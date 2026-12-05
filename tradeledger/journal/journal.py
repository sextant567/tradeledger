"""交易日志：把券商成交记录按先进先出配对成一笔笔完整的交易，算盈亏和统计。

一笔"交易"从仓位由 0 变成非 0 开始，到仓位回到 0 结束，中间的加仓、减仓都算在里面。
股票（含零股）和期权都支持：期权按合约（OCC 代码）单独配对，盈亏乘以合约乘数；到期作废、行权、
被指派都按 0 价平掉期权，行权或指派得到的股票是另一笔股票成交。
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, datetime
from statistics import mean

from . import trade_tags
from .etfs import CASH_LIKE
from .util import div, num, pct

EPSILON = 1e-9
# 加仓价比当时的持仓均价差 0.5% 以上才算摊低或顺势加仓：同一个价位附近的几笔成交多半是一张单子分批成交
SCALE_THRESHOLD = 0.005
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
    sequence: int = 0  # 成交的先后（期货是月结单的单号）
    fees: float = 0.0  # 摊到这一部分的手续费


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
    def entry_style(self) -> str:
        """开仓分了几天、或者价格差 0.5% 以上就算分批建仓。"""
        entry_side = "buy" if self.direction == "long" else "sell"
        return _batches([f for f in self.fills if f.side == entry_side], "分批建仓", "一次建仓")

    @property
    def exit_style(self) -> str:
        """平仓分了几天、或者价格差 0.5% 以上就算分批平仓。"""
        exit_side = "sell" if self.direction == "long" else "buy"
        exits = [f for f in self.fills if f.side == exit_side]
        return _batches(exits, "分批平仓", "一次平仓") if exits else "未平仓"

    def unrealized_pnl(self, last_price: float | None) -> float | None:
        if self.closed or last_price is None:
            return None
        sign = 1 if self.direction == "long" else -1
        return sum(abs(q) * (last_price - p) * sign for q, p in self.lots) * self.multiplier

    def _realize(self, day: date, value: float) -> None:
        self.realized_pnl += value
        self.realized_by_date[day] = self.realized_by_date.get(day, 0.0) + value


def _batches(fills: list[Fill], many: str, one: str) -> str:
    prices = [f.price for f in fills]
    spread = max(prices) / min(prices) - 1 if min(prices) > 0 else 0.0
    return many if len({f.date for f in fills}) > 1 or spread > SCALE_THRESHOLD else one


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

    只要成交记录不变，编号就不变，页面的地址用它找到交易。match_trades 里同一个代码的交易按时间先后排列。
    """
    seen: Counter = Counter()
    ids = []
    for t in trades:
        key = f"{t.symbol}-{t.entry_date.isoformat()}"
        seen[key] += 1
        ids.append(key if seen[key] == 1 else f"{key}-{seen[key]}")
    return ids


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


