"""单向读 Polaris 的本机接口（方案第 2 节），取不到时用上次的。

只发 GET，只用返回里 last 和 series 的 day、equity、deposits（嘉信最新一天和以前每天的日期、净值、累计入金），
什么都不往 Polaris 写。
"""

from __future__ import annotations

import os
import sqlite3
from typing import Callable

import httpx

from . import calc, db

# LEDGER_POLARIS_URL=off 时不去读（用编的数检查页面时）
URL = os.environ.get("LEDGER_POLARIS_URL", "http://127.0.0.1:8000/api/journal/account")


def fetch_account(url: str = URL) -> dict:
    r = httpx.get(url, timeout=3)
    r.raise_for_status()
    js = r.json()
    last = js["last"]
    s = js.get("series") or {}
    history = [{"day": str(d)[:10], "equity": str(e), "deposits": str(p)}
               for d, e, p in zip(s.get("day", []), s.get("equity", []), s.get("deposits", []))]
    return {"day": str(last["day"])[:10], "equity": str(last["equity"]), "deposits": str(last["deposits"]),
            "history": history}


def _valid(row: dict) -> bool:
    try:
        calc.D(row["equity"]), calc.D(row["deposits"]), calc.day(row["day"])
        return True
    except Exception:
        return False


def refresh(conn: sqlite3.Connection, fetch: Callable[[], dict] = fetch_account) -> dict:
    """取一次。最新一天取到了存一条（和上一条一样就只改取的时间）；取不到返回上次的，写明截至哪天。

    以前每天的（history）以 Polaris 为准：没有的那天补一条，存过的历史变了就改掉；
    那天已经有取到的最新数或者手填的，不动。
    """
    if (fetch is fetch_account and URL == "off") or db.polaris_account(conn)["closed_on"]:
        return {"ok": False, "skipped": True, "latest": latest(conn)}
    stamp = db.now_bj().isoformat(timespec="seconds")
    try:
        got = fetch()
        if not _valid(got):  # 格式不对也当取不到
            raise ValueError("Polaris 返回的格式不对")
    except Exception as e:
        db.set_setting(conn, "polaris_error", f"Polaris 取不到（{type(e).__name__}），用上次的数")
        return {"ok": False, "error": str(e), "latest": latest(conn)}
    history = [h for h in got.get("history") or [] if _valid(h) and h["day"] < got["day"]]
    prev = latest(conn)
    with conn:
        if history:
            by_day = {r["day"]: r for r in db.rows(conn, "SELECT * FROM polaris_reads ORDER BY id")}
            for h in history:
                r = by_day.get(h["day"])
                if r is None:
                    conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) "
                                 "VALUES (?, ?, ?, ?, 'history')", (stamp, h["day"], h["equity"], h["deposits"]))
                elif r["source"] == "history" and (r["equity"], r["deposits"]) != (h["equity"], h["deposits"]):
                    conn.execute("UPDATE polaris_reads SET fetched_at = ?, equity = ?, deposits = ? WHERE id = ?",
                                 (stamp, h["equity"], h["deposits"], r["id"]))
        if prev and prev["source"] == "polaris" and (prev["day"], prev["equity"], prev["deposits"]) == \
                (got["day"], got["equity"], got["deposits"]):
            conn.execute("UPDATE polaris_reads SET fetched_at = ? WHERE id = ?", (stamp, prev["id"]))
        else:
            conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) "
                         "VALUES (?, ?, ?, ?, 'polaris')", (stamp, got["day"], got["equity"], got["deposits"]))
    db.set_setting(conn, "polaris_error", None)
    return {"ok": True, "latest": latest(conn)}


def latest(conn: sqlite3.Connection) -> dict | None:
    r = conn.execute("SELECT * FROM polaris_reads ORDER BY day DESC, id DESC LIMIT 1").fetchone()
    return dict(r) if r else None
