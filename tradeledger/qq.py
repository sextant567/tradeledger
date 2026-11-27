"""QQ 上记账、查账（方案第 25 节）：常驻的服务用 WebSocket 连 QQ 官方机器人（电脑主动连出去，不开公网），
你在手机 QQ 上给机器人说一句，走对话页同一个 chat.reply 填成草稿，回一条 markdown，点「存」才记进账本。

- 设置（settings 的 qq）：AppID、AppSecret（页面上只给最后 4 位）、认的人（openid）、问数按哪种本位币折
- 当前的 QQ 对话（settings 的 qq_chat）：当天第一句开一个，隔天、说「新对话」开新的
- Link 管连接：调用凭证两小时一换、心跳、断了接回去（短的断开 QQ 补发中间的消息）
- Bot 管一句话：认人、「存 12」「不要 12」「新对话」、别的交给对话；一句一句排着处理，不耽误心跳
"""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import date, datetime

import httpx
from fastapi import HTTPException
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect as ws_connect

from . import calc, chat, db, qq_text

log = logging.getLogger(__name__)

BASE = "https://api.bot.qq.com"  # 2026-08 起 QQ 机器人的接口都在这个域名下
INTENTS = 1 << 25  # GROUP_AND_C2C_EVENT：单聊的消息
TIMEOUT = 20
OPEN_TIMEOUT = 15
RETRY_MAX = 60  # 断了以后隔几秒再连，1、2、4……最多 60 秒
STOPPED_WAIT = 600  # AppSecret 不对、机器人被封这类：改了设置马上再试，没改的 10 分钟后再试
CANDIDATES = 5  # 没认人时最多列几个发过消息的
TOKEN_ERRORS = {100007: "AppID 不对", 100016: "AppSecret 不对", 10004: "没有这个机器人"}
# 连接被 QQ 关掉时的原因（文档的错误码表）
CLOSED = {4004: "调用凭证不对", 4006: "会话失效", 4007: "序号不对", 4008: "发得太快", 4009: "连接超时",
          4013: "intents 不对", 4014: "这个机器人还不能收单聊的消息", 4914: "机器人已下架，只能连沙箱", 4915: "机器人被封了"}
NO_RESUME = {4004, 4006, 4007, 4013, 4014}  # 这几种不能接着上次的会话，重新登录
STOPPING = {4013, 4014, 4914, 4915}  # 接着连也没用，等你在 QQ 开放平台上看过、改了设置
NOT_OWNED = "这个机器人还没认人：在电脑上打开账本的「设置」页签，QQ 那一块点「是我」，以后只认你。"
NEW_CHAT = "新对话"
_COMMAND = re.compile(r"(存|不要)((?:\s*\d+)*)")


# ---------- 设置 ----------

def config(c) -> dict:
    """设置页上填的：app_id、secret、owner（认的人的 openid）、base（问数按哪种本位币折），没填的是 None。"""
    try:
        got = json.loads(db.setting(c, "qq") or "null")
    except ValueError:
        got = None
    got = got if isinstance(got, dict) else {}
    out = {k: v if isinstance(v := got.get(k), str) and v else None for k in ("app_id", "secret", "owner")}
    out["base"] = got.get("base") if got.get("base") in calc.BASES else "CNY"
    return out


def save(c, **changes) -> dict:
    """设置页上改 AppID、AppSecret、本位币，带了哪项改哪项，空着是清掉。换了 AppID 认的人也清掉（openid 每个机器人不一样）。"""
    now = config(c)
    if "app_id" in changes:
        app_id = (changes["app_id"] or "").strip() or None
        if app_id and not re.fullmatch(r"[0-9A-Za-z]{1,40}", app_id):
            raise db.Refused("AppID 写得不对：在 QQ 开放平台的「开发设置」里复制")
        if app_id != now["app_id"]:
            now["owner"] = None
        now["app_id"] = app_id
    if "secret" in changes:
        secret = (changes["secret"] or "").strip() or None
        if secret and (len(secret) > 100 or not secret.isascii() or not secret.isprintable() or re.search(r"\s", secret)):
            raise db.Refused("AppSecret 里有空格、中文或者别的字，看看是不是多复制了")
        now["secret"] = secret
    if "base" in changes:
        if changes["base"] not in calc.BASES:
            raise db.Refused(f"本位币只能是 {'、'.join(calc.BASES)}")
        now["base"] = changes["base"]
    _write(c, now)
    return now


