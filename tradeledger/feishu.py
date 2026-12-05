"""飞书上记账、查账（方案第 26 节）：常驻的服务用长连接连飞书的自建应用「账房」（服务主动连出去，不开公网），
你在手机飞书上给它说一句，走对话页同一个 chat.reply 填成草稿，回一张卡片，点「存」才记进账本；每天早上把提醒推一张卡片给你。

- 设置（settings 的 feishu）：App ID、App Secret（页面上只给最后 4 位）、你的 open_id（最近给账房说话的人，提醒推给他）、
  推不推提醒。问数、提醒折成设置页上挑的本位币（settings 的 base，和网页一个）。
  不认人：飞书上只有应用「可用范围」里的人找得到账房，可用范围只放你
- 当前的飞书对话（settings 的 feishu_chat）：离上一句超过 4 小时的、说了「新对话」的，下一句开新的
- Link 管连接：长连接收消息和按钮回调用飞书官方 SDK（lark-oapi），发消息、改卡片走开放接口
- Bot 管一句话和按钮：「存」「不要」「新对话」、别的交给对话；一句一句排着处理，不耽误长连接。
  要等模型的先回一张「在想」的卡片（Progress，12-05 加的）：看了图、看了哪几块数一步一步改上去，回好了换成回答。
  截图（11-28 加的）：从飞书取下来，看图的模型抄成字，再像一句话那样交给对话；文件不认是哪家的，问你是哪个账户的交易记录，
  点了照网页「导入交易记录」导入（不经过模型）
- Pusher 管提醒：每天早上 9 点（北京时间）以后推一次，那会儿服务没在跑的，起来了当天补；休息日另推「这周的账户」（weekly，
  第 28 节）：嘉信导没导这周的、常用账户按流水算的余额，点「都对上了」按这些数记成那天的余额（Bot.week_ok）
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
from pathlib import Path

import httpx
from fastapi import HTTPException

from . import calc, chat, db, dca, feishu_card, ledger, monthly, weekly
from .journal import pipeline

log = logging.getLogger(__name__)

BASE = "https://open.feishu.cn"
TIMEOUT = 20
RETRY_MAX = 60  # 断了以后隔几秒再连，1、2、4……最多 60 秒
STOPPED_WAIT = 600  # App Secret 不对这类：改了设置马上再试，没改的 10 分钟后再试
PUSH_AT = 9  # 每天几点以后推提醒（北京时间）
PUSH_RETRY = 1800  # 推提醒没成的，半小时后再试
TICK = 60  # 隔多久看一次要不要推提醒
HEARTBEAT = 10  # 「在想」的卡片隔多久没动，改一下走了几秒（看得出还在想；飞书一条消息一秒最多改 5 次）
NEW_CHAT = "新对话"
CHAT_IDLE = timedelta(hours=4)  # 离上一句超过这么久，下一句开新的对话（11-28 定的：先改成 12 小时，嫌太久改成 4 小时；以前是按天）
_COMMAND = re.compile(r"(存|不要)((?:\s*\d+)*)")
# 图片、文件（11-28 加的）：图交给看图的模型抄成字再走对话；文件问是哪个账户的交易记录，点了照网页「导入交易记录」导入
FETCH_TIMEOUT = 60
MAX_IMAGES = 4  # 一条消息最多看几张图
MAX_IMAGE = 10 * 1024 * 1024  # 一张图最大多少字节（几家看图的接口 data: 地址大多限 10 MB）
MAX_FILE = 64 * 1024 * 1024  # 交易记录的文件最大多少字节（和网页上传的一样）
IMAGE_EXT = {"png", "jpg", "jpeg", "webp", "gif", "bmp"}  # 当成文件发的截图，照图看
EXPORT_EXT = {"json", "csv"}
_KEY = re.compile(r"[A-Za-z0-9_\-]{1,200}")  # 消息编号、图片和文件的 key：只放进地址里用，别的字不要
NO_SCOPE = {99991672, 99991679}  # 飞书说应用没开要的权限
# 飞书缺权限的报错照原话写着要哪几个：「One of the following scopes is required: [im:message.history:readonly, …]」
_SCOPES = re.compile(r"scopes? (?:is |are )?required: ?\[([^\]]*)\]", re.I)
SCOPE_NAMES = {"im:message:readonly": "获取单聊、群组消息", "im:message": "获取与发送单聊、群组消息",
               "im:resource": "获取与上传图片或文件资源"}


def need_scope(msg: str) -> str:
    """飞书说账房缺权限：照它的原话列出要开哪几个（几个的开任一个就行），只读的那个放前面。"""
    got = _SCOPES.search(msg)
    scopes = [s.strip() for s in got.group(1).split(",") if s.strip()] if got else []
    scopes.sort(key=lambda s: (not s.endswith(":readonly"), s != "im:message:readonly"))
    names = "、".join(f"「{SCOPE_NAMES[s]}」（{s}）" if s in SCOPE_NAMES else s for s in scopes)
    if not names:
        return f"飞书说账房缺权限（{msg[:120]}）：到飞书开放平台看看，开了发布一个新版本以后再发"
    pick = "下面开任一个就行" if len(scopes) > 1 else "开"
    return f"飞书说账房缺权限：到飞书开放平台「权限管理」里搜，{pick}：{names}；开了发布一个新版本以后再发"


# ---------- 设置 ----------

def config(c) -> dict:
    """设置页上填的：app_id、secret、user（最近给账房说话的人的 open_id）、push（推不推提醒）；base 是设置页上挑的本位币
    （问数、提醒按它折，和网页一个，存在 settings 的 base，不在飞书这份里）。"""
    try:
        got = json.loads(db.setting(c, "feishu") or "null")
    except ValueError:
        got = None
    got = got if isinstance(got, dict) else {}
    out = {k: v if isinstance(v := got.get(k), str) and v else None for k in ("app_id", "secret", "user")}
    out["base"] = db.base(c)
    out["push"] = got.get("push") is not False
    return out


def pushing(c) -> bool:
    """推不推提醒：填了 App ID、App Secret，没关提醒（每周维护账户要取今年、明年的放假安排，第 28 节）。"""
    conf = config(c)
    return bool(conf["push"] and conf["app_id"] and conf["secret"])


def save(c, **changes) -> dict:
    """设置页上改 App ID、App Secret、推不推提醒，带了哪项改哪项，空着是清掉。换了 App ID，记的 open_id 也清掉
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
    if "push" in changes:
        now["push"] = bool(changes["push"])
    _write(c, now)
    return now


