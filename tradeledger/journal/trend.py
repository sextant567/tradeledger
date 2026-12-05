"""指标走势（docs/tradezella-replace.md 第 4.4 节）：一个指标一条序列，按日、周、月，要哪条取哪条。

交易的数按平仓日归到那一段，跟着顶上的筛选。账户的数（回撤、净值、夏普、索提诺）是整个账户按市值逐日算的，只跟时间范围，
取那一段最后一天的值；回撤的高点、夏普都从选的时间范围的第一天算起，和账户页同一档范围的数一样。「到现在为止」的几条
（累计、最长连胜连亏、最大回撤、平均回撤、夏普、索提诺）后面的段没有新数时接着前一段。
"""
from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import replace
from datetime import date

from . import performance
from .journal_stats import _is_num, _picker, _sum, bounds, Filters, finite, monday_of, month_end, nav_of, RISK_MIN_DAYS, SERIES_FIELDS, shift_day

PERIODS = ("day", "week", "month")

# (键, 名字, 组, 单位, 画法)；单位页面按它格式化、分左右轴：money、pct、ratio、count、r、days
CATALOG = [
    ("cum_pnl", "累计净盈亏", "盈利", "money", "line"),
    ("net_pnl", "净盈亏", "盈利", "money", "bar"),
    ("avg_day", "日均净盈亏", "盈利", "money", "bar"),
    ("avg_win", "平均盈利", "盈利", "money", "line"),
    ("avg_loss", "平均亏损", "盈利", "money", "line"),
    ("payoff", "盈亏比", "盈利", "ratio", "line"),
    ("day_payoff", "日盈亏比", "盈利", "ratio", "line"),
    ("largest_win", "最大单笔盈利", "盈利", "money", "bar"),
    ("largest_loss", "最大单笔亏损", "盈利", "money", "bar"),
    ("avg_trade", "每笔平均", "盈利", "money", "line"),
    ("expectancy", "期望（每笔占净值）", "盈利", "pct", "line"),
    ("profit_factor", "利润因子", "盈利", "ratio", "line"),
    ("drawdown", "回撤", "风险", "pct", "line"),
    ("max_drawdown", "最大回撤", "风险", "pct", "line"),
    ("avg_drawdown", "平均回撤", "风险", "pct", "line"),
    ("flat_days", "持平天数", "风险", "count", "bar"),
    ("red_days", "亏损天数", "风险", "count", "bar"),
    ("plan_r", "计划 R", "风险", "r", "line"),
    ("actual_r", "实际 R", "风险", "r", "line"),
    ("count", "笔数", "活动", "count", "bar"),
    ("wins", "盈利笔数", "活动", "count", "bar"),
    ("losses", "亏损笔数", "活动", "count", "bar"),
    ("flats", "持平笔数", "活动", "count", "bar"),
    ("long_count", "做多笔数", "活动", "count", "bar"),
    ("long_wins", "做多盈利笔数", "活动", "count", "bar"),
    ("long_losses", "做多亏损笔数", "活动", "count", "bar"),
    ("short_count", "做空笔数", "活动", "count", "bar"),
    ("short_wins", "做空盈利笔数", "活动", "count", "bar"),
    ("short_losses", "做空亏损笔数", "活动", "count", "bar"),
    ("open_count", "持仓中笔数", "活动", "count", "line"),
    ("volume", "成交量", "活动", "count", "bar"),
    ("avg_volume", "日均成交量", "活动", "count", "bar"),
    ("diary_days", "已写日记天数", "活动", "count", "bar"),
    ("equity", "净值", "活动", "money", "line"),
    ("win_rate", "胜率", "连续", "pct", "line"),
    ("day_win_rate", "日胜率", "连续", "pct", "line"),
    ("long_win_rate", "做多胜率", "连续", "pct", "line"),
    ("short_win_rate", "做空胜率", "连续", "pct", "line"),
    ("green_days", "盈利天数", "连续", "count", "bar"),
    ("win_streak", "最长连胜（笔）", "连续", "count", "line"),
    ("loss_streak", "最长连亏（笔）", "连续", "count", "line"),
    ("green_streak", "最长连胜（天）", "连续", "count", "line"),
    ("red_streak", "最长连亏（天）", "连续", "count", "line"),
    ("sharpe", "夏普比率", "连续", "ratio", "line"),
    ("sortino", "索提诺比率", "连续", "ratio", "line"),
    ("avg_days", "平均持仓天数", "时间", "days", "line"),
    ("max_days", "最长持仓天数", "时间", "days", "bar"),
]
KEYS = {row[0] for row in CATALOG}
ACCOUNT = {"drawdown", "max_drawdown", "avg_drawdown", "equity", "sharpe", "sortino"}  # 整个账户的，不跟筛选
RUNNING = {"cum_pnl", "win_streak", "loss_streak", "green_streak", "red_streak"}       # 后面的段没有平仓时接着前一段
FILLS = {"open_count", "volume", "avg_volume"}                                         # 看成交的日子，不看平仓的日子
DIARY = {"diary_days"}


