"""交易日志：把券商成交记录按先进先出配对成一笔笔完整的交易，算盈亏和统计。

一笔"交易"从仓位由 0 变成非 0 开始，到仓位回到 0 结束，中间的加仓、减仓都算在里面。
股票（含零股）和期权都支持：期权按合约（OCC 代码）单独配对，盈亏乘以合约乘数；到期作废、行权、
被指派都按 0 价平掉期权，行权或指派得到的股票是另一笔股票成交。
"""
from __future__ import annotations

import hashlib
import math
import re
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import mean

from . import trade_checks, trade_tags
from .etfs import CASH_LIKE
from .notes import annotate
from .policy import Policy
from .util import div, num, pct

EPSILON = 1e-9
# 加仓价比当时的持仓均价差 0.5% 以上才算摊低或顺势加仓：同一个价位附近的几笔成交多半是一张单子分批成交
SCALE_THRESHOLD = 0.005
PREVIOUS_DAY_WINDOW = 4  # 开仓前几天内最近一个有平仓的日子算"前一个交易日"（跨周末、节假日）
SIZE_UP = trade_tags.SIZE_UP  # 仓位是之前中位数的几倍算"加大仓位"（trade_tags.measure 的 size_ratio）
REENTRY_DAYS = 3         # 同一个标的亏损平仓后几天内又进场
# 交易标签在 trade_tags 里按规则打（v2：每个面一个值，加违规清单）。下单前检查用这几个名字；
# 「亏损后马上再进」交易标签不打，以后做下单前检查时再看
FLAG_AVERAGING_DOWN = "摊低成本"
FLAG_SIZE_UP_AFTER_LOSS = "亏损后加大仓位"
FLAG_REENTRY_AFTER_LOSS = "亏损后马上再进"
# OCC 期权代码（Yahoo 也用它）：标的 + 到期日 YYMMDD + C/P + 行权价 × 1000（8 位），如 NVDA261121C00220000
OCC_SYMBOL = re.compile(r"(?P<underlying>[A-Z0-9.]+?)(?P<expiry>\d{6})(?P<right>[CP])(?P<strike>\d{8})")
STRATEGIES = {("long", None): "做多", ("short", None): "做空", ("long", "C"): "买入看涨", ("long", "P"): "买入看跌",
              ("short", "C"): "卖出看涨", ("short", "P"): "卖出看跌"}


@dataclass(frozen=True)
class OptionContract:
    underlying: str
    expiry: date
    right: str  # C 看涨 / P 看跌
    strike: float

    @property
    def symbol(self) -> str:
        return f"{self.underlying}{self.expiry:%y%m%d}{self.right}{round(self.strike * 1000):08d}"

    @property
    def label(self) -> str:
        return f"{self.underlying} {self.expiry.isoformat()} {self.strike:g} {'Call' if self.right == 'C' else 'Put'}"


def parse_option(symbol: str) -> OptionContract | None:
    """OCC 代码 → 期权合约；股票代码返回 None。"""
    found = OCC_SYMBOL.fullmatch(symbol)
    if not found:
        return None
    return OptionContract(found["underlying"], datetime.strptime(found["expiry"], "%y%m%d").date(),
                          found["right"], int(found["strike"]) / 1000)


SPLIT = "split"  # 拆股：不是成交，是 pipeline.load_executions 按日线的拆股比例插进来的一条（嘉信导出里没有拆股行）


@dataclass(frozen=True)
class Execution:
    """一笔成交。quantity 总是正数（期权是张数），方向看 side：buy / sell，或者 close、split。

    close 是期权到期作废、行权、被指派：不管原来是多是空，按 price（0）平掉现有仓位。
    split 是拆股：quantity 是比例（10 拆 1 为 10，1 合 10 为 0.1），当天开盘前生效，持仓股数 × 比例、成本价 ÷ 比例，
    金额是 0。
    """
    trade_date: date
    symbol: str
    side: str
    quantity: float
    price: float
    fees: float = 0.0
    amount: float | None = None
    action: str = ""
    description: str = ""
    sequence: int = 0  # 同一天里的先后顺序；券商导出没有具体时间，按文件里的顺序推断
    multiplier: float = 1.0  # 每单位对应的股数：股票 1，标准期权 100


@dataclass
class Fill:
    date: date
    side: str
    quantity: float
    price: float
    action: str = ""  # 券商记录的动作（Buy、Assigned……），认行权、被指派接来的股票用


