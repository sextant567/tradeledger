"""单向读 Polaris 的本机接口（方案第 2 节），取不到时用上次的。

只发 GET，只用返回里 last 的 day、equity、deposits（嘉信的日期、净值、累计入金），什么都不往 Polaris 写。
"""

from __future__ import annotations

import os
import sqlite3
from typing import Callable

import httpx

from . import calc, db

# LEDGER_POLARIS_URL=off 时不去读（用编的数检查页面时）
URL = os.environ.get("LEDGER_POLARIS_URL", "http://127.0.0.1:8000/api/journal/account")


def fetch_last(url: str = URL) -> dict:
    r = httpx.get(url, timeout=3)
    r.raise_for_status()
    last = r.json()["last"]
    return {"day": str(last["day"])[:10], "equity": str(last["equity"]), "deposits": str(last["deposits"])}


def refresh(conn: sqlite3.Connection, fetch: Callable[[], dict] = fetch_last) -> dict:
    """取一次。取到了存一条（和上一条一样就只改取的时间）；取不到返回上次的，写明截至哪天。"""
    if (fetch is fetch_last and URL == "off") or not conn.execute("SELECT 1 FROM accounts WHERE method = 'polaris'").fetchone():
        return {"ok": False, "skipped": True, "latest": latest(conn)}
    stamp = db.now_bj().isoformat(timespec="seconds")
    try:
        got = fetch()
        calc.D(got["equity"]), calc.D(got["deposits"]), calc.day(got["day"])  # 格式不对也当取不到
    except Exception as e:
        db.set_setting(conn, "polaris_error", f"Polaris 取不到（{type(e).__name__}），用上次的数")
        return {"ok": False, "error": str(e), "latest": latest(conn)}
    prev = latest(conn)
    with conn:
        if prev and prev["source"] == "polaris" and (prev["day"], prev["equity"], prev["deposits"]) == \
                (got["day"], got["equity"], got["deposits"]):
            conn.execute("UPDATE polaris_reads SET fetched_at = ? WHERE id = ?", (stamp, prev["id"]))
        else:
            conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) "
                         "VALUES (?, ?, ?, ?, 'polaris')", (stamp, got["day"], got["equity"], got["deposits"]))
    db.set_setting(conn, "polaris_error", None)
    return {"ok": True, "latest": latest(conn)}


def add_manual(conn: sqlite3.Connection, day: str, equity: str, deposits: str) -> dict:
    """Polaris 一直没开时手填一次嘉信的数。"""
    stamp = db.now_bj().isoformat(timespec="seconds")
    with conn:
        conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES (?, ?, ?, ?, 'manual')",
                     (stamp, day, equity, deposits))
    return latest(conn)


def latest(conn: sqlite3.Connection) -> dict | None:
    r = conn.execute("SELECT * FROM polaris_reads ORDER BY day DESC, id DESC LIMIT 1").fetchone()
    return dict(r) if r else None
