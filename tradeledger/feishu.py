"""飞书上记账、查账（方案第 26 节）：常驻的服务用长连接连飞书的自建应用「账房」（服务主动连出去，不开公网），
你在手机飞书上给它说一句，走对话页同一个 chat.reply 填成草稿，回一张卡片，点「存」才记进账本；每天早上把提醒推一张卡片给你。

- 设置（settings 的 feishu）：App ID、App Secret（页面上只给最后 4 位）、你的 open_id（最近给账房说话的人，提醒推给他）、
  问数按哪种本位币折、推不推提醒。不认人：飞书上只有应用「可用范围」里的人找得到账房，可用范围只放你
- 当前的飞书对话（settings 的 feishu_chat）：离上一句超过 4 小时的、说了「新对话」的，下一句开新的
- Link 管连接：长连接收消息和按钮回调用飞书官方 SDK（lark-oapi），发消息、改卡片走开放接口
- Bot 管一句话和按钮：「存」「不要」「新对话」、别的交给对话；一句一句排着处理，不耽误长连接
- Pusher 管提醒：每天早上 9 点（北京时间）以后推一次，那会儿服务没在跑的，起来了当天补；每月 1–7 号另推一张上个月底按流水算的
  余额，对一下（填过的不列），点「都对上了」按这些数记成月底的余额（Bot.month_end_ok）
"""

from __future__ import annotations

import asyncio
import json
import logging
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import httpx
from fastapi import HTTPException

from . import calc, chat, db, dca, feishu_card, monthly

log = logging.getLogger(__name__)

BASE = "https://open.feishu.cn"
TIMEOUT = 20
RETRY_MAX = 60  # 断了以后隔几秒再连，1、2、4……最多 60 秒
STOPPED_WAIT = 600  # App Secret 不对这类：改了设置马上再试，没改的 10 分钟后再试
PUSH_AT = 9  # 每天几点以后推提醒（北京时间）
PUSH_RETRY = 1800  # 推提醒没成的，半小时后再试
TICK = 60  # 隔多久看一次要不要推提醒
NEW_CHAT = "新对话"
CHAT_IDLE = timedelta(hours=4)  # 离上一句超过这么久，下一句开新的对话（11-28 定的：先改成 12 小时，嫌太久改成 4 小时；以前是按天）
_COMMAND = re.compile(r"(存|不要)((?:\s*\d+)*)")


# ---------- 设置 ----------

def config(c) -> dict:
    """设置页上填的：app_id、secret、user（最近给账房说话的人的 open_id）、base（问数、提醒按哪种本位币折）、push（推不推提醒）。"""
    try:
        got = json.loads(db.setting(c, "feishu") or "null")
    except ValueError:
        got = None
    got = got if isinstance(got, dict) else {}
    out = {k: v if isinstance(v := got.get(k), str) and v else None for k in ("app_id", "secret", "user")}
    out["base"] = got.get("base") if got.get("base") in calc.BASES else "CNY"
    out["push"] = got.get("push") is not False
    return out


def save(c, **changes) -> dict:
    """设置页上改 App ID、App Secret、本位币、推不推提醒，带了哪项改哪项，空着是清掉。换了 App ID，记的 open_id 也清掉
    （open_id 每个应用不一样）。"""
    now = config(c)
    if "app_id" in changes:
        app_id = (changes["app_id"] or "").strip() or None
        if app_id and not re.fullmatch(r"cli_[0-9A-Za-z]{1,40}", app_id):
            raise db.Refused("App ID 写得不对：在飞书开放平台的「凭证与基础信息」里复制，cli_ 开头")
        if app_id != now["app_id"]:
            now["user"] = None
        now["app_id"] = app_id
    if "secret" in changes:
        secret = (changes["secret"] or "").strip() or None
        if secret and (len(secret) > 100 or not secret.isascii() or not secret.isprintable() or re.search(r"\s", secret)):
            raise db.Refused("App Secret 里有空格、中文或者别的字，看看是不是多复制了")
        now["secret"] = secret
    if "base" in changes:
        if changes["base"] not in calc.BASES:
            raise db.Refused(f"本位币只能是 {'、'.join(calc.BASES)}")
        now["base"] = changes["base"]
    if "push" in changes:
        now["push"] = bool(changes["push"])
    _write(c, now)
    return now