@dataclass
class Trade:
    symbol: str
    direction: str  # long / short
    multiplier: float = 1.0
    fills: list[Fill] = field(default_factory=list)
    lots: deque = field(default_factory=deque)  # 未平仓的批次 [带方向的数量, 价格]
    entered_quantity: float = 0.0
    entry_cost: float = 0.0  # 金额，已乘合约乘数
    exited_quantity: float = 0.0
    exit_value: float = 0.0
    fees: float = 0.0
    realized_pnl: float = 0.0  # 已实现盈亏，已扣手续费
    realized_by_date: dict[date, float] = field(default_factory=dict)
    splits: list[tuple[date, float]] = field(default_factory=list)  # 持有期间的拆股（生效日, 比例）

    def split(self, day: date, ratio: float) -> None:
        """拆股：没平的批次股数 × 比例、价格 ÷ 比例；累计的开仓、平仓股数也换成拆股后的口径（金额不变），平均价按拆股后
        的股数算。fills 留着券商记录的原样。"""
        for lot in self.lots:
            lot[0] *= ratio
            lot[1] /= ratio
        self.entered_quantity *= ratio
        self.exited_quantity *= ratio
        self.splits.append((day, ratio))

    @property
    def option(self) -> OptionContract | None:
        return parse_option(self.symbol)

    @property
    def underlying(self) -> str:
        option = self.option
        return option.underlying if option else self.symbol

    @property
    def cash_like(self) -> bool:
        return self.underlying in CASH_LIKE

    @property
    def strategy(self) -> str:
        option = self.option
        return STRATEGIES[(self.direction, option.right if option else None)]

    @property
    def bullish(self) -> bool:
        """这笔交易押的是标的上涨还是下跌：买看涨、卖看跌和做多股票一样是看多。"""
        option = self.option
        return (self.direction == "long") == (option is None or option.right == "C")

    @property
    def entry_date(self) -> date:
        return self.fills[0].date

    @property
    def closed(self) -> bool:
        return not self.lots

    @property
    def exit_date(self) -> date | None:
        return self.fills[-1].date if self.closed else None

    @property
    def open_quantity(self) -> float:
        return abs(sum(lot[0] for lot in self.lots))

    @property
    def open_cost(self) -> float | None:
        """未平仓部分的平均成本。"""
        return div(sum(abs(q) * p for q, p in self.lots), self.open_quantity)

    @property
    def avg_entry(self) -> float | None:
        return div(self.entry_cost, self.entered_quantity * self.multiplier)

    @property
    def avg_exit(self) -> float | None:
        return div(self.exit_value, self.exited_quantity * self.multiplier)

    @property
    def return_pct(self) -> float | None:
        return pct(div(self.realized_pnl, self.entry_cost))

    def holding_days(self, today: date) -> int:
        return ((self.exit_date or today) - self.entry_date).days

    @property
    def scaling(self) -> str:
        """加仓方式：每次加仓的价格和当时剩下的持仓均价比，比均价差（做多更低、做空更高）是摊低成本，比均价好是顺势加仓。"""
        entry_side = "buy" if self.direction == "long" else "sell"
        sign = 1 if self.direction == "long" else -1
        lots: deque = deque()  # 还拿着的批次 [数量, 价格]，平仓按先进先出
        against = with_trend = False
        for f in self.fills:
            if f.side == entry_side:
                if lots:
                    held = sum(q for q, _ in lots)
                    move = sign * (f.price / (sum(q * p for q, p in lots) / held) - 1)
                    against |= move < -SCALE_THRESHOLD
                    with_trend |= move > SCALE_THRESHOLD
                lots.append([f.quantity, f.price])
                continue
            remaining = f.quantity
            while remaining > EPSILON and lots:
                taken = min(remaining, lots[0][0])
                lots[0][0] -= taken
                remaining -= taken
                if lots[0][0] < EPSILON:
                    lots.popleft()
        if against and with_trend:
            return "摊低又加仓"
        return "摊低成本" if against else "顺势加仓" if with_trend else "一次建仓"

    @property
    def exit_style(self) -> str:
        """平仓分了几天、或者价格差 0.5% 以上就算分批平仓。"""
        exit_side = "sell" if self.direction == "long" else "buy"
        exits = [f for f in self.fills if f.side == exit_side]
        if not exits:
            return "未平仓"
        prices = [f.price for f in exits]
        spread = max(prices) / min(prices) - 1 if min(prices) > 0 else 0.0
        return "分批平仓" if len({f.date for f in exits}) > 1 or spread > SCALE_THRESHOLD else "一次平仓"

    def unrealized_pnl(self, last_price: float | None) -> float | None:
        if self.closed or last_price is None:
            return None
        sign = 1 if self.direction == "long" else -1
        return sum(abs(q) * (last_price - p) * sign for q, p in self.lots) * self.multiplier

    def _realize(self, day: date, value: float) -> None:
        self.realized_pnl += value
        self.realized_by_date[day] = self.realized_by_date.get(day, 0.0) + value


def execution_ids(executions: list[Execution]) -> list[str]:
    """去重用的指纹：同一笔成交不管导入几次都得到同一个 id。

    同一天同价同量的成交可能真的有好几笔，按它们在文件里出现的次序区分。
    """
    seen: Counter = Counter()
    ids = []
    for e in executions:
        key = f"{e.trade_date}|{e.action}|{e.symbol}|{e.quantity:g}|{e.price:g}|{e.amount}"
        seen[key] += 1
        ids.append(hashlib.sha1(f"{key}|{seen[key]}".encode()).hexdigest()[:16])
    return ids


