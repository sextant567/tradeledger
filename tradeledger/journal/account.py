"""账户汇总：每个交易日收盘时的净值、出入金、扣掉出入金的收益率，"同样的出入金都买 SPY"的对照，以及要比的几组基准
（账户规矩里的 comparisons，默认 SPY、QQQ、SMH、SPY + QQQ、SPY + SMH）每天收盘的指数。收益率、超额这些的口径见 performance.py。

净值全部从券商记录倒推：现金是开户以来所有记录（成交、出入金、分红、利息……）金额的累加，持仓是成交逐日累加，
市值按当天的实际收盘价（拆股前的日子用拆股前的价格，和成交记录里的股数对得上；不按分红调整，分红另算在现金里）。
所以导入的记录必须从开户起连续、没有缺口，coverage_gaps 用 JSON 导出自带的起止日期检查这一点。

没有收盘价的持仓（主要是已经过期的期权，Yahoo 过期就删数据）按最近一次成交价估算。每次运行把逐日的持仓和价格
存进库里的 account_snapshots（一个交易日一行，store.py）：期权活着时取到的收盘价存进去，过期以后重算还能用上。
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from .journal import SPLIT, Execution, parse_option
from .performance import dietz, mix_index
from .policy import mix_text
from .util import clean, num

# 出入金：钱从账户外面进来或出去，不算盈亏。MoneyLink 是绑定的银行账户，Journal 是嘉信账户之间的划转
EXTERNAL_ACTIONS = re.compile(r"transfer|wire|moneylink|journal|deposit|withdraw|funds", re.IGNORECASE)
FLOW_KINDS = ("deposit", "withdrawal", "dividend", "interest", "margin_interest", "tax", "other")
INDEX_FLOOR = 1e-6  # 净值指数存 6 位小数，再小也不存成 0：后面算收益、回撤都拿它当分母


@dataclass(frozen=True)
class CashFlow:
    """一条不是成交、但改变现金的记录：出入金、分红、利息、融资利息、预扣税等。amount 正数是钱进账户。"""
    flow_date: date
    action: str
    amount: float
    symbol: str = ""
    description: str = ""

    @property
    def kind(self) -> str:
        return flow_kind(self.action, self.amount)


def flow_kind(action: str, amount: float) -> str:
    """资金流水的类别。只有出入金（deposit / withdrawal）不算收益，其余都算进账户盈亏。"""
    a = action.lower()
    if EXTERNAL_ACTIONS.search(a):
        return "deposit" if amount > 0 else "withdrawal"
    if "margin" in a and "interest" in a:
        return "margin_interest"
    if "div" in a:  # Qualified Dividend、Cash Dividend、Non-Qualified Div、Reinvest Dividend……
        return "dividend"
    if "interest" in a:
        return "interest"
    if "tax" in a:  # NRA Tax Adj（非居民预扣税）、Foreign Tax Paid
        return "tax"
    return "other"


def cash_flow_ids(flows: list[CashFlow]) -> list[str]:
    """去重用的指纹，和 journal.execution_ids 一样：同一条记录不管出现在几份导出里都得到同一个 id，
    同一天完全相同的几条按出现次序区分。"""
    seen: Counter = Counter()
    ids = []
    for f in flows:
        key = f"{f.flow_date}|{f.action}|{f.symbol}|{f.amount:.2f}"
        seen[key] += 1
        ids.append(hashlib.sha1(f"{key}|{seen[key]}".encode()).hexdigest()[:16])
    return ids


def execution_cash(e: Execution) -> float:
    """一笔成交让现金变了多少：用券商记录的金额，缺了就按数量、价格和手续费算。"""
    if e.amount is not None:
        return e.amount
    if e.side in ("close", SPLIT):
        return 0.0
    return (-1 if e.side == "buy" else 1) * e.quantity * e.price * e.multiplier - e.fees


def coverage_gaps(ranges: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """几份导出的起止日期拼起来以后，中间没有被任何一份覆盖的日子（首尾都含）。"""
    gaps: list[tuple[date, date]] = []
    end = None
    for start, stop in sorted(ranges):
        if end is not None and (start - end).days > 1:
            gaps.append((end + timedelta(days=1), start - timedelta(days=1)))
        end = stop if end is None else max(end, stop)
    return gaps


# ---------- 逐日持仓 ----------

def daily_positions(executions: list[Execution], days: list[date]) -> list[dict[str, float]]:
    """每个交易日收盘时的持仓：代码 → 带方向的数量（股数或张数，空头为负）。当天及以前的成交都算上。

    到期、行权、被指派（side 为 close）和 journal.match_trades 一样，最多把仓位平到 0，不会反向开仓。
    """
    ordered = sorted(executions, key=lambda e: (e.trade_date, e.sequence))
    position: dict[str, float] = defaultdict(float)
    out, i = [], 0
    for day in days:
        while i < len(ordered) and ordered[i].trade_date <= day:
            e = ordered[i]
            if e.side == SPLIT:
                if e.symbol in position:
                    position[e.symbol] *= e.quantity
            elif e.side == "close":
                held = position[e.symbol]
                position[e.symbol] = held - min(abs(held), e.quantity) * (1 if held > 0 else -1)
            else:
                position[e.symbol] += e.quantity if e.side == "buy" else -e.quantity
            if abs(position[e.symbol]) < 1e-9:
                del position[e.symbol]
            i += 1
        out.append(dict(position))
    return out


def held_windows(executions: list[Execution], days: list[date]) -> dict[str, tuple[date, date]]:
    """每个隔夜持有过的代码，第一天和最后一天收盘时还拿着它。当天开当天平的不需要收盘价。"""
    windows: dict[str, tuple[date, date]] = {}
    for day, held in zip(days, daily_positions(executions, days)):
        for symbol in held:
            windows[symbol] = (windows.get(symbol, (day, day))[0], day)
    return windows


# ---------- 净值 ----------

def account_history(
    executions: list[Execution],
    flows: list[CashFlow],
    days: list[date],
    closes: dict[str, pd.Series],
    benchmark: pd.Series | None,
    archived: dict[tuple[str, str], float] | None = None,
) -> list[dict]:
    """逐个交易日算收盘时的账户。

    closes 是持仓的实际收盘价（按日期索引）；archived 是快照存档里以前取到的收盘价 {(日期, 代码): 价格}，
    两者合在一起（同一天以 closes 为准），某天的价格取当天或之前最近的一个；都没有就用最近一次成交价（标为估算）。
    benchmark 是基准（SPY）复权后的收盘价，含分红，用来算"同样的出入金都买 SPY"；取不到是 None，这两列就空着，净值照算。

    收益率按时间加权：每天按 Modified Dietz（出入金当作日中到账，performance.dietz），连乘得到净值指数。

    每天另记当天的盈亏按代码拆开（moves）和不是成交的收入（income），交易日志的「每日盈亏」页签用（daily_moves）。
    """
    marks = _merge_marks(closes, archived or {})
    multipliers = {e.symbol: e.multiplier for e in executions}
    by_day_cash: dict[date, float] = defaultdict(float)
    for e in executions:
        by_day_cash[e.trade_date] += execution_cash(e)
    external: dict[date, float] = defaultdict(float)
    for f in flows:
        by_day_cash[f.flow_date] += f.amount
        if f.kind in ("deposit", "withdrawal"):
            external[f.flow_date] += f.amount
    fills = sorted(executions, key=lambda e: (e.trade_date, e.sequence))
    incomes = sorted((f for f in flows if f.kind not in ("deposit", "withdrawal") and f.amount), key=lambda f: f.flow_date)

    rows: list[dict] = []
    cash = net_deposits = units = previous_equity = 0.0
    index = 1.0
    last_fill: dict[str, float] = {}
    previous: dict[str, dict] = {}  # 前一天收盘的持仓（代码 → positions 里的一项）
    cash_days = sorted(by_day_cash)
    ci = fi = ii = 0
    for day, held in zip(days, daily_positions(executions, days)):
        flow = 0.0
        while ci < len(cash_days) and cash_days[ci] <= day:  # 周末、节假日的记录算到下一个交易日
            cash += by_day_cash[cash_days[ci]]
            flow += external.get(cash_days[ci], 0.0)
            ci += 1
        traded: dict[str, float] = defaultdict(float)  # 当天各代码成交收付的现金（和上面记现金同一个口径）
        while fi < len(fills) and fills[fi].trade_date <= day:
            f = fills[fi]
            traded[f.symbol] += execution_cash(f)
            if f.side == SPLIT:
                if f.symbol in last_fill:
                    last_fill[f.symbol] /= f.quantity
            elif f.side != "close":
                last_fill[f.symbol] = f.price
            fi += 1
        income = []
        while ii < len(incomes) and incomes[ii].flow_date <= day:
            f = incomes[ii]
            income.append([f.kind, f.symbol, num(f.amount)])
            ii += 1
        positions = []
        for symbol, quantity in sorted(held.items()):
            price, source = _mark(marks.get(symbol), day, last_fill.get(symbol))
            value = quantity * (price or 0.0) * multipliers.get(symbol, 1.0)
            positions.append({"symbol": symbol, "quantity": num(quantity, 4), "price": num(price, 4),
                              "value": num(value), "source": source})
        equity = cash + sum(p["value"] for p in positions)
        index *= 1 + (dietz(previous_equity, flow, equity) or 0.0)
        bench = clean(benchmark.asof(pd.Timestamp(day))) if benchmark is not None else None
        units += flow / bench if bench else 0.0
        net_deposits += flow
        rows.append({
            "date": day.isoformat(), "equity": num(equity), "cash": num(cash), "flow": num(flow),
            "net_deposits": num(net_deposits), "pnl": num(equity - previous_equity - flow),
            "index": max(round(index, 6), INDEX_FLOOR), "benchmark": num(bench, 4), "shadow": num(units * bench) if bench else None,
            "positions": positions, "moves": daily_moves(previous, positions, traded), "income": income,
        })
        previous = {p["symbol"]: p for p in positions}
        previous_equity = equity
    return rows


def daily_moves(previous: dict[str, dict], positions: list[dict], traded: dict[str, float]) -> list[list]:
    """一天的盈亏按代码拆开：收盘市值 − 前一天收盘市值 + 当天这个代码成交收付的现金（买入是负、卖出是正，已扣手续费）。
    各代码加起来，再加上当天的分红、利息这些收入，就是账户当天的盈亏（净值的变化扣掉出入金）。

    返回 [[代码, 盈亏, 收盘时的数量（当天平掉的是 0）, 价格是不是按成交价估算的], ...]，按盈亏的绝对值从大到小；
    差不到半分钱的不列。估算：当天或前一天的价格是按最近一次成交价估的（过期的期权拿不到收盘价）。"""
    now = {p["symbol"]: p for p in positions}
    out = []
    for symbol in sorted(set(previous) | set(now) | set(traded)):
        before, after = previous.get(symbol), now.get(symbol)
        pnl = (after["value"] if after else 0.0) - (before["value"] if before else 0.0) + traded.get(symbol, 0.0)
        if abs(pnl) < 0.005:
            continue
        estimated = any(p is not None and p["source"] == "fill" for p in (before, after))
        out.append([symbol, num(pnl), after["quantity"] if after else 0.0, estimated])
    return sorted(out, key=lambda m: -abs(m[1]))


def _merge_marks(closes: dict[str, pd.Series], archived: dict[tuple[str, str], float]) -> dict[str, pd.Series]:
    by_symbol: dict[str, dict[pd.Timestamp, float]] = defaultdict(dict)
    for (day, symbol), price in archived.items():
        by_symbol[symbol][pd.Timestamp(day)] = price
    marks = {}
    for symbol in set(closes) | set(by_symbol):
        fresh = closes.get(symbol, pd.Series(dtype=float)).dropna()
        saved = pd.Series(by_symbol.get(symbol, {}), dtype=float)
        marks[symbol] = fresh.combine_first(saved).sort_index() if len(saved) else fresh.sort_index()
    return marks


def _mark(marks: pd.Series | None, day: date, last_fill: float | None) -> tuple[float | None, str]:
    stamp = pd.Timestamp(day)
    if marks is not None and len(marks) and marks.index[0] <= stamp:
        return float(marks.asof(stamp)), "close"
    return last_fill, "fill"


# ---------- 快照存档 ----------

def archived_marks(snapshots: list[dict]) -> dict[tuple[str, str], float]:
    """快照（store.snapshots）里当时取到的收盘价 {(日期, 代码): 价格}；按成交价估算的不算。"""
    marks = {}
    for row in snapshots:
        for p in row["positions"]:
            if p["source"] == "close" and p["price"] is not None:
                marks[(row["date"], p["symbol"])] = p["price"]
    return marks


# ---------- 对比基准 ----------

def bill_yield(discount_pct: float, days: int = 91) -> float:
    """^IRX 报的是 13 周（91 天）国库券的贴现率 d（按面值、一年 360 天，%），换成债券等价收益率（按买入价、一年 365 天，%）：
    365·d ÷ (360 − d·天数)。贴现率 4% 时收益率约 4.10%。"""
    d = discount_pct / 100
    return 365 * d / (360 - d * days) * 100


def benchmark_panel(days: list[date], closes: dict[str, pd.Series], mixes: list[dict[str, float]]) -> tuple[list[dict], list[str]]:
    """要比的几组基准在账户每个交易日收盘的指数（performance.mix_index，第一天 = 1）。closes 是各成分含分红的复权收盘价。
    返回 ([{"key", "name", "weights", "index", "missing"}], 提醒)：同一组只算一次；拿不到日线的组不算，写进提醒；
    missing 是成分缺收盘价、按前一天价格算的日子。"""
    panel, notes, seen = [], [], set()
    for weights in mixes:
        key = mix_text(weights)
        if key in seen:
            continue
        seen.add(key)
        index, missing = mix_index(closes, weights, days)
        if index is None:
            notes.append(f"对比基准 {key} 拿不到 {days[0] if days else ''} 起的日线，这次没算")
            continue
        panel.append({"key": key, "name": key, "weights": dict(weights), "index": index, "missing": missing})
        if missing:
            notes.append(f"对比基准 {key} 有 {len(missing)} 个交易日缺收盘价（{'、'.join(missing[:3])}"
                         f"{' 等' if len(missing) > 3 else ''}），按前一天的价格算，涨跌并到下一个有价的日子")
    return panel, notes


# ---------- 页面数据 ----------

def account_view(
    history: list[dict],
    flows: list[CashFlow],
    executions: list[Execution],
    *,
    benchmark: str,
    coverage: list[tuple[date, date]] = (),
    csv_files: int = 0,
    warnings: list[str] = (),
    riskfree: dict[str, float] | None = None,
    benchmarks: list[dict] = (),
    primary: str | None = None,
    core: list[str] | tuple[str, ...] = (),
    splits: list[list] = (),
) -> dict:
    """交易日志页「账户」页签的数据。区间收益、回撤、月度表、夏普这些风险指标由页面按选中的时间范围从逐日数据算。

    riskfree 是每个交易日的无风险年利率（%，13 周国库券的债券等价收益率），算夏普、索提诺、Alpha 用；没有就按 0。
    benchmarks 是 benchmark_panel 算好的几组基准（index 和 history 一天对一天），primary 是主动仓的主基准（账户规矩的
    benchmark）那一组的 key。core 是账户规矩里的核心仓，「每日盈亏」页签只看主动仓时去掉。
    """
    if not history:
        return {}
    last = history[-1]
    fees: dict[date, float] = defaultdict(float)
    for e in executions:
        fees[e.trade_date] += e.fees
    estimated = [(row["date"], p["symbol"]) for row in history for p in row["positions"] if p["source"] == "fill"]
    records_through = max([e.trade_date for e in executions] + [f.flow_date for f in flows])
    return {
        "as_of": last["date"],
        "benchmark": benchmark,
        # [日期, 净值, 现金, 累计净入金, 当天出入金, 当天盈亏, 净值指数, 基准收盘价, 同样出入金买基准的市值,
        #  多头市值, 空头市值（负数）, 持仓个数, 无风险年利率（%）]
        "series": [[r["date"], r["equity"], r["cash"], r["net_deposits"], r["flow"], r["pnl"], r["index"],
                    r["benchmark"], r["shadow"], *exposure(r["positions"]), (riskfree or {}).get(r["date"])]
                   for r in history],
        "positions": sorted(({**p, **_label(p["symbol"])} for p in last["positions"]),
                            key=lambda p: -abs(p["value"] or 0)),
        "flows": [[f.flow_date.isoformat(), f.kind, f.action, f.symbol, num(f.amount)]
                  for f in sorted(flows, key=lambda f: f.flow_date)],
        "fees": [[day.isoformat(), num(-value)] for day, value in sorted(fees.items()) if value],
        "estimated": {"days": len({d for d, _ in estimated}), "symbols": sorted({s for _, s in estimated})},
        "records_through": records_through.isoformat(),
        "coverage": {
            "files": len(coverage),
            "csv_files": csv_files,
            "from": min(c[0] for c in coverage).isoformat() if coverage else None,
            "to": max(c[1] for c in coverage).isoformat() if coverage else None,
            "gaps": [[a.isoformat(), b.isoformat()] for a, b in coverage_gaps(list(coverage))],
        },
        "warnings": list(warnings),
        # 几组对比基准：名字、权重、缺价的日子；每天收盘的指数在 bench_index（[日期, 第 1 组, 第 2 组, ...]，和 series 一天对一天）
        "benchmarks": [{k: b[k] for k in ("key", "name", "weights", "missing")} for b in benchmarks],
        "primary": primary,
        "bench_index": [[row["date"], *(round(b["index"][i], 6) for b in benchmarks)] for i, row in enumerate(history)]
        if benchmarks else [],
        # 每天的盈亏按代码拆开和当天的收入：[日期, [[代码, 盈亏, 收盘时的数量, 估算], ...], [[类别, 代码, 金额], ...]]，
        # 和 series 一天对一天（account_history 的 moves、income）
        "daily": [[r["date"], r.get("moves") or [], r.get("income") or []] for r in history],
        "core": sorted(core),
        "splits": list(splits),  # 按日线比例调过股数的拆股：[日期, 代码, 比例]（pipeline.split_executions）
    }


def exposure(positions: list[dict]) -> tuple[float, float, int]:
    """收盘时的敞口：多头市值、空头市值（负数，卖出的期权按市值算）和持仓个数。"""
    values = [p["value"] or 0.0 for p in positions]
    return num(sum(v for v in values if v > 0)), num(sum(v for v in values if v < 0)), len(positions)


def _label(symbol: str) -> dict:
    option = parse_option(symbol)
    return {"label": option.label if option else symbol, "asset": "option" if option else "stock"}


# ---------- 账户规模 ----------

EQUITY_STALE_DAYS = 30  # 交易日志里的净值是这么多天以前的（很久没导入嘉信记录）就不用，退回设置页的账户规模


def account_size(journal: dict | None, today: date, fallback: float | None) -> dict:
    """下单前检查、卖出看跌、期权分析换算「占账户」用的账户规模：交易日志里最近一天的收盘净值（导入嘉信记录时
    account_view 从券商记录逐日倒推的 series 最后一行），取整到千位——仓位按风险比例算，差几百块无所谓，发给模型的
    也只是大致的数。没有交易日志、净值不到 $500、或者是 EQUITY_STALE_DAYS 天以前的，用 fallback（设置页「账户」的
    账户规模）。返回 {"size", "as_of", "source", "text"}：source 是 "equity"（净值）、"config"（设置页填的）或 None
    （都没有，size 也是 None），as_of 是净值那天，text 是页面上写的来源。"""
    series = ((journal or {}).get("account") or {}).get("series") or []
    day, size = (series[-1][0], round((series[-1][1] or 0) / 1000) * 1000) if series else (None, 0)
    if size > 0 and (today - date.fromisoformat(day)).days <= EQUITY_STALE_DAYS:
        return {"size": size, "as_of": day, "source": "equity", "text": f"账户净值 {_thousands(size)}，截至 {day[5:]} 导入"}
    if not fallback:
        return {"size": None, "as_of": None, "source": None, "text": "没设账户规模"}
    why = f"交易日志的净值停在 {day}，太久没导入" if size > 0 else "交易日志里还没有账户净值"
    return {"size": fallback, "as_of": None, "source": "config",
            "text": f"账户规模 {_thousands(fallback)}（设置页填的；{why}）"}


def _thousands(x: float) -> str:
    return f"${x / 1000:,.4g}K" if x >= 1000 else f"${x:,.0f}"