def set_user(c, open_id: str | None) -> None:
    now = config(c)
    now["user"] = open_id
    _write(c, now)


def _write(c, conf: dict) -> None:
    out = {k: v for k, v in conf.items() if v and k != "push"}
    if not conf["push"]:
        out["push"] = False
    db.set_setting(c, "feishu", json.dumps(out, ensure_ascii=False))


def current_chat(c, now: datetime) -> int | None:
    """当前的飞书对话：离在飞书上说的上一句不到 4 小时、还在的；超过了、删掉了、说了「新对话」的是 None（下一句开新的）。
    以前按天记的（只有 day，没有 at）照这个对话最后一次说话的时间算。"""
    try:
        got = json.loads(db.setting(c, "feishu_chat") or "null")
    except ValueError:
        got = None
    if not isinstance(got, dict) or not isinstance(got.get("id"), int):
        return None
    row = chat.get_chat_row(c, got["id"])
    if row is None:
        return None
    try:
        last = datetime.fromisoformat(got.get("at") or row["updated_at"])
    except (TypeError, ValueError):
        return None
    return got["id"] if now - last <= CHAT_IDLE else None


def set_current_chat(c, chat_id: int | None, now: datetime) -> None:
    """记下当前的对话和这一句的时间（每说一句都记，4 小时从最后一句算）。"""
    db.set_setting(c, "feishu_chat", json.dumps({"id": chat_id, "at": now.isoformat(timespec="seconds")}) if chat_id else None)


# ---------- 连接 ----------

class Stopped(Exception):
    """接着连也没用的（App ID、App Secret 不对，应用没开长连接……）：等改了设置再连。"""


class Dropped(Exception):
    """连接断了，过一会儿接着连。"""


class SendError(Exception):
    pass


Session = Callable[[dict, Callable, Callable, Callable[[], bool], Callable], None]