def match_trades(executions: list[Execution]) -> list[Trade]:
    """按先进先出把成交配对成交易。一笔成交如果把多头直接卖成空头（或反过来），会拆成平仓和新开仓两部分。"""
    trades: list[Trade] = []
    by_symbol: dict[str, list[Execution]] = defaultdict(list)
    for e in sorted(executions, key=lambda e: (e.trade_date, e.sequence)):
        by_symbol[e.symbol].append(e)

    for symbol, fills in by_symbol.items():
        trade: Trade | None = None
        for e in fills:
            if e.side == SPLIT:
                if trade is not None:
                    trade.split(e.trade_date, e.quantity)
                continue
            if e.side == "close":
                # 到期、行权、指派：平掉现有仓位，最多平到 0；没有仓位（开仓记录不在导出范围里）就忽略
                position = sum(lot[0] for lot in trade.lots) if trade else 0.0
                remaining = -position if abs(position) <= e.quantity else -e.quantity * (1 if position > 0 else -1)
                side = "sell" if position > 0 else "buy"
            else:
                remaining = e.quantity if e.side == "buy" else -e.quantity
                side = e.side
            fee_per_share = e.fees / e.quantity if e.quantity else 0.0
            while abs(remaining) > EPSILON:
                position = sum(lot[0] for lot in trade.lots) if trade else 0.0
                if trade is None or abs(position) < EPSILON or (position > 0) == (remaining > 0):
                    # 开仓或加仓
                    if trade is None:
                        trade = Trade(symbol, "long" if remaining > 0 else "short", e.multiplier)
                        trades.append(trade)
                    quantity = abs(remaining)
                    trade.lots.append([remaining, e.price])
                    trade.entered_quantity += quantity
                    trade.entry_cost += quantity * e.price * e.multiplier
                    _add_fill(trade, e, side, quantity, fee_per_share)
                    remaining = 0.0
                    continue
                # 减仓或平仓：先平最早的批次
                lot = trade.lots[0]
                quantity = min(abs(remaining), abs(lot[0]))
                gain = (e.price - lot[1]) * quantity if lot[0] > 0 else (lot[1] - e.price) * quantity
                trade._realize(e.trade_date, gain * trade.multiplier)
                trade.exited_quantity += quantity
                trade.exit_value += quantity * e.price * trade.multiplier
                _add_fill(trade, e, side, quantity, fee_per_share)
                lot[0] += quantity if lot[0] < 0 else -quantity
                remaining += quantity if remaining < 0 else -quantity
                if abs(lot[0]) < EPSILON:
                    trade.lots.popleft()
                if not trade.lots:
                    trade = None  # 仓位归零，这笔交易结束；剩下的数量（如果有）会开一笔反方向的新交易
    return trades


def held_symbols(trades: list[Trade], today: date) -> list[str]:
    """持仓中的代码（期权是 OCC 代码），用来取最新价。已过到期日的期权拿不到行情，不取。"""
    return sorted({t.symbol for t in trades if not t.closed and not (t.option and t.option.expiry < today)})


def trade_ids(trades: list[Trade]) -> list[str]:
    """每笔交易的编号：代码-开仓日，同一个代码同一天开了几笔的，从第二笔起加 -2、-3。

    只要成交记录不变，编号就不变，交易笔记（trade_notes）用它对应到交易。match_trades 里同一个代码的交易按时间先后排列。
    """
    seen: Counter = Counter()
    ids = []
    for t in trades:
        key = f"{t.symbol}-{t.entry_date.isoformat()}"
        seen[key] += 1
        ids.append(key if seen[key] == 1 else f"{key}-{seen[key]}")
    return ids


# ---------- 开仓时的处境：用来看亏损之后的行为 ----------

