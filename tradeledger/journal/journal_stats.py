"""交易日志页的统计：胜率、盈亏比、分组、盈亏分布、账户收益和风险这些数字都在这里算，网站的 React 页面只负责显示。

重算交易日志时按不筛选算一份存起来（attach，store.save_journal）；页面上换了筛选（时间、品种、方向、标的……），接口用同一个
trade_stats 现算一份，不存（api.py）。

输入是 journal.build_journal 给的数据（交易是 dict）：已平仓的交易整笔算在平仓那天；持仓中的交易只在概览和交易记录里
列出，另在概览里按收盘估值标明，不进别的统计。

口径：
- 金额按美元照给；盈亏分布按占开仓时净值的百分比（nav_pct）：账户陆续存钱、规模变化大，按美元比会让后期交易的权重大十倍
求和按顺序逐个相加（不用 Python 3.12 起 sum 的补偿求和）。没有亏损时利润因子是无穷大，JSON 里写成 "inf"。

12-05 起只算概览、交易记录、分析、业绩要的：综合分、要点、每日盈亏、行为、输赢对比、对比和透视表、策略与复盘、蒙特卡洛、
滚动统计和月历都删了（docs/tradezella-replace.md 开头）。
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from . import performance, report

# 这份代码的印记，attach 时存下来。这个文件改过以后，上次重算存的统计是旧代码算的，字段可能和页面对不上，接口不用它、现算（api.py）
STATS_CODE = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]
INF = "inf"
RANGES = ("all", "ytd", "90", "30", "7", "custom")
ACCOUNT_RANGES = ("all", "ytd", "365", "90", "30")
FLOW_KINDS = {"deposit": "入金", "withdrawal": "出金", "dividend": "分红", "interest": "利息", "margin_interest": "融资利息",
              "tax": "税", "other": "其他", "fees": "手续费"}
RISK_MIN_DAYS = performance.MIN_DAYS  # 交易日少于这么多天不算风险指标；年化收益另要满 performance.ANNUAL_DAYS 天
WORST_DRAWDOWNS = 6
OCC = re.compile(r"^([A-Z0-9.]+?)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")
# 概览、交易记录以外的页签要的，各算一项（trade_stats 的 parts）：分析的分组模板、风险里的盈亏分布
PARTS = ("report", "distribution")


@dataclass(frozen=True)
class Filters:
    """页面顶部的筛选，作用于概览、交易记录、分析（业绩页签不受影响）。时间按平仓日。"""
    range: str = "all"   # RANGES 之一；custom 时用 start、end（含，空的一端不限）
    start: str = ""
    end: str = ""
    asset: str = ""      # stock / option
    direction: str = ""  # long / short：按开仓方向，卖出看跌是卖出开仓
    symbol: str = ""     # 标的，期权算在标的里
    status: str = ""     # closed 已平 / open 持仓中
    outcome: str = ""    # win 赚的 / loss 亏的 / flat 持平（持仓中的按已实现加浮动）
    hold_min: str = ""   # 持仓天数，含两端，空的一端不限
    hold_max: str = ""

    def __post_init__(self):
        if self.range not in RANGES:
            raise ValueError(f"时间范围只能是 {'、'.join(RANGES)}")


# ---------- 小工具 ----------

def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _sum(values) -> float:
    total = 0
    for v in values:
        total += v
    return total


def share(part, whole) -> float | None:
    return 100 * part / whole if whole else None


def growth(end, start) -> float | None:
    return (end / start - 1) * 100 if _is_num(end) and _is_num(start) and start else None


def quantile(values, q: float) -> float | None:
    v = sorted(x for x in values if _is_num(x))
    if not v:
        return None
    pos = (len(v) - 1) * q
    low = math.floor(pos)
    return v[low] + (v[min(low + 1, len(v) - 1)] - v[low]) * (pos - low)


def shift_day(day: str, n: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


def finite(x):
    """无穷大写成 "inf"（JSON 没有无穷大）。"""
    return INF if x == math.inf else x


def num(x, digits: int = 2) -> str:
    """1,234.56，和页面上的格式一样（四舍五入，正好一半时远离 0）；不是数字时是 —。"""
    if not _is_num(x):
        return "—"
    value = Decimal(x).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    return f"{abs(value) if value == 0 else value:,.{digits}f}"


def option_label(symbol: str) -> str:
    """OCC 期权代码 → "NVDA 2026-11-21 220 Call"，股票代码原样。"""
    found = OCC.match(symbol)
    if not found:
        return symbol
    strike = str(int(found[6]) / 1000).removesuffix(".0")
    return f"{found[1]} 20{found[2]}-{found[3]}-{found[4]} {strike} {'Call' if found[5] == 'C' else 'Put'}"


def nav_of(t: dict) -> float | None:
    """这笔盈亏占开仓时净值的百分比（journal 算好的 nav_pct）；开户头几天、没有账户数据时是 None。"""
    return t["nav_pct"] if _is_num(t.get("nav_pct")) else None


def grouped(items, key, value) -> list[dict]:
    """按 key(项) 分组（None 不算），value(项) 是这一项的盈亏：笔数、胜率、净盈亏、平均、利润因子。"""
    groups: dict = {}
    for item in items:
        name = key(item)
        if name is not None:
            groups.setdefault(name, []).append(item)
    rows = []
    for name, members in groups.items():
        values = [value(x) for x in members]
        profit, loss = _sum(v for v in values if v > 0), -_sum(v for v in values if v < 0)
        rows.append({"name": name, "count": len(values), "win_rate": share(len([v for v in values if v > 0]), len(values)),
                     "pnl": profit - loss, "avg": (profit - loss) / len(values),
                     "profit_factor": profit / loss if loss else math.inf if profit else None})
    return rows


# ---------- 筛选 ----------

def bounds(filters: Filters, end: str) -> tuple[str, str]:
    """筛选的起止日期（含），空字符串是不限。"""
    if filters.range == "custom":
        return filters.start, filters.end
    if filters.range == "ytd":
        return f"{end[:4]}-01-01", end
    if filters.range == "all":
        return "", ""
    return shift_day(end, 1 - int(filters.range)), end


def _picker(filters: Filters, end: str):
    start, stop = bounds(filters, end)
    hold_low = float(filters.hold_min) if filters.hold_min else None
    hold_high = float(filters.hold_max) if filters.hold_max else None

    def outcome_of(t: dict) -> str:
        total = t["pnl"] if "pnl" in t else (t.get("realized") or 0) + (t.get("unrealized") or 0)
        return "win" if total > 0 else "loss" if total < 0 else "flat"

    def more(t: dict) -> bool:
        """时间、品种、方向、标的以外的筛选。"""
        if filters.status and bool(t.get("open")) != (filters.status == "open"):
            return False
        if filters.outcome and outcome_of(t) != filters.outcome:
            return False
        if hold_low is not None or hold_high is not None:
            days = t.get("days")
            if not _is_num(days) or (hold_low is not None and days < hold_low) or (hold_high is not None and days > hold_high):
                return False
        return True

    def pick(t: dict, day: str) -> bool:
        return ((not start or day >= start) and (not stop or day <= stop)
                and (not filters.asset or t.get("asset") == filters.asset)
                and (not filters.direction or t.get("direction") == filters.direction)
                and (not filters.symbol or t.get("underlying") == filters.symbol)
                and more(t))
    return pick


# ---------- 交易的统计：概览、交易记录 ----------

def summary(trades: list[dict]) -> dict:
    """一组已平仓交易（平仓日新的在前）的整体表现：概览的四个数、对话的 get_trades 要的；days 是按平仓日的每天（旧的在前，
    带当天的交易），curve 是累计净盈亏。"""
    wins, losses = [t for t in trades if t["pnl"] > 0], [t for t in trades if t["pnl"] < 0]
    gross_profit, gross_loss = _sum(t["pnl"] for t in wins), -_sum(t["pnl"] for t in losses)
    net = gross_profit - gross_loss
    avg_win = gross_profit / len(wins) if wins else None
    avg_loss = -gross_loss / len(losses) if losses else None
    by_day: dict[str, list[dict]] = {}
    for t in trades:
        by_day.setdefault(t["exit_date"], []).append(t)
    days = [{"day": day, "trades": by_day[day], "pnl": _sum(t["pnl"] for t in by_day[day]),
             "nav": _sum(nav_of(t) or 0 for t in by_day[day])} for day in sorted(by_day)]
    total, curve = 0, []
    for d in days:
        total += d["pnl"]
        curve.append([d["day"], total])
    navs = [v for v in (nav_of(t) for t in trades) if v is not None]
    return {
        "count": len(trades), "wins": len(wins), "losses": len(losses), "flat": len(trades) - len(wins) - len(losses),
        "net": net, "gross_profit": gross_profit, "gross_loss": gross_loss, "fees": _sum(t.get("fees") or 0 for t in trades),
        "win_rate": share(len(wins), len(trades)), "avg_win": avg_win, "avg_loss": avg_loss,
        "payoff": avg_win / -avg_loss if avg_win is not None and avg_loss is not None else None,
        "profit_factor": gross_profit / gross_loss if gross_loss else math.inf if gross_profit else None,
        "nav": _sum(navs) if navs else None,
        "largest_win": max(wins, key=lambda t: t["pnl"], default=None),
        "largest_loss": min(losses, key=lambda t: t["pnl"], default=None),
        "days": days, "curve": curve,
    }


def _trade_ref(t: dict | None) -> dict | None:
    return None if t is None else {"id": t["id"], "label": t.get("label") or t["symbol"], "pnl": t["pnl"],
                                   "nav": nav_of(t), "exit_date": t["exit_date"]}


def _day_view(d: dict) -> dict:
    return {"day": d["day"], "pnl": d["pnl"], "nav": d["nav"]}


def open_view(opens: list[dict]) -> dict:
    """持仓中的交易按收盘价估值（已实现 + 浮动），只在概览上单列，不进胜率、期望这些。"""
    navs = [nav_of(t) for t in opens if not t.get("cash_like")]
    return {"count": len([t for t in opens if not t.get("cash_like")]),
            "pnl": _sum((t.get("realized") or 0) + (t.get("unrealized") or 0) for t in opens if not t.get("cash_like")),
            "nav": _sum(v for v in navs if v is not None)}


def trade_stats(data: dict, filters: Filters = Filters(), parts: tuple[str, ...] = PARTS) -> dict:
    """交易日志页要显示的数字：按 filters 筛出的已平仓交易算。

    概览、交易记录的总是有：trade_ids 是筛出的已平仓交易（平仓日新的在前）；open_ids 是列出的持仓中交易（当作截至今天
    还没平，时间范围包含今天才列出）。分析要的各一项（parts 里的，PARTS 是全部）。
    """
    end = data["as_of"]
    trades, opens = data.get("trades") or [], data.get("open_trades") or []
    pick = _picker(filters, end)
    closed = [t for t in trades if pick(t, t["exit_date"])]
    s = summary(closed)
    out = {
        "filters": asdict(filters), "bounds": list(bounds(filters, end)), "end": end,
        "first": min([trades[-1]["exit_date"] if trades else end, *(t["entry_date"] for t in opens)]),
        "underlyings": sorted({t["underlying"] for t in [*trades, *opens]}),
        "trade_ids": [t["id"] for t in closed],
        "open_ids": [t["id"] for t in opens if pick(t, end)],
        "summary": {
            **{k: finite(v) for k, v in s.items() if k not in ("days", "curve", "largest_win", "largest_loss")},
            "largest_win": _trade_ref(s["largest_win"]), "largest_loss": _trade_ref(s["largest_loss"]),
            "open": open_view([t for t in opens if pick(t, end)]),
        },
        "days": [_day_view(d) for d in s["days"]],
        "curve": s["curve"],
    }
    builders = {
        "report": lambda: report.report_part(closed),
        "distribution": lambda: distribution_part(s, closed),
    }
    for part in parts:
        out[part] = builders[part]()
    return out


# ---------- 风险里的盈亏分布 ----------

def average(values) -> float | None:
    v = [x for x in values if _is_num(x)]
    return _sum(v) / len(v) if v else None


def median(values) -> float | None:
    return quantile(values, 0.5)


def nice_step(span: float) -> float:
    """刻度间隔：约分成 4 段，取 1、2、5、10 乘 10 的整数次方。"""
    raw = span / 4
    magnitude = 10 ** math.floor(math.log10(raw or 1))
    ratio = raw / magnitude
    return (1 if ratio < 1.5 else 2 if ratio < 3 else 5 if ratio < 7 else 10) * magnitude


def histogram(values, width: float, low: float, high: float) -> dict:
    """直方图：按 width 分档，low、high 以外的并进两端的档。"""
    start = math.floor(low / width) * width
    count = max(1, math.ceil((high - start) / width))
    bins = [{"low": start + i * width, "high": start + (i + 1) * width, "n": 0} for i in range(count)]
    numbers = [v for v in values if _is_num(v)]
    for v in numbers:
        bins[min(count - 1, max(0, math.floor((v - start) / width)))]["n"] += 1
    return {"start": start, "width": width, "bins": bins, "total": len(numbers)}


def distribution_part(s: dict, trades: list[dict]) -> dict:
    """每笔盈亏占净值的分布，和去掉最好、最差几笔以后的合计：结果是不是靠一两笔撑着、被一两笔拖垮。"""
    symbols = sorted(grouped(trades, lambda t: t["underlying"], lambda t: t["pnl"]), key=lambda r: r["pnl"], reverse=True)
    navs = [v for v in (nav_of(t) for t in trades) if v is not None]
    ranked = sorted(navs, reverse=True)
    spread = max(abs(quantile(navs, 0.02) or 0), abs(quantile(navs, 0.98) or 0), 0.1)
    width = nice_step(spread * 2 / 2.5) / 4

    def without(drop: int) -> dict:  # drop > 0 去掉最差的几笔，< 0 去掉最好的
        kept = ranked[:-drop] if drop > 0 else ranked[-drop:]
        profit, loss = _sum(x for x in kept if x > 0), -_sum(x for x in kept if x < 0)
        return {"drop": drop, "nav": profit - loss, "profit_factor": finite(profit / loss if loss else math.inf)}

    gross_profit, gross_loss = _sum(x for x in navs if x > 0), -_sum(x for x in navs if x < 0)
    best_day = max((d["nav"] for d in s["days"]), default=0)
    return {
        "histogram": histogram(navs, width, -spread, spread),
        "median": median(navs), "mean": average(navs),
        "top10": share(_sum(x for x in ranked[:10] if x > 0), gross_profit),
        "bottom10": share(-_sum(x for x in ranked[-10:] if x < 0), gross_loss),
        "without": [without(n) for n in (0, 1, 5, 10, -1, -5, -10) if abs(n) < len(navs)],
        "best_day": share(best_day, gross_profit),
        "top3_symbols": share(_sum(r["pnl"] for r in symbols[:3]), abs(s["net"])),
    }


# ---------- 账户：净值、收益率、风险、回撤、敞口、资金流水、对比基准（不受顶部筛选影响，有自己的时间范围） ----------

SERIES_FIELDS = ("day", "equity", "cash", "deposits", "flow", "pnl", "index", "bench", "shadow", "long", "short", "count", "rf")


def _benchmarks(account: dict, series: list[dict]) -> list[dict]:
    """对比基准（SPY）每天收盘的指数，和 series 一天对一天，第一天 = 1。取不到基准时是空的。"""
    closes = [p["bench"] for p in series]
    if not closes or not _is_num(closes[0]) or not closes[0]:
        return []
    name = account.get("benchmark") or "SPY"
    return [{"key": name, "name": name, "weights": {name: 1.0}, "missing": [],
             "index": [c / closes[0] if _is_num(c) else None for c in closes]}]


def _period(series: list[dict], key: str) -> dict:
    """选中的时间范围 → 区间。区间第一天的前一个交易日收盘是起点；"全部"从第一个交易日收盘算起，净值指数的起点是 1
    （开户前），累计盈亏的起点是 0。start 是起点在逐日数据里的位置。"""
    end = series[-1]["day"]
    since = "" if key == "all" else f"{end[:4]}-01-01" if key == "ytd" else shift_day(end, 1 - int(key))
    found = next((i for i, p in enumerate(series) if p["day"] >= since), -1)
    start = max(0, found - 1)
    points = series[start:]
    base, last = points[0], points[-1]
    whole = found <= 0
    index0 = 1 if whole else base["index"]
    profit0 = 0 if whole else base["equity"] - base["deposits"]
    days = points if whole else points[1:]  # 区间内的交易日（不含起点那天）
    peak, peak_day, worst, worst_from, worst_to = index0, base["day"], 0, None, None
    for p in points:
        if p["index"] > peak:
            peak, peak_day = p["index"], p["day"]
        dd = (p["index"] / peak - 1) * 100
        if dd < worst:
            worst, worst_from, worst_to = dd, peak_day, p["day"]
    value, flows, length = _cashflows(points, whole)
    return {
        "start": start, "all": whole, "from": series[0]["day"] if whole else (days[0]["day"] if days else base["day"]),
        "to": last["day"], "trading_days": len(points) if whole else len(points) - 1,
        "ret": growth(last["index"], index0),
        "mwr": _pct(performance.money_weighted(value, flows, last["equity"], length)),
        "pnl": last["equity"] - last["deposits"] - profit0, "flow": _sum(p["flow"] for p in days),
        "drawdown": worst, "drawdown_from": worst_from, "drawdown_to": worst_to,
        "account_curve": [growth(p["index"], index0) for p in points],
        "_points": points,
    }


def _pct(x: float | None) -> float | None:
    return None if x is None else x * 100


def _cashflows(points: list[dict], whole: bool) -> tuple[float, list[tuple[int, float]], int]:
    """区间的资金：起点的钱（「全部」是开户那天的出入金，否则是起点那天收盘的净值）、之后每天的出入金 [(离起点的日历日, 金额)]、
    整段的日历日数。资金加权收益、同样出入金买基准都按它算。"""
    first = date.fromisoformat(points[0]["day"])
    value = (points[0]["flow"] or 0.0) if whole else points[0]["equity"]
    flows = [((date.fromisoformat(p["day"]) - first).days, p["flow"]) for p in points[1:] if p["flow"]]
    return value, flows, (date.fromisoformat(points[-1]["day"]) - first).days


def _versus(points: list[dict], whole: bool, ret: float | None, index: list, bench: dict) -> dict:
    """区间里账户对基准：基准的收益和最大回撤、几何超额，以及「同样的出入金都买它」的期末市值、盈亏、和账户差多少、资金加权
    收益。index 是基准从区间起点起每天的指数。"""
    bench_ret = growth(index[-1], index[0]) if _is_num(index[-1]) and _is_num(index[0]) else None
    value, flows, length = _cashflows(points, whole)
    shadow = None
    if all(_is_num(x) for x in index):
        shadow = performance.same_flows(index, [p["flow"] or 0.0 for p in points], 0, value)[-1]
    invested = value + _sum(a for _, a in flows)
    return {
        "key": bench["key"], "name": bench["name"], "ret": bench_ret,
        "excess": performance.geometric_excess(ret, bench_ret),
        "drawdown": performance.max_drawdown([x for x in index if _is_num(x)]),
        "shadow_end": shadow, "shadow_pnl": shadow - invested if shadow is not None else None,
        "gap": points[-1]["equity"] - shadow if shadow is not None else None,
        "shadow_mwr": _pct(performance.money_weighted(value, flows, shadow, length)) if shadow is not None else None,
    }


def _risk(points: list[dict], drawdown: float, riskfree: list[float]) -> dict | None:
    """年化波动、夏普（带 95% 区间）、索提诺、最差的一天；满一年（performance.ANNUAL_DAYS 个交易日）的另给年化收益和
    卡玛比率。交易日不到 RISK_MIN_DAYS 天时是 None。riskfree 是从区间起点起每天的无风险收益（performance.riskfree_daily）。"""
    rows = [(p["index"] / q["index"] - 1, f) for q, p, f in zip(points, points[1:], riskfree[1:]) if q["index"]]
    if len(rows) < RISK_MIN_DAYS:
        return None
    mean = lambda xs: _sum(xs) / len(xs)  # noqa: E731

    def sd(xs):
        m = mean(xs)
        return math.sqrt(_sum((x - m) ** 2 for x in xs) / (len(xs) - 1))

    r, excess = [x for x, _ in rows], [x - f for x, f in rows]
    n = len(rows)
    annual = ((points[-1]["index"] / points[0]["index"]) ** (performance.ANNUAL_DAYS / n) - 1) * 100 \
        if n >= performance.ANNUAL_DAYS else None
    downside = math.sqrt(mean([min(0, x) ** 2 for x in excess]))
    sharpe = performance.sharpe(excess) or {}
    return {
        "days": n, "annual": annual, "volatility": sd(r) * math.sqrt(performance.ANNUAL_DAYS) * 100,
        "sharpe": sharpe.get("value"), "sharpe_low": sharpe.get("low"), "sharpe_high": sharpe.get("high"),
        "sortino": mean(excess) / downside * math.sqrt(performance.ANNUAL_DAYS) if downside else None,
        "calmar": annual / -drawdown if annual is not None and drawdown else None,
        "worst_day": min(r) * 100, "worst_5pct": quantile(r, 0.05) * 100,
    }


def _drawdowns(points: list[dict]) -> dict:
    """水下曲线（净值指数离此前最高点的距离）和最深的几次回撤；天数是交易日。"""
    peak, peak_day, peak_i, current = points[0]["index"], points[0]["day"], 0, None
    episodes, underwater = [], []
    for i, p in enumerate(points):
        if p["index"] >= peak:
            if current:
                episodes.append({**current, "recovered": p["day"], "recover_days": i - current["trough_i"]})
                current = None
            peak, peak_day, peak_i = p["index"], p["day"], i
            underwater.append([p["day"], 0])
            continue
        depth = (p["index"] / peak - 1) * 100
        underwater.append([p["day"], depth])
        if not current:
            current = {"peak": peak_day, "peak_i": peak_i, "trough": p["day"], "trough_i": i, "depth": depth}
        elif depth < current["depth"]:
            current.update(trough=p["day"], trough_i=i, depth=depth)
    if current:
        episodes.append(current)
    worst = sorted(episodes, key=lambda e: e["depth"])[:WORST_DRAWDOWNS]
    return {"underwater": underwater, "worst": [
        {"peak": e["peak"], "trough": e["trough"], "depth": e["depth"], "down_days": e["trough_i"] - e["peak_i"],
         "recovered": e.get("recovered"), "recover_days": e.get("recover_days")} for e in worst]}


def _flows(account: dict, start: str, end: str) -> dict:
    """区间里的资金流水：各类合计（手续费已经算在每笔成交里，这里只是汇总出来看）和逐笔明细（新的在前，不含手续费）。"""
    inside = lambda day: start <= day <= end  # noqa: E731
    flows = [f for f in account.get("flows") or [] if inside(f[0])]
    fees = [f for f in account.get("fees") or [] if inside(f[0])]
    totals = []
    for kind, name in FLOW_KINDS.items():
        items = [value for _, value in fees] if kind == "fees" else [f[4] for f in flows if f[1] == kind]
        if items:
            totals.append({"kind": kind, "name": name, "count": len(items), "total": _sum(items)})
    return {"totals": totals, "items": [{"day": day, "kind": kind, "name": FLOW_KINDS.get(kind, kind), "action": action,
                                         "symbol": symbol, "value": value} for day, kind, action, symbol, value in reversed(flows)]}


def _period_table(series: list[dict], unit: str, benches: list[dict]) -> list[dict]:
    """按月 / 按年（新的在前）：每段末的净值指数比上一段末，第一段从第一个交易日收盘算起（和"全部"的口径一致）；
    versus 是每组基准同一段的收益和几何超额。"""
    width = 7 if unit == "month" else 4
    groups: list[tuple[str, list[int]]] = []
    for i, p in enumerate(series):
        if not groups or groups[-1][0] != p["day"][:width]:
            groups.append((p["day"][:width], []))
        groups[-1][1].append(i)
    rows = []
    for g, (name, positions) in enumerate(groups):
        end, before = positions[-1], groups[g - 1][1][-1] if g else None
        ret = growth(series[end]["index"], series[before]["index"] if before is not None else 1)
        versus = {}
        for b in benches:
            low, high = b["index"][before if before is not None else 0], b["index"][end]
            bench = growth(high, low) if _is_num(low) and _is_num(high) else None
            versus[b["key"]] = {"ret": bench, "excess": performance.geometric_excess(ret, bench)}
        points = [series[i] for i in positions]
        rows.append({"name": name, "ret": ret, "versus": versus,
                     "pnl": _sum(p["pnl"] for p in points), "flow": _sum(p["flow"] for p in points), "equity": points[-1]["equity"]})
    return rows[::-1]


def _notices(account: dict) -> dict:
    """会影响账户数字的提醒（记录有缺口）放最上面；导出不是最新、估算了哪些持仓之类的写成一行小字
    （docs/ui.md 第 13 节：导出截至哪天是隔几天就有的，不当警示）。"""
    coverage, estimated = account.get("coverage") or {}, account.get("estimated") or {}
    warnings = list(account.get("warnings") or [])
    for start, end in coverage.get("gaps") or []:
        warnings.append(f"{start} – {end} 未被任何一份 JSON 导出覆盖。期间如有成交或出入金，现金和持仓会算错：请从嘉信导出这段时间的"
                        "交易历史，在「设置」页签导入。")
    notes = []
    if coverage.get("to") and coverage["to"] < (account.get("as_of") or ""):
        notes.append(f"导出的交易历史截至 {coverage['to']}，之后的成交和出入金未计入，近几日净值按当时持仓估算。")
    if estimated.get("days"):
        symbols = estimated.get("symbols") or []
        notes.append(f"{estimated['days']} 个交易日有持仓无收盘价，按最近一次成交价估算："
                     f"{'、'.join(option_label(s) for s in symbols[:8])}{f' 等 {len(symbols)} 个' if len(symbols) > 8 else ''}。")
    if coverage.get("csv_files"):
        notes.append(f"有 {coverage['csv_files']} 份 CSV 导出：CSV 不含起止日期，无法检查缺口，建议改用 JSON 导出。")
    return {"warnings": warnings, "notes": notes}


def account_view(account: dict) -> dict | None:
    """账户页签要显示的数字（account.account_view 算好的逐日净值 → 各档时间范围的收益、风险、回撤、资金流水，按月按年的
    收益，资产构成）。series 是逐日数据（图用，各档范围从 ranges[*].start 起截）；还没有账户数据时是 None。"""
    rows = account.get("series") or []
    if not rows:
        return None
    series = [dict(zip(SERIES_FIELDS, row)) for row in rows]
    last, previous = series[-1], series[-2] if len(series) > 1 else None
    benches = _benchmarks(account, series)
    riskfree = performance.riskfree_daily([date.fromisoformat(p["day"]) for p in series], [p["rf"] for p in series])
    ranges = {}
    for key in ACCOUNT_RANGES:
        period = _period(series, key)
        points, start = period.pop("_points"), period["start"]
        ranges[key] = {**period, "risk": _risk(points, period["drawdown"], riskfree[start:]),
                       "versus": [_versus(points, period["all"], period["ret"], b["index"][start:], b) for b in benches],
                       **_drawdowns(points), "flows": _flows(account, period["from"], period["to"])}
    holdings = [{"name": p.get("label") or p["symbol"], "estimated": p.get("source") == "fill", "asset": p.get("asset"),
                 "quantity": p.get("quantity"), "price": p.get("price"), "value": p.get("value"),
                 "share": share(p.get("value"), last["equity"])} for p in account.get("positions") or []]
    holdings.append({"name": "现金", "estimated": False, "asset": None, "quantity": None, "price": None, "value": last["cash"],
                     "share": share(last["cash"], last["equity"])})
    return {
        "benchmark": account.get("benchmark") or "SPY",
        # 对比基准（SPY，每天收盘的指数，第一天 = 1，页面按选中的范围从 start 起截）；没取到是空的
        "benchmarks": [{k: b[k] for k in ("key", "name", "weights", "missing", "index")} for b in benches],
        "series": {key: [p[key] for p in series]
                   for key in ("day", "equity", "deposits", "flow", "pnl", "shadow", "long", "short", "count")}
        | {"exposure": [share(p["long"] - p["short"], p["equity"]) if _is_num(p["long"]) else None for p in series]},
        "last": {"day": last["day"], "equity": last["equity"], "cash": last["cash"], "invested": last["equity"] - last["cash"],
                 "deposits": last["deposits"], "pnl": last["pnl"],
                 "change": growth(last["index"], previous["index"]) if previous else None},
        "ranges": ranges,
        "months": _period_table(series, "month", benches), "years": _period_table(series, "year", benches),
        "holdings": holdings, "notices": _notices(account),
        "splits": account.get("splits") or [],
    }


def attach(data: dict) -> dict:
    """交易日志的数据加上不筛选的统计（stats）和账户页签的数字（account_view），存之前调用。"""
    return {**data, "stats": trade_stats(data), "account_view": account_view(data.get("account") or {}), "stats_code": STATS_CODE}