def _mean(values: list[float]) -> float | None:
    return _sum(values) / len(values) if values else None


def _rate(part: list, whole: list) -> float | None:
    return len(part) / len(whole) * 100 if whole else None


def _ratio(top: float | None, bottom: float | None) -> float | None:
    return top / -bottom if top is not None and bottom else None


def _closed_values(items: list[dict]) -> dict:
    """一段时间里平仓的交易的数。"""
    wins, losses = [t for t in items if t["pnl"] > 0], [t for t in items if t["pnl"] < 0]
    gained, lost = [t["pnl"] for t in wins], [t["pnl"] for t in losses]
    by_day: dict[str, float] = {}
    for t in items:
        by_day[t["exit_date"]] = by_day.get(t["exit_date"], 0.0) + t["pnl"]
    green, red = [v for v in by_day.values() if v > 0], [v for v in by_day.values() if v < 0]
    longs, shorts = [t for t in items if t.get("direction") == "long"], [t for t in items if t.get("direction") == "short"]
    long_wins, short_wins = [t for t in longs if t["pnl"] > 0], [t for t in shorts if t["pnl"] > 0]
    net = _sum(t["pnl"] for t in items)
    gross = _sum(gained)
    loss = -_sum(lost)
    return {
        "net_pnl": net, "avg_day": net / len(by_day), "avg_win": _mean(gained), "avg_loss": _mean(lost),
        "payoff": _ratio(_mean(gained), _mean(lost)), "day_payoff": _ratio(_mean(green), _mean(red)),
        "largest_win": max(gained, default=None), "largest_loss": min(lost, default=None),
        "avg_trade": net / len(items), "expectancy": _mean([v for v in (nav_of(t) for t in items) if v is not None]),
        "profit_factor": gross / loss if loss else math.inf if gross else None,
        "flat_days": len(by_day) - len(green) - len(red), "red_days": len(red), "green_days": len(green),
        "plan_r": _mean([r for t in items if _is_num(r := (t.get("note") or {}).get("plan_rr"))]),
        "actual_r": _mean([t["r"] for t in items if _is_num(t.get("r"))]),
        "count": len(items), "wins": len(wins), "losses": len(losses), "flats": len(items) - len(wins) - len(losses),
        "long_count": len(longs), "long_wins": len(long_wins), "long_losses": len([t for t in longs if t["pnl"] < 0]),
        "short_count": len(shorts), "short_wins": len(short_wins), "short_losses": len([t for t in shorts if t["pnl"] < 0]),
        "win_rate": _rate(wins, items), "day_win_rate": _rate(green, list(by_day)),
        "long_win_rate": _rate(long_wins, longs), "short_win_rate": _rate(short_wins, shorts),
        "avg_days": _mean([t["days"] for t in items]), "max_days": max(t["days"] for t in items),
    }


def _account_values(data: dict, start: str, stop: str, label: Callable[[str], str]) -> dict[str, dict]:
    """每段最后一天的账户数。时间加权的指数算回撤、夏普，不受出入金影响；无风险利率和账户页同一份。"""
    series = [dict(zip(SERIES_FIELDS, row)) for row in (data.get("account") or {}).get("series") or []]
    if not series:
        return {}
    riskfree = performance.riskfree_daily([date.fromisoformat(p["day"]) for p in series], [p["rf"] for p in series])
    out: dict[str, dict] = {}
    peak = worst = previous = None
    total_dd = 0.0
    days = n = 0
    mean = m2 = down = 0.0
    for p, rf in zip(series, riskfree):
        if (start and p["day"] < start) or (stop and p["day"] > stop) or not p["index"]:
            continue
        index = p["index"]
        peak = max(peak or index, index)
        dd = (index / peak - 1) * 100
        worst = min(worst or 0.0, dd)
        days += 1
        total_dd += dd
        if previous:  # 每天超过无风险的收益：一边走一边算均值和方差
            x = index / previous - 1 - rf
            n += 1
            delta = x - mean
            mean += delta / n
            m2 += delta * (x - mean)
            down += min(0.0, x) ** 2
        previous = index
        enough = n >= RISK_MIN_DAYS
        scale = math.sqrt(performance.ANNUAL_DAYS)
        out[label(p["day"])] = {
            "drawdown": dd, "max_drawdown": worst, "avg_drawdown": total_dd / days, "equity": p["equity"],
            "sharpe": mean / math.sqrt(m2 / (n - 1)) * scale if enough and m2 > 0 else None,
            "sortino": mean / math.sqrt(down / n) * scale if enough and down > 0 else None,
        }
    return out


