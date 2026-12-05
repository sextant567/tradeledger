"""报表模板要的数（docs/tradezella-replace.md 第 4.3 节）：每个维度一份，结构都一样：几档交易的胜率、净盈亏、笔数这些，
最好、最差、最活跃、胜率最高四张卡，和前 10 个标的的交叉矩阵。

输入是已平仓的交易（dict），日期按平仓日（盈亏算在那天）。金额、占净值、R 三种单位都算好，页面只挑一种显示。这里不算区间和
显著性：报表是看分布的，要检验的放在对比页。分档都是定死的，一笔交易一个维度里落一档；错误、违规一笔可以落几档。
"""
from __future__ import annotations

import math
from collections.abc import Callable
from datetime import date

from .journal import parse_option

TOP_SYMBOLS = 10  # 交叉矩阵看前几个标的（按笔数）

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
MONTHS = [f"{m} 月" for m in range(1, 13)]
# 每档的上限（含）
HOLD = [("日内平仓", 0), ("1 天", 1), ("2–5 天", 5), ("6–20 天", 20), ("20 天以上", math.inf)]
QUANTITY = [("1–4 股", 4), ("5–9 股", 9), ("10–19 股", 19), ("20–49 股", 49), ("50–99 股", 99), ("100–499 股", 499), ("500–999 股", 999),
            ("1000 股以上", math.inf)]
AMOUNT = [("2 万以下", 20_000), ("2–4 万", 40_000), ("4–6 万", 60_000), ("6–8 万", 80_000), ("8–10 万", 100_000), ("10–14 万", 140_000), ("14 万以上", math.inf)]
DTE = [("当天到期", 0), ("1 天", 1), ("2 天", 2), ("3–5 天", 5), ("6–10 天", 10), ("11 天以上", math.inf)]
DAY_ENTRIES = [("1–3 笔", 3), ("4–7 笔", 7), ("8–15 笔", 15), ("16 笔以上", math.inf)]
# 每档的上限（不含）
PRICE = [("$2 以下", 2), ("$2–5", 5), ("$5–10", 10), ("$10–20", 20), ("$20–50", 50), ("$50–100", 100), ("$100–200", 200), ("$200–500", 500),
         ("$500–5000", 5000), ("$5000 以上", math.inf)]
R = [("-2R 以下", -2), ("-2R ~ -1R", -1), ("-1R ~ 0", 0), ("0 ~ 1R", 1), ("1R ~ 2R", 2), ("2R ~ 3R", 3), ("3R 以上", math.inf)]
SIZE_RATIO = [("0.5 倍以下", 0.5), ("0.5–1.5 倍", 1.5), ("1.5–3 倍", 3), ("3 倍以上", math.inf)]
PREVIOUS = ["前一个交易日盈利", "前一个交易日持平", "前一个交易日亏损", "前几日无平仓"]
STREAK = ["之前连亏 3 笔以上", "之前连亏 1–2 笔", "之前没有交易或持平", "之前连胜 1–2 笔", "之前连胜 3 笔以上"]
REENTRY = ["当天再入场", "1 天后再入场", "2 天后再入场", "3 天后再入场", "其他"]


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _up_to(buckets, x):
    return next((name for name, high in buckets if x <= high), None) if _is_num(x) else None


def _below(buckets, x):
    return next((name for name, high in buckets if x < high), None) if _is_num(x) else None


def _names(buckets) -> list[str]:
    return [name for name, _ in buckets]


def _facet(t: dict, key: str):
    return (t.get("facets") or {}).get(key)


def _weekday(t: dict) -> str:
    return WEEKDAYS[date.fromisoformat(t["exit_date"]).weekday()]


def _month(t: dict) -> str:
    return MONTHS[int(t["exit_date"][5:7]) - 1]


def _stock(value: Callable[[dict], object]) -> Callable[[dict], object]:
    """股价、股数只比股票：期权的是每股权利金和张数，放一起没有意义。"""
    return lambda t: value(t) if t.get("asset") == "stock" else None


