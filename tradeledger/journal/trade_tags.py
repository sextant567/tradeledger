"""交易的两个分组：品种和方向、仓位（最大持仓占开仓时净值）。分析页签按它们分档，不用模型。

12-05 起只留这两个：打法、下单前准备、违规、近况、持有周期、结果这些复盘用的面和账户规矩（policy.py）一起删了，
见 docs/tradezella-replace.md 开头。

- 仓位按占开仓时净值算：卖出期权按担保额（行权价 × 100 × 张数），买入期权按权利金，股票按成本
- 开仓时净值是前一个交易日收盘的净值加当天转进来的钱，取整到千位（equity_lookup）
"""
from __future__ import annotations

import math
from bisect import bisect_left

from .etfs import LEVERAGED  # 杠杆和反向 ETF（ETF 资料里倍数不等于 1 的）

MIN_EQUITY = 1000  # 开户头几天账户里只有几美元，那时的净值当分母没有意义

FACETS = [  # (键, 名字, 值的顺序；None 是按笔数排)
    ("instrument", "品种和方向", ["个股", "ETF", "杠杆 ETF", "反向 ETF（看空）", "做空", "买期权", "卖期权"]),
    ("size", "仓位（最大持仓占净值）", None),
]
SIZE_EDGES = [(10, "轻仓 ≤10%"), (25, "标准 10–25%"), (50, "偏重 25–50%"), (100, "重仓 50–100%"), (math.inf, "超过净值 >100%")]


def equity_lookup(series: list[list] | None):
    """开仓日 → 账户净值：前一个交易日收盘的净值，加上开仓当天转进来的钱（入金后当天就交易的不少），取整到千位。
    series 是 account.account_view 的 series，每行前五列是日期、净值、现金、累计净入金、当天出入金。"""
    rows = series or []
    days = [row[0] for row in rows]

    def at(day: str) -> float | None:
        k = bisect_left(days, day)
        if not k:
            return None
        today = rows[k][4] if k < len(rows) and days[k] == day else 0
        value = rows[k - 1][1] + max(0.0, today or 0)
        return round(value, -3) if value >= MIN_EQUITY else None
    return at


def position_value(t: dict) -> float:
    """按成交顺序的最大持仓（美元）：开仓方向的成交加、反方向按比例减，取过程中的最大值。嘉信导出没有成交时间，同一天里的
    先后只是大致。卖出期权按担保额（行权价 × 100 × 张数，被指派时要接的金额），买入期权按权利金，股票按成本；杠杆 ETF
    不乘倍数。"""
    opening = "sell" if t.get("direction") == "short" else "buy"
    qty = basis = top = top_qty = 0.0
    for _day, side, quantity, price in t.get("fills") or []:
        if side == opening:
            qty, basis = qty + quantity, basis + quantity * price
        elif qty:
            used = min(quantity, qty)
            qty, basis = qty - used, basis * (1 - used / qty)
        if basis > top:
            top, top_qty = basis, qty
    strike = _strike(t)
    if strike is not None and t.get("direction") == "short":
        return strike * 100 * top_qty
    return top * (t.get("multiplier") or 1)


def _strike(t: dict) -> float | None:
    from .journal import parse_option  # journal 导入这个模块，放在这里避免循环导入

    option = parse_option(t["symbol"]) if t.get("asset") == "option" else None
    return option.strike if option else None


def instrument(t: dict) -> str:
    """卖期权、买期权、做空、反向 ETF（买它等于看空跟踪的标的）、杠杆 ETF、普通 ETF、个股，按这个先后。"""
    strategy = t.get("strategy") or ""
    if strategy.startswith("卖出"):
        return "卖期权"
    if strategy.startswith("买入"):
        return "买期权"
    if t.get("direction") == "short":
        return "做空"
    leverage = LEVERAGED.get(t["symbol"], (None, 1.0))[1]
    if leverage < 0:
        return "反向 ETF（看空）"
    if leverage != 1:
        return "杠杆 ETF"
    return "ETF" if t.get("kind") == "ETF" else "个股"


def size(share_pct: float | None) -> str:
    if share_pct is None:
        return "无法计算"
    return next(name for edge, name in SIZE_EDGES if share_pct <= edge)


def tag(t: dict) -> dict:
    """一笔交易的 measures（share_pct：最大持仓占开仓时净值）和 facets（FACETS 的两个）。当现金用的短债 ETF 都是空的。"""
    if t.get("cash_like"):
        return {"measures": {}, "facets": {}}
    equity = t.get("account_equity")
    share = position_value(t) / equity * 100 if equity else None
    return {"measures": {"share_pct": share}, "facets": {"instrument": instrument(t), "size": size(share)}}