class Link:
    """连飞书的线程。open_conn 读设置；on_message 收到一句话时调（在长连接的线程里，要马上返回）；on_card 点了按钮时调，
    3 秒内要回（{"toast": …, "card": …}）。session 是测试换成本机假的长连接用的，transport 换掉开放接口。"""

    def __init__(self, open_conn: Callable, on_message: Callable[[dict], None], on_card: Callable[[dict], dict],
                 base: str = BASE, transport: httpx.BaseTransport | None = None, session: Session | None = None):
        self.open_conn, self.on_message, self.on_card, self.base = open_conn, on_message, on_card, base
        self.session = session or sdk_session
        self.http = httpx.Client(timeout=TIMEOUT, transport=transport)
        self.lock = threading.Lock()
        self.wake, self.stopping = threading.Event(), threading.Event()
        self.token: tuple[str, str, str, float] | None = None  # （app_id，secret，凭证，几点过期）
        self.state = {"state": "off", "since": None, "error": None}
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name="tradeledger-feishu", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stopping.set()
        self.wake.set()

    def reconnect(self) -> None:
        """设置改了：断开，按新的设置马上再连。"""
        self.wake.set()

    def status(self) -> dict:
        with self.lock:
            return dict(self.state)

    def _set(self, state: str, error: str | None = None) -> None:
        with self.lock:
            changed = state != self.state["state"]
            self.state.update(state=state, error=error)
            if changed:
                self.state["since"] = db.now_bj().isoformat(timespec="seconds")

    def _conf(self) -> dict:
        c = self.open_conn()
        try:
            return config(c)
        finally:
            c.close()

    def _sleep(self, seconds: float | None) -> None:
        self.wake.wait(seconds)
        self.wake.clear()

    def _alive(self) -> bool:
        return not (self.wake.is_set() or self.stopping.is_set())

    def _run(self) -> None:
        wait = 1
        while not self.stopping.is_set():
            try:
                conf = self._conf()
            except Exception as e:  # noqa: BLE001  库一时打不开：过一会儿再试
                self._set("retrying", f"读不到设置：{e}")
                self._sleep(RETRY_MAX)
                continue
            if not (conf["app_id"] and conf["secret"]):
                self._set("off")
                self._sleep(None)
                continue
            try:
                self._set("connecting")
                self.access_token(conf)  # App ID、App Secret 不对的，在这里就知道
                self.wake.clear()
                self.session(conf, self.on_message, self.on_card, self._alive, self._set)
                if self._alive():
                    raise Dropped("连接断了，在重连")
                wait = 1
                continue
            except Stopped as e:
                self._set("stopped", str(e))
                self._sleep(STOPPED_WAIT)
                continue
            except Dropped as e:
                self._set("retrying", str(e))
            except Exception as e:  # noqa: BLE001  没联网、飞书那边出错：过一会儿再连
                log.warning("飞书连接出错：%r", e)
                self._set("retrying", _why(e))
            self._sleep(wait)
            wait = min(wait * 2, RETRY_MAX)

    def access_token(self, conf: dict) -> str:
        """调用凭证（tenant_access_token）：两小时一换，快过期的前一分钟换新的；发消息、改卡片都用它。"""
        with self.lock:
            t = self.token
            if t and t[:2] == (conf["app_id"], conf["secret"]) and time.time() < t[3] - 60:
                return t[2]
        r = self.http.post(f"{self.base}/open-apis/auth/v3/tenant_access_token/internal",
                           json={"app_id": conf["app_id"], "app_secret": conf["secret"]})
        if r.status_code >= 500:
            raise Dropped(f"飞书那边出错了（{r.status_code}），在重连")
        data = _json(r)
        if data.get("code") != 0 or not data.get("tenant_access_token"):
            raise Stopped(f"取调用凭证没成，看看 App ID 和 App Secret 对不对（{data.get('code')}：{data.get('msg') or r.status_code}）")
        try:
            expires = int(data.get("expire") or 7200)
        except (TypeError, ValueError):
            expires = 7200
        with self.lock:
            self.token = (conf["app_id"], conf["secret"], data["tenant_access_token"], time.time() + expires)
        return data["tenant_access_token"]

    def call(self, method: str, path: str, **kw) -> dict:
        r = self.http.request(method, self.base + path, headers={"Authorization": f"Bearer {self.access_token(self._conf())}"}, **kw)
        data = _json(r)
        if r.status_code >= 300 or data.get("code"):
            raise SendError(f"{data.get('code') or r.status_code} {data.get('msg') or ''}".strip())
        return data.get("data") or {}

    def send(self, open_id: str, card: dict) -> str | None:
        """发一张卡片给这个人，回飞书的消息编号。"""
        data = self.call("POST", "/open-apis/im/v1/messages", params={"receive_id_type": "open_id"},
                         json={"receive_id": open_id, "msg_type": "interactive", "content": json.dumps(card, ensure_ascii=False)})
        return data.get("message_id")

    def patch(self, message_id: str, card: dict) -> None:
        """换掉发出去的一张卡片（14 天以内的；卡片要是 update_multi 的）。"""
        self.call("PATCH", f"/open-apis/im/v1/messages/{message_id}", json={"content": json.dumps(card, ensure_ascii=False)})


def sdk_session(conf: dict, on_message: Callable, on_card: Callable, alive: Callable[[], bool], set_state: Callable) -> None:
    """用飞书官方 SDK 连一次长连接，连着直到 alive() 是 False；中间断了 SDK 自己接回去。
    SDK 的 start() 连上就一直跑、停不下来，这里照它 start() 里的几步自己走（_connect、_ping_loop、_disconnect），
    在自己的线程里开一个新的事件循环（SDK 用模块里的 loop 建任务，所以连之前换成这个）。"""
    import lark_oapi as lark
    from lark_oapi.ws import client as ws
    from lark_oapi.ws.exception import ClientException

    loop = asyncio.new_event_loop()
    ws.loop = loop
    cli = lark.ws.Client(conf["app_id"], conf["secret"], event_handler=sdk_handler(on_message, on_card),
                         log_level=lark.LogLevel.WARNING)
    cli.on_reconnecting = lambda: set_state("retrying", "断了，在重连")
    cli.on_reconnected = lambda: set_state("on")

    async def run() -> None:
        await cli._connect()
        set_state("on")
        loop.create_task(cli._ping_loop())
        while alive():
            await asyncio.sleep(0.5)

    try:
        loop.run_until_complete(run())
    except ClientException as e:
        raise Stopped(f"飞书不让连（{e}）：看看应用发布了没有、事件和回调是不是选的长连接") from e
    finally:
        tasks = [t for t in asyncio.all_tasks(loop) if not t.done()]
        for t in tasks:
            t.cancel()
        loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
        loop.run_until_complete(cli._disconnect())
        loop.close()