def _dte(t: dict):
    option = parse_option(t["symbol"]) if t.get("asset") == "option" else None
    return _up_to(DTE, (option.expiry - date.fromisoformat(t["entry_date"])).days) if option else None


def previous_label(t: dict) -> str:
    pnl = t.get("previous_day_pnl")
    if not _is_num(pnl):
        return "前几日无平仓"
    return "前一个交易日亏损" if pnl < 0 else "前一个交易日盈利" if pnl > 0 else "前一个交易日持平"


def streak_label(t: dict) -> str:
    n = t.get("streak") or 0
    return "之前连亏 3 笔以上" if n <= -3 else "之前连亏 1–2 笔" if n < 0 else "之前没有交易或持平" if n == 0 \
        else "之前连胜 1–2 笔" if n < 3 else "之前连胜 3 笔以上"


def _reentry(t: dict) -> str:
    n = t.get("reentry_days")
    return "其他" if n is None or n > 3 else "当天再入场" if n == 0 else f"{n} 天后再入场"


def _setup(t: dict) -> str:
    return _facet(t, "setup") or "未写策略"


# (键, 名字, 这笔落在哪档（一档、几档或不算）, 档的顺序（None 按笔数）, 没有交易的档也列出来)
Dim = tuple[str, str, Callable[[dict], object], "list[str] | None", bool]
TABS: list[tuple[str, str, list[Dim]]] = [
    ("time", "时间", [
        ("weekday", "星期", _weekday, WEEKDAYS[:5] + WEEKDAYS[5:], False),
        ("month", "月份", _month, MONTHS, True),
        ("hold", "持仓时长", lambda t: _up_to(HOLD, t.get("days")), _names(HOLD), True),
    ]),
    ("symbol", "标的", [
        ("symbol", "标的", lambda t: t.get("underlying"), None, False),
        ("instrument", "品种", lambda t: _facet(t, "instrument"), ["个股", "ETF", "杠杆 ETF", "反向 ETF（看空）", "做空", "买期权", "卖期权"], False),
        ("price", "入场价", _stock(lambda t: _below(PRICE, t.get("avg_entry"))), _names(PRICE), False),
    ]),
    ("risk", "风险", [
        ("quantity", "股数", _stock(lambda t: _up_to(QUANTITY, t.get("quantity"))), _names(QUANTITY), False),
        ("amount", "仓位金额", lambda t: _up_to(AMOUNT, t.get("cost")), _names(AMOUNT), False),
        ("size", "仓位占净值", lambda t: _facet(t, "size"), None, False),
        ("r", "R", lambda t: _below(R, t.get("r")), _names(R), False),
    ]),
    ("setup", "策略", [
        ("setup", "策略", _setup, None, False),
        ("mistake", "错误", lambda t: list((t.get("note") or {}).get("mistakes") or []) or None, None, False),
        ("emotion", "情绪", lambda t: (t.get("note") or {}).get("emotion") or None, None, False),
    ]),
    ("option", "期权", [
        ("dte", "到期天数", _dte, _names(DTE), False),
    ]),
    ("behavior", "行为", [
        ("scaling", "加仓方式", lambda t: _facet(t, "scaling"), ["一次建仓", "顺势加仓", "摊低成本", "摊低又加仓"], False),
        ("previous", "前一日盈亏", previous_label, PREVIOUS, False),
        ("streak", "连胜连亏", streak_label, STREAK, False),
        ("size_ratio", "仓位倍数", lambda t: _below(SIZE_RATIO, t.get("size_ratio")), _names(SIZE_RATIO), False),
        ("exit_style", "平仓方式", lambda t: t.get("exit_style"), ["一次平仓", "分批平仓"], False),
        ("reentry", "亏损后再入场", _reentry, REENTRY, False),
        ("day_entries", "当天开仓笔数", lambda t: _up_to(DAY_ENTRIES, t.get("day_entries")), _names(DAY_ENTRIES), False),
        ("recent", "近况", lambda t: _facet(t, "recent"), None, False),
        ("drawdown", "账户回撤", lambda t: _facet(t, "drawdown"), None, False),
    ]),
]