def behavior(trades: list[Trade]) -> list[dict]:
    """每笔交易开仓时的处境，和 trades 一一对应：

    - previous_day：开仓前最近一个有平仓的日子（PREVIOUS_DAY_WINDOW 天内）的已实现盈亏，太久没交易为 None
    - streak：开仓之前（平仓日早于开仓日）的已平仓交易里，最近连续盈利几笔（正数）或连续亏损几笔（负数）
    - reentry_days：同一个标的（股票和它的期权算一起）上一笔亏损平仓后几天又进场，超过 REENTRY_DAYS 天为 None

    现金类 ETF（etfs.CASH_LIKE，ETF 资料里标了现金类的）不算：卖 SGOV 的几块钱盈亏不是「前一天亏损」，也不打断连胜连亏。
    仓位倍数（size_ratio）按占净值算，在 trade_tags.measure 里。

    嘉信导出没有成交时间，不同代码同一天里的先后分不清，所以前一天、连胜连亏都只看开仓日之前的日子。
    """
    daily = {date.fromisoformat(day): value for day, value in daily_pnl([t for t in trades if not t.cash_like])}
    days = sorted(daily)
    closed = sorted((t for t in trades if t.closed and not t.cash_like), key=lambda t: (t.exit_date, t.entry_date))
    exits = [t.exit_date for t in closed]
    order = {id(t): i for i, t in enumerate(trades)}
    by_underlying: dict[str, list[Trade]] = defaultdict(list)
    for t in closed:
        by_underlying[t.underlying].append(t)

    out = []
    for i, t in enumerate(trades):
        k = bisect_left(days, t.entry_date)
        previous = days[k - 1] if k and (t.entry_date - days[k - 1]).days <= PREVIOUS_DAY_WINDOW else None
        streak = 0
        for done in reversed(closed[:bisect_left(exits, t.entry_date)]):
            sign = 1 if done.realized_pnl > 0 else -1 if done.realized_pnl < 0 else 0
            if sign == 0 or (streak and (streak > 0) != (sign > 0)):
                break
            streak += sign
        reentry = None
        for done in [] if t.cash_like else by_underlying.get(t.underlying, []):
            # 同一天先平后开：同一个代码看 match_trades 里的先后；股票和期权之间分不清，算作先平后开
            earlier = done.exit_date < t.entry_date or (
                done.exit_date == t.entry_date and (done.symbol != t.symbol or order[id(done)] < i))
            if done is t or done.realized_pnl >= 0 or not earlier or done.entry_date > t.entry_date:
                continue
            gap = (t.entry_date - done.exit_date).days
            if gap <= REENTRY_DAYS and (reentry is None or gap < reentry):
                reentry = gap
        previous_pnl = daily[previous] if previous else None
        out.append({
            "previous_day": previous.isoformat() if previous else None,
            "previous_day_pnl": num(previous_pnl),
            "streak": streak,
            "reentry_days": reentry,
        })
    return out


# ---------- 交易计划、止损、R ----------

def plan_for(trade: Trade, plans: list | None) -> dict | None:
    """开仓时有效的交易计划（plans.Plan）：同一只、同方向（期权看押的是涨还是跌）、计划写在开仓日之前、开仓日没过有效期。
    几个都对得上时用最近写的。"""
    found = [p for p in plans or [] if trade_checks.code(p.symbol) == trade_checks.code(trade.underlying)
             and (p.side == "long") == trade.bullish and p.since < trade.entry_date
             and (p.until is None or trade.entry_date <= p.until)]
    if not found:
        return None
    p = max(found, key=lambda p: p.since)
    return {"id": p.id, "stop": p.stop, "target": p.target, "setup": p.setup, "risk_pct": p.risk_pct,
            "since": p.since.isoformat(), "until": p.until.isoformat() if p.until else None}


ASSIGNED = {"assigned": "被指派", "exchange or exercise": "行权"}


def assignment_links(trades: list[Trade], ids: list[str]) -> dict[str, dict]:
    """卖出看跌被指派（或者行权）接来的股票，和那张期权连成一个仓位看：股票那笔第一笔成交是 Assigned / Exchange or Exercise
    的，找同一天、同一标的被这样平掉的期权。返回 {交易编号: 关联}：股票那笔是 {"kind", "option_id"}，期权那笔是
    {"kind", "stock_id"}。合起来的盈亏页面上把两笔相加（pipeline.assignment_prices 已按收盘价分好账）。"""
    links: dict[str, dict] = {}
    closed_options = {}
    for i, t in enumerate(trades):
        option = t.option
        last = t.fills[-1] if t.fills else None
        if option and t.closed and last and last.action.lower() in ASSIGNED:
            closed_options.setdefault((option.underlying, last.date), []).append(i)
    for i, t in enumerate(trades):
        first = t.fills[0] if t.fills else None
        if t.option or not first or first.action.lower() not in ASSIGNED:
            continue
        for j in closed_options.get((t.underlying, first.date), []):
            if ids[j] in links:
                continue
            kind = ASSIGNED[first.action.lower()]
            links[ids[i]] = {"kind": kind, "option_id": ids[j]}
            links[ids[j]] = {"kind": kind, "stock_id": ids[i]}
            break
    return links


def first_entry(trade: Trade) -> tuple[float, float] | None:
    """首日开仓（开仓那天开仓方向的几笔成交）的均价和数量（券商记录的原样，不复权）。"""
    side = "buy" if trade.direction == "long" else "sell"
    fills = [f for f in trade.fills if f.side == side and f.date == trade.entry_date]
    quantity = sum(f.quantity for f in fills)
    return (sum(f.quantity * f.price for f in fills) / quantity, quantity) if quantity else None


def resolve_stop(view: dict) -> dict | None:
    """这笔的止损：笔记里写的、交易计划的失效价、下单前检查记的止损，按这个先后；都没有是 None。只给正股：期权的风险按
    权利金（买）或担保额（卖）算。打法的止损规则（财报前收盘价这类）要当时的价格，没有接进来。"""
    if view.get("asset") == "option":
        return None
    note, plan, check = view.get("note") or {}, view.get("plan") or {}, view.get("check") or {}
    for price, source in ((note.get("stop"), "笔记"), (plan.get("stop"), "交易计划"), (check.get("stop"), "下单前检查")):
        if isinstance(price, (int, float)) and price > 0:
            return {"price": float(price), "source": source}
    return None


