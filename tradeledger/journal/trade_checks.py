"""开仓前有没有做下单前检查。第一版没有下单前检查（第 21 节），build_journal 的 checks 是 None，每笔都配不上；
配法留着，以后做了直接接上。

- 只配做多正股：下单前检查只查买入正股；期权、做空、当现金用的短债 ETF 不配
- 同一只、检查在开仓日当天或前一个交易日收盘以后（晚上、周末查好了下一个交易日下单）。嘉信导出只有成交日期、没有时间，
  开仓日当天的检查都算，也可能是下单以后才查的
- 没记决定的检查也算做过。查了几次的，看最后一次记了决定的那次，都没记就看最后一次：它的决定和「要停下来想一想」那一栏
  有几条（记了决定的按记的时候重算的那份，没记的按检查时的）
- 检查记录从 SINCE 起才有，之前开的仓不知道查没查过，不配
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

SINCE = date(2026, 10, 23)  # 检查记录从这天起才有
NEW_YORK = ZoneInfo("America/New_York")  # 和 market.NEW_YORK 一样；这里不导入 market，交易日志（journal.py）用得轻


def code(symbol: str) -> str:
    """比代码用：嘉信写 BRKB，股票页写 BRK-B，也有写 BRK.B、BRK/B 的。"""
    return symbol.upper().replace("-", "").replace(".", "").replace("/", "")


def window(day: date) -> tuple[datetime, datetime]:
    """day 开的仓算「开仓前」的检查时间：前一个交易日收盘以后（半天交易日是 13:00），到 day 当天结束（美东）。"""
    from . import trading_calendar  # 交易日历加载要半秒，交易日志的别处用不着

    return (trading_calendar.close(trading_calendar.previous_session(day)),
            datetime.combine(day + timedelta(days=1), time(), NEW_YORK))


def before_entry(symbol: str, day: date, checks: list[dict]) -> dict:
    """day 开仓的 symbol 开仓前的检查：没查过是 {"done": False}；查过的另有那次检查的任务编号（任务被清掉了是 None）、
    时间（美东）、记下的决定（没记是 None）、「要停下来想一想」有几条、这段时间一共查了几次。"""
    start, end = window(day)
    found = sorted((c for c in checks if code(c["symbol"] or "") == code(symbol) and start < c["at"] < end),
                   key=lambda c: c["at"])
    if not found:
        return {"done": False}
    chosen = next((c for c in reversed(found) if c["decision"]), found[-1])
    return {"done": True, "job_id": chosen["job_id"], "at": chosen["at"].astimezone(NEW_YORK).isoformat(timespec="minutes"),
            "decision": chosen["decision"], "warnings": len(chosen["warnings"]), "times": len(found),
            "stop": chosen.get("stop"), "setup": chosen.get("setup")}


def attach(trades: list, checks: list[dict] | None) -> list[dict | None]:
    """每笔交易（journal.Trade）开仓前的检查（before_entry），和 trades 一一对应。配不了的是 None：SINCE 以前开的、
    期权、做空、现金类，或者没读到检查记录（checks 是 None）。"""
    if checks is None:
        return [None] * len(trades)
    return [before_entry(t.symbol, t.entry_date, checks)
            if t.option is None and t.direction == "long" and not t.cash_like and t.entry_date >= SINCE else None
            for t in trades]


def coverage(journal: dict, recent_from: str | None) -> dict | None:
    """首页那一行：检查记录有了以后开的（配得上的）几笔、其中开仓前做了检查的、检查提醒了还下的；recent_from 以后没做检查
    就开的逐笔列出（新的在前）。交易日志还没配过检查（这以前生成的，或者没读到检查记录）时是 None。"""
    since = journal.get("checks_since")
    if not since:
        return None
    rows = [t for t in [*(journal.get("trades") or []), *(journal.get("open_trades") or [])] if t.get("check")]
    missed = [t for t in rows if not t["check"]["done"] and (not recent_from or t["entry_date"] >= recent_from)]
    return {"since": since, "opened": len(rows), "checked": sum(t["check"]["done"] for t in rows),
            "warned": sum(bool(t["check"]["done"] and t["check"]["warnings"]) for t in rows),
            "missed": [{"trade_id": t["id"], "symbol": t.get("underlying") or t["symbol"], "label": t.get("label") or t["symbol"],
                        "entry_date": t["entry_date"], "open": bool(t.get("open"))}
                       for t in sorted(missed, key=lambda t: (t["entry_date"], t["id"]), reverse=True)]}
