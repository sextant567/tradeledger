"""纽约证券交易所的交易日历：哪天休市、哪天提前收盘（exchange_calendars 的 XNYS）。

数交易日（距财报几个交易日、往后数 n 个交易日）用 busday_count / busday_offset：和 np.busday_* 用法一样，只是再扣掉
休市日。以前直接用 np.busday_*，只扣周末，跨感恩节、圣诞这些会多算一天。"""
from __future__ import annotations

import functools
from datetime import date, datetime, time

import exchange_calendars
import numpy as np
import pandas as pd

from .market import NEW_YORK

REGULAR_CLOSE = time(16, 0)
DAY_BAR_FINAL = time(16, 15)  # 美东这个时刻以后当天的日线才算收盘（market.drop_unfinished_bar 同一口径，半天交易日也一样）
FIRST_DAY, LAST_DAY = "2020-01-01", "2035-12-31"  # 不给范围时只排到一年以后，网站一直开着会超出去


@functools.cache
def _calendar():
    return exchange_calendars.get_calendar("XNYS", start=FIRST_DAY, end=LAST_DAY)


@functools.cache
def _busdaycal() -> np.busdaycalendar:
    """给 np.busday_* 用的：周末之外再去掉休市的工作日。日历范围以外的日子只扣周末。"""
    closed = pd.bdate_range(FIRST_DAY, LAST_DAY).difference(_calendar().sessions)
    return np.busdaycalendar(holidays=closed.to_numpy("datetime64[D]"))


def is_session(day: date) -> bool:
    return bool(_calendar().is_session(pd.Timestamp(day)))


def close(day: date) -> datetime:
    """day 的收盘时刻（美东）：平时 16:00，半天交易日 13:00。day 不是交易日时报错。"""
    return _calendar().session_close(pd.Timestamp(day)).tz_convert(NEW_YORK).to_pydatetime()


def next_session(day: date) -> date:
    """day 之后的第一个交易日，不含 day。"""
    return _calendar().date_to_session(pd.Timestamp(day) + pd.Timedelta(days=1), direction="next").date()


def previous_session(day: date) -> date:
    """day 之前的最后一个交易日，不含 day。"""
    return _calendar().date_to_session(pd.Timestamp(day) - pd.Timedelta(days=1), direction="previous").date()


def reaction_day(report: date | str | None, timing: str | None) -> date | None:
    """财报反映到股价上的那个交易日：盘前（含盘中）发的是公布日当天（当天不开市就是下一个交易日），盘后发的是公布日之后
    的下一个交易日。时段不明（None、「未知」）时是 None：两天都可能，不替它挑，更不能按哪天跳空大来挑（那是按结果
    挑日子）。timing 用 config.PRE_OPEN / AFTER_CLOSE 的「盘前」「盘后」。日历范围以外的日子只扣周末，和 busday_* 一样：
    Yahoo 给有的公司的财报历史早到 2019 年（L、CCEP），以前直接报错，整次扫描跟着失败。"""
    if not report or timing not in ("盘前", "盘中", "盘后"):
        return None
    day = date.fromisoformat(report) if isinstance(report, str) else report
    if not _calendar().first_session.date() <= day < _calendar().last_session.date():
        after = timing == "盘后"
        return busday_offset(day, int(after), roll="backward" if after else "forward").astype(date)
    if timing == "盘后":
        return next_session(day)
    return day if is_session(day) else next_session(day)


def sessions_between(start: date, end: date) -> int:
    """start 之后（不含）到 end（含）有几个交易日。"""
    if end <= start:
        return 0
    return len(_calendar().sessions_in_range(pd.Timestamp(start) + pd.Timedelta(days=1), pd.Timestamp(end)))


def busday_count(begin, end):
    """begin（含）到 end（不含）之间有几个交易日，用法同 np.busday_count（可以传日期、ISO 字符串、数组）。"""
    return np.busday_count(begin, end, busdaycal=_busdaycal())


def busday_offset(day, n: int, roll: str = "forward"):
    """往后数 n 个交易日（n 是负数时往前），day 不是交易日时先按 roll 挪到交易日，用法同 np.busday_offset。"""
    return np.busday_offset(day, n, roll=roll, busdaycal=_busdaycal())


def sessions_in(start: date, end: date) -> list[date]:
    """start 到 end（含）之间的交易日。"""
    days = pd.date_range(start, end, freq=pd.offsets.CustomBusinessDay(calendar=_busdaycal()))
    return [d.date() for d in days]


def last_closed_session(now: datetime | None = None) -> date:
    """现在取日线，最后一根应该是哪个交易日的：交易日 16:15 以后是当天，之前（和休市日）是上一个交易日。"""
    now = (now or datetime.now(NEW_YORK)).astimezone(NEW_YORK)
    day = now.date()
    return day if is_session(day) and now.time() >= DAY_BAR_FINAL else previous_session(day)


def special_days(start: date, end: date) -> list[dict]:
    """start 到 end（含）之间的工作日里休市和提前收盘的日子：{"day", "closed": True} 或 {"day", "closed": False, "close": "13:00"}。"""
    found = []
    for stamp in pd.bdate_range(start, end):
        day = stamp.date()
        if not is_session(day):
            found.append({"day": day, "closed": True, "close": None})
        elif (at := close(day).time()) != REGULAR_CLOSE:
            found.append({"day": day, "closed": False, "close": at.strftime("%H:%M")})
    return found


# ---------- 记时间 ----------
def stamp(now: datetime | None = None) -> str:
    """存档里记「什么时候生成的」：美东时间、带时区（2026-10-22T08:36:12-04:00），网站按美东显示，悬停看本地时间。
    以前用 datetime.now() 不带时区，是跑它的那台电脑的本地时间，换台电脑就对不上。"""
    return (now or datetime.now(NEW_YORK)).astimezone(NEW_YORK).isoformat(timespec="seconds")


def stamp_text(value: str | None) -> str:
    """Markdown 里的写法：2026-10-22 08:36 美东。以前存的不带时区（不知道是哪台电脑的本地时间），原样截到分钟。"""
    if not value:
        return ""
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:  # 更早的「10-22 08:36」
        return value
    if moment.tzinfo is None:
        return value.replace("T", " ")[:16]
    return f"{moment.astimezone(NEW_YORK):%Y-%m-%d %H:%M} 美东"