def risk_multiples(view: dict) -> dict:
    """真正的 R（Van Tharp：盈亏 ÷ 开仓时定下的风险）：正股有写下的止损时，风险 = 首日开仓的数量 × |首日开仓均价 − 止损|，
    不被之后的加仓摊薄；买入期权的风险是首日付的权利金。另按同一个风险把 MAE、MFE 换成 R。没有止损的正股不算 R，看
    trade_context 的 unit_r（2×ATR 波动单位）。还没平仓的只算 MAE、MFE 这一侧（没有）。止损在开仓价错误一侧的写进 problems。"""
    first, quantity = view.get("first_price"), view.get("first_quantity")
    if not first or not quantity:
        return {}
    multiplier = view.get("multiplier") or 1
    if view.get("asset") == "option":
        if view.get("direction") != "long" or "pnl" not in view:
            return {}
        return {"r": num(view["pnl"] / (first * quantity * multiplier))}
    stop = (view.get("stop") or {}).get("price")
    if stop is None:
        return {}
    sign = 1 if view.get("direction") == "long" else -1
    per_share = sign * (first - stop)
    if per_share <= 0:
        return {"stop_problem": f"止损 {stop:g} 在首日开仓价 {first:g} 的{'上方' if sign > 0 else '下方'}，算不了 R"}
    out = {}
    if "pnl" in view and not view.get("open"):
        out["r"] = num(view["pnl"] / (quantity * per_share * multiplier))
    for key, name in (("mae_pct", "mae_r"), ("mfe_pct", "mfe_r")):
        if isinstance(view.get(key), (int, float)):
            out[name] = num(view[key] / 100 * first / per_share)
    return out


def disposition(trades: list[Trade], bars: dict[str, list], skip: set[str] | frozenset[str] = frozenset()) -> dict | None:
    """处置效应（Odean 1998）：每个卖过股票的日子，开盘时还拿着的每一笔正股交易算一次——当天卖了的按卖出均价和成本比，是
    「兑现的盈利」或「兑现的亏损」；没卖的按当天收盘价和成本比，是「账面盈利」或「账面亏损」。PGR = 兑现盈利 ÷ (兑现盈利 +
    账面盈利)，PLR 同理；PGR 明显大于 PLR 说明赚了急着卖、亏了拿着。差的标准误按 Odean 的公式（各次当成独立的，偏乐观）。

    只算正股（期权没有日线），不算当天开当天卖的（开盘时还没拿着）、现金类和 skip 里的（核心仓：长期拿着本来就不卖）。
    成本是那天开盘时还没平的批次的均价，持有期间拆过股的按比例换算。bars 是交易日志的单笔 K 线日线（实际成交价）。
    卖出的日子不到 10 个时是 None。"""
    closes = {u: {row[0]: row[4] for row in rows if row[4] is not None} for u, rows in bars.items()}
    eligible = [t for t in trades if t.option is None and not t.cash_like and t.underlying not in skip]
    exits = {id(t): ("sell" if t.direction == "long" else "buy") for t in eligible}
    sale_days = sorted({f.date for t in eligible for f in t.fills if f.side == exits[id(t)]})
    if len(sale_days) < 10:
        return None
    counts = {"rg": 0, "rl": 0, "pg": 0, "pl": 0}
    for day in sale_days:
        for t in eligible:
            if t.entry_date >= day or (t.closed and t.exit_date < day):
                continue
            # 那天开盘时还没平的批次，换成那天的口径：之后（含那天）生效的拆股，股数 × 比例、价格 ÷ 比例
            ratios = [(d, r) for d, r in t.splits if d <= day]
            scale = lambda when: math.prod(r for d, r in ratios if when < d)  # noqa: E731
            entry_side = "buy" if t.direction == "long" else "sell"
            lots: deque = deque()
            for f in t.fills:
                if f.date >= day:
                    break
                quantity = f.quantity * scale(f.date)
                if f.side == entry_side:
                    lots.append([quantity, f.price / scale(f.date)])
                    continue
                while quantity > EPSILON and lots:
                    taken = min(quantity, lots[0][0])
                    lots[0][0] -= taken
                    quantity -= taken
                    if lots[0][0] <= EPSILON:
                        lots.popleft()
            held = sum(q for q, _ in lots)
            if held <= EPSILON:
                continue
            cost = sum(q * p for q, p in lots) / held
            sign = 1 if t.direction == "long" else -1
            sold = [f for f in t.fills if f.date == day and f.side == exits[id(t)]]
            if sold:
                price = sum(f.quantity * f.price for f in sold) / sum(f.quantity for f in sold)
                kind = "rg" if sign * (price - cost) > 0 else "rl" if sign * (price - cost) < 0 else None
            else:
                close = closes.get(t.underlying, {}).get(day.isoformat())
                if close is None:
                    continue
                kind = "pg" if sign * (close - cost) > 0 else "pl" if sign * (close - cost) < 0 else None
            if kind:
                counts[kind] += 1
    gains, losses = counts["rg"] + counts["pg"], counts["rl"] + counts["pl"]
    if not gains or not losses:
        return None
    pgr, plr = counts["rg"] / gains, counts["rl"] / losses
    se = math.sqrt(pgr * (1 - pgr) / gains + plr * (1 - plr) / losses)
    return {**counts, "days": len(sale_days), "pgr": num(pgr * 100), "plr": num(plr * 100),
            "diff": num((pgr - plr) * 100), "t": num((pgr - plr) / se) if se else None}


