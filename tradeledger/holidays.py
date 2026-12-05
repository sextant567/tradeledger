"""国务院每年的放假安排（方案第 7 节）：每个交易日扣的定投，还没到的日子按它算哪天扣（过去的日子看上证指数的日线）。

NateScarlet/holiday-cn 这个公开的项目把国务院的通知整理成一年一个 JSON，发了通知一两天内更新；先从 jsDelivr 取，
取不到再去 GitHub。只下载这个公开的文件，不往外发东西。

有每个交易日扣的定投才取：从最早那个计划开始的那年到明年，一年一天取一次（常驻的服务每小时问一次 refresh）。
开了飞书的提醒也取今年和明年：每周维护账户按内地的休息日推（第 28 节），调休上班的周末要用它。
明年的国务院一般 11 月前后才发，之前文件里是空的，空着存（页面上按周一到周五算）；取到过的不会被空的盖掉。
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Callable

import httpx

from . import calc, db

URLS = (
    "https://cdn.jsdelivr.net/gh/NateScarlet/holiday-cn@master/{year}.json",
    "https://raw.githubusercontent.com/NateScarlet/holiday-cn/master/{year}.json",
)


def fetch_year(year: int) -> list[dict]:
    """那一年的 [{"date": "2026-10-01", "off": True}, …]：off 是放假，False 是调休上班；国务院还没发的是 []。"""
    err: Exception | None = None
    for url in URLS:
        try:
            r = httpx.get(url.format(year=year), timeout=15, follow_redirects=True)
            r.raise_for_status()
            return parse(r.json(), year)
        except Exception as e:  # 换下一个地址
            err = e
    raise err or RuntimeError("取不到")


def parse(payload: dict, year: int) -> list[dict]:
    if payload.get("year") != year:
        raise ValueError(f"文件里写的不是 {year} 年")
    # 元旦的假偶尔从上一年的 12-31 放起，写在这一年的通知里，照存（算的时候按日期归到那一年）
    return [{"date": date.fromisoformat(x["date"]).isoformat(), "off": bool(x["isOffDay"])}
            for x in payload.get("days") or []]


def years_needed(data: dict, today: date, weekly: bool = False) -> list[int]:
    """weekly：开了飞书的提醒（每周维护账户要知道哪天休息）。"""
    starts = [calc.day(p["start_on"]).year for p in data["dca_plans"] if p["freq"] == "daily"]
    if weekly:
        starts.append(today.year)
    if not starts:
        return []
    return list(range(min(min(starts), today.year), today.year + 2))


Fetch = Callable[[int], list[dict]]


def refresh(conn: db.Connection, today: date | None = None, fetch: Fetch = fetch_year, weekly: bool = False) -> dict:
    """把要用的几年补齐。返回取到了哪几年、哪几年没取到。"""
    today = today or calc.today_bj()
    data = db.load_all(conn)
    have = {r["year"]: r for r in data["cn_holidays"]}
    # 「今天取过没有」看 fetched_at 的日子，所以记的日子也用传进来的 today（线上传的就是北京时间的今天）
    stamp = datetime.combine(today, db.now_bj().timetz()).isoformat(timespec="seconds")
    ok, errors = [], []
    for year in years_needed(data, today, weekly):
        old = have.get(year)
        if old and old["fetched_at"][:10] == today.isoformat():
            continue
        try:
            days = fetch(year)
        except Exception as e:  # 一年取不到不影响别的
            errors.append(f"{year} 年的节假日安排：{e}")
            continue
        if not days and old and json.loads(old["days"]):
            days = json.loads(old["days"])
        with conn.transaction():
            conn.execute("INSERT INTO cn_holidays (year, days, fetched_at) VALUES (%s, %s, %s) "
                         "ON CONFLICT (year) DO UPDATE SET days = excluded.days, fetched_at = excluded.fetched_at",
                         (year, json.dumps(days), stamp))
        ok.append(year)
    return {"ok": ok, "errors": errors}
