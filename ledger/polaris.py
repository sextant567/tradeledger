"""单向读 Polaris 的本机接口（方案第 2 节），取不到时用上次的。

只发 GET，只用返回里 last 和 series 的 day、equity、deposits（嘉信最新一天和以前每天的日期、净值、累计入金），
什么都不往 Polaris 写。读哪个地址、读不读在「设置」页签上改（方案第 20 节），存在库里 settings 的 polaris_url。
"""

from __future__ import annotations

import os
import re
import sqlite3
from functools import partial
from typing import Callable
from urllib.parse import urlsplit

import httpx

from . import calc, db

# 设置页上没改过的读这个；LEDGER_POLARIS_URL=off 时默认不读（用编的数检查页面时）
DEFAULT_URL = os.environ.get("LEDGER_POLARIS_URL", "http://127.0.0.1:8000/api/journal/account")


def url(conn: sqlite3.Connection) -> str | None:
    """现在读哪个地址：设置页上改过的，没改过的用默认的；不读的是 None。"""
    u = db.setting(conn, "polaris_url") or DEFAULT_URL
    return None if u == "off" else u


def save_url(conn: sqlite3.Connection, text: str | None, off: bool = False) -> None:
    """设置页上改：不读（嘉信用上次读到的数）；或者读哪个地址，空着、和默认的一样都存成空的（用默认的）。"""
    t = (text or "").strip()
    if off:
        t = "off"
    elif not t or t == DEFAULT_URL:
        t = None
    else:
        u = urlsplit(t)
        if re.search(r"\s", t) or len(t) > 300 or u.scheme not in ("http", "https") or not u.hostname:
            raise db.Refused("Polaris 的地址写得不对，照 http://127.0.0.1:8000/api/journal/account 这样写")
    db.set_setting(conn, "polaris_url", t)


def view(conn: sqlite3.Connection) -> dict:
    """设置页上的：读哪个地址（不读是空的）、改没改过、上次读到是几点、这次没读到的原因。"""
    r = conn.execute("SELECT max(fetched_at) FROM polaris_reads WHERE source = 'polaris'").fetchone()
    return {"url": url(conn), "default": None if DEFAULT_URL == "off" else DEFAULT_URL,
            "custom": db.setting(conn, "polaris_url") is not None, "read_at": r[0],
            "error": db.setting(conn, "polaris_error"), "closed": bool(db.polaris_account(conn)["closed_on"])}


def fetch_account(url: str) -> dict:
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


def refresh(conn: sqlite3.Connection, fetch: Callable[[], dict] | None = None) -> dict:
    """取一次（fetch 是测试换成编好的，没给的读设置页上的地址）。最新一天取到了存一条（和上一条一样就只改取的时间）；
    取不到返回上次的，写明截至哪天。

    以前每天的（history）以 Polaris 为准：没有的那天补一条，存过的历史变了就改掉；
    那天已经有取到的最新数或者手填的，不动。
    """
    if fetch is None:
        u = url(conn)
        fetch = partial(fetch_account, u) if u else None
    if fetch is None or db.polaris_account(conn)["closed_on"]:
        db.set_setting(conn, "polaris_error", None)  # 不读了：以前没读到的不再挂在标题下面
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