def set_user(c, open_id: str | None) -> None:
    now = config(c)
    now["user"] = open_id
    _write(c, now)


def _write(c, conf: dict) -> None:
    out = {k: v for k, v in conf.items() if v and k not in ("push", "base")}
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


class Unreadable(Exception):
    """你发的图、文件看不了（取不到、太大、格式不对）：照这句话回你。"""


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

    def resource(self, message_id: str, key: str, kind: str) -> tuple[bytes, str | None]:
        """取你发的一条消息里的图片、文件（kind 是 image 或 file）：回（字节，Content-Type）。要应用开了读消息的权限
        （im:message:readonly、im:message.history:readonly、im:message 任一个，11-28 照飞书的报错查的；不是 im:resource）。
        飞书说缺权限的，换一个新的调用凭证再试一次（刚开了权限、手里还是旧凭证）；还是缺的照飞书的原话说要开哪几个。
        取不到的抛 Unreadable，写着为什么。"""
        if not (_KEY.fullmatch(message_id or "") and _KEY.fullmatch(key or "")):
            raise Unreadable("这条消息看不懂")
        what = "图" if kind == "image" else "文件"
        for fresh in (False, True):
            if fresh:
                with self.lock:
                    self.token = None
            try:
                r = self.http.get(f"{self.base}/open-apis/im/v1/messages/{message_id}/resources/{key}", params={"type": kind},
                                  headers={"Authorization": f"Bearer {self.access_token(self._conf())}"}, timeout=FETCH_TIMEOUT)
            except httpx.HTTPError as e:
                raise Unreadable(f"从飞书取{what}没成（{_why(e).removesuffix('，在重连')}），再发一次试试") from e
            ctype = r.headers.get("content-type") or ""
            if r.status_code < 300 and not ctype.startswith("application/json"):
                return r.content, ctype or None
            data = _json(r)
            msg = f"{data.get('code') or r.status_code} {data.get('msg') or ''}".strip()
            if data.get("code") not in NO_SCOPE and not _SCOPES.search(msg):
                raise Unreadable(f"从飞书取{what}没成（{msg[:120]}），再发一次试试")
        log.warning("飞书说账房缺权限：%s", msg[:300])
        raise Unreadable(need_scope(msg))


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

class Progress:
    """一句要等模型的话（12-05 加的）：先回一张「在想」的卡片，每一步改一下（看了图、看了哪几块数、在想），
    隔 HEARTBEAT 秒没动的改一下走了几秒；回好了把这张换成回答（finish），聊天里还是一句一张。
    第一次 step 才发：不用问模型的（存、不要、认不了的）不发，回答照旧另发一张。patch 是 None 的（改不了卡片）不发。
    「在想」的卡片发不出去、改不了的不管，照旧往下做；最后换不了的另发一张。"""

    def __init__(self, send: Callable, patch: Callable | None, open_id: str, heartbeat: float = HEARTBEAT,
                 clock: Callable[[], float] = time.monotonic):
        self.send, self.patch, self.open_id, self.heartbeat, self.clock = send, patch, open_id, heartbeat, clock
        self.start = self.shown_at = clock()
        self.done: list[str] = []
        self.doing: str | None = None
        self.message_id: str | None = None
        self.off = patch is None  # 发不出去、改不了：不再试
        self.lock = threading.Lock()
        self.over = threading.Event()

    def step(self, done: str | None, doing: str) -> None:
        """做完了一步（done，可以是 None）、这会儿在做 doing：卡片上改一下；什么都没变的不改。"""
        with self.lock:
            if self.off or self.over.is_set() or (done is None and doing == self.doing):
                return
            if done:
                self.done.append(done)
            self.doing = doing
            first = self.message_id is None
            self._show()
        if first and self.message_id:
            threading.Thread(target=self._tick, name="tradeledger-feishu-progress", daemon=True).start()

    def _show(self) -> None:
        """照现在的样子发、改一下（拿着 lock 调）。"""
        card = feishu_card.thinking(self.done, self.doing or "在想", int(self.clock() - self.start))
        self.shown_at = self.clock()
        try:
            if self.message_id is None:
                self.message_id = self.send(self.open_id, card)
                self.off = not self.message_id
            else:
                self.patch(self.message_id, card)
        except Exception as e:  # noqa: BLE001  「在想」的卡片没发成、没改成：不影响回答
            log.warning("飞书「在想」的卡片没发成：%r", e)
            self.off = self.message_id is None

    def _tick(self) -> None:
        while not self.over.wait(min(1.0, max(0.05, self.shown_at + self.heartbeat - self.clock()))):
            with self.lock:
                if self.over.is_set():
                    return
                if self.clock() - self.shown_at >= self.heartbeat:
                    self._show()

    def finish(self, card: dict) -> None:
        """回好了：把「在想」那张换成回答；没发过的、换不了的另发一张（另发也没成的抛出去）。"""
        with self.lock:  # 等着正在改的改完，以后不再改
            self.over.set()
            mid = None if self.off else self.message_id
        if mid:
            try:
                self.patch(mid, card)
                return
            except Exception as e:  # noqa: BLE001
                log.warning("飞书把「在想」换成回答没成：%r", e)
        self.send(self.open_id, card)