def set_owner(c, openid: str | None) -> None:
    now = config(c)
    now["owner"] = openid
    _write(c, now)


def _write(c, conf: dict) -> None:
    db.set_setting(c, "qq", json.dumps({k: v for k, v in conf.items() if v}, ensure_ascii=False))


def current_chat(c, today: date) -> int | None:
    """当前的 QQ 对话：今天开的、还在的；隔天、删掉了、说了「新对话」的是 None（下一句开新的）。"""
    try:
        got = json.loads(db.setting(c, "qq_chat") or "null")
    except ValueError:
        got = None
    if not isinstance(got, dict) or got.get("day") != today.isoformat() or not isinstance(got.get("id"), int):
        return None
    return got["id"] if chat.get_chat_row(c, got["id"]) else None


def set_current_chat(c, chat_id: int | None, today: date) -> None:
    db.set_setting(c, "qq_chat", json.dumps({"id": chat_id, "day": today.isoformat()}) if chat_id else None)


# ---------- 连接 ----------

class Stopped(Exception):
    """接着连也没用的（AppSecret 不对、机器人被封……）：等改了设置再连。"""


class Dropped(Exception):
    """连接断了，过一会儿接着连。"""


class SendError(Exception):
    pass


class Link:
    """连 QQ 的线程。open_conn 读设置；on_event 收到单聊的消息时调（在连接的线程里，要马上返回）。
    transport、connect 是测试换成本机假的 QQ 用的。"""

    def __init__(self, open_conn: Callable, on_event: Callable[[dict], None], base: str = BASE,
                 transport: httpx.BaseTransport | None = None, connect: Callable = ws_connect):
        self.open_conn, self.on_event, self.base, self.connect = open_conn, on_event, base, connect
        self.http = httpx.Client(timeout=TIMEOUT, transport=transport)
        self.lock = threading.Lock()
        self.wake, self.stopping = threading.Event(), threading.Event()
        self.token: tuple[str, str, str, float] | None = None  # （app_id，secret，凭证，几点过期）
        self.session: tuple[str, str] | None = None  # （app_id，session_id）：断了以后接着这个会话
        self.seq: int | None = None
        self.state = {"state": "off", "since": None, "error": None, "bot": None}
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name="tradeledger-qq", daemon=True)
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

    def _set(self, state: str, error: str | None = None, **more) -> None:
        with self.lock:
            changed = state != self.state["state"]
            self.state.update(state=state, error=error, **more)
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
                self._session(conf)
                wait = 1
                continue
            except Stopped as e:
                self.session = None
                self._set("stopped", str(e))
                self._sleep(STOPPED_WAIT)
                continue
            except Dropped as e:
                self._set("retrying", str(e))
            except Exception as e:  # noqa: BLE001  没联网、QQ 那边出错：过一会儿再连
                log.warning("QQ 连接出错：%r", e)
                self._set("retrying", _why(e))
            self._sleep(wait)
            wait = min(wait * 2, RETRY_MAX)

    def access_token(self, conf: dict) -> str:
        """调用凭证：两小时一换，快过期的前一分钟换新的；连接和回消息都用它。"""
        with self.lock:
            t = self.token
            if t and t[:2] == (conf["app_id"], conf["secret"]) and time.time() < t[3] - 60:
                return t[2]
        r = self.http.post(f"{self.base}/app/getAppAccessToken", json={"appId": conf["app_id"], "clientSecret": conf["secret"]})
        data = _json(r)
        if not data.get("access_token"):
            code = data.get("code")
            raise Stopped(TOKEN_ERRORS.get(code) or f"取调用凭证没成（{code}）：{data.get('message') or r.status_code}")
        try:
            expires = int(data.get("expires_in") or 7200)
        except (TypeError, ValueError):
            expires = 7200
        with self.lock:
            self.token = (conf["app_id"], conf["secret"], data["access_token"], time.time() + expires)
        return data["access_token"]

    def call(self, conf: dict, method: str, path: str, **kw) -> dict:
        r = self.http.request(method, self.base + path, headers={"Authorization": f"QQBot {self.access_token(conf)}"}, **kw)
        data = _json(r)
        if r.status_code >= 300 or data.get("code"):
            raise SendError(f"{data.get('code') or r.status_code} {data.get('message') or ''}".strip())
        return data

    def send(self, openid: str, msg_id: str, seq: int, body: dict) -> None:
        """回一条（被动回复：带着那句话的 msg_id，同一句的第几条回复 msg_seq 从 1 起）。"""
        self.call(self._conf(), "POST", f"/v2/users/{openid}/messages", json={**body, "msg_id": msg_id, "msg_seq": seq})

    def _session(self, conf: dict) -> None:
        """连一次：Hello → 登录或者接着上次的会话 → 收事件、按时心跳；设置改了、要停了就断开返回。"""
        self._set("connecting")
        token = self.access_token(conf)
        url = self.call(conf, "GET", "/gateway").get("url")
        if not url:
            raise Dropped("没取到连接地址")
        self.wake.clear()
        try:
            with self.connect(url, open_timeout=OPEN_TIMEOUT, max_size=None) as ws:
                hello = json.loads(ws.recv(timeout=OPEN_TIMEOUT))
                if hello.get("op") != 10:
                    raise Dropped("连上以后第一条不是 Hello")
                every = hello["d"]["heartbeat_interval"] / 1000
                if self.session and self.session[0] == conf["app_id"]:
                    ws.send(json.dumps({"op": 6, "d": {"token": f"QQBot {token}", "session_id": self.session[1], "seq": self.seq}}))
                else:
                    self.session, self.seq = None, None
                    ws.send(json.dumps({"op": 2, "d": {"token": f"QQBot {token}", "intents": INTENTS, "shard": [0, 1],
                                                       "properties": {}}}))
                beat = time.monotonic() + every
                while not (self.wake.is_set() or self.stopping.is_set()):
                    try:
                        raw = ws.recv(timeout=max(0.05, min(beat - time.monotonic(), 1.0)))
                    except TimeoutError:
                        if time.monotonic() >= beat:
                            ws.send(json.dumps({"op": 1, "d": self.seq}))
                            beat += every
                        continue
                    if not self._handle(json.loads(raw), conf):
                        return
        except ConnectionClosed as e:
            code = e.rcvd.code if e.rcvd else None
            why = CLOSED.get(code, "")
            if code in NO_RESUME:
                self.session = None
            if code in STOPPING:
                raise Stopped(f"QQ 关了连接（{code}）：{why}")
            raise Dropped(f"连接断了（{code}{'：' + why if why else ''}），在重连")

    def _handle(self, p: dict, conf: dict) -> bool:
        """一条事件；返回 False 是要断开重连（QQ 让重连、会话无效）。"""
        if p.get("s") is not None:
            self.seq = p["s"]
        op, t, d = p.get("op"), p.get("t"), p.get("d") or {}
        if op == 0 and t == "READY":
            self.session = (conf["app_id"], d.get("session_id"))
            self._set("on", bot=(d.get("user") or {}).get("username"))
        elif op == 0 and t == "RESUMED":
            self._set("on")
        elif op == 0 and t == "C2C_MESSAGE_CREATE":
            self.on_event(d)
        elif op == 7:
            raise Dropped("QQ 让重连")
        elif op == 9:
            self.session = None
            raise Dropped("QQ 说会话无效，重新登录")
        return True