def _sum(values) -> float:
    total = 0.0
    for v in values:
        total += v
    return total


def _row(name: str, items: list[dict]) -> dict:
    """一档的数。金额、占净值、R 各一个合计；没写止损的单子没有 R，r_count 是有 R 的笔数。"""
    pnls = [t["pnl"] for t in items]
    wins, losses = [p for p in pnls if p > 0], [p for p in pnls if p < 0]
    navs = [t["nav_pct"] for t in items if _is_num(t.get("nav_pct"))]
    rs = [t["r"] for t in items if _is_num(t.get("r"))]
    profit, loss = _sum(wins), -_sum(losses)
    return {
        "name": name, "count": len(items), "wins": len(wins), "losses": len(losses),
        "win_rate": len(wins) / len(items) * 100 if items else None,
        "pnl": _sum(pnls), "nav": _sum(navs) if navs else None, "r": _sum(rs) if rs else None, "r_count": len(rs),
        "avg_win": profit / len(wins) if wins else None, "avg_loss": -loss / len(losses) if losses else None,
        "avg_quantity": _sum(t.get("quantity") or 0 for t in items) / len(items) if items else None,
        "profit_factor": (profit / loss if loss else None) if items else None,
    }


def _extreme(rows: list[dict], key: str) -> dict:
    """某种单位下最好、最差的一档：这个单位有数的才比。"""
    known = [r for r in rows if _is_num(r.get(key))]
    if not known:
        return {"best": None, "worst": None}
    return {"best": max(known, key=lambda r: r[key])["name"], "worst": min(known, key=lambda r: r[key])["name"]}


def dimension(trades: list[dict], value: Callable[[dict], object], order: list[str] | None, keep_empty: bool, cross: list[str]) -> dict:
    groups: dict[str, list[dict]] = {}
    for t in trades:
        found = value(t)
        for name in found if isinstance(found, list) else [found]:
            if name is not None:
                groups.setdefault(name, []).append(t)
    names = list(order) if keep_empty and order else (
        [n for n in order if n in groups] + [n for n in groups if n not in order] if order else sorted(groups, key=lambda n: (-len(groups[n]), n)))
    rows = [_row(n, groups.get(n, [])) for n in names]
    filled = [r for r in rows if r["count"]]
    cells = []
    for name in names:
        items = groups.get(name, [])
        cells.append([{k: row[k] for k in ("count", "win_rate", "pnl", "nav", "r")}
                      for row in (_row(s, [t for t in items if t.get("underlying") == s]) for s in cross)])
    return {
        "rows": rows,
        "cards": {
            "pnl": _extreme(filled, "pnl"), "nav": _extreme(filled, "nav"), "r": _extreme(filled, "r"),
            "active": max(filled, key=lambda r: r["count"])["name"] if filled else None,
            "win": max(filled, key=lambda r: (r["win_rate"] or 0, r["count"]))["name"] if filled else None,
        },
        "cross": {"symbols": cross, "cells": cells},
    }


def top_symbols(trades: list[dict]) -> list[str]:
    counts: dict[str, int] = {}
    for t in trades:
        counts[t["underlying"]] = counts.get(t["underlying"], 0) + 1
    return sorted(counts, key=lambda s: (-counts[s], s))[:TOP_SYMBOLS]


def report_part(trades: list[dict]) -> dict:
    """{"tabs": [{key, name, dims: [{key, name}]}], "dims": {维度的键: dimension 的结果}}。标的这个维度不做交叉矩阵。"""
    cross = top_symbols(trades)
    dims = {}
    for _, _, items in TABS:
        for key, _, value, order, keep in items:
            dims[key] = dimension(trades, value, order, keep, [] if key == "symbol" else cross)
    return {"tabs": [{"key": key, "name": name, "dims": [{"key": d[0], "name": d[1]} for d in items]} for key, name, items in TABS], "dims": dims}
