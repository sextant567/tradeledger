"""交易日志的接口（方案第 21 节）：页面从这里取 JSON，只负责显示。都带 account（账户编号），一次看一个账户。

按页签分开取：/api/journal 只给页头要的几项，账户、交易明细、AI 复盘、统计各一个接口，页面看哪个页签取哪几份。
统计都在 Python 里算（journal_stats.py）：不带筛选直接给存好的；带了筛选，或者对比、透视表换了维度，或者上次重算以后统计的代码改过，用同一个函数现算，不存。

导入、重算、AI 复盘都排队在后台跑（Jobs，同一时间只跑一个），页面问 /api/journal/job 看跑完了没有。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Path as PathParam, Query
from pydantic import BaseModel, Field

from .. import chat, db
from . import futures, journal_stats, pipeline, review, store, trend

log = logging.getLogger(__name__)

# 页头用不着、各页签另取的部分；account 是原始账户数据，账户页签看算好的 account_view
SEPARATE = ("trades", "open_trades", "positions", "put_risk", "reviews", "account", "stats_code", *store.SPLIT_PARTS)
COMPUTED = ("stats", "account_view")  # journal_stats 算的，要是存的时候的代码算的才用


# ---------- 后台任务 ----------

class Jobs:
    """排队跑：同一时间只跑一个，同一个账户排着的重算不重复排。background 是 False 时当场跑完（测试）。"""

    RETRY_SECONDS = 3600  # 后台自动重算：一个账户一小时最多试一次（Yahoo 还没出当天的日线时不用一直试）

    def __init__(self, open_conn: Callable, background: bool):
        self.open_conn, self.background = open_conn, background
        self.lock = threading.Lock()
        self.queue: deque[tuple[str, int, Callable]] = deque()
        self.draining = False
        self.current: dict | None = None
        self.last: dict[int, dict] = {}  # 账户 → 上一次跑完的
        self.tried: dict[int, float] = {}

    def add(self, kind: str, account_id: int, work: Callable) -> None:
        with self.lock:
            if kind != "rebuild" or not any(k == kind and a == account_id for k, a, _ in self.queue):
                self.queue.append((kind, account_id, work))
            if self.draining:
                return
            self.draining = True
        if self.background:
            threading.Thread(target=self._drain, name="tradeledger-journal", daemon=True).start()
        else:
            self._drain()

    def rebuild(self, account_id: int) -> None:
        self.add("rebuild", account_id, lambda c: pipeline.update_journal(c, account_id))

    def _drain(self) -> None:
        while True:
            with self.lock:
                if not self.queue:
                    self.current, self.draining = None, False
                    return
                kind, account_id, work = self.queue.popleft()
                self.current = {"kind": kind, "account_id": account_id}
            try:
                conn = self.open_conn()
                try:
                    done = {"kind": kind, "ok": True, "result": work(conn)}
                finally:
                    conn.close()
            except Exception as e:  # noqa: BLE001  接着跑排着的，出错的写在页面上
                log.exception("交易日志的后台任务出错：%s", kind)
                done = {"kind": kind, "ok": False, "error": str(e) or type(e).__name__}
            done["finished_at"] = db.now_bj().isoformat(timespec="seconds")
            self.last[account_id] = done

    def view(self, account_id: int) -> dict:
        with self.lock:
            mine = [k for k, a, _ in self.queue if a == account_id]
            running = self.current["kind"] if self.current and self.current["account_id"] == account_id else None
            return {"running": running or (mine[0] if mine else None), "last": self.last.get(account_id)}

    def tick(self) -> None:
        """每个美股交易日收盘后重算一次（server 的后台循环隔几分钟调一次）：没有新成交时净值也跟着行情变。"""
        conn = self.open_conn()
        try:
            due = pipeline.due_accounts(conn)
        finally:
            conn.close()
        now = time.monotonic()
        for account_id in due:
            if now - self.tried.get(account_id, -self.RETRY_SECONDS) >= self.RETRY_SECONDS:
                self.tried[account_id] = now
                self.rebuild(account_id)


# ---------- 读 ----------

@dataclass(frozen=True)
class Journal:
    """一个账户的一份交易日志。saved 取存好的 stats、account_view、bars，没存（或者不是同一次写的、统计是旧代码算的）时是 None。"""
    data: dict
    saved: Callable[[str], Any]


def head(journal: Journal) -> dict:
    """页头和各页签都要的几项：数据日期、成交笔数、提醒、笔记的设置……（去掉 SEPARATE）。stats_saved 说不筛选时的统计是
    存好的还是现算的，has_account 说有没有账户数据（没有时默认打开概览），events 是月历上标的 CPI、FOMC。"""
    data = journal.data
    if data.get("kind") == futures.KIND:  # 期货账户：页面看到 kind 换成期货的页签，数据另取（/api/journal/futures）
        return {k: data.get(k) for k in ("kind", "currency", "as_of", "built_at", "executions", "warnings")} | {
            "stats_saved": False, "has_account": False, "events": []}
    return {k: v for k, v in data.items() if k not in SEPARATE} | {
        "stats_saved": journal.saved("stats") is not None,
        "has_account": bool((data.get("account") or {}).get("series")),
        "events": journal_stats.events_for(data),
    }


def stats_for(journal: Journal, chosen: journal_stats.Filters, tab: str | None, picked: journal_stats.Choice,
              scope: str = "all") -> dict:
    """不筛选（对比和透视表也是默认的维度，每日盈亏看全部仓位）时给存好的，否则现算；都只带 tab 这个页签的那一项（不是
    PARTS 里的页签，比如概览、每日复盘、交易记录，只要各页签共用的部分）。"""
    if journal.data.get("kind") == futures.KIND:
        raise HTTPException(422, "期货账户的统计在 /api/journal/futures/stats")
    parts = tuple(p for p in (tab or "").split(",") if p in journal_stats.PARTS)  # 一个页面可以要几份，逗号分开
    default = (chosen == journal_stats.Filters() and ("compare" not in parts or picked == journal_stats.Choice())
               and ("daily" not in parts or scope == "all"))
    saved = journal.saved("stats") if default else None
    if saved and all(part in saved for part in parts):
        return {k: v for k, v in saved.items() if k not in journal_stats.PARTS or k in parts}
    return journal_stats.trade_stats(journal.data, chosen, parts, picked, scope)


NUMBER = r"^(-?\d+(\.\d+)?)?$"  # 筛选里的数：可以空着
DAY = r"^\d{4}-\d{2}-\d{2}$"


def _real_day(day: str) -> str:
    """2026-02-30 这种也能过正则，这里拦下。"""
    try:
        return date.fromisoformat(day).isoformat()
    except ValueError as e:
        raise HTTPException(422, f"日期无效：{day}") from e


# ---------- 写的时候带的字段 ----------

class FileIn(BaseModel):
    account: int
    name: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=64_000_000)


class AccountRef(BaseModel):
    account: int


class NoteIn(BaseModel):
    account: int
    setup: str | None = Field(default=None, max_length=60)
    stop: Decimal | None = Field(default=None, gt=0)
    target: Decimal | None = Field(default=None, gt=0)
    mistakes: list[str] = Field(default_factory=list, max_length=20)
    emotion: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=4000)


class ScoreIn(BaseModel):
    """单笔页上的评分和已复盘：带了哪项改哪项。"""
    account: int
    rating: float | None = Field(default=None, ge=0.5, le=5, multiple_of=0.5)
    reviewed: bool | None = None


class DiaryIn(BaseModel):
    """一天的日记：Tiptap 的文档（JSON），空的是 null。"""
    body: dict | None = None


class SetupIn(BaseModel):
    rules: str | None = Field(default=None, max_length=4000)
    hold_days: int | None = Field(default=None, gt=0, le=2000)
    stop: str | None = Field(default=None, max_length=30)
    risk_pct: Decimal | None = Field(default=None, gt=0, le=100)
    entry: str | None = Field(default=None, max_length=500)
    exit: str | None = Field(default=None, max_length=500)
    previous: str | None = None  # 改名时原来的名字：写了原来名字的笔记跟着改


class ReviewIn(BaseModel):
    account: int
    start: date | None = None
    end: date | None = None


NOTE_TEXT = ("setup", "stop", "target", "mistakes", "emotion", "note")  # trade_notes 里写的那几项


def _setups(c) -> list[dict]:
    return list(store.load_setups(c)[1].values())


def _note_row(r: dict) -> dict:
    return {"setup": r["setup"], "stop": float(r["stop"]) if r["stop"] else None, "target": float(r["target"]) if r["target"] else None,
            "mistakes": json.loads(r["mistakes"] or "[]"), "emotion": r["emotion"], "note": r["note"]}


def _write_note(c, account: int, trade_id: str, row, values: dict) -> None:
    """一笔交易一行；全空的删掉。走 db.py 的增改删，有修改记录、能放回去。"""
    if row is None:
        if any(values.values()):
            db.insert(c, "trade_notes", {"account_id": account, "trade_id": trade_id, **values})
    elif not any(values.values()):
        db.delete(c, "trade_notes", row["id"])
    else:
        db.update(c, "trade_notes", row["id"], {"account_id": account, "trade_id": trade_id, **values}, row["version"])


def save_note(c, trade_id: str, body: NoteIn) -> None:
    """写的笔记；评分和已复盘留着（save_score）。"""
    mistakes = [m.strip() for m in body.mistakes if m.strip()]
    values = {"setup": (body.setup or "").strip() or None, "stop": str(body.stop) if body.stop is not None else None,
              "target": str(body.target) if body.target is not None else None,
              "mistakes": json.dumps(mistakes, ensure_ascii=False) if mistakes else None,
              "emotion": (body.emotion or "").strip() or None, "note": (body.note or "").strip() or None}
    row = c.execute("SELECT * FROM trade_notes WHERE account_id = %s AND trade_id = %s", (body.account, trade_id)).fetchone()
    kept = {"rating": row["rating"], "reviewed": row["reviewed"]} if row else {}
    _write_note(c, body.account, trade_id, row, {**values, **kept})


def save_score(c, trade_id: str, body: ScoreIn) -> dict:
    """评分、已复盘，只改带了的那项；返回改完的两项。"""
    row = c.execute("SELECT * FROM trade_notes WHERE account_id = %s AND trade_id = %s", (body.account, trade_id)).fetchone()
    now = {k: row[k] for k in (*NOTE_TEXT, "rating", "reviewed")} if row else {**dict.fromkeys(NOTE_TEXT), "rating": None, "reviewed": 0}
    if "rating" in body.model_fields_set:
        now["rating"] = body.rating
    if "reviewed" in body.model_fields_set:
        now["reviewed"] = int(bool(body.reviewed))
    _write_note(c, body.account, trade_id, row, now)
    return {"rating": now["rating"], "reviewed": bool(now["reviewed"])}


DIARY_MAX = 1_000_000  # 一天的日记最长多少字符（存的是 JSON）


def diary_of(c, day: str) -> dict:
    row = c.execute("SELECT * FROM journal_days WHERE day = %s", (day,)).fetchone()
    return {"day": day, "body": json.loads(row["body"]) if row else None, "updated_at": row["updated_at"] if row else None}


def save_diary(c, day: str, body: dict | None) -> dict:
    """一天一行，不分账户；空的删掉，没改的不记。走 db.py 的增改删，有修改记录、能放回去。"""
    row = c.execute("SELECT * FROM journal_days WHERE day = %s", (day,)).fetchone()
    text = json.dumps(body, ensure_ascii=False) if body else None
    if text and len(text) > DIARY_MAX:
        raise db.Refused("日记过长，无法保存")
    now = db.now_bj().isoformat(timespec="seconds")
    if row is None:
        if text:
            db.insert(c, "journal_days", {"day": day, "body": text, "updated_at": now})
    elif not text:
        db.delete(c, "journal_days", row["id"])
    elif text != row["body"]:
        db.update(c, "journal_days", row["id"], {"day": day, "body": text, "updated_at": now}, row["version"])
    return diary_of(c, day)


def save_setup(c, name: str, body: SetupIn) -> None:
    """改名时写了旧名字的笔记跟着改，一起成、一起不成。"""
    name = name.strip()
    if not name:
        raise db.Refused("策略名称不能为空")
    values = {"rules": (body.rules or "").strip() or None, "hold_days": body.hold_days, "stop": (body.stop or "").strip() or None,
              "risk_pct": str(body.risk_pct) if body.risk_pct is not None else None,
              "entry": (body.entry or "").strip() or None, "exit": (body.exit or "").strip() or None}
    previous = (body.previous or name).strip()
    row = c.execute("SELECT * FROM setups WHERE name = %s", (previous,)).fetchone()
    with c.transaction():
        if row is None:
            if c.execute("SELECT 1 FROM setups WHERE name = %s", (name,)).fetchone():
                raise db.Refused(f"策略「{name}」已存在")
            last = c.execute("SELECT COALESCE(MAX(position), 0) FROM setups").fetchone()[0]
            db.insert_in_tx(c, "setups", {"name": name, **values, "position": last + 1})
            return
        if name != previous and c.execute("SELECT 1 FROM setups WHERE name = %s", (name,)).fetchone():
            raise db.Refused(f"策略「{name}」已存在")
        db.update_in_tx(c, "setups", row["id"], {"name": name, **values, "position": row["position"]}, row["version"])
        if name != previous:
            for n in db.rows(c, "SELECT * FROM trade_notes WHERE setup = %s ORDER BY id", (previous,)):
                db.update_in_tx(c, "trade_notes", n["id"], {**{k: n[k] for k in db.COLUMNS["trade_notes"]}, "setup": name}, n["version"])


# ---------- 接口 ----------

def add_routes(app: FastAPI, open_conn: Callable, background: bool, ask_review: Callable | None = None) -> Jobs:
    """挂到网站上（server.create_app）。ask_review 是 AI 复盘问模型的（测试换成编好的）。"""
    jobs = Jobs(open_conn, background)

    def conn():
        c = open_conn()
        try:
            yield c
        finally:
            c.close()

    def _has_account(c, account_id: int) -> None:
        pipeline.account_of(c, account_id)

    def latest(account: int, c=Depends(conn)) -> Journal:
        _has_account(c, account)
        data = store.load_journal(c, account)
        if data is None:
            raise HTTPException(404, "该账户暂无交易日志数据，请先导入交易记录")
        built = data.get("built_at")
        current = data.get("stats_code") == journal_stats.STATS_CODE

        def saved(key: str):
            if key in COMPUTED and not current:
                return None
            return data[key] if key in data else store.load_part(c, account, key, built)
        return Journal(data, saved)

    def filters(range: Literal[journal_stats.RANGES] = "all",  # noqa: A002  和页面上的叫法一样
                start: str = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$"), end: str = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$"),
                asset: Literal["", "stock", "option"] = "", direction: Literal["", "long", "short"] = "",
                symbol: str = Query("", max_length=20),
                horizon: Literal["", "intraday", "overnight"] = "", status: Literal["", "closed", "open"] = "",
                outcome: Literal["", "win", "loss", "flat"] = "",
                weekdays: str = Query("", pattern=r"^([0-6](,[0-6])*)?$"), months: str = Query("", pattern=r"^((1[0-2]|[1-9])(,(1[0-2]|[1-9]))*)?$"),
                hold_min: str = Query("", pattern=NUMBER), hold_max: str = Query("", pattern=NUMBER),
                entry_min: str = Query("", pattern=NUMBER), entry_max: str = Query("", pattern=NUMBER),
                exit_min: str = Query("", pattern=NUMBER), exit_max: str = Query("", pattern=NUMBER),
                amount_min: str = Query("", pattern=NUMBER), amount_max: str = Query("", pattern=NUMBER),
                qty_min: str = Query("", pattern=NUMBER), qty_max: str = Query("", pattern=NUMBER),
                r_min: str = Query("", pattern=NUMBER), r_max: str = Query("", pattern=NUMBER),
                setups: str = Query("", max_length=2000), mistakes: str = Query("", max_length=2000),
                emotions: str = Query("", max_length=2000), marks: str = Query("", max_length=2000),
                reviewed: Literal["", "yes", "no"] = "",
                rating_min: str = Query("", pattern=NUMBER), rating_max: str = Query("", pattern=NUMBER)) -> journal_stats.Filters:
        return journal_stats.Filters(range=range, start=start, end=end, asset=asset, direction=direction, symbol=symbol.strip().upper(),
                                     horizon=horizon, status=status, outcome=outcome, weekdays=weekdays, months=months,
                                     hold_min=hold_min, hold_max=hold_max, entry_min=entry_min, entry_max=entry_max,
                                     exit_min=exit_min, exit_max=exit_max, amount_min=amount_min, amount_max=amount_max,
                                     qty_min=qty_min, qty_max=qty_max, r_min=r_min, r_max=r_max,
                                     setups=setups, mistakes=mistakes, emotions=emotions, marks=marks, reviewed=reviewed,
                                     rating_min=rating_min, rating_max=rating_max)

    def choice(key: str = "", a: str = "", b: str = "", rows: str = "hold", cols: str = "scaling") -> journal_stats.Choice:
        """对比、透视表选的维度。"""
        try:
            return journal_stats.Choice(key=key, a=a, b=b, rows=rows, cols=cols)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/api/journal/accounts")
    def journal_accounts(c=Depends(conn)):
        """能看交易日志的账户。"""
        return pipeline.journal_accounts(c)

    @app.get("/api/journal/job")
    def journal_job(account: int):
        return jobs.view(account)

    @app.get("/api/journal/files")
    def journal_files(account: int, c=Depends(conn)):
        _has_account(c, account)
        return pipeline.file_rows(c, account)

    @app.post("/api/journal/files")
    def journal_upload(body: FileIn, c=Depends(conn)):
        """传一份导出：去掉账号存下、导入，再排一次重算（要取行情）。不是这家的格式不存。"""
        got = pipeline.add_file(c, body.account, body.name, body.text)
        jobs.rebuild(body.account)
        return {k: v for k, v in got.items() if k != "coverage"}

    @app.delete("/api/journal/files/{file_id}")
    def journal_delete_file(file_id: int, account: int, c=Depends(conn)):
        got = pipeline.delete_file(c, account, file_id)
        if got["files"]:
            jobs.rebuild(account)
        return {k: v for k, v in got.items() if k != "coverage"}

    @app.post("/api/journal/rebuild")
    def journal_rebuild(body: AccountRef, c=Depends(conn)):
        _has_account(c, body.account)
        jobs.rebuild(body.account)
        return jobs.view(body.account)

    @app.get("/api/journal", response_model=dict[str, Any])
    def journal_head(journal: Journal = Depends(latest)):
        """页头要的几项；各页签的数据另取。"""
        return head(journal)

    @app.get("/api/journal/stats", response_model=dict[str, Any])
    def journal_stats_view(tab: str | None = None, chosen: journal_stats.Filters = Depends(filters),
                           picked: journal_stats.Choice = Depends(choice),
                           scope: Literal[journal_stats.SCOPES] = "all", journal: Journal = Depends(latest)):
        """统计（journal_stats.trade_stats）：tab 是正在看的页签，只带它的那一项；scope 是每日盈亏的仓位范围。"""
        return stats_for(journal, chosen, tab, picked, scope)

    @app.get("/api/journal/account", response_model=dict[str, Any] | None)
    def journal_account(journal: Journal = Depends(latest)):
        """账户页签的数字（journal_stats.account_view）；还没有账户数据时是 null。"""
        view = journal.saved("account_view")
        return view if view is not None else journal_stats.account_view(journal.data.get("account") or {})

    @app.get("/api/journal/trades", response_model=dict[str, Any])
    def journal_trades(journal: Journal = Depends(latest)):
        """交易明细：已平仓的和持仓中的。哪些算进来由统计的 trade_ids、open_ids 定。"""
        return {"trades": journal.data.get("trades") or [], "open_trades": journal.data.get("open_trades") or []}

    @app.get("/api/journal/futures", response_model=dict[str, Any])
    def journal_futures(journal: Journal = Depends(latest)):
        """期货账户的一整份：合约、交易明细、成交明细、每天、每月（含和月结单的核对）、资金流水（futures.build）。"""
        if journal.data.get("kind") != futures.KIND:
            raise HTTPException(422, "这个账户不是期货账户")
        return journal.data

    @app.get("/api/journal/futures/stats", response_model=dict[str, Any])
    def journal_futures_stats(start: str = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$"),
                              end: str = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$"),
                              root: str = Query("", max_length=10), direction: Literal["", "long", "short"] = "",
                              journal: Journal = Depends(latest)):
        """期货的统计：按平仓日的时间段、品种、方向筛过现算（futures.stats），几百笔，不存。"""
        if journal.data.get("kind") != futures.KIND:
            raise HTTPException(422, "这个账户不是期货账户")
        return futures.stats(journal.data, start, end, root.strip().upper(), direction)

    @app.get("/api/journal/reviews", response_model=list[dict[str, Any]])
    def journal_reviews(journal: Journal = Depends(latest)):
        """AI 复盘（策略与复盘页签）。"""
        return journal.data.get("reviews") or []

    @app.post("/api/journal/reviews")
    def journal_review(body: ReviewIn, c=Depends(conn)):
        """AI 复盘：排队跑，点了才发，发的是这段时间每笔交易的代码、盈亏、标签和笔记（设置页上填的接口地址）。"""
        _has_account(c, body.account)
        llm = chat.chosen(c)
        if ask_review is None and not (llm.base and llm.key and llm.model):
            raise db.Refused("模型未配置：请在「设置」页签填写接口地址和 key，并选择默认模型")
        ask = ask_review or (lambda payload: review.ask_review(payload, llm))
        jobs.add("review", body.account, lambda conn_: pipeline.trade_review(conn_, body.account, ask, llm.model, body.start, body.end))
        return jobs.view(body.account)

    @app.get("/api/journal/notes")
    def journal_notes(account: int, c=Depends(conn)):
        """笔记的表单：交易策略和写过的笔记。"""
        _has_account(c, account)
        rows = db.rows(c, "SELECT * FROM trade_notes WHERE account_id = %s ORDER BY id", (account,))
        return {"setups": _setups(c), "notes": {r["trade_id"]: _note_row(r) for r in rows}}

    @app.put("/api/journal/notes/{trade_id}")
    def journal_save_note(trade_id: str, body: NoteIn, c=Depends(conn)):
        """存完排一次重算：止损、策略会改 R 和标签。"""
        _has_account(c, body.account)
        save_note(c, trade_id, body)
        jobs.rebuild(body.account)
        return {"ok": True}

    @app.patch("/api/journal/notes/{trade_id}")
    def journal_save_score(trade_id: str, body: ScoreIn, c=Depends(conn)):
        """评分、已复盘：不影响别的数，不用重算，存好的那份直接改（重算时从库里读，这里漏了也会补回来）。"""
        _has_account(c, body.account)
        data = store.load_journal(c, body.account)
        view = next((t for t in [*((data or {}).get("trades") or []), *((data or {}).get("open_trades") or [])] if t["id"] == trade_id), None)
        if view is None:
            raise HTTPException(404, f"交易日志中没有交易 {trade_id}")
        view.update(save_score(c, trade_id, body))
        store.update_journal_body(c, body.account, data)
        return {"rating": view["rating"], "reviewed": view["reviewed"]}

    @app.get("/api/journal/diary")
    def journal_diary_days(c=Depends(conn)):
        """写了日记的日子（月历、日记页用），不分账户。"""
        return [{"day": r["day"], "updated_at": r["updated_at"]} for r in c.execute("SELECT day, updated_at FROM journal_days ORDER BY day")]

    @app.get("/api/journal/diary/{day}")
    def journal_diary(day: str = PathParam(pattern=DAY), c=Depends(conn)):
        return diary_of(c, _real_day(day))

    @app.put("/api/journal/diary/{day}")
    def journal_save_diary(body: DiaryIn, day: str = PathParam(pattern=DAY), c=Depends(conn)):
        """存一天的日记。不进统计，不用重算。"""
        return save_diary(c, _real_day(day), body.body)

    @app.get("/api/journal/trend", response_model=dict[str, Any])
    def journal_trend(period: Literal[trend.PERIODS] = "day", keys: str = Query("", max_length=2000), chosen: journal_stats.Filters = Depends(filters),
                      journal: Journal = Depends(latest), c=Depends(conn)):
        """指标走势（trend.py）：keys 是要哪几条，逗号分开。写了日记的天数是这里才有的，别的都从交易日志算。"""
        diary = [r["day"] for r in c.execute("SELECT day FROM journal_days ORDER BY id")]
        return trend.series(journal.data, chosen, period, [k for k in keys.split(",") if k], diary)

    @app.put("/api/journal/setups/{name}")
    def journal_save_setup(name: str, body: SetupIn, c=Depends(conn)):
        save_setup(c, name, body)
        return _setups(c)

    @app.delete("/api/journal/setups/{name}")
    def journal_delete_setup(name: str, c=Depends(conn)):
        row = c.execute("SELECT id FROM setups WHERE name = %s", (name,)).fetchone()
        if row is None:
            raise db.NotFound(f"策略「{name}」不存在")
        db.delete(c, "setups", row["id"])
        return _setups(c)

    return jobs