def _json(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        return {"message": r.text[:200]}
    return data if isinstance(data, dict) else {}


def _why(e: Exception) -> str:
    if isinstance(e, httpx.TimeoutException):
        return "QQ 那边一直没回，在重连"
    if isinstance(e, (httpx.HTTPError, OSError)):
        return "连不上 QQ（没联网？），在重连"
    return f"出错了（{type(e).__name__}），在重连"


# ---------- 一句话 ----------

class Bot:
    """收到的一句话：没认人的记下来让你在设置页上认；认的人说的交给对话，回一条 markdown；别人说的不回、不存。
    ask_for(model) 给出问模型的函数（对话页同一个）；check 是存草稿前的字段检查；save(c, draft_id) 和页面上点「存」一样。
    send(openid, msg_id, seq, body) 回一条。today、now 是测试换成固定的日子用的。"""

    def __init__(self, open_conn: Callable, send: Callable, ask_for: Callable, check: chat.Check, save: Callable,
                 today: Callable[[], date] = calc.today_bj, now: Callable[[], datetime] = db.now_bj):
        self.open_conn, self.send, self.ask_for, self.check, self.save = open_conn, send, ask_for, check, save
        self.today, self.now = today, now
        self.lock = threading.Lock()
        self.seen: deque[str] = deque(maxlen=500)
        self.candidates: list[dict] = []
        self.ignored = 0
        self.last_error: str | None = None
        self.queue: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None

    # 连接的线程收到一句就放进来，另一个线程一句一句处理（问模型要几秒，不耽误心跳）
    def put(self, d: dict) -> None:
        mid = d.get("id")
        with self.lock:
            if mid in self.seen:  # QQ 可能把同一句推两次
                return
            self.seen.append(mid)
        self.queue.put(d)
        if self.worker is None:
            self.worker = threading.Thread(target=self._drain, name="tradeledger-qq-bot", daemon=True)
            self.worker.start()

    def _drain(self) -> None:
        while True:
            d = self.queue.get()
            try:
                self.handle(d)
            except Exception:  # noqa: BLE001  这一句出错不影响下一句
                log.exception("QQ 上的一句没处理成")

    def view(self) -> dict:
        with self.lock:
            return {"candidates": [dict(x) for x in self.candidates], "ignored": self.ignored, "last_error": self.last_error}

    def forget_candidates(self) -> None:
        with self.lock:
            self.candidates.clear()

    def handle(self, d: dict) -> None:
        openid = (d.get("author") or {}).get("user_openid")
        msg_id = d.get("id")
        if not openid or not msg_id:
            return
        text = (d.get("content") or "").strip()
        c = self.open_conn()
        try:
            conf = config(c)
            if not conf["owner"]:
                self._remember(openid, text)
                replies = [_text(NOT_OWNED)]
            elif openid != conf["owner"]:
                with self.lock:
                    self.ignored += 1
                return
            else:
                try:
                    replies = self.answer(c, conf, text)
                except Exception:  # noqa: BLE001  账本这边出了岔子：回一句，别让你干等
                    log.exception("QQ 上的一句没处理成")
                    replies = [_text("账本这边出错了，这句没记，再发一次试试")]
        finally:
            c.close()
        for k, body in enumerate(replies, 1):
            try:
                self.send(openid, msg_id, k, body)
                with self.lock:
                    self.last_error = None
            except Exception as e:  # noqa: BLE001  回不出去：设置页上写原因
                log.warning("QQ 回消息没成：%r", e)
                with self.lock:
                    self.last_error = f"{self.now().strftime('%m-%d %H:%M')} 回消息没成：{e}"

    def _remember(self, openid: str, text: str) -> None:
        with self.lock:
            self.candidates = [x for x in self.candidates if x["openid"] != openid]
            self.candidates.insert(0, {"openid": openid, "at": self.now().isoformat(timespec="seconds"),
                                       "text": text[:20] + ("…" if len(text) > 20 else "")})
            del self.candidates[CANDIDATES:]

    def answer(self, c, conf: dict, text: str) -> list[dict]:
        """认的人说的一句 → 要回的几条（平常一条）。"""
        if not text:
            return [_text("说一句话就行，图片、语音还认不了")]
        today = self.today()
        if text == NEW_CHAT:
            set_current_chat(c, None, today)
            return [_text("好，下一句开一个新的对话")]
        cmd = _COMMAND.fullmatch(text)
        ids = [int(x) for x in cmd.group(2).split()] if cmd else []
        # 「存 2000」像是存现金：写了编号、又一张都没有这个编号的草稿，当成一句话交给模型
        if cmd and (not ids or db.rows(c, "SELECT id FROM chat_drafts WHERE id = ANY(%s)", (ids,))):
            done = self.act(c, cmd.group(1), ids, today)
            return [_markdown(done, None) if "**" in done else _text(done)]  # AI 复盘的结论里有加粗的
        chat_id = current_chat(c, today)
        row = chat.get_chat_row(c, chat_id) if chat_id else None
        try:
            # 问数按原来的币种列，说了「以人民币展示」才折（11-27 你定的）；每月的账、投资收益按设置页上挑的折
            got = chat.reply(c, chat_id, text, self.ask_for(row["model"] if row else None), self.check, today=today,
                             base=conf["base"], convert=False)
        except chat.LLMError as e:
            return [_text(f"没回成：{e}")]
        except HTTPException as e:  # 没填模型的接口地址、key，没挑默认模型
            return [_text(f"没回成：{e.detail}")]
        except (db.Refused, db.NotFound, db.Conflict) as e:
            return [_text(str(e))]
        if chat_id is None:
            new = got["chat"]["id"]
            chat.rename_chat(c, new, f"QQ {self.now().strftime('%m-%d %H:%M')}")
            set_current_chat(c, new, today)
        message = got["messages"][-1]
        names = qq_text.Names(db.rows(c, "SELECT id, name, region FROM accounts"), today)
        mine = {}
        if any(d["kind"] == "undo" for d in message.get("drafts") or []):  # 撤销的那张写上撤的是哪张
            mine = {d["id"]: d for m in chat.get_chat(c, got["chat"]["id"])["messages"] for d in m.get("drafts") or []}
        body, keyboard = qq_text.turn(message, names, mine.get)
        return [_markdown(body, keyboard)]

    def act(self, c, verb: str, ids: list[int], today: date) -> str:
        """「存 12」「不要 12 13」：和页面上点「存」「不要了」一样。没写编号的是当前 QQ 对话里最近那条回复里还没存的几张。"""
        if not ids:
            ids = self._latest_pending(c, today)
            if not ids:
                return "没有等着存的草稿；要记什么直接说"
        names = qq_text.Names(db.rows(c, "SELECT id, name, region FROM accounts"), today)
        lines, markdown = [], False
        for i in ids:
            try:
                d = chat.get_draft(c, i)
            except db.NotFound as e:
                lines.append(str(e))
                continue
            what = qq_text.view(d, names).line()
            if d["kind"] == "answer":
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
                    done = self.save(c, i)
                    if done.get("result"):  # AI 复盘：结论接在后面，按 markdown 一段一段空开
                        lines += qq_text.review_result(done["result"])
                        markdown = True
                    else:
                        lines.append(f"✅ 存了：{what}")
                except (db.Refused, db.Conflict, db.NotFound) as e:
                    lines.append(f"没存成：{what}，{e}")
                except HTTPException as e:
                    lines.append(f"没存成：{what}，{e.detail}")
                except chat.LLMError as e:
                    lines.append(f"没复盘成：{e}")
        return "\n".join(qq_text.blocks(lines)) if markdown else qq_text.no_code("\n".join(lines))

    def _latest_pending(self, c, today: date) -> list[int]:
        chat_id = current_chat(c, today)
        if chat_id is None:
            return []
        for m in reversed(chat.get_chat(c, chat_id)["messages"]):
            pending = [d["id"] for d in qq_text.savable(m.get("drafts") or [])]
            if pending:
                return pending
        return []


def _text(s: str) -> dict:
    return {"msg_type": 0, "content": s}


def _markdown(s: str, keyboard: dict | None) -> dict:
    body = {"msg_type": 2, "markdown": {"content": s}}
    return {**body, "keyboard": keyboard} if keyboard else body


# ---------- 合起来 ----------

class Service:
    """server.create_app 里一个：Link 连 QQ，Bot 处理一句句话。start 只在常驻的服务里调。"""

    def __init__(self, open_conn: Callable, ask_for: Callable, check: chat.Check, save: Callable,
                 transport: httpx.BaseTransport | None = None, connect: Callable = ws_connect, base: str = BASE):
        self.open_conn = open_conn
        self.link = Link(open_conn, self._event, base=base, transport=transport, connect=connect)
        self.bot = Bot(open_conn, self.link.send, ask_for, check, save)
        self.started = False

    def _event(self, d: dict) -> None:
        self.bot.put(d)

    def start(self) -> None:
        self.started = True
        self.link.start()

    def stop(self) -> None:
        self.link.stop()

    def changed(self) -> None:
        """设置页上改了 AppID、AppSecret：按新的马上重连。"""
        self.link.reconnect()

    def view(self, c) -> dict:
        """设置页上的 QQ 那一块：AppID、填没填 AppSecret（只给最后 4 位）、认的人（openid 的前 8 位）、本位币、连着没有、
        没认人时谁发过消息、别人发过几次、上次回消息没成的原因。"""
        conf = config(c)
        s = conf["secret"]
        return {"app_id": conf["app_id"], "has_secret": s is not None, "secret_tail": s[-4:] if s and len(s) >= 16 else None,
                "owner": conf["owner"][:8] if conf["owner"] else None, "base": conf["base"],
                "running": self.started, **self.link.status(), **self.bot.view()}