def _add_fill(trade: Trade, e: Execution, side: str, quantity: float, fee_per_share: float) -> None:
    fee = fee_per_share * quantity
    if fee:
        trade.fees += fee
        trade._realize(e.trade_date, -fee)
    trade.fills.append(Fill(e.trade_date, side, quantity, e.price, e.action, e.sequence, fee))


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
    account: dict | None = None,
    context: dict | None = None,
) -> dict:
    """交易日志页需要的全部数据。

    signals 是数据库里的 AI 结论（每条含 symbol、as_of、波段和中长线观点）；last_prices 是持仓的最新收盘价
    （期权按 OCC 代码）。期权的 AI 观点看的是标的股票。put_risk 是卖出看跌的风险，第一版没有。
    已平仓交易逐笔给出，胜率、分组这些统计由页面按当前的筛选条件（时间、品种、方向、标的）计算，
    盈亏一律算在平仓那天；还没平完的交易单独放在 open_trades，带已实现和浮动盈亏，只在概览和交易记录里列出，
    不进统计。account 是 account.account_view 算好的账户汇总（净值、收益率、出入金），放在「业绩」页签。

    context 是 trade_context.gather 取的每笔交易标的的类别（按交易编号）和取行情的说明。每笔交易按 trade_tags 分进
    品种和方向、仓位两组；仓位按开仓时的净值（account 里每天的净值）算，没有账户数据时是「无法计算」。
    """
    trades = match_trades(executions)
    ids = trade_ids(trades)
    equity_at = trade_tags.equity_lookup((account or {}).get("series"))
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for s in signals:
        by_symbol[s["symbol"]].append(s)
    entry_signals = {id(t): signal_before(by_symbol.get(t.underlying, []), t.entry_date) for t in trades}
    measured = (context or {}).get("trades", {})
    links = assignment_links(trades, ids)

    def details(i: int, t: Trade) -> dict:
        """编号、加减仓方式、开仓时的账户净值、行情算出来的字段。"""
        view = {"id": ids[i], "scaling": t.scaling, "entry_style": t.entry_style, "exit_style": t.exit_style,
                "account_equity": equity_at(t.entry_date.isoformat()), **measured.get(ids[i], {})}
        if t.cash_like:
            view["cash_like"] = True
        if ids[i] in links:
            view["assignment"] = links[ids[i]]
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
                            "嘉信导出交易历史时类型需选 All Transactions 才包含这些记录")
        last = last_prices.get(t.symbol)
        unrealized = t.unrealized_pnl(last)
        view = {**trade_view(i, t), "open": True, "open_quantity": num(t.open_quantity, 4), "last": num(last),
                "realized": num(t.realized_pnl), "unrealized": num(unrealized)}
        holding.append(view)
        held.append(i)

    closed = sorted((i for i, t in enumerate(trades) if t.closed),
                    key=lambda i: (trades[i].exit_date, trades[i].entry_date), reverse=True)
    views = []
    for i in closed:
        t = trades[i]
        view = {**trade_view(i, t), "exit_date": t.exit_date.isoformat(), "pnl": num(t.realized_pnl),
                "return_pct": t.return_pct}
        views.append(view)
    by_id = {v["id"]: v for v in [*views, *holding]}
    for view in by_id.values():  # 被指派、行权连成的仓位：两笔合起来（还拿着的按浮动 + 已实现）
        link = view.get("assignment")
        other = by_id.get((link or {}).get("option_id") or (link or {}).get("stock_id") or "")
        if other is not None:
            total = lambda v: v["pnl"] if "pnl" in v else (v.get("realized") or 0) + (v.get("unrealized") or 0)  # noqa: E731
            link["combined_pnl"] = num(total(view) + total(other))
            link["open"] = bool(view.get("open") or other.get("open"))
    for view in [*views, *holding]:
        view.update(trade_tags.tag(view))
        # 盈亏占开仓时净值（%）：统计一律按它比，不按美元（账户陆续存钱、规模变化大，按美元加总后期的权重大十倍）；
        # 持仓中的按收盘价估值（已实现 + 浮动）
        equity = view.get("account_equity")
        total = view["pnl"] if "pnl" in view else (view.get("realized") or 0) + (view.get("unrealized") or 0)
        view["nav_pct"] = num(total / equity * 100, 4) if equity and not view.get("cash_like") else None
        view["gross_pnl"] = num(total + (view.get("fees") or 0))
        if view.get("open"):  # 已平仓的 return_pct 上面给了；持仓中的按收盘估值
            view["return_pct"] = pct(div(total, view.get("cost")))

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
        })
    summary = summarize(trades)
    summary["unrealized_pnl"] = num(sum(p["unrealized"] or 0 for p in positions))
    return {
        "as_of": today.isoformat(),
        "account": account or {},
        "summary": summary,
        "positions": sorted(positions, key=lambda p: (p["underlying"], p["symbol"])),
        "put_risk": put_risk,
        "warnings": warnings,
        "trades": views,
        "open_trades": sorted(holding, key=lambda t: (t["entry_date"], t["symbol"]), reverse=True),
        "context_note": (context or {}).get("note"),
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