def _collect(data: dict, filters: Filters, label: Callable[[str], str], last_of: Callable[[str], str], diary: list[str]) -> tuple[dict[str, dict], dict[str, set[str]]]:
    """每一段的全部指标：({段: {键: 值}}, {哪种来源: 有数的段})。"""
    end = data["as_of"]
    trades, opens = data.get("trades") or [], data.get("open_trades") or []
    start, stop = bounds(filters, end)
    inside = lambda day: (not start or day >= start) and (not stop or day <= stop)  # noqa: E731
    pick = _picker(filters, end)
    closed = sorted((t for t in trades if pick(t, t["exit_date"])), key=lambda t: (t["exit_date"], t["entry_date"]))
    out: dict[str, dict] = {}

    # 平仓的：这一段的数，和到这一段为止的累计、最长连胜连亏
    groups: dict[str, list[dict]] = {}
    for t in closed:
        groups.setdefault(label(t["exit_date"]), []).append(t)
    total = 0.0
    win = loss = best_win = best_loss = green = red = best_green = best_red = 0
    for bucket in sorted(groups):
        items = groups[bucket]
        total += _sum(t["pnl"] for t in items)
        for t in items:
            win, loss = win + 1 if t["pnl"] > 0 else 0, loss + 1 if t["pnl"] < 0 else 0
            best_win, best_loss = max(best_win, win), max(best_loss, loss)
        by_day: dict[str, float] = {}
        for t in items:
            by_day[t["exit_date"]] = by_day.get(t["exit_date"], 0.0) + t["pnl"]
        for day in sorted(by_day):
            green, red = green + 1 if by_day[day] > 0 else 0, red + 1 if by_day[day] < 0 else 0
            best_green, best_red = max(best_green, green), max(best_red, red)
        out[bucket] = {**_closed_values(items), "cum_pnl": total, "win_streak": best_win, "loss_streak": best_loss,
                       "green_streak": best_green, "red_streak": best_red}
    sources = {"closed": set(groups)}

    # 成交的：看成交那天，也跟着筛选，时间范围以外的不算
    every = _picker(replace(filters, range="all", start="", end=""), end)
    chosen = [t for t in [*trades, *opens] if every(t, end)]
    volume: dict[str, dict[str, float]] = {}
    for t in chosen:
        for day, _, quantity, _ in t.get("fills") or []:
            if inside(day):
                by_day = volume.setdefault(label(day), {})
                by_day[day] = by_day.get(day, 0.0) + quantity
    entries = sorted(t["entry_date"] for t in chosen)
    exits = sorted(t["exit_date"] for t in chosen if t.get("exit_date"))
    for bucket, by_day in volume.items():
        amount = _sum(by_day.values())
        moment = min(last_of(bucket), stop or end)
        out.setdefault(bucket, {}).update({
            "volume": amount, "avg_volume": amount / len(by_day),
            "open_count": bisect_right(entries, moment) - bisect_right(exits, moment),
        })
    sources["fills"] = set(volume)

    # 账户的、日记的
    account = _account_values(data, start, stop, label)
    for bucket, values in account.items():
        out.setdefault(bucket, {}).update(values)
    sources["account"] = set(account)
    written: dict[str, int] = {}
    for day in diary:
        if inside(day):
            written[label(day)] = written.get(label(day), 0) + 1
    for bucket, count in written.items():
        out.setdefault(bucket, {})["diary_days"] = count
    sources["diary"] = set(written)
    return out, sources


def _clean(value):
    return round(value, 4) if isinstance(value, float) and math.isfinite(value) else value


def series(data: dict, filters: Filters, period: str, keys: list[str], diary: list[str]) -> dict:
    """要的那几条序列：labels 是段（日是日期，周是周一，月是 2026-11），series 和它一一对应（没有数是 null，利润因子没有亏损的那段也是
    null），totals 是整个时间范围当成一段算的数，catalog 是全部指标。"""
    keys = [k for k in keys if k in KEYS]
    labelers = {"day": lambda d: d, "week": monday_of, "month": lambda d: d[:7]}
    last_days = {"day": lambda b: b, "week": lambda b: shift_day(b, 6), "month": lambda b: month_end(f"{b}-01")}
    values, sources = _collect(data, filters, labelers[period], last_days[period], diary)
    wanted = {"account" if k in ACCOUNT else "fills" if k in FILLS else "diary" if k in DIARY else "closed" for k in keys}
    labels = sorted(set().union(*(sources[s] for s in wanted))) if wanted else []
    out: dict[str, list] = {}
    for key in keys:
        line, last = [], None
        for bucket in labels:
            value = values.get(bucket, {}).get(key)
            if value is None and key in RUNNING:
                value = last
            line.append(None if value == math.inf else _clean(value))
            last = value
        out[key] = line
    whole, _ = _collect(data, filters, lambda d: "all", lambda b: data["as_of"], diary)
    totals = whole.get("all", {})
    return {
        "period": period, "labels": labels, "series": out, "totals": {k: _clean(finite(totals.get(k))) for k in keys},
        "catalog": [{"key": k, "name": n, "group": g, "unit": u, "kind": kind, "account": k in ACCOUNT} for k, n, g, u, kind in CATALOG],
    }