def _quiet(done: str | None, doing: str) -> None:
    """不告诉谁问到哪了（按钮点了以后跑的那些）。"""


class Bot:
    """收到的一句话：单聊里说的交给对话，回一张卡片；按钮：存、不要，回一张按库里现在的样子重画的卡片。
    ask_for(model) 给出问模型的函数（对话页同一个）；check 是存草稿前的字段检查；save(c, draft_id) 和页面上点「存」一样。
    send(open_id, card) 发一张卡片，patch(message_id, card) 换掉发出去的一张。today、now 是测试换成固定的日子用的。
    fetch(message_id, key, kind) 从飞书取你发的图、文件；see(images) 让看图的模型把几张图抄成字；rebuild(account_id) 导入交易记录
    以后排一次重算（和网页上传一样）；confirm(c, act) 是每天提醒上的按钮：和网页上点「已还」「已扣」「到上个月都按计划还了」一样。"""

    def __init__(self, open_conn: Callable, send: Callable, ask_for: Callable, check: chat.Check, save: Callable,
                 today: Callable[[], date] = calc.today_bj, now: Callable[[], datetime] = db.now_bj,
                 patch: Callable | None = None, fetch: Callable | None = None, see: Callable | None = None,
                 rebuild: Callable[[int], None] | None = None, confirm: Callable | None = None):
        self.open_conn, self.send, self.ask_for, self.check, self.save = open_conn, send, ask_for, check, save
        self.patch, self.fetch, self.see, self.rebuild, self.confirm = patch, fetch, see, rebuild, confirm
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
        progress = Progress(self.send, self.patch, open_id)
        c = self.open_conn()
        try:
            conf = config(c)
            if open_id != conf["user"]:  # 提醒推给最近给账房说话的人
                set_user(c, open_id)
            try:
                card = self.take(c, conf, d, progress.step)
            except Exception:  # noqa: BLE001  账本这边出了岔子：回一句，别让你干等
                log.exception("飞书上的一句没处理成")
                card = feishu_card.text_card("账本这边出错了，这句没记，再发一次试试")
        finally:
            c.close()
        try:
            progress.finish(card)
            with self.lock:
                self.last_error = None
        except Exception as e:  # noqa: BLE001  回不出去：设置页上写原因
            log.warning("飞书回消息没成：%r", e)
            with self.lock:
                self.last_error = f"{self.now().strftime('%m-%d %H:%M')} 消息回复失败：{e}"

    def take(self, c, conf: dict, d: dict, progress: chat.Progress = _quiet) -> dict:
        """收到的一条：字交给 answer；图（也可以带着字）先抄成字再交给 answer；文件问是哪个账户的交易记录。
        progress：要等模型的，告诉 Progress 问到哪了（先回一张「在想」的卡片）。"""
        said = _said(d)
        if said is None:
            return feishu_card.text_card("说一句话、发截图或者交易记录的文件就行，语音、视频还认不了")
        text, images, file = said
        if file:
            key, name = file
            if _ext(name) in IMAGE_EXT:  # 当成文件发的截图
                images = [(key, "file")]
            else:
                return self.ask_file(c, d["message_id"], key, name)
        if not images:
            return self.answer(c, conf, text, progress=progress)
        try:
            seen = self.look(d["message_id"], images, progress)
        except Unreadable as e:
            return feishu_card.text_card(str(e))
        except chat.LLMError as e:
            return feishu_card.text_card(f"没看成：{e}")
        except HTTPException as e:  # 没填模型的接口地址、key，没挑默认模型
            return feishu_card.text_card(f"没看成：{e.detail}")
        progress(f"看了图（{len(images)} 张）" if len(images) > 1 else "看了图", "在想")
        return self.answer(c, conf, f"{text}\n\n{chat.IMAGE_MARK}\n{seen}" if text else f"{chat.IMAGE_MARK}\n{seen}", typed=False,
                           progress=progress)

    def look(self, message_id: str, images: list[tuple[str, str]], progress: chat.Progress = _quiet) -> str:
        """从飞书取这几张图，交给看图的模型抄成字。"""
        if self.fetch is None or self.see is None:
            raise Unreadable("图片还认不了")
        if len(images) > MAX_IMAGES:
            raise Unreadable(f"一次最多看 {MAX_IMAGES} 张图，多的分几次发")
        progress(None, "在看图")
        got = []
        for key, kind in images:
            raw, ctype = self.fetch(message_id, key, kind)
            if len(raw) > MAX_IMAGE:
                raise Unreadable(f"图太大了（超过 {MAX_IMAGE // 1024 // 1024} MB），截小一点再发")
            mime = _image_type(raw)
            if mime is None:
                raise Unreadable("这张图的格式看不了，发 PNG、JPG 的截图" + (f"（飞书说是 {ctype}）" if ctype else ""))
            got.append((raw, mime))
        return self.see(got)

    def answer(self, c, conf: dict, text: str | None, typed: bool = True, progress: chat.Progress = _quiet) -> dict:
        """你说的一句 → 回的一张卡片。typed：是你打的字（不是图里抄的），「存」「不要」「新对话」照命令办。"""
        if not text:
            return feishu_card.text_card("说一句话、发截图或者交易记录的文件就行，语音、视频还认不了")
        today = self.today()
        if not typed:
            return self._chat(c, conf, text, today, progress)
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
                    return feishu_card.text_card("没有待保存的草稿；要记什么直接说")
            lines, rich, _ = self.act(c, cmd.group(1), ids, today, progress)
            # AI 复盘的结论里有加粗、列表，记号已经换过了；别的是平常的字
            return feishu_card.card([feishu_card.md("\n".join(lines))]) if rich else feishu_card.text_card("\n".join(lines))
        return self._chat(c, conf, text, today, progress)

    def _chat(self, c, conf: dict, text: str, today: date, progress: chat.Progress = _quiet) -> dict:
        """交给对话（和对话页同一个 chat.reply），接着当前的飞书对话说；回这一轮的卡片。"""
        now = self.now()
        chat_id = current_chat(c, now)
        row = chat.get_chat_row(c, chat_id) if chat_id else None
        try:
            # 问数按原来的币种列，说了「以人民币展示」才折（11-27 定的）；每月的账、投资收益按设置页上挑的折
            got = chat.reply(c, chat_id, text, self.ask_for(row["model"] if row else None), self.check, today=today,
                             base=conf["base"], convert=False, progress=progress)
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
        回按库里现在的样子重画的这张卡片（飞书要 3 秒内回）。卡片上看得出的（存了、不要了、已经存过、没填好）不再弹提示
        （手机上是一块黑底的，和卡片说的一样），只有没存成的原因卡片上看不出来，弹一句。每周那张的「都对上了」见 week_ok（以前月初那张的见 month_end_ok）。"""
        value = d.get("value") or {}
        act = value.get("act")
        if act == feishu_card.WEEK_OK:
            return self.week_ok(value)
        if act == feishu_card.MONTH_END_OK:
            return self.month_end_ok(value)
        if act == feishu_card.IMPORT:
            return self.import_click(d)
        if act == feishu_card.REMIND:
            return self.remind(value)
        ids =[x for x in value.get("ids") or [] if isinstance(x, int)]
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
            lines, _, failed = self.act(c, "存" if act == "save" else "不要", ids, today)
            got = db.rows(c, "SELECT m.chat_id, d.message_id FROM chat_drafts d JOIN chat_messages m ON m.id = d.message_id "
                             "WHERE d.id = %s", (ids[0],))
            card = self._turn(c, got[0]["chat_id"], got[0]["message_id"], today) if got else None
        except Exception:  # noqa: BLE001
            log.exception("飞书上的按钮没处理成")
            return {"toast": {"type": "error", "content": "账本这边出错了，没保存成，再点一次试试"}}
        finally:
            c.close()
        if not card:  # 找不到是哪一轮的：只能说一句
            return {"toast": {"type": "warning" if failed else "success", "content": "；".join(lines)[:120]}}
        out = {"card": {"type": "raw", "data": card}}
        if failed:  # 卡片上看不出没存成的原因
            out["toast"] = {"type": "warning", "content": "；".join(failed)[:120]}
        return out

    def week_ok(self, value: dict) -> dict:
        """每周那张点了「都对上了」（{"spec": 这张管哪几块, "rows": [[账户, 货币, 卡片上的数], …]}，第 28 节）：重新按流水算一遍，
        这周还没填过、数也没变的按这个数记成今天的余额，几行一起记或者都不记（和网页上填余额一样过字段检查、进修改记录）；
        这周填过的不再记；按流水算的变了的（中间补记了流水）不记，卡片上写新的数再对一下。回重画的这张卡片，不弹提示。"""
        today = self.today()
        spec = value.get("spec")
        try:
            rows = [(int(a), str(cur), Decimal(str(v))) for a, cur, v in value.get("rows") or []]
            weekly.check_spec(spec)
        except (TypeError, ValueError, InvalidOperation):
            rows = []
        if not rows or not spec.get("cn"):
            return {"toast": {"type": "error", "content": "看不懂这个按钮"}}
        c = self.open_conn()
        try:
            data = db.load_all(c)
            now = {(r["account_id"], r["currency"]): r for r in weekly.collect(c, data, today, {**spec, "us": None})["rows"]}
            status, save = {}, []
            for aid, cur, v in rows:
                r = now.get((aid, cur))
                if r is None:
                    status[(aid, cur)] = {"status": "gone"}
                elif r["filled"]:
                    status[(aid, cur)] = {"status": "filled"}
                elif r["amount"] != v:
                    status[(aid, cur)] = {"status": "changed", "was": v}
                else:
                    status[(aid, cur)] = {"status": "saved"}
                    save.append(self.check("balances", {"account_id": aid, "currency": cur, "on_date": today.isoformat(), "amount": str(v)}))
            with c.transaction():
                for row in save:
                    db.insert_in_tx(c, "balances", row)
            parts = weekly.collect(c, db.load_all(c), today, spec)
        except Exception:  # noqa: BLE001
            log.exception("飞书上每周那张的「都对上了」没处理成")
            return {"toast": {"type": "error", "content": "账本这边出错了，没记成，再点一次试试"}}
        finally:
            c.close()
        return {"card": {"type": "raw", "data": feishu_card.weekly_card(spec, parts, status)}}

    def week_imported(self, account_id: int) -> None:
        """飞书上导入了嘉信的记录：最近那张每周的卡片上有嘉信那块的，按现在的样子重画（导到了的打勾）。"""
        c = self.open_conn()
        try:
            got = json.loads(db.setting(c, weekly.SETTING) or "null") or {}
            spec, msg = got.get("spec"), got.get("msg")
            if not (isinstance(spec, dict) and spec.get("us") and isinstance(msg, str) and self.patch is not None):
                return
            data = db.load_all(c)
            if next((a["id"] for a in data["accounts"] if a["method"] == "journal"), None) != account_id:
                return
            card = feishu_card.weekly_card(spec, weekly.collect(c, data, self.today(), spec))
        finally:
            c.close()
        try:
            self.patch(msg, card)
        except Exception as e:  # noqa: BLE001  改不了（超过 14 天了这类）：不要紧，下次推的时候按现在的算
            log.warning("飞书改每周那张没成：%r", e)

    def month_end_ok(self, value: dict) -> dict:
        """以前月初对余额那张点了「都对上了」（{"month_end": "2026-11-30", "rows": [[账户, 货币, 卡片上的数], …]}）：重新按流水算一遍，
        还没填过、数也没变的按这个数记成月底的余额，几行一起记或者都不记（和「每月」里填月底的余额一样过字段检查、进修改记录）；
        之前填过的不再记；按流水算的变了的（中间补记了流水）不记，卡片上写新的数再对一下。回重画的这张卡片，不弹提示。"""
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
        # 卡片上每行写着记了、填过了、按流水算的变了，不再弹提示
        return {"card": {"type": "raw", "data": feishu_card.month_end_card(me, out)}}

    def remind(self, value: dict) -> dict:
        """每天提醒上点了「已还」「已扣」「到上个月都按计划还了」（{"day": 推的那天, "do": {"k": loan / dca / through, …}}）：
        和网页上点一样按计划记（金额、日子不一样的在对话里说）；网页上已经点过的不再记。那天推的那张照记下的重画，
        办了的打勾，不弹提示；以前哪天推的那张不重画，回一句提示。"""
        do, day_ = value.get("do"), value.get("day")
        if not (isinstance(do, dict) and _remind_act(do) and isinstance(day_, str) and self.confirm is not None):
            return {"toast": {"type": "error", "content": "看不懂这个按钮"}}
        today = self.today()
        c = self.open_conn()
        try:
            stored = json.loads(db.setting(c, REMINDER) or "null")
            same = isinstance(stored, dict) and stored.get("day") == day_
            what = next((x["text"] for x in ([*stored.get("due", []), *stored.get("alerts", [])] if same else [])
                         if x.get("act") == do), None)
            try:
                got = self.confirm(c, do)
                tip = f"已确认 {got} 期" if do["k"] == "through" else "已确认" + (f"：{what}" if what else "")
                kind = "success"
            except db.Conflict:
                tip, kind = "此前已确认", "info"
            except (db.NotFound, db.Refused) as e:
                return {"toast": {"type": "error", "content": str(e)[:120]}}
            except HTTPException as e:
                return {"toast": {"type": "error", "content": str(e.detail)[:120]}}
            card = None
            if same:
                due = [{**r, "done": bool(r.get("act")) and done_already(c, r["act"], today)} for r in stored.get("due", [])]
                alerts = [{**a, "done": bool(a.get("act")) and done_already(c, a["act"], today)} for a in stored.get("alerts", [])]
                card = feishu_card.reminders(date.fromisoformat(day_), due, alerts)
        except Exception:  # noqa: BLE001
            log.exception("飞书提醒上的按钮没处理成")
            return {"toast": {"type": "error", "content": "账本这边出错了，没记成，再点一次试试"}}
        finally:
            c.close()
        if card:  # 重画的那张上这一行打了勾（点的、网页上点过的都是），不再弹提示
            return {"card": {"type": "raw", "data": card}}
        return {"toast": {"type": kind, "content": tip[:120]}}

    # ---------- 交易记录的文件：不认是哪家的，问你是哪个账户的，点了照网页「导入交易记录」导入 ----------

    def ask_file(self, c, message_id: str, key: str, name: str) -> dict:
        """收到一个文件：JSON、CSV 的回一张卡片问是哪个账户的（交易日志里能导入的账户一个一个按钮，只有一个也问）。"""
        if _ext(name) not in EXPORT_EXT:
            return feishu_card.text_card(f"{name} 认不了：文件只认券商网站导出的交易历史（JSON、CSV）；截图直接发图片")
        accounts = pipeline.journal_accounts(c)
        if not any(a["can_import"] for a in accounts):
            return feishu_card.text_card("暂无支持导入交易记录的券商账户：先在网页上新增账户")
        return feishu_card.file_ask(name, accounts, {"msg": message_id, "file": key, "name": name})

    def import_click(self, d: dict) -> dict:
        """点了「导进哪个账户」的一个按钮：取文件、导入要一会儿（飞书 3 秒就不等了），先把卡片换成「在导入」，
        后台导完换成结果。"""
        value = d.get("value") or {}
        account, name = value.get("account"), value.get("name")
        if not (isinstance(account, int) and isinstance(name, str) and _KEY.fullmatch(str(value.get("msg") or ""))
                and _KEY.fullmatch(str(value.get("file") or ""))):
            return {"toast": {"type": "error", "content": "看不懂这个按钮"}}
        c = self.open_conn()
        try:
            acct = db.get(c, "accounts", account)
        finally:
            c.close()
        if acct is None:
            return {"toast": {"type": "error", "content": "没有这个账户了"}}
        self._enqueue({"job": "import", "account": account, "msg": value["msg"], "file": value["file"], "name": name,
                       "message_id": d.get("message_id"), "open_id": d.get("open_id")})
        return {"card": {"type": "raw", "data": feishu_card.file_busy(name, acct["name"])}}

    def import_file(self, job: dict) -> dict:
        """后台导入：从飞书取文件，和网页上传一样存下（去掉账号）、导入，再排一次重算。回结果的卡片。"""
        name = job["name"]
        c = self.open_conn()
        try:
            acct = db.get(c, "accounts", job["account"])
            if acct is None:
                return feishu_card.file_done(name, "这个账户", error="没有这个账户了")
            try:
                if self.fetch is None:
                    raise Unreadable("文件还认不了")
                raw, _ = self.fetch(job["msg"], job["file"], "file")
                if len(raw) > MAX_FILE:
                    raise Unreadable(f"文件太大了（超过 {MAX_FILE // 1024 // 1024} MB），到网页上传")
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeDecodeError as e:
                    raise Unreadable("文件里的字不是 UTF-8 的，看不懂；是不是从券商网站直接导出的？") from e
                got = pipeline.add_file(c, acct["id"], name, text)
            except (Unreadable, db.Refused, db.NotFound) as e:
                return feishu_card.file_done(name, acct["name"], error=str(e))
        finally:
            c.close()
        if self.rebuild:
            self.rebuild(acct["id"])
        return feishu_card.file_done(name, acct["name"], got, rebuilding=self.rebuild is not None)

    def later(self, job: dict) -> None:
        """点了按钮、要跑一阵子的（AI 复盘、导入交易记录）：跑完按库里现在的样子重画那张卡片换上去；换不了的另发一张。"""
        if job["job"] == "import":
            try:
                card = self.import_file(job)
                self.week_imported(job["account"])
            except Exception:  # noqa: BLE001  账本这边出了岔子：卡片别一直停在「在导入」
                log.exception("飞书上的文件没导成")
                card = feishu_card.file_done(job["name"], "账户", error="账本这边出错了，再发一次文件试试")
            try:
                if not job.get("message_id") or self.patch is None:
                    raise SendError("没有原来那张卡片")
                self.patch(job["message_id"], card)
            except Exception as e:  # noqa: BLE001  换不了原来那张：另发一张
                log.warning("飞书改卡片没成：%r", e)
                try:
                    self.send(job["open_id"], card)
                except Exception as e2:  # noqa: BLE001
                    with self.lock:
                        self.last_error = f"{self.now().strftime('%m-%d %H:%M')} 消息回复失败：{e2}"
            return
        today = self.today()
        c = self.open_conn()
        try:
            lines, rich, _ = self.act(c, "存", job["ids"], today)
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
                    self.last_error = f"{self.now().strftime('%m-%d %H:%M')} 消息回复失败：{e2}"

    def act(self, c, verb: str, ids: list[int], today: date, progress: chat.Progress = _quiet) -> tuple[list[str], bool, list[str]]:
        """「存」「不要」几张草稿：和页面上点「存」「不要了」一样，一张一行写结果；AI 复盘是点了才跑，结论接在后面
        （几行 markdown，第二个回的是 True；打字「存」的先回一张「在复盘」）。第三个回的是重画的卡片上看不出来的几行：
        没有这张草稿、没存成和为什么（存了、不要了、已经存过、没填好，卡片上都写着）。"""
        names = self._names(c, today)
        lines, rich, failed = [], False, []
        for i in ids:
            try:
                d = chat.get_draft(c, i)
            except db.NotFound as e:
                lines.append(str(e))
                failed.append(lines[-1])
                continue
            what = feishu_card.view(d, names).line()
            if d["kind"] in chat.NO_SAVE:
                lines.append(f"{what}：是账本算给你看的数，不用保存")
            elif d["status"] != "pending":
                lines.append(f"{'已保存过' if d['status'] == 'saved' else '已放弃'}：{what}")
            elif verb == "不要":
                chat.mark_draft(c, i, "dropped")
                lines.append(f"已放弃：{what}")
            elif d["problems"]:
                lines.append(f"⚠️ 未填完整：{what}（{'；'.join(d['problems'])}）。直接说哪里不对让它重填，或者到网页上编辑")
            else:
                if d["kind"] == "review":
                    progress(None, "在复盘")
                try:
                    done = self.save(c, i) or {}
                    if done.get("result"):  # AI 复盘：结论接在后面
                        lines += feishu_card.review_result(done["result"])
                        rich = True
                    else:
                        lines.append(f"已保存：{what}")  # 完成不上色：不带绿的 ✅
                except (db.Refused, db.Conflict, db.NotFound) as e:
                    lines.append(f"保存失败：{what}，{e}")
                    failed.append(lines[-1])
                except HTTPException as e:
                    lines.append(f"保存失败：{what}，{e.detail}")
                    failed.append(lines[-1])
                except chat.LLMError as e:
                    lines.append(f"复盘失败：{e}")
                    failed.append(lines[-1])
        return lines, rich, failed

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


def _said(d: dict) -> tuple[str, list[tuple[str, str]], tuple[str, str] | None] | None:
    """收到的一条拆成（字，图 [(key, image)]，文件 (key, 文件名) 或 None）；语音、视频、表情这些认不了的是 None。
    富文本（post，手机上图和字一起发的）里的字连起来、图一张张取。"""
    try:
        got = json.loads(d.get("content") or "{}")
    except ValueError:
        return None
    if not isinstance(got, dict):
        return None
    kind = d.get("message_type")
    if kind == "text":
        return (got.get("text") or "").strip(), [], None
    if kind == "image":
        key = got.get("image_key")
        return ("", [(key, "image")], None) if isinstance(key, str) and key else None
    if kind == "file":
        key, name = got.get("file_key"), got.get("file_name")
        return ("", [], (key, Path(name).name if isinstance(name, str) and name.strip() else "文件")) \
            if isinstance(key, str) and key else None
    if kind == "post":
        # 收到的是 {"title", "content": [[一段里的几样], …]}；按语言包了一层的（{"zh_cn": {…}}）也认
        body = got if "content" in got else next((v for v in got.values() if isinstance(v, dict) and "content" in v), {})
        lines = [body["title"].strip()] if isinstance(body.get("title"), str) and body["title"].strip() else []
        images = []
        for para in body.get("content") or []:
            line = ""
            for el in para if isinstance(para, list) else []:
                if not isinstance(el, dict):
                    continue
                if el.get("tag") in ("text", "a", "code_block") and isinstance(el.get("text"), str):
                    line += el["text"]
                elif el.get("tag") == "img" and isinstance(el.get("image_key"), str) and el["image_key"]:
                    images.append((el["image_key"], "image"))
            lines.append(line)
        return "\n".join(lines).strip(), images, None
    return None


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _image_type(raw: bytes) -> str | None:
    """看文件头认图的格式（飞书给的 Content-Type 不一定准）；看图的接口大多只认这几种。"""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw.startswith(b"BM"):
        return "image/bmp"
    return None


# ---------- 每天的提醒 ----------

REMINDER = "feishu_reminder"


class Pusher:
    """每天早上 9 点以后，把今天要还要扣、过了日期还没确认的，和总览最上面要你做点什么的提醒（🔵 只是写出来的不推），
    合成一张卡片推给你（tick）；没有要提醒的不推。那会儿服务没在跑的，起来了当天补；推过的记在 settings 的 feishu_pushed，一天一次。
    休息日另推「这周的账户」（week_tick，第 28 节）：什么时候推、推什么在 weekly。"""

    def __init__(self, open_conn: Callable, send: Callable, now: Callable[[], datetime] = db.now_bj):
        self.open_conn, self.send, self.now = open_conn, send, now
        self.lock = threading.Lock()
        self.tried = 0.0
        self.week_tried = 0.0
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
            due, alerts = collect(c, today, conf["base"])
            if due or alerts:
                # 按钮点了以后照推的这张重画（办了的打勾）：记在 settings 的 feishu_reminder，一天一份
                db.set_setting(c, REMINDER, json.dumps({"day": today.isoformat(), "due": due, "alerts": alerts}, ensure_ascii=False))
                self.send(conf["user"], feishu_card.reminders(today, due, alerts))
            db.set_setting(c, "feishu_pushed", today.isoformat())
        except Exception as e:  # noqa: BLE001  推不出去：设置页上写原因，半小时后再试
            log.warning("飞书推提醒没成：%r", e)
            with self.lock:
                self.last_error = f"{now.strftime('%m-%d %H:%M')} 提醒推送失败：{e}"
            return False
        finally:
            c.close()
        with self.lock:
            self.last_error = None
        return bool(due or alerts)

    def week_tick(self) -> bool:
        """每周维护账户（第 28 节）：到了哪套的一个时间点、还没看过的看一次，有要弄的推一张（两套撞在一起的合成一张）；推了回 True。
        这套的事弄完了不推；只剩看一眼的（要扣的不够、中转剩着钱）只在第一次推。看过哪几次记在 settings 的 feishu_weekly，
        推的那张的消息编号和样子也记着（飞书上导入了嘉信的记录，照它重画）。推不出去的半小时后再试。"""
        now = _bj(self.now())
        if time.time() - self.week_tried < PUSH_RETRY:
            return False
        c = self.open_conn()
        pushed = False
        try:
            conf = config(c)
            if not (conf["push"] and conf["user"] and conf["app_id"] and conf["secret"]):
                return False
            cal = weekly.calendar(c)
            due = {s: got for s in (weekly.CN, weekly.US) if (got := weekly.current(cal, s, now))}
            seen = json.loads(db.setting(c, weekly.SETTING) or "null") or {}
            fresh = {s: (br, slot) for s, (br, slot) in due.items() if f"{br.first}:{slot}" not in seen.get(s, [])}
            if not fresh:
                return False
            self.week_tried = time.time()
            today = now.date()
            data = db.load_all(c)
            spec = weekly.spec_for(cal, {s: br for s, (br, _) in fresh.items()}, today)
            parts = weekly.collect(c, data, today, spec)
            cn, us = fresh.get(weekly.CN), fresh.get(weekly.US)
            show_cn = cn and (any(not r["filled"] for r in parts["rows"]) or (cn[1] == weekly.FIRST and weekly.look(parts)))
            show_us = us and parts["schwab"] and not parts["schwab"]["done"]
            if not show_cn:
                spec.pop("cn", None)
                parts.update(rows=[], short=[], transit=[], to_close=[])
            if not show_us:
                spec.pop("us", None)
                parts["schwab"] = None
            if show_cn or show_us:
                shown = {weekly.CN: show_cn, weekly.US: show_us}
                spec["last"] = any(slot == weekly.LAST_PM for s, (_, slot) in fresh.items() if shown[s])
                spec["rows"] = [[r["account_id"], r["currency"]] for r in parts["rows"] if not r["filled"]]
                msg = self.send(conf["user"], feishu_card.weekly_card(spec, parts))
                seen.update(msg=msg, spec=spec)
                pushed = True
            for s, (br, slot) in fresh.items():
                seen[s] = [*seen.get(s, []), f"{br.first}:{slot}"][-12:]
            db.set_setting(c, weekly.SETTING, json.dumps(seen, ensure_ascii=False))
        except Exception as e:  # noqa: BLE001  推不出去：设置页上写原因，半小时后再试
            log.warning("飞书推每周的账户没成：%r", e)
            with self.lock:
                self.last_error = f"{now.strftime('%m-%d %H:%M')} 本周账户核对推送失败：{e}"
            return False
        finally:
            c.close()
        with self.lock:
            self.last_error = None
        return pushed

    def next_week_push(self, c) -> str | None:
        """下次什么时候看要不要推每周的账户（设置页上写「12-12 周六 9:00」）。"""
        at = weekly.next_push(weekly.calendar(c), _bj(self.now()))
        return f"{at:%m-%d} 周{feishu_card.WEEKDAY[at.weekday()]} {at.hour}:00" if at else None


def _bj(now: datetime) -> datetime:
    """没写时区的当北京时间（测试里编的）。"""
    return now.replace(tzinfo=calc.BJ) if now.tzinfo is None else now.astimezone(calc.BJ)


def collect(c, today: date, base: str) -> tuple[list[dict], list[dict]]:
    """要推的：总览「这个月」那张表里今天要还要扣、过了日期还没确认的，总览最上面的提醒（和打开总览算的一样）。
    提醒里 info 级的不推（内地的现金不够付 3 个月、明年的放假安排还没发）：只是写出来、没什么要做的，天天一样，
    推到手机上只是每天一张一样的卡片（11-28 定的）；总览上照样写。"""
    dca.sync(c, today)  # 每个交易日扣的定投记到今天，和打开总览一样
    # 今天的账户、平时的花销（从每月的账倒算）、按过去的日子折的读入库时算好的（ledger.py），汇率只读最近的，
    # 和打开总览一样；提醒用不着走势
    states = ledger.load_states(c, today)

    def compute(recent: bool) -> dict:
        data = db.load_all(c, today if recent else None)
        hist = ledger.load_past(c, today, base, "fx") if recent else None
        s = calc.build_summary(data, today, db.now_bj(), base=base, trend=False, states=states, hist=hist)
        return monthly.add_to_summary(s, data, today, None, states, ledger.load_spend(c, today, base))
    s = ledger.recent_first(compute, ledger.stored(c, base, today))
    # 一笔贷款好几期没确认的（刚开始用）：提醒里一行加一个「到上个月都按计划还了」，到上个月的几期不再一期一行
    until = (today.replace(day=1) - timedelta(days=1)).isoformat()
    alerts, through = [], set()
    for a in s["alerts"]:
        if a["level"] == "info":
            continue
        alerts.append({"level": a["level"], "text": a["text"]})
        if a.get("loan_id"):
            alerts[-1]["act"] = {"k": "through", "id": a["loan_id"], "until": until}
            through.add(a["loan_id"])
    due = []
    for r in s["this_month"]["loans"]:
        if r["due"] <= today and not r["confirmed"] and not (r["loan_id"] in through and r["due"].isoformat() <= until):
            due.append({"due": r["due"].isoformat(), "act": {"k": "loan", "id": r["loan_id"], "p": r["period"]},
                        "text": f"{r['name']} 第 {r['period']} 期 · {feishu_card.amt(r['payment'], r['currency'])}"})
    for r in s["this_month"]["dca"]:
        if r.get("due") and r["due"] <= today and not r.get("confirmed") and not r.get("skipped"):
            due.append({"due": r["due"].isoformat(), "act": {"k": "dca", "id": r["plan_id"], "due": r["due"].isoformat()},
                        "text": f"定投 {r['name']} · {feishu_card.amt(r['amount'], r['currency'])}"})
    due.sort(key=lambda r: r["due"])
    return due, alerts


def _remind_act(do: dict) -> bool:
    """提醒上按钮带回来的「点了做什么」认不认得（按钮被改过的不认）。"""
    def iso(v) -> bool:
        try:
            date.fromisoformat(v)
            return True
        except (TypeError, ValueError):
            return False
    if not isinstance(do.get("id"), int) or isinstance(do.get("id"), bool):
        return False
    if do.get("k") == "loan":
        return isinstance(do.get("p"), int) and not isinstance(do.get("p"), bool) and set(do) == {"k", "id", "p"}
    if do.get("k") == "dca":
        return iso(do.get("due")) and set(do) == {"k", "id", "due"}
    if do.get("k") == "through":
        return iso(do.get("until")) and set(do) == {"k", "id", "until"}
    return False


def done_already(c, act: dict, today: date) -> bool:
    """提醒上的一项现在办了没有（网页上点了、对话里说了的也算）：那一期确认了、那一期定投扣了、到那天的几期都确认了。"""
    if act["k"] == "loan":
        return bool(db.rows(c, "SELECT 1 FROM loan_payments WHERE loan_id = %s AND period = %s", (act["id"], act["p"])))
    if act["k"] == "dca":
        return bool(db.rows(c, "SELECT 1 FROM moves WHERE dca_plan_id = %s AND dca_due = %s", (act["id"], act["due"])))
    loan = db.get(c, "loans", act["id"])
    if loan is None:
        return True
    pays = db.rows(c, "SELECT * FROM loan_payments WHERE loan_id = %s ORDER BY id", (act["id"],))
    s = calc.loan_schedule(loan, pays, today)
    return not any(not p["confirmed"] and p["due"].isoformat() <= act["until"] for p in s["periods"])


# ---------- 合起来 ----------

class Service:
    """server.create_app 里一个：Link 连飞书，Bot 处理一句句话和按钮，Pusher 每天推提醒。start 只在常驻的服务里调。
    see、rebuild 见 Bot。"""

    def __init__(self, open_conn: Callable, ask_for: Callable, check: chat.Check, save: Callable,
                 transport: httpx.BaseTransport | None = None, session: Session | None = None, base: str = BASE,
                 see: Callable | None = None, rebuild: Callable[[int], None] | None = None, confirm: Callable | None = None):
        self.open_conn = open_conn
        self.link = Link(open_conn, self._message, self._card, base=base, transport=transport, session=session)
        self.bot = Bot(open_conn, self.link.send, ask_for, check, save, patch=self.link.patch, fetch=self.link.resource,
                       see=see, rebuild=rebuild, confirm=confirm)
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
                self.pusher.week_tick()  # 休息日早上两张：先推每天的，再推这张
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
        """设置页上的飞书那一块：App ID、填没填 App Secret（只给最后 4 位）、提醒推给谁（open_id 的前 8 位）、
        推不推提醒、今天推过没有、连着没有、上次回消息、推提醒没成的原因。"""
        conf = config(c)
        s = conf["secret"]
        return {"app_id": conf["app_id"], "has_secret": s is not None, "secret_tail": s[-4:] if s and len(s) >= 16 else None,
                "user": conf["user"][:8] if conf["user"] else None, "push": conf["push"],
                "pushed": db.setting(c, "feishu_pushed"), "week_next": self.pusher.next_week_push(c),
                "holidays_missing": not weekly.calendar(c).cn_known(calc.today_bj().year), "running": self.started, **self.link.status(),
                **self.bot.view(), **self.pusher.view()}