def sdk_handler(on_message: Callable, on_card: Callable):
    """飞书推来的事件换成账本自己的 dict：一句话 {message_id, chat_type, message_type, content, open_id}，
    点了按钮 {open_id, value, message_id}，回调回的 dict 交给 SDK 回给飞书。"""
    import lark_oapi as lark
    from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse

    def message(e) -> None:
        m, s = e.event.message, e.event.sender
        on_message({"message_id": m.message_id, "chat_type": m.chat_type, "message_type": m.message_type,
                    "content": m.content, "open_id": s.sender_id.open_id if s and s.sender_id else None})

    def click(e) -> P2CardActionTriggerResponse:
        ev = e.event
        return P2CardActionTriggerResponse(on_card({
            "open_id": ev.operator.open_id if ev.operator else None,
            "value": (ev.action.value if ev.action else None) or {},
            "message_id": ev.context.open_message_id if ev.context else None}))

    return lark.EventDispatcherHandler.builder("", "") \
        .register_p2_im_message_receive_v1(message) \
        .register_p2_card_action_trigger(click) \
        .build()


def _json(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        return {"msg": r.text[:200]}
    return data if isinstance(data, dict) else {}


def _why(e: Exception) -> str:
    if isinstance(e, httpx.TimeoutException):
        return "飞书那边一直没回，在重连"
    if isinstance(e, (httpx.HTTPError, OSError)):
        return "连不上飞书（没联网？），在重连"
    return f"出错了（{type(e).__name__}），在重连"


# ---------- 一句话、一个按钮 ----------

class Bot:
    """收到的一句话：单聊里说的交给对话，回一张卡片；按钮：存、不要，回一张按库里现在的样子重画的卡片。
    ask_for(model) 给出问模型的函数（对话页同一个）；check 是存草稿前的字段检查；save(c, draft_id) 和页面上点「存」一样。
    send(open_id, card) 发一张卡片，patch(message_id, card) 换掉发出去的一张。today、now 是测试换成固定的日子用的。"""

    def __init__(self, open_conn: Callable, send: Callable, ask_for: Callable, check: chat.Check, save: Callable,
                 today: Callable[[], date] = calc.today_bj, now: Callable[[], datetime] = db.now_bj,
                 patch: Callable | None = None):
        self.open_conn, self.send, self.ask_for, self.check, self.save = open_conn, send, ask_for, check, save
        self.patch = patch
        self.today, self.now = today, now
        self.lock = threading.Lock()
        self.seen: deque[str] = deque(maxlen=500)
        self.last_error: str | None = None
        self.queue: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None

    # 长连接的线程收到一句就放进来，另一个线程一句一句处理（问模型要几秒，飞书 3 秒没回完会再推一次）
    def put(self, d: dict) -> None:
        mid = d.get("message_id")
        with self.lock:
            if mid in self.seen:
                return
            self.seen.append(mid)
        self._enqueue(d)

    def _enqueue(self, d: dict) -> None:
        self.queue.put(d)
        if self.worker is None:
            self.worker = threading.Thread(target=self._drain, name="tradeledger-feishu-bot", daemon=True)
            self.worker.start()

    def _drain(self) -> None:
        while True:
            d = self.queue.get()
            try:
                self.later(d) if d.get("job") else self.handle(d)
            except Exception:  # noqa: BLE001  这一句出错不影响下一句
                log.exception("飞书上的一句没处理成")

    def view(self) -> dict:
        with self.lock:
            return {"last_error": self.last_error}

    def handle(self, d: dict) -> None:
        open_id = d.get("open_id")
        if d.get("chat_type") != "p2p" or not open_id:  # 群里的不理
            return
        c = self.open_conn()
        try:
            conf = config(c)
            if open_id != conf["user"]:  # 提醒推给最近给账房说话的人
                set_user(c, open_id)
            try:
                card = self.answer(c, conf, _text(d))
            except Exception:  # noqa: BLE001  账本这边出了岔子：回一句，别让你干等
                log.exception("飞书上的一句没处理成")
                card = feishu_card.text_card("账本这边出错了，这句没记，再发一次试试")
        finally:
            c.close()
        try:
            self.send(open_id, card)
            with self.lock:
                self.last_error = None
        except Exception as e:  # noqa: BLE001  回不出去：设置页上写原因
            log.warning("飞书回消息没成：%r", e)
            with self.lock:
                self.last_error = f"{self.now().strftime('%m-%d %H:%M')} 回消息没成：{e}"

    def answer(self, c, conf: dict, text: str | None) -> dict:
        """你说的一句 → 回的一张卡片。"""
        if not text:
            return feishu_card.text_card("说一句话就行，图片、语音还认不了")
        today = self.today()
        if text == NEW_CHAT:
            set_current_chat(c, None, self.now())
            return feishu_card.text_card("好，下一句开一个新的对话")
        cmd = _COMMAND.fullmatch(text)
        ids = [int(x) for x in cmd.group(2).split()] if cmd else []
        # 「存 2000」像是存现金：写了编号、又一张都没有这个编号的草稿，当成一句话交给模型
        if cmd and (not ids or db.rows(c, "SELECT id FROM chat_drafts WHERE id = ANY(%s)", (ids,))):
            if not ids:
                ids = self._latest_pending(c)
                if not ids:
                    return feishu_card.text_card("没有等着存的草稿；要记什么直接说")
            lines, rich = self.act(c, cmd.group(1), ids, today)
            # AI 复盘的结论里有加粗、列表，记号已经换过了；别的是平常的字
            return feishu_card.card([feishu_card.md("\n".join(lines))]) if rich else feishu_card.text_card("\n".join(lines))
        now = self.now()
        chat_id = current_chat(c, now)
        row = chat.get_chat_row(c, chat_id) if chat_id else None
        try:
            # 问数按原来的币种列，说了「以人民币展示」才折（11-27 定的）；每月的账、投资收益按设置页上挑的折
            got = chat.reply(c, chat_id, text, self.ask_for(row["model"] if row else None), self.check, today=today,
                             base=conf["base"], convert=False)
        except chat.LLMError as e:
            return feishu_card.text_card(f"没回成：{e}")
        except HTTPException as e:  # 没填模型的接口地址、key，没挑默认模型
            return feishu_card.text_card(f"没回成：{e.detail}")
        except (db.Refused, db.NotFound, db.Conflict) as e:
            return feishu_card.text_card(str(e))
        if chat_id is None:
            chat.rename_chat(c, got["chat"]["id"], f"飞书 {now.strftime('%m-%d %H:%M')}")
        set_current_chat(c, got["chat"]["id"], now)
        return self._turn(c, got["chat"]["id"], got["messages"][-1]["id"], today)

    def click(self, d: dict) -> dict:
        """点了卡片上的按钮（{"act": "save" 或 "drop", "ids": [12, 13]}）：和页面上点「存」「不要了」一样，
        回一句提示和按库里现在的样子重画的这张卡片（飞书要 3 秒内回）。月初对余额那张的「都对上了」见 month_end_ok。"""
        value = d.get("value") or {}
        act = value.get("act")
        if act == feishu_card.MONTH_END_OK:
            return self.month_end_ok(value)
        ids = [x for x in value.get("ids") or [] if isinstance(x, int)]
        if act not in ("save", "drop") or not ids:
            return {"toast": {"type": "error", "content": "看不懂这个按钮"}}
        today = self.today()
        c = self.open_conn()
        try:
            if act == "save" and db.rows(c, "SELECT id FROM chat_drafts WHERE id = ANY(%s) AND kind = 'review' AND status = 'pending'",
                                         (ids,)):
                # AI 复盘要等模型一阵子，飞书 3 秒就不等了：先回一句，后台跑完把结论接在这张卡片上
                self._enqueue({"job": "save", "ids": ids, "message_id": d.get("message_id"), "open_id": d.get("open_id")})
                return {"toast": {"type": "info", "content": "在复盘，要一会儿，好了结论接在这张卡片上"}}
            lines, _ = self.act(c, "存" if act == "save" else "不要", ids, today)
            got = db.rows(c, "SELECT m.chat_id, d.message_id FROM chat_drafts d JOIN chat_messages m ON m.id = d.message_id "
                             "WHERE d.id = %s", (ids[0],))
            card = self._turn(c, got[0]["chat_id"], got[0]["message_id"], today) if got else None
        except Exception:  # noqa: BLE001
            log.exception("飞书上的按钮没处理成")
            return {"toast": {"type": "error", "content": "账本这边出错了，没存成，再点一次试试"}}
        finally:
            c.close()
        good = not any(x.startswith(("没存成", "⚠️", "已经", "没复盘成", "没有")) or "不用存" in x for x in lines)
        tip = lines[0] if len(ids) == 1 else (f"{'存了' if act == 'save' else '不要了'} {len(lines)} 张" if good else "；".join(lines))
        out = {"toast": {"type": "success" if good else "warning", "content": tip[:120]}}
        if card:
            out["card"] = {"type": "raw", "data": card}
        return out

    def month_end_ok(self, value: dict) -> dict:
        """月初对余额那张点了「都对上了」（{"month_end": "2026-11-30", "rows": [[账户, 货币, 卡片上的数], …]}）：重新按流水算一遍，
        还没填过、数也没变的按这个数记成月底的余额，几行一起记或者都不记（和「每月」里填月底的余额一样过字段检查、进修改记录）；
        之前填过的不再记；按流水算的变了的（中间补记了流水）不记，卡片上写新的数再对一下。回一句提示和重画的这张卡片。"""
        today = self.today()
        try:
            me = date.fromisoformat(value.get("month_end") or "")
            rows = [(int(a), str(cur), Decimal(str(v))) for a, cur, v in value.get("rows") or []]
        except (TypeError, ValueError, InvalidOperation):
            rows, me = [], None
        if not rows or me is None or me != calc.month_end(me) or me >= today:
            return {"toast": {"type": "error", "content": "看不懂这个按钮"}}
        c = self.open_conn()
        try:
            data = db.load_all(c)
            now = {(r["account_id"], r["currency"]): r for r in monthly.month_end_rows(data, today, me, config(c)["base"])}
            names = {a["id"]: a["name"] for a in data["accounts"]}
            out, save = [], []
            for aid, cur, v in rows:
                r = now.get((aid, cur))
                if r is None:
                    out.append({"account_id": aid, "name": names.get(aid, "这个账户"), "currency": cur, "amount": v, "status": "gone"})
                elif r["filled"]:
                    out.append({**r, "amount": v, "status": "filled"})
                elif r["amount"] != v:
                    out.append({**r, "status": "changed", "was": v})
                else:
                    out.append({**r, "status": "saved"})
                    save.append(self.check("balances", {"account_id": aid, "currency": cur, "on_date": me.isoformat(), "amount": str(v)}))
            with c.transaction():
                for row in save:
                    db.insert_in_tx(c, "balances", row)
        except Exception:  # noqa: BLE001
            log.exception("飞书上的「都对上了」没处理成")
            return {"toast": {"type": "error", "content": "账本这边出错了，没记成，再点一次试试"}}
        finally:
            c.close()
        changed = sum(r["status"] == "changed" for r in out)
        tip = f"记了 {len(save)} 个 {me.month} 月底的余额" if save else "一个都没记"
        if changed:
            tip += f"；{changed} 个按流水算的变了，再对一下"
        elif not save:
            tip = "都填过了，没再记"
        return {"toast": {"type": "warning" if changed else "success", "content": tip},
                "card": {"type": "raw", "data": feishu_card.month_end_card(me, out)}}

    def later(self, job: dict) -> None:
        """点了按钮、要跑一阵子的（AI 复盘）：跑完按库里现在的样子重画那张卡片换上去；换不了的另发一张。"""
        today = self.today()
        c = self.open_conn()
        try:
            lines, rich = self.act(c, "存", job["ids"], today)
            got = db.rows(c, "SELECT m.chat_id, d.message_id FROM chat_drafts d JOIN chat_messages m ON m.id = d.message_id "
                             "WHERE d.id = %s", (job["ids"][0],))
            card = self._turn(c, got[0]["chat_id"], got[0]["message_id"], today) if got else None
        finally:
            c.close()
        try:
            if card is None or not job.get("message_id") or self.patch is None:
                raise SendError("没有原来那张卡片")
            self.patch(job["message_id"], card)
            if not rich:  # 没复盘成：卡片还是原来的样子，另外说一句为什么
                self.send(job["open_id"], feishu_card.text_card("\n".join(lines)))
        except Exception as e:  # noqa: BLE001  换不了原来那张：另发一张
            log.warning("飞书改卡片没成：%r", e)
            try:
                self.send(job["open_id"], card or feishu_card.card([feishu_card.md("\n".join(lines))]))
            except Exception as e2:  # noqa: BLE001
                with self.lock:
                    self.last_error = f"{self.now().strftime('%m-%d %H:%M')} 回消息没成：{e2}"

    def act(self, c, verb: str, ids: list[int], today: date) -> tuple[list[str], bool]:
        """「存」「不要」几张草稿：和页面上点「存」「不要了」一样，一张一行写结果；AI 复盘是点了才跑，结论接在后面
        （几行 markdown，第二个回的是 True）。"""
        names = self._names(c, today)
        lines, rich = [], False
        for i in ids:
            try:
                d = chat.get_draft(c, i)
            except db.NotFound as e:
                lines.append(str(e))
                continue
            what = feishu_card.view(d, names).line()
            if d["kind"] in chat.NO_SAVE:
                lines.append(f"{what}：是账本算给你看的数，不用存")
            elif d["status"] != "pending":
                lines.append(f"{'已经存过了' if d['status'] == 'saved' else '已经说了不要'}：{what}")
            elif verb == "不要":
                chat.mark_draft(c, i, "dropped")
                lines.append(f"不要了：{what}")
            elif d["problems"]:
                lines.append(f"⚠️ 还没填好：{what}（{'；'.join(d['problems'])}）。直接说哪里不对让它重填，或者去页面上改一下")
            else:
                try:
                    done = self.save(c, i) or {}
                    if done.get("result"):  # AI 复盘：结论接在后面
                        lines += feishu_card.review_result(done["result"])
                        rich = True
                    else:
                        lines.append(f"✅ 存了：{what}")
                except (db.Refused, db.Conflict, db.NotFound) as e:
                    lines.append(f"没存成：{what}，{e}")
                except HTTPException as e:
                    lines.append(f"没存成：{what}，{e.detail}")
                except chat.LLMError as e:
                    lines.append(f"没复盘成：{e}")
        return lines, rich

    def _names(self, c, today: date) -> feishu_card.Names:
        return feishu_card.Names(db.rows(c, "SELECT id, name, region FROM accounts"), today)

    def _turn(self, c, chat_id: int, message_id: int, today: date) -> dict:
        """对话里的一轮按库里现在的样子写成卡片；撤销的那张要找这个会话里别的草稿。"""
        msgs = chat.get_chat(c, chat_id)["messages"]
        mine = {d["id"]: d for m in msgs for d in m.get("drafts") or []}
        message = next(m for m in msgs if m["id"] == message_id)
        return feishu_card.turn(message, self._names(c, today), mine.get)

    def _latest_pending(self, c) -> list[int]:
        chat_id = current_chat(c, self.now())
        if chat_id is None:
            return []
        for m in reversed(chat.get_chat(c, chat_id)["messages"]):
            pending = [d["id"] for d in feishu_card.savable(m.get("drafts") or [])]
            if pending:
                return pending
        return []


def _text(d: dict) -> str | None:
    if d.get("message_type") != "text":
        return None
    try:
        got = json.loads(d.get("content") or "{}")
    except ValueError:
        return None
    return (got.get("text") or "").strip() if isinstance(got, dict) else None


# ---------- 每天的提醒 ----------

class Pusher:
    """每天早上 9 点以后，把今天要还要扣、过了日期还没确认的，和总览最上面的提醒，合成一张卡片推给你；每月 1–7 号另推一张
    上个月底按流水算的余额，对一下（monthly.month_end_check，填过的不列）。没有要提醒的不推。
    那会儿服务没在跑的，起来了当天补；推过的记在 settings 的 feishu_pushed，一天一次。"""

    def __init__(self, open_conn: Callable, send: Callable, now: Callable[[], datetime] = db.now_bj):
        self.open_conn, self.send, self.now = open_conn, send, now
        self.lock = threading.Lock()
        self.tried = 0.0
        self.last_error: str | None = None

    def view(self) -> dict:
        with self.lock:
            return {"push_error": self.last_error}

    def tick(self) -> bool:
        """到点了、今天还没推的推一次；推了回 True。"""
        now = self.now()
        if now.hour < PUSH_AT or time.time() - self.tried < PUSH_RETRY:
            return False
        today = now.date()
        c = self.open_conn()
        try:
            conf = config(c)
            if not (conf["push"] and conf["user"] and conf["app_id"] and conf["secret"]):
                return False
            if db.setting(c, "feishu_pushed") == today.isoformat():
                return False
            self.tried = time.time()
            due, alerts, check = collect(c, today, conf["base"])
            if due or alerts:
                self.send(conf["user"], feishu_card.reminders(today, due, alerts))
            if check:  # 单独一张：点了「都对上了」只换这张
                self.send(conf["user"], feishu_card.month_end_card(check["month_end"], check["rows"]))
            db.set_setting(c, "feishu_pushed", today.isoformat())
        except Exception as e:  # noqa: BLE001  推不出去：设置页上写原因，半小时后再试
            log.warning("飞书推提醒没成：%r", e)
            with self.lock:
                self.last_error = f"{now.strftime('%m-%d %H:%M')} 推提醒没成：{e}"
            return False
        finally:
            c.close()
        with self.lock:
            self.last_error = None
        return bool(due or alerts or check)


def collect(c, today: date, base: str) -> tuple[list[dict], list[dict], dict | None]:
    """要推的：总览「这个月」那张表里今天要还要扣、过了日期还没确认的，总览最上面的提醒（和打开总览算的一样），
    每月 1–7 号上个月底按流水算、还没填过的余额。"""
    dca.sync(c, today)  # 每个交易日扣的定投记到今天，和打开总览一样
    data = db.load_all(c)
    s = monthly.add_to_summary(calc.build_summary(data, today, db.now_bj(), base=base), data, today)
    due = []
    for r in s["this_month"]["loans"]:
        if r["due"] <= today and not r["confirmed"]:
            due.append({"due": r["due"], "text": f"{r['name']} 第 {r['period']} 期要还 {feishu_card.amt(r['payment'], r['currency'])}"})
    for r in s["this_month"]["dca"]:
        if r.get("due") and r["due"] <= today and not r.get("confirmed") and not r.get("skipped"):
            due.append({"due": r["due"], "text": f"定投 {r['name']} 要扣 {feishu_card.amt(r['amount'], r['currency'])}"})
    due.sort(key=lambda r: r["due"])
    return due, [{"level": a["level"], "text": a["text"]} for a in s["alerts"]], monthly.month_end_check(data, today, base)


# ---------- 合起来 ----------

class Service:
    """server.create_app 里一个：Link 连飞书，Bot 处理一句句话和按钮，Pusher 每天推提醒。start 只在常驻的服务里调。"""

    def __init__(self, open_conn: Callable, ask_for: Callable, check: chat.Check, save: Callable,
                 transport: httpx.BaseTransport | None = None, session: Session | None = None, base: str = BASE):
        self.open_conn = open_conn
        self.link = Link(open_conn, self._message, self._card, base=base, transport=transport, session=session)
        self.bot = Bot(open_conn, self.link.send, ask_for, check, save, patch=self.link.patch)
        self.pusher = Pusher(open_conn, self.link.send)
        self.started = False
        self.stopping = threading.Event()

    def _message(self, d: dict) -> None:
        self.bot.put(d)

    def _card(self, d: dict) -> dict:
        return self.bot.click(d)

    def start(self) -> None:
        self.started = True
        self.link.start()
        threading.Thread(target=self._push_loop, name="tradeledger-feishu-push", daemon=True).start()

    def _push_loop(self) -> None:
        while not self.stopping.is_set():
            try:
                self.pusher.tick()
            except Exception:  # noqa: BLE001
                log.exception("飞书推提醒出错")
            self.stopping.wait(TICK)

    def stop(self) -> None:
        self.stopping.set()
        self.link.stop()

    def changed(self) -> None:
        """设置页上改了 App ID、App Secret：按新的马上重连。"""
        self.link.reconnect()

    def view(self, c) -> dict:
        """设置页上的飞书那一块：App ID、填没填 App Secret（只给最后 4 位）、提醒推给谁（open_id 的前 8 位）、本位币、
        推不推提醒、今天推过没有、连着没有、上次回消息、推提醒没成的原因。"""
        conf = config(c)
        s = conf["secret"]
        return {"app_id": conf["app_id"], "has_secret": s is not None, "secret_tail": s[-4:] if s and len(s) >= 16 else None,
                "user": conf["user"][:8] if conf["user"] else None, "base": conf["base"], "push": conf["push"],
                "pushed": db.setting(c, "feishu_pushed"), "running": self.started, **self.link.status(),
                **self.bot.view(), **self.pusher.view()}