def _add_fill(trade: Trade, e: Execution, side: str, quantity: float, fee_per_share: float) -> None:
    fee = fee_per_share * quantity
    if fee:
        trade.fees += fee
        trade._realize(e.trade_date, -fee)
    trade.fills.append(Fill(e.trade_date, side, quantity, e.price, e.action))


# ---------- 统计 ----------

def summarize(trades: list[Trade]) -> dict:
    """已平仓交易的整体表现。"""
    closed = [t for t in trades if t.closed]
    pnls = [t.realized_pnl for t in closed]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    curve = equity_curve(trades)
    return {
        "closed_trades": len(closed),
        "open_trades": len(trades) - len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": pct(div(len(wins), len(closed))),
        "total_pnl": num(sum(pnls)),
        "realized_pnl_all": num(curve[-1][1]) if curve else 0.0,
        "avg_win": num(mean(wins)) if wins else None,
        "avg_loss": num(mean(losses)) if losses else None,
        "payoff_ratio": num(div(mean(wins), -mean(losses))) if wins and losses else None,
        "profit_factor": num(div(sum(wins), -sum(losses))) if losses else None,
        "expectancy": num(mean(pnls)) if pnls else None,
        "avg_return_pct": num(mean(t.return_pct for t in closed if t.return_pct is not None)) if closed else None,
        "avg_hold_days_win": _avg_days([t for t in closed if t.realized_pnl > 0]),
        "avg_hold_days_loss": _avg_days([t for t in closed if t.realized_pnl < 0]),
        "largest_win": num(max(wins)) if wins else None,
        "largest_loss": num(min(losses)) if losses else None,
        "max_drawdown": num(_max_drawdown([value for _, value in curve])),
    }


def equity_curve(trades: list[Trade]) -> list[tuple[str, float]]:
    """按日累计的已实现盈亏（含尚未平完的交易里已经平掉的部分）。"""
    return [(day, round(total, 2)) for day, total in _cumulative(daily_pnl(trades))]


def daily_pnl(trades: list[Trade]) -> list[tuple[str, float]]:
    totals: dict[date, float] = defaultdict(float)
    for t in trades:
        for day, value in t.realized_by_date.items():
            totals[day] += value
    return [(day.isoformat(), round(value, 2)) for day, value in sorted(totals.items())]


def signal_before(signals: list[dict], day: date) -> dict | None:
    """day 之前（不含当天）最近的一条 AI 结论：当天收盘后才生成的结论，当天下单时还看不到。"""
    earlier = [s for s in signals if s["as_of"] < day.isoformat()]
    return max(earlier, key=lambda s: s["as_of"]) if earlier else None


def ai_relation(trade: Trade, signal: dict | None) -> str:
    """入场方向（期权看押的是涨还是跌）和当时 AI 对标的波段观点的关系。"""
    if signal is None:
        return "当时没有 AI 结论"
    stance = signal["swing_stance"]
    if stance == "中性":
        return "AI 当时中性"
    agrees = (stance == "偏多") == trade.bullish
    return "顺着 AI" if agrees else "逆着 AI"


