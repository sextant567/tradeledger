"""期货账户（AMP）的交易分析（方案第 21 节）：月结单解析出的成交（amp.py）按先进先出配成一笔笔交易，算交易明细、成交明细、
按天、按月、按品种的数，存进 journal_cache；页面「交易」页签切到期货账户时只显示。不联网：权益照月结单，不按行情算。

口径（docs/journal.md「期货」）：
- 一笔交易：一个合约的仓位从 0 到非 0 再回到 0，同一天里按单号排先后，多空反手拆成两笔
- 毛盈亏 =（平仓价 − 开仓价）× 手数 × 合约乘数，空头反过来；交易费用 = 交易所费 + NFA 费 + 清算费 + 路由费 + 佣金，
  月结单按一天一个合约合计，按手数摊到每笔成交；净盈亏 = 毛盈亏 − 交易费用。盈亏记在平仓那天
- 点数是每手的价差（平仓均价 − 开仓均价，空头反过来），跳数 = 点数 ÷ 最小变动价位；保本跳数 = 每手往返费用 ÷ 每跳价值
- 行情费是账户的费用，不摊到交易上：账户盈亏 = 净盈亏 − 行情费 = 期末权益 − 期初权益 − 净入金
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import date

from .account import CashFlow, cash_flow_ids
from .amp import CONTRACTS, FEE_NAMES, Spec
from .journal import Execution, Trade, execution_ids, match_trades, trade_ids
from .schwab import ParseResult
from .util import div, num as _round, pct

KIND = "futures"
FLOW_KINDS = {"Deposit": "deposit", "Withdrawal": "withdrawal", "Market Data Fee": "data_fee"}
FEE_ORDER = list(FEE_NAMES)  # exchange、nfa、clearing、routing、commission
WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
SIZE_BUCKETS = [(1, 1, "1 手"), (2, 2, "2 手"), (3, 4, "3–4 手"), (5, math.inf, "5 手及以上")]
ORDER_CAP = 5  # 当天第几笔：5 笔以后并成一组


def num(x, digits: int = 2) -> float | None:
    """util.num，-0.0 写成 0.0（页面上不出「-0.00」）。"""
    value = _round(x, digits)
    return None if value is None else value + 0.0


def root_of(symbol: str) -> str:
    """MESH26 → MES：代码去掉最后的月份字母和两位年份。"""
    return symbol[:-3] if len(symbol) > 3 and symbol[-2:].isdigit() and symbol[-3].isalpha() else symbol


# ---------- 存的那一份 ----------

def build(files: list[tuple[str, ParseResult]]) -> dict:
    """存着的月结单（文件名, 解析结果）→ 交易页的一整份数据。同一笔成交、同一条流水在几份里都有的只算一次；
    同一个月有几份结单的，取时间段最长的（月结单比日结单优先），一样长的取后传的。"""
    executions, sources, flows, flow_sources, warnings = [], [], [], [], []
    seen_fills, seen_flows = set(), set()
    multipliers: dict[str, float] = {}
    expiries: dict[str, str] = {}
    fee_rows: dict[tuple, float] = {}
    statements: dict[str, tuple[str, ParseResult]] = {}
    for name, result in files:
        st = result.statement or {}
        pages = st.get("pages") or [None] * len(result.executions)
        for e, id_, page in zip(result.executions, execution_ids(result.executions), pages):
            if id_ not in seen_fills:
                seen_fills.add(id_)
                executions.append(e)
                sources.append((name, page))
                multipliers[root_of(e.symbol)] = e.multiplier
        flow_pages = st.get("flow_pages") or [None] * len(result.cash_flows)
        for f, id_, page in zip(result.cash_flows, cash_flow_ids(result.cash_flows), flow_pages):
            if id_ not in seen_flows:
                seen_flows.add(id_)
                flows.append(f)
                flow_sources.append((name, page))
        for r in st.get("fees") or []:
            fee_rows[(r["date"], r["symbol"], r["kind"])] = r["amount"]
        expiries.update(st.get("expiries") or {})
        warnings += result.warnings
        if result.coverage:
            month = result.coverage[1].strftime("%Y-%m")
            span = (result.coverage[1] - result.coverage[0]).days
            kept = statements.get(month)
            if kept and kept[1].coverage and (kept[1].coverage[1] - kept[1].coverage[0]).days > span:
                continue
            statements[month] = (name, result)
    order = sorted(range(len(executions)), key=lambda i: (executions[i].trade_date, executions[i].sequence))
    executions = [executions[i] for i in order]
    sources = [sources[i] for i in order]
    trades = match_trades(executions)
    ids = trade_ids(trades)
    entry_order = _entry_order(trades)
    closed = [_trade_row(t, id_, entry_order[i], expiries) for i, (t, id_) in enumerate(zip(trades, ids)) if t.closed]
    opened = [_trade_row(t, id_, entry_order[i], expiries) for i, (t, id_) in enumerate(zip(trades, ids)) if not t.closed]
    days = _days(trades, executions)
    flow_rows = [{"date": f.flow_date.isoformat(), "kind": FLOW_KINDS.get(f.action, "other"), "amount": num(f.amount),
                  "description": f.description, "file": src[0], "page": src[1]} for f, src in zip(flows, flow_sources)]
    flow_rows.sort(key=lambda r: r["date"])
    fill_rows = [[e.trade_date.isoformat(), e.sequence, e.symbol, root_of(e.symbol), e.side, num(e.quantity), num(e.price, 6),
                  num(e.fees), e.description.rsplit(" · ", 1)[-1], src[0], src[1]] for e, src in zip(executions, sources)]
    months = _months(statements, days, closed, flows, fee_rows, executions)
    as_of = max([r.coverage[1] for _, r in statements.values() if r.coverage] + [e.trade_date for e in executions],
                default=None)
    # 提醒分两种（docs/ui.md 第 13 节）：warnings 是数确定错了、缺了的（黄条）；notes 是说明（小字），还没平仓、月末有持仓这些
    notes = [f"{len(opened)} 笔交易到 {as_of} 还没平仓，不进统计"] if opened else []
    month_warnings, month_notes = _month_warnings(months)
    roots = sorted({root_of(e.symbol) for e in executions})
    return {
        "kind": KIND,
        "currency": "USD",
        "as_of": as_of.isoformat() if as_of else None,
        "executions": {"count": len(executions), "first": executions[0].trade_date.isoformat() if executions else None,
                       "last": executions[-1].trade_date.isoformat() if executions else None},
        "warnings": list(dict.fromkeys(warnings + month_warnings)),
        "notes": notes + month_notes,
        "contracts": [_spec_row(r, multipliers.get(r)) for r in roots],
        "fee_names": FEE_NAMES,
        "trades": closed,
        "open_trades": opened,
        "fills": fill_rows,
        "days": days,
        "months": months,
        "flows": flow_rows,
    }


def _spec_row(root: str, multiplier: float | None) -> dict:
    spec = CONTRACTS.get(root)
    if spec is None:  # 不认识的：乘数是月结单倒推的，最小变动价位不知道
        return {"root": root, "name": root, "exchange": "", "multiplier": multiplier, "tick": None, "tick_value": None}
    return {"root": root, "name": spec.name, "exchange": spec.exchange, "multiplier": spec.multiplier, "tick": spec.tick,
            "tick_value": num(spec.tick_value, 4)}


def _entry_order(trades: list[Trade]) -> list[int]:
    """每笔交易是开仓那天的第几笔（不分品种，按开仓那笔的单号）。"""
    keyed = sorted(range(len(trades)), key=lambda i: (trades[i].entry_date, trades[i].fills[0].sequence))
    out, count = [0] * len(trades), Counter()
    for i in keyed:
        count[trades[i].entry_date] += 1
        out[i] = count[trades[i].entry_date]
    return out


def _trade_row(t: Trade, id_: str, order: int, expiries: dict[str, str]) -> dict:
    sign = 1 if t.direction == "long" else -1
    spec: Spec | None = CONTRACTS.get(root_of(t.symbol))
    entry_side = "buy" if t.direction == "long" else "sell"
    position = peak = 0.0
    for f in t.fills:
        position += f.quantity if f.side == entry_side else -f.quantity
        peak = max(peak, position)
    points = (t.avg_exit - t.avg_entry) * sign if t.closed and t.avg_exit is not None and t.avg_entry is not None else None
    gross = t.realized_pnl + t.fees
    return {
        "id": id_, "symbol": t.symbol, "root": root_of(t.symbol), "direction": t.direction,
        "entry_date": t.entry_date.isoformat(), "exit_date": t.exit_date.isoformat() if t.exit_date else None,
        "overnight": bool(t.exit_date and t.exit_date != t.entry_date), "order": order,
        "quantity": num(t.entered_quantity, 4), "peak": num(peak, 4),
        "entry": num(t.avg_entry, 6), "exit": num(t.avg_exit, 6) if t.closed else None,
        "points": num(points, 6), "ticks": num(div(points, spec.tick), 2) if spec and points is not None else None,
        "gross": num(gross), "fees": num(t.fees), "net": num(t.realized_pnl),
        "multiplier": t.multiplier, "expiry": expiries.get(t.symbol),
        "fills": [[f.date.isoformat(), f.sequence, f.side, num(f.quantity, 4), num(f.price, 6), num(f.fees)] for f in t.fills],
    }


def _days(trades: list[Trade], executions: list[Execution]) -> list[dict]:
    """有成交的每一天：毛盈亏、交易费用按那天的成交算，净盈亏 = 毛盈亏 − 交易费用，平仓了几笔、几笔盈利。"""
    fees: dict[date, float] = defaultdict(float)
    lots: dict[date, float] = defaultdict(float)
    for e in executions:
        fees[e.trade_date] += e.fees
        lots[e.trade_date] += e.quantity
    gross: dict[date, float] = defaultdict(float)
    for t in trades:
        for day, value in t.realized_by_date.items():
            gross[day] += value
    for day, value in fees.items():
        gross[day] += value  # realized_by_date 里已经扣了费用，加回来是毛盈亏
    count, wins = Counter(), Counter()
    for t in trades:
        if t.closed:
            count[t.exit_date] += 1
            wins[t.exit_date] += t.realized_pnl > 0
    return [{"date": d.isoformat(), "gross": num(gross[d]), "fees": num(fees[d]), "net": num(gross[d] - fees[d]),
             "trades": count[d], "wins": wins[d], "lots": num(lots[d], 4)} for d in sorted(set(fees) | set(gross))]


def _months(statements: dict[str, tuple[str, ParseResult]], days: list[dict], trades: list[dict], flows: list[CashFlow],
            fee_rows: dict[tuple, float], executions: list[Execution]) -> list[dict]:
    """有成交、流水或结单的头一个月到最后一个月，每月一行。核对：月结单的已实现盈亏、交易费用（期初 + 出入金 + 已实现 −
    期末现金）、出入金和这里按成交、流水算的差。两份结单中间缺的月份：前后现金接得上的当 0 手的月份，接不上的标出来；
    最后一份以后的月份（以后的成交从 CQG Desktop 的导出来，不一定有月结单）不核对、不提示。"""
    if not statements and not days:
        return []
    keys = sorted(set(statements) | {d["date"][:7] for d in days} | {f.flow_date.strftime("%Y-%m") for f in flows})
    months, (y, m) = [], map(int, keys[0].split("-"))
    while f"{y:04d}-{m:02d}" <= keys[-1]:
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    by_month: dict[str, dict] = {k: defaultdict(float) for k in months}
    for d in days:
        row = by_month[d["date"][:7]]
        row["gross"] += d["gross"]
        row["fees"] += d["fees"]
        row["sides"] += d["lots"]
        row["days"] += 1
    for t in trades:
        row = by_month[t["exit_date"][:7]]
        row["trades"] += 1
        row["wins"] += t["net"] > 0
        row["lots"] += t["quantity"]
    for (day, _, kind), amount in fee_rows.items():
        by_month[day[:7]]["fee_" + kind] += amount
    for f in flows:
        kind = FLOW_KINDS.get(f.action, "other")
        by_month[f.flow_date.strftime("%Y-%m")][kind] += f.amount
    def cash(month: str, key: str) -> float | None:
        result = statements[month][1]
        return ((result.statement or {}).get("summary") or {}).get(key)

    out, previous = [], None
    for month in months:
        v = by_month[month]
        name, result = statements.get(month, (None, None))
        s = (result.statement or {}).get("summary", {}) if result else {}
        flow_total = v["deposit"] + v["withdrawal"] + v["data_fee"] + v["other"]
        opening = previous if previous is not None else s.get("opening_cash")
        quiet = False
        equity = s.get("equity")
        row = {
            "month": month, "statement": name, "days": int(v["days"]), "trades": int(v["trades"]), "wins": int(v["wins"]),
            "win_rate": pct(div(v["wins"], v["trades"])), "lots": num(v["lots"], 4), "sides": num(v["sides"], 4),
            "gross": num(v["gross"]), "fees": num(v["fees"]), "net": num(v["gross"] - v["fees"]),
            "fee_parts": {k: num(v["fee_" + k]) for k in [*FEE_ORDER, "other"] if v["fee_" + k]},
            "data_fees": num(-v["data_fee"]), "deposits": num(v["deposit"]), "withdrawals": num(-v["withdrawal"]),
            "other_flows": num(v["other"]),
            "opening": num(opening), "equity": num(equity),
            "pnl": num(equity - opening - v["deposit"] - v["withdrawal"]) if equity is not None and opening is not None else None,
            "check": None,
        }
        if result is not None:
            implied = s.get("opening_cash", 0.0) + s.get("payments", 0.0) + s.get("realized", 0.0) - s.get("cash", 0.0)
            row["check"] = {"realized": num(s.get("realized", 0.0) - v["gross"]), "fees": num(implied - v["fees"]),
                            "flows": num(s.get("payments", 0.0) - flow_total),
                            "open_equity": num(s.get("open_equity", 0.0))}
        elif statements and min(statements) < month < max(statements):
            # 前后两份结单的现金接得上（前一份的期末 = 后一份的期初），中间又没有成交和流水：这个月没动过，当 0 手的月份，
            # 不提示；接不上的才是真缺了
            before = max(k for k in statements if k < month)
            after = min(k for k in statements if k > month)
            ends, starts = cash(before, "cash"), cash(after, "opening_cash")
            quiet = (not v["days"] and not flow_total and ends is not None and starts is not None
                     and abs(ends - starts) < 0.005)
            if quiet:
                row |= {"equity": num(opening), "pnl": 0.0}
            else:
                row["check"] = {"missing": True}
        out.append(row)
        if equity is not None:
            previous = equity
        elif quiet or (row["check"] is None and not v["days"] and not flow_total):
            previous = opening  # 没动过的月份：期末权益照期初
        else:
            previous = None  # 缺了结单、又有动过的：下个月的期初照它自己的结单
    return out


def _month_warnings(months: list[dict]) -> tuple[list[str], list[str]]:
    out, notes = [], []
    for r in months:
        c = r["check"] or {}
        if c.get("missing"):
            out.append(f"缺 {r['month']} 的月结单：前后两个月的现金接不上，当月的成交和出入金不全")
            continue
        diffs = [f"{label}差 {abs(c[k]):,.2f}" for k, label in (("realized", "已实现盈亏"), ("fees", "交易费用"), ("flows", "出入金"))
                 if c.get(k) and abs(c[k]) >= 0.01]
        if diffs:
            out.append(f"{r['month']} 和月结单对不上：" + "，".join(diffs))
        if c.get("open_equity"):
            notes.append(f"{r['month']} 月末有持仓（浮动盈亏 {c['open_equity']:,.2f}），按月末权益看")
    return out, notes


# ---------- 页面上按筛选现算的统计 ----------

def stats(data: dict, start: str = "", end: str = "", root: str = "", direction: str = "") -> dict:
    """按平仓日在 [start, end]、品种、方向筛过的交易算：概览的数、每天的盈亏曲线、按品种、方向、星期、当天第几笔、手数、
    日内还是隔夜分组。都是净盈亏（扣了交易费用），不含行情费。"""
    trades = [t for t in data.get("trades") or []
              if (not start or t["exit_date"] >= start) and (not end or t["exit_date"] <= end)
              and (not root or t["root"] == root) and (not direction or t["direction"] == direction)]
    specs = {c["root"]: c for c in data.get("contracts") or []}
    return {
        "filters": {"start": start, "end": end, "root": root, "direction": direction},
        "summary": summary(trades),
        "curve": _curve(trades),
        "products": [{**_spec_cols(specs.get(r, {"root": r})), **group(rows, specs.get(r))}
                     for r, rows in _grouped(trades, lambda t: t["root"])],
        "directions": [{"key": k, "label": "做多" if k == "long" else "做空", **group(rows)}
                       for k, rows in _grouped(trades, lambda t: t["direction"])],
        "weekdays": [{"key": k, "label": WEEKDAYS[k], **group(rows)}
                     for k, rows in _grouped(trades, lambda t: date.fromisoformat(t["exit_date"]).weekday())],
        "orders": [{"key": k, "label": f"第 {k} 笔" if k < ORDER_CAP else f"第 {ORDER_CAP} 笔及以后", **group(rows)}
                   for k, rows in _grouped(trades, lambda t: min(t["order"], ORDER_CAP))],
        "sizes": [{"key": i, "label": label, **group(rows)} for i, (lo, hi, label) in enumerate(SIZE_BUCKETS)
                  if (rows := [t for t in trades if lo <= t["peak"] <= hi])],
        "holds": [{"key": k, "label": "隔夜" if k else "日内", **group(rows)}
                  for k, rows in _grouped(trades, lambda t: t["overnight"])],
    }


def _spec_cols(spec: dict) -> dict:
    return {k: spec.get(k) for k in ("root", "name", "exchange", "multiplier", "tick", "tick_value")}


def _grouped(trades: list[dict], key) -> list[tuple]:
    groups: dict = defaultdict(list)
    for t in trades:
        groups[key(t)].append(t)
    return sorted(groups.items(), key=lambda kv: kv[0])


def group(trades: list[dict], spec: dict | None = None) -> dict:
    """一组交易的数：笔数、胜率、净盈亏、毛盈亏、交易费用、每笔平均、利润因子、手数、每手平均点数和跳数、每手往返费用；
    给了合约规格（一个品种）的再算保本跳数。"""
    wins = [t["net"] for t in trades if t["net"] > 0]
    losses = [t["net"] for t in trades if t["net"] < 0]
    lots = sum(t["quantity"] for t in trades)
    points = [t["points"] * t["quantity"] for t in trades if t["points"] is not None]
    fees = sum(t["fees"] for t in trades)
    out = {
        "count": len(trades), "wins": len(wins), "losses": len(losses),
        "win_rate": pct(div(len(wins), len(trades))),
        "net": num(sum(t["net"] for t in trades)), "gross": num(sum(t["gross"] for t in trades)), "fees": num(fees),
        "avg": num(div(sum(t["net"] for t in trades), len(trades))),
        "profit_factor": _factor(sum(wins), -sum(losses)), "gross_profit": num(sum(wins)), "gross_loss": num(-sum(losses)),
        "lots": num(lots, 4), "fee_per_lot": num(div(fees, lots)),
    }
    if spec is not None:
        out["avg_points"] = num(div(sum(points), lots), 4) if len(points) == len(trades) else None
        out["avg_ticks"] = num(div(out["avg_points"], spec.get("tick")), 2) if out["avg_points"] is not None and spec.get("tick") else None
        out["breakeven_ticks"] = num(div(out["fee_per_lot"], spec.get("tick_value")), 2) if spec.get("tick_value") else None
    return out


def _factor(won: float, lost: float) -> float | str | None:
    if lost > 0:
        return num(won / lost, 2)
    return "inf" if won > 0 else None


def summary(trades: list[dict]) -> dict:
    """概览的数：净盈亏、毛盈亏、交易费用、胜率、盈亏比、利润因子、期望（每笔平均净盈亏）、最大单笔、最大回撤（按平仓先后
    累计净盈亏，从高点往下最深的一次）、最长连胜连亏、交易天数和盈利天数。"""
    ordered = sorted(trades, key=lambda t: (t["exit_date"], t["fills"][-1][1]))
    base = group(ordered)
    wins = [t["net"] for t in ordered if t["net"] > 0]
    losses = [t["net"] for t in ordered if t["net"] < 0]
    avg_win, avg_loss = div(sum(wins), len(wins)), div(sum(losses), len(losses))
    peak = running = depth = 0.0
    streak = longest_win = longest_loss = 0
    for t in ordered:
        running += t["net"]
        peak = max(peak, running)
        depth = min(depth, running - peak)
        if t["net"] > 0:
            streak = streak + 1 if streak > 0 else 1
        elif t["net"] < 0:
            streak = streak - 1 if streak < 0 else -1
        else:
            streak = 0
        longest_win, longest_loss = max(longest_win, streak), max(longest_loss, -streak)
    day_net: dict[str, float] = defaultdict(float)
    for t in ordered:
        day_net[t["exit_date"]] += t["net"]
    return {
        **base,
        "avg_win": num(avg_win), "avg_loss": num(avg_loss),
        "payoff": num(div(avg_win, -avg_loss), 2) if avg_win is not None and avg_loss else None,
        "largest_win": num(max(wins, default=None)), "largest_loss": num(min(losses, default=None)),
        "max_drawdown": num(depth), "win_streak": longest_win, "loss_streak": longest_loss,
        "days": len(day_net), "win_days": sum(v > 0 for v in day_net.values()),
        "best_day": num(max(day_net.values(), default=None)), "worst_day": num(min(day_net.values(), default=None)),
        "first": ordered[0]["exit_date"] if ordered else None, "last": ordered[-1]["exit_date"] if ordered else None,
    }


def _curve(trades: list[dict]) -> list[list]:
    """按平仓日：[日期, 当天净盈亏, 累计净盈亏, 笔数, 毛盈亏, 交易费用]。"""
    by_day: dict[str, list[float]] = defaultdict(lambda: [0.0, 0, 0.0, 0.0])
    for t in trades:
        row = by_day[t["exit_date"]]
        row[0] += t["net"]
        row[1] += 1
        row[2] += t["gross"]
        row[3] += t["fees"]
    out, running = [], 0.0
    for d in sorted(by_day):
        net, count, gross, fees = by_day[d]
        running += net
        out.append([d, num(net), num(running), count, num(gross), num(fees)])
    return out


def period_summary(data: dict, start: str, end: str, symbol: str = "") -> dict:
    """对话问数用（chat._ask_trades）：一段日子平掉的交易，和嘉信那条一样的几项。symbol 可以是品种（MES）或合约（MESH26）。"""
    trades = [t for t in data.get("trades") or [] if start <= t["exit_date"] <= end
              and (not symbol or symbol in (t["root"], t["symbol"]))]
    s = summary(trades)
    days = defaultdict(float)
    for t in trades:
        days[t["exit_date"]] += t["net"]
    win = max((t for t in trades if t["net"] > 0), key=lambda t: t["net"], default=None)
    loss = min((t for t in trades if t["net"] < 0), key=lambda t: t["net"], default=None)
    return {"count": s["count"], "wins": s["wins"], "losses": s["losses"], "net": s["net"], "win_rate": s["win_rate"],
            "payoff": s["payoff"], "profit_factor": s["profit_factor"], "fees": s["fees"], "largest_win": _ref(win),
            "largest_loss": _ref(loss), "open": len(data.get("open_trades") or []),
            "days": [{"day": d, "pnl": num(v)} for d, v in sorted(days.items())]}


def _ref(t: dict | None) -> dict | None:
    """和嘉信那条的最大单笔一个样子（journal_stats._trade_ref）：卡片上写合约和平仓日。"""
    return None if t is None else {"id": t["id"], "label": t["symbol"], "pnl": t["net"], "nav": None, "exit_date": t["exit_date"]}
