"""交易日志的接口（方案第 21 节）：页面从这里取 JSON，只负责显示。都带 account（账户编号），一次看一个账户。

按页签分开取：/api/journal 只给页头要的几项，业绩、交易明细、统计各一个接口，页面看哪个页签取哪几份。
统计都在 Python 里算（journal_stats.py）：不带筛选直接给存好的；带了筛选，或者上次重算以后统计的代码改过，用同一个函数现算，不存。

导入、重算都排队在后台跑（Jobs，同一时间只跑一个），页面问 /api/journal/job 看跑完了没有。
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from .. import db
from . import futures, journal_stats, pipeline, store

log = logging.getLogger(__name__)

# 页头用不着、各页签另取的部分；account 是原始账户数据，账户页签看算好的 account_view
SEPARATE = ("trades", "open_trades", "positions", "put_risk", "account", "stats_code", *store.SPLIT_PARTS)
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
    """页头和各页签都要的几项：数据日期、成交笔数、提醒……（去掉 SEPARATE）。stats_saved 说不筛选时的统计是
    存好的还是现算的，has_account 说有没有账户数据（没有时没有业绩页签）。12-05 以前存的数据里还有笔记、复盘这些，不给。"""
    data = journal.data
    if data.get("kind") == futures.KIND:  # 期货账户：页面看到 kind 换成期货的页签，数据另取（/api/journal/futures）
        return {k: data.get(k) for k in ("kind", "currency", "as_of", "built_at", "executions", "warnings", "notes")} | {
            "stats_saved": False, "has_account": False, "events": []}
    return {k: v for k, v in data.items() if k not in SEPARATE and k not in RETIRED} | {
        "stats_saved": journal.saved("stats") is not None,
        "has_account": bool((data.get("account") or {}).get("series")),
    }


def stats_for(journal: Journal, chosen: journal_stats.Filters, tab: str | None) -> dict:
    """不筛选时给存好的，否则现算；都只带 tab 要的那几项（不是 PARTS 里的页签，比如概览、交易记录，只要各页签共用的部分）。"""
    if journal.data.get("kind") == futures.KIND:
        raise HTTPException(422, "期货账户的统计在 /api/journal/futures/stats")
    parts = tuple(p for p in (tab or "").split(",") if p in journal_stats.PARTS)  # 一个页面可以要几份，逗号分开
    saved = journal.saved("stats") if chosen == journal_stats.Filters() else None
    if saved and all(part in saved for part in parts):
        return {k: v for k, v in saved.items() if k not in journal_stats.PARTS or k in parts}
    return journal_stats.trade_stats(journal.data, chosen, parts)


# 12-05 以前存的交易日志里有、现在不给页面的（笔记、AI 复盘、下单前检查、分档的线）：重算一次就没了
RETIRED = ("notes", "reviews", "system_start", "checks_since", "tag_edges")
NUMBER = r"^(-?\d+(\.\d+)?)?$"  # 筛选里的数：可以空着


# ---------- 写的时候带的字段 ----------

class FileIn(BaseModel):
    account: int
    name: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=64_000_000)


class AccountRef(BaseModel):
    account: int


# ---------- 接口 ----------

def add_routes(app: FastAPI, open_conn: Callable, background: bool) -> Jobs:
    """挂到网站上（server.create_app）。"""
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
                status: Literal["", "closed", "open"] = "", outcome: Literal["", "win", "loss", "flat"] = "",
                hold_min: str = Query("", pattern=NUMBER), hold_max: str = Query("", pattern=NUMBER)) -> journal_stats.Filters:
        return journal_stats.Filters(range=range, start=start, end=end, asset=asset, direction=direction, symbol=symbol.strip().upper(),
                                     status=status, outcome=outcome, hold_min=hold_min, hold_max=hold_max)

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
                           journal: Journal = Depends(latest)):
        """统计（journal_stats.trade_stats）：tab 是正在看的页签要的那几项。"""
        return stats_for(journal, chosen, tab)

    @app.get("/api/journal/account", response_model=dict[str, Any] | None)
    def journal_account(journal: Journal = Depends(latest)):
        """业绩页签的数字（journal_stats.account_view）；还没有账户数据时是 null。"""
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

    return jobs