def build_journal(
    executions: list[Execution],
    signals: list[dict],
    last_prices: dict[str, float],
    today: date,
    put_risk: dict | None = None,
    account_size: float | None = None,
    account: dict | None = None,
    context: dict | None = None,
    notes: dict | None = None,
    reviews: list[dict] | None = None,
    system_start: str | None = None,
    checks: list[dict] | None = None,
    plans: list | None = None,
    policy: Policy | None = None,
) -> dict:
    """交易日志页需要的全部数据。

    signals 是数据库里的 AI 结论（每条含 symbol、as_of、波段和中长线观点）；last_prices 是持仓的最新收盘价
    （期权按 OCC 代码）。期权的 AI 观点看的是标的股票。put_risk 是卖出看跌的风险，第一版没有。
    已平仓交易逐笔给出，胜率、日历、分组这些统计由页面按当前的筛选条件（时间、品种、方向、标的）计算，
    盈亏一律算在平仓那天；还没平完的交易单独放在 open_trades，带已实现和浮动盈亏，只在交易记录和每日复盘里列出，
    不进统计。account 是 account.account_view 算好的账户汇总（净值、收益率、出入金），放在「账户」页签；回撤占账户
    按它的逐日净值取每笔开仓那天的账户规模（journal_stats.account_sizes），没有逐日净值时才用 account_size（第一版不填
    的 [account] size）。

    context 是 trade_context.build_context 用行情算的每笔交易的进出场质量和入场时的环境（按交易编号），以及单笔
    K 线用的日线；notes 是 store.load_notes 读到的交易笔记；reviews 是存档的 AI 复盘；system_start 是
    开始使用的日期，对比页签用它分出上线前后；checks 是库里的下单前检查（trade_checks.load），每笔开仓配上那之前的
    检查（check），没读到时是 None，都不配。

    plans 是交易计划（plans.Plan），开仓时有效的那份配到交易上；policy 是账户规矩（违规的线：单只、杠杆 ETF、回撤、单笔风险、
    总风险），不给用默认值。每笔交易先配上笔记、交易计划、开仓前的下单前检查，定下止损和 R，再按 trade_tags 打标签
    （每个面一个值和违规清单），按账户算的几个（仓位、开仓风险、回撤……）用 account 里每天的净值，没有账户数据时是「算不出」。
    """
    policy = policy or Policy()
    trades = match_trades(executions)
    ids = trade_ids(trades)
    situations = behavior(trades)
    checked = trade_checks.attach(trades, checks)
    series = (account or {}).get("series")
    days = trade_tags.day_context(trades, ids, series)
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for s in signals:
        by_symbol[s["symbol"]].append(s)
    entry_signals = {id(t): signal_before(by_symbol.get(t.underlying, []), t.entry_date) for t in trades}
    measured = (context or {}).get("trades", {})
    noted = (notes or {}).get("trades", {})
    setups = (notes or {}).get("playbook", {})
    links = assignment_links(trades, ids)

    def details(i: int, t: Trade) -> dict:
        """编号、加减仓方式、开仓时的处境（含当天的处境、账户净值、交易计划和开仓前的下单前检查）、行情算出来的字段。"""
        view = {"id": ids[i], "scaling": t.scaling, "exit_style": t.exit_style, **situations[i], **days[i],
                **measured.get(ids[i], {})}
        started = first_entry(t)
        if started:
            view["first_price"], view["first_quantity"] = num(started[0], 4), num(started[1], 4)
        if t.cash_like:
            view["cash_like"] = True
        if checked[i] is not None:
            view["check"] = checked[i]
        plan = plan_for(t, plans)
        if plan:
            view["plan"] = plan
        if ids[i] in links:
            view["assignment"] = links[ids[i]]
        return view

    def finish(view: dict, raw_note: dict | None) -> dict:
        """配上笔记，定下止损和 R（risk_multiples）。标签等全部交易都齐了再打（trade_tags.measure 要跨交易算）。"""
        if raw_note is not None:
            view["note"] = annotate(view, raw_note)
        stop = resolve_stop(view)
        if stop:
            view["stop"] = stop
        view.update(risk_multiples(view))
        return view

    def trade_view(i: int, t: Trade) -> dict:
        """已平仓和持仓中的交易共用的字段：持仓中的天数算到今天，平均卖出价是已经平掉的那部分。"""
        return {
            **_instrument(t),
            "entry_date": t.entry_date.isoformat(),
            "days": t.holding_days(today),
            "quantity": num(t.entered_quantity, 4),
            "cost": num(t.entry_cost),  # 开仓金额（分批加仓累计），按仓位大小分组用
            "avg_entry": num(t.avg_entry),
            "avg_exit": num(t.avg_exit),
            "fees": num(t.fees),
            "fills": [[f.date.isoformat(), f.side, num(f.quantity, 4), num(f.price)] for f in t.fills],
            # 按日期记的已实现盈亏（卖出那天记平掉那部分的盈亏，手续费记在成交那天）：每日盈亏页签的「当天平仓」用
            "realized_by_day": [[day.isoformat(), num(value)] for day, value in sorted(t.realized_by_date.items())
                                if abs(value) >= 0.005],
            "ai": _signal_view(entry_signals[id(t)]),
            "relation": ai_relation(t, entry_signals[id(t)]),
            **details(i, t),
        }

    holding, warnings, held = [], [], []
    for i, t in enumerate(trades):
        if t.closed:
            continue
        option = t.option
        if option and option.expiry < today:
            warnings.append(f"{option.label} 已过到期日，但没有到期作废、行权或被指派的记录，仍按持仓显示。"
                            "嘉信导出交易历史时类型要选 All Transactions，才会包含这些记录")
        last = last_prices.get(t.symbol)
        unrealized = t.unrealized_pnl(last)
        view = {**trade_view(i, t), "open": True, "open_quantity": num(t.open_quantity, 4), "last": num(last),
                "realized": num(t.realized_pnl), "unrealized": num(unrealized)}
        holding.append(finish(view, noted.get(ids[i])))
        held.append(i)

    closed = sorted((i for i, t in enumerate(trades) if t.closed),
                    key=lambda i: (trades[i].exit_date, trades[i].entry_date), reverse=True)
    views = []
    for i in closed:
        t = trades[i]
        view = {**trade_view(i, t), "exit_date": t.exit_date.isoformat(), "pnl": num(t.realized_pnl),
                "return_pct": t.return_pct}
        views.append(finish(view, noted.get(ids[i])))
    by_id = {v["id"]: v for v in [*views, *holding]}
    for view in by_id.values():  # 被指派、行权连成的仓位：两笔合起来（还拿着的按浮动 + 已实现）
        link = view.get("assignment")
        other = by_id.get((link or {}).get("option_id") or (link or {}).get("stock_id") or "")
        if other is not None:
            total = lambda v: v["pnl"] if "pnl" in v else (v.get("realized") or 0) + (v.get("unrealized") or 0)  # noqa: E731
            link["combined_pnl"] = num(total(view) + total(other))
            link["open"] = bool(view.get("open") or other.get("open"))
    trade_tags.measure([*views, *holding], series, policy)
    for view in [*views, *holding]:
        view.update(trade_tags.tag(view, policy, setups=setups, series=series, system_start=system_start))
        # 盈亏占开仓时净值（%）：统计一律按它比，不按美元（账户陆续存钱、规模变化大，按美元加总后期的权重大十倍）；
        # 持仓中的按收盘价估值（已实现 + 浮动）
        equity = view.get("account_equity")
        total = view["pnl"] if "pnl" in view else (view.get("realized") or 0) + (view.get("unrealized") or 0)
        view["nav_pct"] = num(total / equity * 100, 4) if equity and not view.get("cash_like") else None

    positions = []
    for i, view in zip(held, holding):
        t = trades[i]
        latest = max(by_symbol[t.underlying], key=lambda s: s["as_of"]) if by_symbol.get(t.underlying) else None
        positions.append({
            **_instrument(t),
            "id": ids[i],
            "quantity": num(t.open_quantity, 4),
            "avg_cost": num(t.open_cost),
            "last": view["last"],
            "unrealized": view["unrealized"],
            "unrealized_pct": pct(div(view["unrealized"], (t.open_cost or 0) * t.open_quantity * t.multiplier)),
            "realized": num(t.realized_pnl),
            "entry_date": t.entry_date.isoformat(),
            "days": t.holding_days(today),
            "ai_now": _signal_view(latest),
            "violations": view["violations"],
            "note": view.get("note"),
        })
    summary = summarize(trades)
    summary["unrealized_pnl"] = num(sum(p["unrealized"] or 0 for p in positions))
    known = set(ids)
    note_warnings = list((notes or {}).get("errors", []))
    note_warnings += [f"笔记里的 {key} 找不到对应的交易（编号是 代码-开仓日，同一天第二笔起加 -2）"
                      for key in noted if key not in known]
    return {
        "as_of": today.isoformat(),
        "account_size": account_size,
        "account": account or {},
        "summary": summary,
        "positions": sorted(positions, key=lambda p: (p["underlying"], p["symbol"])),
        "put_risk": put_risk,
        "warnings": warnings,
        "trades": views,
        "open_trades": sorted(holding, key=lambda t: (t["entry_date"], t["symbol"]), reverse=True),
        "bars": (context or {}).get("bars", {}),
        "context_note": (context or {}).get("note"),
        "notes": {"path": (notes or {}).get("path"), "setups": (notes or {}).get("setups", {}),
                  "warnings": note_warnings},
        "reviews": reviews or [],
        "system_start": system_start,
        "checks_since": trade_checks.SINCE.isoformat() if checks is not None else None,  # 检查记录从哪天起才有
        "disposition": disposition(trades, (context or {}).get("bars", {}), set(policy.core)),
        # 仓位、开仓风险分档的线（按账户规矩），下单前检查给新的一笔归档要用同一套：[[上限（含，最后一档是 None）, 名字]]
        "tag_edges": {key: [[None if edge == math.inf else edge, name] for edge, name in edges(policy)]
                      for key, edges in (("size", trade_tags.size_edges), ("risk", trade_tags.risk_edges))},
        "executions": {
            "count": len([e for e in executions if e.side != SPLIT]),
            "first": min(e.trade_date for e in executions).isoformat() if executions else None,
            "last": max(e.trade_date for e in executions).isoformat() if executions else None,
        },
    }


def _instrument(trade: Trade) -> dict:
    """持仓和交易共用的品种信息。期权的价格是每股权利金，数量是张数。"""
    option = trade.option
    return {
        "symbol": trade.symbol,
        "label": option.label if option else trade.symbol,
        "underlying": trade.underlying,
        "asset": "option" if option else "stock",
        "direction": trade.direction,
        "strategy": trade.strategy,
        "multiplier": trade.multiplier,
    }


def _signal_view(signal: dict | None) -> dict | None:
    if signal is None:
        return None
    return {key: signal[key] for key in ("as_of", "swing_stance", "swing_confidence", "position_stance", "position_confidence")}


def _cumulative(rows: list[tuple[str, float]]) -> list[tuple[str, float]]:
    total, out = 0.0, []
    for day, value in rows:
        total += value
        out.append((day, total))
    return out


def _max_drawdown(values: list[float]) -> float:
    peak, worst = 0.0, 0.0
    for v in values:
        peak = max(peak, v)
        worst = min(worst, v - peak)
    return worst


def _avg_days(trades: list[Trade]) -> float | None:
    return num(mean(t.holding_days(t.exit_date) for t in trades), 1) if trades else None
