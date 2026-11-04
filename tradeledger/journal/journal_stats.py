"""交易日志页的统计：胜率、期望、要点、每日盈亏、账户收益和风险这些数字都在这里算，网站的 React 页面只负责显示。

重算交易日志时按不筛选算一份存起来（attach，store.save_journal）；页面上换了筛选（时间、品种、方向、标的），接口用同一个
trade_stats 现算一份，不存（api.py）。

输入是 journal.build_journal 给的数据（交易是 dict）：已平仓的交易整笔算在平仓那天；持仓中的交易只在交易记录和
每日复盘里列出，另在概览里按收盘估值标明，不进别的统计。

口径：
- 比较一律按占开仓时净值的百分比（nav_pct），不按美元：账户陆续存钱、规模变化大，按美元加总会让后期交易的权重大十倍
- 每组都给每笔平均占净值的 95% 区间：交易之间不独立（同一周、同一只、同一种行情），按开仓那一周整块重抽（stats.block_bootstrap_ci）
- 一组和其余的差，t 值按开仓那一周聚类（stats.cluster_diff）；同一张表里几组一起比，按 Benjamini–Hochberg 校正（q 值），
  「要点」里只写校正后显著的比较，描述性的（盈亏比、最大一笔亏损）照写
- 回撤按占净值累加；蒙特卡洛按交易日分块重抽每天的盈亏占净值
求和按顺序逐个相加（不用 Python 3.12 起 sum 的补偿求和）。没有亏损时利润因子是无穷大，JSON 里写成 "inf"。
"""
from __future__ import annotations

import math
import re
from bisect import bisect_left
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import numpy as np

from . import macro_events, performance, stats
from .etfs import CASH_LIKE
from .trade_tags import FACETS, VIOLATIONS

INF = "inf"
RANGES = ("all", "ytd", "90", "30", "7", "custom")
ACCOUNT_RANGES = ("all", "ytd", "365", "90", "30")
DIRECTION = {"long": "做多", "short": "做空"}
BUSY_DAY = 10  # 平仓超过这么多笔的日子算"交易多的日子"
# 开仓当天账户一共开了几笔，含上限
DAY_ENTRY_BUCKETS = [("1–3 笔", 3), ("4–7 笔", 7), ("8–15 笔", 15), ("16 笔以上", math.inf)]
FLOW_KINDS = {"deposit": "入金", "withdrawal": "出金", "dividend": "分红", "interest": "利息", "margin_interest": "融资利息",
              "tax": "税", "other": "其他", "fees": "手续费"}
RISK_MIN_DAYS = performance.MIN_DAYS  # 交易日少于这么多天不算风险指标；年化收益另要满 performance.ANNUAL_DAYS 天
WORST_DRAWDOWNS = 6
OCC = re.compile(r"^([A-Z0-9.]+?)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")
# 单笔 K 线：开仓前、平仓后各多画几根
CHART_BEFORE, CHART_AFTER = 30, 15
# 概览、每日复盘、交易记录以外的页签，各算一项（trade_stats 的 parts）
PARTS = ("daily", "reports", "behavior", "execution", "context", "compare", "playbook")
SCOPES = ("all", "active")  # 每日盈亏的仓位范围：全部，或者去掉核心仓和现金类短债 ETF 只看主动仓
NAV_RUNS = 1000       # 每组每笔平均占净值的 95% 区间：按开仓那一周整块重抽几次
NAV_MIN = 10          # 一组不到这么多笔不给区间
SIGNIFICANT_Q = 0.05  # BH 校正后的 q 值不到它算显著
BIG_LOSS = -1.0       # 一笔亏掉开仓时净值的百分之几算大亏
MC_RUNS, MC_BLOCK, MC_SEED = 1000, 5, 20261024  # 蒙特卡洛：重抽几次、按几个交易日一块、固定种子（每次结果一样）


@dataclass(frozen=True)
class Filters:
    """页面顶部的筛选，作用于概览、每日复盘、交易记录（账户页签不受影响）。时间按平仓日。"""
    range: str = "all"   # RANGES 之一；custom 时用 start、end（含，空的一端不限）
    start: str = ""
    end: str = ""
    asset: str = ""      # stock / option
    direction: str = ""  # long / short：按开仓方向，卖出看跌是卖出开仓
    symbol: str = ""     # 标的，期权算在标的里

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


def monday_of(day: str) -> str:
    return shift_day(day, -date.fromisoformat(day).weekday())


def month_end(day: str) -> str:
    """这个月的最后一天：月历上这个月还没到的 CPI、FOMC 也标出来。"""
    first = date.fromisoformat(day[:7] + "-01")
    return (date(first.year + first.month // 12, first.month % 12 + 1, 1) - timedelta(days=1)).isoformat()


def events_for(data: dict) -> list[dict]:
    """月历上标的 CPI、FOMC（macro_events）：从第一条成交（或账户第一天）到数据日期那个月的月底。"""
    series = (data.get("account") or {}).get("series") or []
    starts = [d for d in ((data.get("executions") or {}).get("first"), series[0][0] if series else None) if d]
    return macro_events.events(min(starts), month_end(data["as_of"])) if starts and data.get("as_of") else []


def finite(x):
    """无穷大写成 "inf"（JSON 没有无穷大）。"""
    return INF if x == math.inf else x


def num(x, digits: int = 2) -> str:
    """1,234.56，和页面上的格式一样（四舍五入，正好一半时远离 0）；不是数字时是 —。"""
    if not _is_num(x):
        return "—"
    value = Decimal(x).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    return f"{abs(value) if value == 0 else value:,.{digits}f}"


def money(x) -> str:
    return ("-$" if x < 0 else "$") + num(abs(x)) if _is_num(x) else "—"


def rate(x, digits: int = 1) -> str:
    return f"{num(x, digits)}%" if _is_num(x) else "—"


def option_label(symbol: str) -> str:
    """OCC 期权代码 → "NVDA 2026-11-21 220 Call"，股票代码原样。"""
    found = OCC.match(symbol)
    if not found:
        return symbol
    strike = str(int(found[6]) / 1000).removesuffix(".0")
    return f"{found[1]} 20{found[2]}-{found[3]}-{found[4]} {strike} {'Call' if found[5] == 'C' else 'Put'}"


def below(buckets, x) -> str | None:
    """分档，不含上限。"""
    return next(name for name, high in buckets if x < high) if _is_num(x) else None


def nav_of(t: dict) -> float | None:
    """这笔盈亏占开仓时净值的百分比（journal 算好的 nav_pct）；开户头几天、没有账户数据时是 None。"""
    return t["nav_pct"] if _is_num(t.get("nav_pct")) else None


def week_of(t: dict) -> str:
    """整块重抽、聚类按开仓那一周。"""
    return monday_of(t["entry_date"])


def nav_interval(trades: list[dict]) -> tuple[float | None, float | None]:
    """每笔平均占净值的 95% 区间（按开仓那一周整块重抽）；不到 NAV_MIN 笔或者不到 5 周时是 (None, None)。"""
    values = [nav_of(t) for t in trades]
    if sum(v is not None for v in values) < NAV_MIN:
        return None, None
    found = stats.block_bootstrap_ci(values, [week_of(t) for t in trades], runs=NAV_RUNS)
    return found if found else (None, None)


def _members(key, item, name) -> bool:
    found = key(item)
    return name in found if isinstance(found, list) else found == name


def grouped(items, key, value, order: list[str] | None = None, nav=None, cluster=None) -> list[dict]:
    """按 key(项) 分组（返回列表时每一项各算一次，None 不算），value(项) 是这一项的盈亏：笔数、胜率、净盈亏、平均、利润因子。
    给了 nav（项 → 占净值 %）和 cluster（项 → 整块重抽、聚类的组）时另算：nav（合计）、nav_avg（每笔平均）、nav_low /
    nav_high（95% 区间，NAV_MIN 笔以上）、big（大亏笔数）、diff（这组每笔平均 − 其余的）、p、q（同一张表里 BH 校正后）。"""
    groups: dict = {}
    for item in items:
        names = key(item)
        for name in names if isinstance(names, list) else [names]:
            if name is not None:
                groups.setdefault(name, []).append(item)
    rows = []
    for name, members in groups.items():
        values = [value(x) for x in members]
        profit, loss = _sum(v for v in values if v > 0), -_sum(v for v in values if v < 0)
        row = {"name": name, "count": len(values), "win_rate": share(len([v for v in values if v > 0]), len(values)),
               "pnl": profit - loss, "avg": (profit - loss) / len(values),
               "profit_factor": profit / loss if loss else math.inf if profit else None}
        if nav is not None:
            navs = [v for v in (nav(x) for x in members) if v is not None]
            row.update(nav=_sum(navs) if navs else None, nav_avg=_sum(navs) / len(navs) if navs else None,
                       big=len([v for v in navs if v <= BIG_LOSS]))
            ci = stats.block_bootstrap_ci([nav(x) for x in members], [cluster(x) for x in members], runs=NAV_RUNS) \
                if cluster is not None and len(navs) >= NAV_MIN else None
            row["nav_low"], row["nav_high"] = ci or (None, None)
        rows.append(row)
    if nav is not None and cluster is not None and len(rows) > 1:
        scored = [x for x in items if nav(x) is not None]
        values, weeks = [nav(x) for x in scored], [cluster(x) for x in scored]
        for row in rows:
            found = stats.cluster_diff(values, [_members(key, x, row["name"]) for x in scored], weeks)
            row["diff"], row["p"] = (found["diff"], found["p"]) if found else (None, None)
        for row, q in zip(rows, stats.bh_fdr([row["p"] for row in rows])):
            row["q"] = q
    if order:
        rows.sort(key=lambda r: order.index(r["name"]) if r["name"] in order else -1)
    return rows


def streaks(values) -> tuple[int, int]:
    """按时间顺序的盈亏 → (最长连续盈利, 最长连续亏损)；持平打断两边。"""
    win = loss = best_win = best_loss = 0
    for v in values:
        win = win + 1 if v > 0 else 0
        loss = loss + 1 if v < 0 else 0
        best_win, best_loss = max(best_win, win), max(best_loss, loss)
    return best_win, best_loss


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

    def pick(t: dict, day: str) -> bool:
        return ((not start or day >= start) and (not stop or day <= stop)
                and (not filters.asset or t.get("asset") == filters.asset)
                and (not filters.direction or t.get("direction") == filters.direction)
                and (not filters.symbol or t.get("underlying") == filters.symbol))
    return pick


# ---------- 交易的统计：概览、每日复盘、交易记录 ----------

def summary(trades: list[dict]) -> dict:
    """一组已平仓交易（平仓日新的在前）的整体表现，days 是按平仓日的每天（旧的在前，带当天的交易）。美元的数照给（对账用），
    比较、期望按占开仓时净值（nav_*）。"""
    wins, losses = [t for t in trades if t["pnl"] > 0], [t for t in trades if t["pnl"] < 0]
    gross_profit, gross_loss = _sum(t["pnl"] for t in wins), -_sum(t["pnl"] for t in losses)
    net = gross_profit - gross_loss
    avg_win = gross_profit / len(wins) if wins else None
    avg_loss = -gross_loss / len(losses) if losses else None
    by_day: dict[str, list[dict]] = {}
    for t in trades:
        by_day.setdefault(t["exit_date"], []).append(t)
    days = []
    for day in sorted(by_day):
        items = by_day[day]
        days.append({"day": day, "trades": items, "pnl": _sum(t["pnl"] for t in items),
                     "nav": _sum(nav_of(t) or 0 for t in items),
                     "wins": len([t for t in items if t["pnl"] > 0]), "losses": len([t for t in items if t["pnl"] < 0]),
                     "cost": _sum(t.get("cost") or 0 for t in items), "fees": _sum(t.get("fees") or 0 for t in items)})
    total = peak = max_drawdown = 0
    curve, drawdown = [], []
    for d in days:
        total += d["pnl"]
        peak = max(peak, total)
        max_drawdown = min(max_drawdown, total - peak)
        curve.append([d["day"], total])
        drawdown.append([d["day"], total - peak])
    weeks = grouped(days, lambda d: monday_of(d["day"]), lambda d: d["pnl"])
    green, red = len([d for d in days if d["pnl"] > 0]), len([d for d in days if d["pnl"] < 0])
    win_streak, loss_streak = streaks(t["pnl"] for t in reversed(trades))
    green_streak, red_streak = streaks(d["pnl"] for d in days)
    payoff = avg_win / -avg_loss if avg_win is not None and avg_loss is not None else None
    navs = [v for v in (nav_of(t) for t in trades) if v is not None]
    nav_avg = _sum(navs) / len(navs) if navs else None
    nav_sd = math.sqrt(_sum((v - nav_avg) ** 2 for v in navs) / (len(navs) - 1)) if len(navs) > 1 else None
    low, high = nav_interval(trades)
    return {
        "count": len(trades), "wins": len(wins), "losses": len(losses), "flat": len(trades) - len(wins) - len(losses),
        "net": net, "gross_profit": gross_profit, "gross_loss": gross_loss, "fees": _sum(t.get("fees") or 0 for t in trades),
        "win_rate": share(len(wins), len(trades)), "avg_win": avg_win, "avg_loss": avg_loss,
        "payoff": payoff, "breakeven": 100 / (1 + payoff) if payoff is not None else None,  # 按这个盈亏比，胜率高于它才赚钱
        "profit_factor": gross_profit / gross_loss if gross_loss else math.inf if gross_profit else None,
        "expectancy": net / len(trades) if trades else None,
        "nav": _sum(navs) if navs else None, "nav_avg": nav_avg, "nav_low": low, "nav_high": high, "nav_sd": nav_sd,
        "nav_count": len(navs),
        # SQN（Van Tharp）：每笔期望 ÷ 标准差 × √笔数（笔数封顶 100），这里按占净值算，不按 R
        "sqn": nav_avg / nav_sd * math.sqrt(min(len(navs), 100)) if nav_sd else None,
        "big_losses": len([v for v in navs if v <= BIG_LOSS]), "big_wins": len([v for v in navs if v >= -BIG_LOSS]),
        "largest_win": max(wins, key=lambda t: t["pnl"], default=None),
        "largest_loss": min(losses, key=lambda t: t["pnl"], default=None),
        "hold_win": _sum(t["days"] for t in wins) / len(wins) if wins else None,
        "hold_loss": _sum(t["days"] for t in losses) / len(losses) if losses else None,
        "days": days, "green_days": green, "red_days": red, "flat_days": len(days) - green - red,
        "day_win_rate": share(green, len(days)),
        "avg_day": net / len(days) if days else None,
        "best_day": max(days, key=lambda d: d["pnl"], default=None), "worst_day": min(days, key=lambda d: d["pnl"], default=None),
        "curve": curve, "drawdown": drawdown, "max_drawdown": max_drawdown,
        "recovery": net / -max_drawdown if max_drawdown else math.inf if net > 0 else None,
        "week_win_rate": share(len([w for w in weeks if w["pnl"] > 0]), len(weeks)),
        "win_streak": win_streak, "loss_streak": loss_streak, "green_streak": green_streak, "red_streak": red_streak,
    }


def account_sizes(data: dict) -> tuple:
    """每笔交易开仓时的账户规模，换算回撤占账户用：返回 (交易 → 规模的函数, 来源)。

    账户是陆续存进来的，中间也取过钱，按一个固定的数（现在的净值或 config）去除会把早期的回撤说小。有账户数据时来源是
    "equity"，用每笔的 account_equity（trade_tags.equity_lookup：开仓前一个交易日收盘的净值加当天入金，取整到千位，
    和交易详情里的「账户净值」是同一个数）；开户头几天账户不到 $1,000 没有这个数，按之后最近一笔有的算。没有账户数据时
    来源是 "config"，每笔都按 data["account_size"]（第一版不填）；都没有时是 (None, None)。"""
    known = sorted((t["entry_date"], t["account_equity"]) for t in [*(data.get("trades") or []), *(data.get("open_trades") or [])]
                   if _is_num(t.get("account_equity")))
    if known:
        days = [day for day, _ in known]

        def size(t: dict) -> float:
            if _is_num(t.get("account_equity")):
                return t["account_equity"]
            return known[min(bisect_left(days, t["entry_date"]), len(known) - 1)][1]
        return size, "equity"
    fixed = data.get("account_size")
    return ((lambda t: fixed), "config") if fixed else (None, None)


def account_drawdown(days: list[dict], size) -> dict:
    """回撤占账户：每笔盈亏除以开仓时的账户规模（size，见 account_sizes）换成百分比，按平仓日累加，从此前最高点
    （起点 0 也算）往下最深的一次。和账户页签的收益率一样不受出入金影响：回撤开始后取了钱，之后的亏损按变小的账户算。
    peak 是开始往下的那天（从起点就往下时是 None），trough 是最低的那天；没有账户规模时都是 None。"""
    if size is None:
        return {"pct": None, "peak": None, "trough": None}
    total = peak = worst = 0
    peak_day = start = trough = None
    for d in days:
        total += _sum(t["pnl"] / size(t) * 100 for t in d["trades"])
        if total >= peak:
            peak, peak_day = total, d["day"]
        elif total - peak < worst:
            worst, start, trough = total - peak, peak_day, d["day"]
    return {"pct": -worst, "peak": start, "trough": trough}


def verdict(low: float | None, high: float | None) -> str | None:
    """95% 区间说明了什么：包含 0 是和 0 分不开。"""
    if low is None or high is None:
        return None
    return "和 0 分不开" if low <= 0 <= high else "显著为正" if low > 0 else "显著为负"


def score(s: dict) -> dict:
    """这组交易值不值：每笔平均占开仓时净值、它的 95% 区间（按开仓那一周整块重抽）、SQN、大亏笔数。区间包含 0，就是说不清
    这套做法本身有没有优势；胜率、利润因子这些各打一个分再平均的「评分」不再算（换个门槛分数就变，也不带不确定性）。"""
    return {"expectancy": s["nav_avg"], "low": s["nav_low"], "high": s["nav_high"], "verdict": verdict(s["nav_low"], s["nav_high"]),
            "sqn": s["sqn"], "count": s["nav_count"], "total": s["nav"], "big_losses": s["big_losses"], "big_wins": s["big_wins"]}


def _significant(found: dict | None) -> bool:
    return bool(found) and found.get("p") is not None and found["p"] < SIGNIFICANT_Q


def insights(s: dict, trades: list[dict], size_rows: list[dict] | None = None) -> list[str]:
    """要点：先写每笔期望和它的区间；描述性的（盈亏比、最大一笔亏损、哪只亏得最多）照写；比较类的（亏损单拿得更久、交易多的
    日子更差、哪一档仓位最差）只在统计上显著时写（按开仓那一周聚类的 t 检验，几组一起比的按 BH 校正的 q 值）。"""
    lines = []
    if _is_num(s["nav_avg"]):
        span = f"，95% 区间 {signed(s['nav_low'], 3)} ~ {signed(s['nav_high'], 3)}（{verdict(s['nav_low'], s['nav_high'])}）" \
            if _is_num(s["nav_low"]) else "，笔数太少不给区间"
        lines.append(f"每笔平均 {signed(s['nav_avg'], 3)} 净值（{s['nav_count']} 笔{span}）；亏损超过净值 1% 的 {s['big_losses']} 笔。")
    payoff, win_rate = s["payoff"], s["win_rate"]
    if _is_num(payoff) and _is_num(win_rate):
        breakeven = 100 / (1 + payoff)
        lines.append(f"盈亏比 {num(payoff)}，胜率要高于 {rate(breakeven)} 才赚钱；你的胜率 {rate(win_rate)}，"
                     + (f"高出 {num(win_rate - breakeven, 1)} 个百分点。" if win_rate >= breakeven
                        else f"差 {num(breakeven - win_rate, 1)} 个百分点。"))
    closed = [t for t in trades if t["pnl"] != 0]
    held = stats.cluster_diff([t["days"] for t in closed], [t["pnl"] < 0 for t in closed], [week_of(t) for t in closed])
    if _significant(held) and held["diff"] > 0:
        lines.append(f"亏损单平均拿 {num(s['hold_loss'], 1)} 天，盈利单 {num(s['hold_win'], 1)} 天，差别在统计上站得住"
                     f"（p = {num(held['p'], 3)}）：留意是不是在扛单。")
    worst, avg_win = s["largest_loss"], s["avg_win"]
    if worst and _is_num(avg_win) and -worst["pnl"] > 3 * avg_win:
        lines.append(f"最大一笔亏损 {money(worst['pnl'])}（{worst['label']}，{worst['exit_date']} 平仓"
                     + (f"，{signed(nav_of(worst), 2)} 净值" if nav_of(worst) is not None else "")
                     + f"），相当于 {num(-worst['pnl'] / avg_win, 0)} 笔平均盈利。")
    days = s["days"]
    busy = stats.cluster_diff([d["nav"] for d in days], [len(d["trades"]) > BUSY_DAY for d in days],
                              [monday_of(d["day"]) for d in days])
    if _significant(busy):
        lines.append(f"平仓超过 {BUSY_DAY} 笔的日子，每天平均比其余的日子{'多' if busy['diff'] > 0 else '少'} "
                     f"{num(abs(busy['diff']), 2)}% 净值（p = {num(busy['p'], 3)}）。")
    worst_size = min((r for r in size_rows or [] if (r.get("q") or 1) < SIGNIFICANT_Q and _is_num(r.get("diff"))),
                     key=lambda r: r["diff"], default=None)
    if worst_size and worst_size["diff"] < 0:
        lines.append(f"仓位 {worst_size['name']} 的 {worst_size['count']} 笔，每笔平均 {signed(worst_size['nav_avg'], 3)} 净值，"
                     f"比其余的低 {num(-worst_size['diff'], 3)} 个百分点（校正后 q = {num(worst_size['q'], 3)}）。")
    symbols = sorted(grouped(trades, lambda t: t["underlying"], lambda t: t["pnl"]), key=lambda r: r["pnl"])
    if len(symbols) >= 5 and symbols[0]["pnl"] < 0:
        worst, best = symbols[0], symbols[-1]
        lines.append(f"亏得最多的标的是 {worst['name']}（{worst['count']} 笔，{money(worst['pnl'])}）"
                     + (f"，赚得最多的是 {best['name']}（{best['count']} 笔，{money(best['pnl'])}）。" if best["pnl"] > 0 else "。"))
    return lines


def calendar(days: list[dict], count=lambda d: len(d["trades"])) -> list[dict]:
    """月历：每个有平仓的月份，按周一到周五排，每周一个合计。weeks 里不属于这个月的日子是 None。count(天) 是格子里写的
    笔数（每日盈亏页签是当天有盈亏的仓位个数）。"""
    by_day = {d["day"]: d for d in days}
    out = []
    for month in sorted({d["day"][:7] for d in days}):
        in_month = [d for d in days if d["day"].startswith(month)]
        weeks, monday = [], monday_of(f"{month}-01")
        while monday[:7] <= month:
            week = [shift_day(monday, i) for i in range(5)]
            if any(day.startswith(month) for day in week):  # 1 号是周末时，上一周不属于这个月
                traded = [by_day[day] for day in week if day.startswith(month) and day in by_day]
                weeks.append({"days": [day if day.startswith(month) else None for day in week],
                              "pnl": _sum(d["pnl"] for d in traded) if traded else None,
                              "count": _sum(count(d) for d in traded)})
            monday = shift_day(monday, 7)
        out.append({"month": month, "pnl": _sum(d["pnl"] for d in in_month), "days": len(in_month),
                    "green_days": len([d for d in in_month if d["pnl"] > 0]),
                    "max_abs": max([abs(d["pnl"]) for d in in_month] + [1]), "weeks": weeks})
    return out


def _trade_ref(t: dict | None) -> dict | None:
    return None if t is None else {"id": t["id"], "label": t.get("label") or t["symbol"], "pnl": t["pnl"],
                                   "nav": nav_of(t), "exit_date": t["exit_date"]}


def _day_view(d: dict) -> dict:
    return {"day": d["day"], "pnl": d["pnl"], "nav": d["nav"], "count": len(d["trades"]), "wins": d["wins"], "losses": d["losses"],
            "win_rate": share(d["wins"], len(d["trades"])), "cost": d["cost"], "fees": d["fees"], "ids": [t["id"] for t in d["trades"]]}


def open_view(opens: list[dict]) -> dict:
    """持仓中的交易按收盘价估值（已实现 + 浮动），只在概览上单列，不进胜率、期望这些。"""
    navs = [nav_of(t) for t in opens if not t.get("cash_like")]
    return {"count": len([t for t in opens if not t.get("cash_like")]),
            "pnl": _sum((t.get("realized") or 0) + (t.get("unrealized") or 0) for t in opens if not t.get("cash_like")),
            "nav": _sum(v for v in navs if v is not None)}


def trade_stats(data: dict, filters: Filters = Filters(), parts: tuple[str, ...] = PARTS, choice: Choice | None = None,
                scope: str = "all") -> dict:
    """交易日志页要显示的数字：按 filters 筛出的已平仓交易算。

    概览、每日复盘、交易记录的总是有：trade_ids 是筛出的已平仓交易（平仓日新的在前）；open_ids 是交易记录里列出的
    持仓中交易（当作截至今天还没平，时间范围包含今天才列出）；day_cards 是每日复盘的日子（新的在前），持仓中的交易按
    开仓日放进 open_ids，统计在 days 里。其余页签各一项（parts 里的，PARTS 是全部），对比和透视表按 choice 选的维度，
    每日盈亏按 scope 选的仓位范围（SCOPES）。
    """
    end = data["as_of"]
    trades, opens = data.get("trades") or [], data.get("open_trades") or []
    pick = _picker(filters, end)
    closed = [t for t in trades if pick(t, t["exit_date"])]
    s = summary(closed)
    cards: dict[str, list[str]] = {d["day"]: [] for d in s["days"]}
    for t in opens:
        if pick(t, t["entry_date"]):
            cards.setdefault(t["entry_date"], []).append(t["id"])
    best, worst = s["best_day"], s["worst_day"]
    size, basis = account_sizes(data)
    drawdown = account_drawdown(s["days"], size)
    sizes = group_trades(closed, lambda t: facet(t, "size"), FACET_ORDER["size"])
    out = {
        "filters": asdict(filters), "bounds": list(bounds(filters, end)), "end": end,
        "first": min([trades[-1]["exit_date"] if trades else end, *(t["entry_date"] for t in opens)]),
        "underlyings": sorted({t["underlying"] for t in [*trades, *opens]}),
        "trade_ids": [t["id"] for t in closed],
        "open_ids": [t["id"] for t in opens if pick(t, end)],
        "summary": {
            **{k: finite(v) for k, v in s.items() if k not in ("days", "curve", "drawdown", "largest_win", "largest_loss",
                                                                "best_day", "worst_day")},
            "day_count": len(s["days"]),
            "largest_win": _trade_ref(s["largest_win"]), "largest_loss": _trade_ref(s["largest_loss"]),
            "best_day": best and {"day": best["day"], "pnl": best["pnl"], "count": len(best["trades"])},
            "worst_day": worst and {"day": worst["day"], "pnl": worst["pnl"], "count": len(worst["trades"])},
            "drawdown_pct": drawdown["pct"], "drawdown_pct_from": drawdown["peak"], "drawdown_pct_to": drawdown["trough"],
            "account_basis": basis,
            "trades_per_day": s["count"] / len(s["days"]) if s["days"] else None,
            "fees_share": share(s["fees"], s["gross_profit"]),
            "open": open_view([t for t in opens if pick(t, end)]),
        },
        "days": [_day_view(d) for d in s["days"]],
        "curve": s["curve"], "drawdown": s["drawdown"],
        "score": score(s),
        "insights": insights(s, closed, sizes),
        "calendar": calendar(s["days"]),
        "day_cards": [{"day": day, "open_ids": ids} for day, ids in sorted(cards.items(), reverse=True)],
    }
    builders = {
        "daily": lambda: daily_part(data, filters, scope),
        "reports": lambda: reports_part(s, closed, size, data.get("checks_since"), sizes),
        "behavior": lambda: behavior_part(s, closed, data.get("disposition")),
        "execution": lambda: execution_part(closed),
        "context": lambda: context_part(closed),
        "compare": lambda: compare_part(closed, data.get("system_start"), choice or Choice()),
        "playbook": lambda: playbook_part(closed, data.get("notes") or {}),
    }
    for part in parts:
        out[part] = builders[part]()
    return out


# ---------- 每日盈亏：账户每天的涨跌，按仓位拆开 ----------

DAILY_MIN_CAPITAL = 1000.0  # 当天本钱不到这么多时不算百分比（开户头几天账户里只有几块钱），和 attribution.MIN_CAPITAL 一样
DAILY_TOP = 10              # 这段时间赚得最多、亏得最多的标的各列几只


def _symbol_info(symbol: str) -> dict:
    """找不到对应交易的代码（不该有）：按代码认品种和标的，方向不知道。"""
    found = OCC.match(symbol)
    return {"asset": "option" if found else "stock", "underlying": found[1] if found else symbol, "direction": None,
            "label": option_label(symbol)}


def _holder(trades: list[dict], day: str) -> dict | None:
    """同一个代码的交易（按开仓日排）里，这天的盈亏算哪一笔：收盘还拿着的那笔；当天平掉的算平掉的那笔（同一天平了又开的
    算新开的那笔）。"""
    held = done = None
    for t in trades:
        if t["entry_date"] > day:
            break
        leave = t.get("exit_date")
        if leave is None or leave > day:
            held = t
        elif leave == day:
            done = t
    return held or done


def _day_ref(d: dict | None) -> dict | None:
    return None if d is None else {"day": d["day"], "pnl": d["pnl"], "pct": d["pct"]}


def daily_part(data: dict, filters: Filters = Filters(), scope: str = "all") -> dict | None:
    """每日盈亏页签：账户每天的盈亏（净值的变化扣掉出入金，拿着没卖的仓位当天涨跌也算），按代码拆开（account.daily_moves），
    跟着筛选现算。

    - 时间范围按日期；品种、方向、标的筛的是仓位：每个代码每天的盈亏算到一笔交易上（_holder），按那笔交易的品种、开仓方向、
      标的筛。筛了或者只看主动仓时，分红利息这些不属于哪笔交易的收入不算
    - scope 是 "active" 时去掉账户规矩的核心仓（account 的 core）和现金类短债 ETF
    - 百分比除以当天的本钱（前一天收盘净值 + 当天出入金的一半），和账户页签的时间加权收益同一个分母
    - realized 是当天卖出（平仓）的已实现盈亏，分批平仓按各自卖出那天记（交易的 realized_by_day），和概览按交易统计、
      整笔记在最后一笔平仓那天的不一样
    - 没有持仓、没有收入、也没有平仓的日子不算

    没有账户数据时是 None；账户数据是加这个页签以前算的（没有 daily）时是 {"missing": True}，重算一次交易日志才有。
    """
    account = data.get("account") or {}
    series = account.get("series") or []
    if not series:
        return None
    rows = account.get("daily")
    if rows is None:
        return {"missing": True}
    start, stop = bounds(filters, data["as_of"])
    narrowed = bool(filters.asset or filters.direction or filters.symbol)
    skip = set(account.get("core") or []) | set(CASH_LIKE) if scope == "active" else set()
    with_income = scope == "all" and not narrowed
    trades = sorted([*(data.get("trades") or []), *(data.get("open_trades") or [])], key=lambda t: t["entry_date"])
    by_symbol: dict[str, list[dict]] = {}
    for t in trades:
        by_symbol.setdefault(t["symbol"], []).append(t)

    def keep(info: dict) -> bool:
        return (info.get("underlying") not in skip
                and (not filters.asset or info.get("asset") == filters.asset)
                and (not filters.direction or info.get("direction") == filters.direction)
                and (not filters.symbol or info.get("underlying") == filters.symbol))

    capital = {}
    for previous, row in zip(series, series[1:]):
        base = (previous[1] or 0) + 0.5 * (row[4] or 0)
        capital[row[0]] = base if base >= DAILY_MIN_CAPITAL else None
    realized: dict[str, list] = {}
    for t in trades:
        if keep(t):
            for day, value in t.get("realized_by_day") or []:
                realized.setdefault(day, []).append((t, value))

    days, details = [], {}
    for day, moves, income in rows:
        if (start and day < start) or (stop and day > stop):
            continue
        base = capital.get(day)
        pct = (lambda x: x / base * 100) if base else (lambda x: None)  # noqa: E731
        kept = []
        for symbol, pnl, quantity, estimated in moves:
            t = _holder(by_symbol.get(symbol, []), day)
            if keep(t or _symbol_info(symbol)):
                kept.append((symbol, pnl, quantity, estimated, t))
        earned = [list(item) for item in income] if with_income else []
        closed = realized.get(day, [])
        if not kept and not earned and not closed:
            continue
        values = [m[1] for m in kept] + [e[2] for e in earned]
        total, up, down = _sum(values), _sum(v for v in values if v > 0), _sum(v for v in values if v < 0)
        days.append({"day": day, "pnl": total, "pct": pct(total), "up": up, "down": down, "up_pct": pct(up), "down_pct": pct(down),
                     "income": _sum(e[2] for e in earned), "realized": _sum(v for _, v in closed),
                     "wins": len([m for m in kept if m[1] > 0]), "losses": len([m for m in kept if m[1] < 0]),
                     "estimated": any(m[3] for m in kept)})
        details[day] = {
            "base": base,  # 当天的本钱：隐私模式下页面把收入、已实现也换成百分比
            # [代码, 名称, 盈亏, 占本钱 %, 收盘时的数量, 交易编号, 价格是估算的]
            "moves": [[symbol, (t or {}).get("label") or option_label(symbol), pnl, pct(pnl), quantity,
                       t["id"] if t else None, estimated] for symbol, pnl, quantity, estimated, t in kept],
            "income": earned,  # [类别, 代码, 金额]
            "realized": [[t["id"], t.get("label") or t["symbol"], value] for t, value in closed],  # [交易编号, 名称, 金额]
        }

    pnls = [d["pnl"] for d in days]
    green, red = [d for d in days if d["pnl"] > 0], [d for d in days if d["pnl"] < 0]
    green_sum, red_sum = _sum(d["pnl"] for d in green), _sum(d["pnl"] for d in red)
    green_streak, red_streak = streaks(pnls)
    run = 0
    for v in reversed(pnls):  # 到最后一天为止连续盈利（正数）或亏损（负数）了几天
        if v == 0 or (run and (v > 0) != (run > 0)):
            break
        run += 1 if v > 0 else -1

    def avg_pct(items: list[dict]) -> float | None:
        values = [d["pct"] for d in items if d["pct"] is not None]
        return _sum(values) / len(values) if values else None

    avg_green, avg_red = (green_sum / len(green) if green else None), (red_sum / len(red) if red else None)
    rates = [d["pct"] for d in days]
    summary = {
        "days": len(days), "green": len(green), "red": len(red), "flat": len(days) - len(green) - len(red),
        "win_rate": share(len(green), len(days)),
        "net": _sum(pnls), "up": _sum(d["up"] for d in days), "down": _sum(d["down"] for d in days),
        "income": _sum(d["income"] for d in days), "realized": _sum(d["realized"] for d in days),
        "green_sum": green_sum, "red_sum": red_sum,
        "profit_factor": finite(green_sum / -red_sum if red_sum else math.inf if green_sum else None),
        "avg_green": avg_green, "avg_red": avg_red, "avg_green_pct": avg_pct(green), "avg_red_pct": avg_pct(red),
        "payoff": avg_green / -avg_red if avg_green is not None and avg_red else None,
        "best": _day_ref(max(days, key=lambda d: d["pnl"], default=None)),
        "worst": _day_ref(min(days, key=lambda d: d["pnl"], default=None)),
        "green_streak": green_streak, "red_streak": red_streak, "current": run,
        # 不筛选、全部仓位时，每天的百分比连乘就是这几天账户的时间加权收益（本钱太小、不算百分比的日子跳过）
        "compound": (math.prod(1 + r / 100 for r in rates if r is not None) - 1) * 100
        if with_income and any(r is not None for r in rates) else None,
    }

    per: dict[str, dict[str, float]] = {}  # 标的 → 日期 → 当天合计（期权并进标的）
    for day, found in details.items():
        for symbol, _, pnl, *_ in found["moves"]:
            underlying = _symbol_info(symbol)["underlying"]
            per.setdefault(underlying, {})
            per[underlying][day] = per[underlying].get(day, 0.0) + pnl
    names = []
    for name, by_day in per.items():
        best, worst = max(by_day.items(), key=lambda x: x[1]), min(by_day.items(), key=lambda x: x[1])
        names.append({"name": name, "pnl": _sum(by_day.values()), "up_days": len([v for v in by_day.values() if v > 0]),
                      "down_days": len([v for v in by_day.values() if v < 0]),
                      "best": {"day": best[0], "pnl": best[1]}, "worst": {"day": worst[0], "pnl": worst[1]}})
    gains, losses = [n for n in names if n["pnl"] > 0], [n for n in names if n["pnl"] < 0]
    gained, lost = _sum(n["pnl"] for n in gains), _sum(n["pnl"] for n in losses)
    for n in gains:
        n["share"] = share(n["pnl"], gained)
    for n in losses:
        n["share"] = share(n["pnl"], lost)
    return {
        "scope": scope, "narrowed": narrowed, "income_shown": with_income, "skipped": sorted(skip),
        "summary": summary, "days": days, "details": details,
        "calendar": calendar(days, count=lambda d: d["wins"] + d["losses"]),
        "symbols": {"gains": sorted(gains, key=lambda n: -n["pnl"])[:DAILY_TOP],
                    "losses": sorted(losses, key=lambda n: n["pnl"])[:DAILY_TOP]},
        "estimated": sorted({m[0] for found in details.values() for m in found["moves"] if m[6]}),
    }


# ---------- 报表、行为、进出场、环境、对比、策略与复盘：分组的维度和分档 ----------

WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]  # 和页面上一样周日排第一
# 持仓天数、当天笔数含上限（up_to）；其余不含上限（below）
HOLD_BUCKETS = [("当天平仓", 0), ("1–3 天", 3), ("4–14 天", 14), ("15–60 天", 60), ("60 天以上", math.inf)]
DAY_COUNT_BUCKETS = [("1–2 笔", 2), ("3–5 笔", 5), ("6–10 笔", 10), ("11–20 笔", 20), ("20 笔以上", math.inf)]
PRICE_BUCKETS = [("$10 以下", 10), ("$10–25", 25), ("$25–50", 50), ("$50–100", 100), ("$100–250", 250), ("$250–500", 500),
                 ("$500 以上", math.inf)]
SIZE_RATIO_BUCKETS = [("不到一半", 0.5), ("0.5–1.5 倍", 1.5), ("1.5–3 倍", 3), ("3 倍以上", math.inf)]
LOCATION_BUCKETS = [("当天低位（下 30%）", 0.3), ("中间", 0.7), ("当天高位（上 30%）", math.inf)]
MOVE_BUCKETS = [("比前一天收盘跌 3% 以上", -3), ("跌 0–3%", 0), ("涨 0–3%", 3), ("涨 3% 以上", math.inf)]
GAP_BUCKETS = [("低开 2% 以上", -2), ("平开（±2% 以内）", 2), ("高开 2% 以上", math.inf)]
VIX_BUCKETS = [("15 以下", 15), ("15–20", 20), ("20–25", 25), ("25–30", 30), ("30 以上", math.inf)]
RSI_BUCKETS = [("30 以下", 30), ("30–50", 50), ("50–70", 70), ("70 以上", math.inf)]
MA50_BUCKETS = [("低于 MA50 2 个 ATR 以上", -2), ("MA50 下方 0–2 个 ATR", 0), ("MA50 上方 0–2 个 ATR", 2), ("高出 2–4 个 ATR", 4),
                ("高出 4 个 ATR 以上", math.inf)]
FROM_HIGH_BUCKETS = [("离 52 周高点 30% 以上", -30), ("离高点 15–30%", -15), ("离高点 5–15%", -5), ("离高点 5% 以内", math.inf)]
ATR_BUCKETS = [("2% 以下", 2), ("2–4%", 4), ("4–6%", 6), ("6% 以上", math.inf)]
# 入场当天的成交量 ÷ 之前 50 个交易日的平均
VOLUME_BUCKETS = [("不到 0.7 倍", 0.7), ("0.7–1.3 倍", 1.3), ("1.3–2 倍", 2), ("2–3 倍", 3), ("3 倍以上", math.inf)]
EFFICIENCY_BUCKETS = [("亏着出场（< 0）", 0), ("0–33%", 33.34), ("33–67%", 66.67), ("67% 以上", math.inf)]
TREND_ORDER = ["MA50 和 MA200 上方", "MA200 上方、MA50 下方", "MA200 下方"]
PREVIOUS_ORDER = ["前一个交易日盈利", "前一个交易日持平", "前一个交易日亏损", "前几天没有平仓"]
STREAK_ORDER = ["之前连亏 3 笔以上", "之前连亏 1–2 笔", "之前没有交易或持平", "之前连赚 1–2 笔", "之前连赚 3 笔以上"]
REENTRY_ORDER = ["当天就再进", "1 天后再进", "2 天后再进", "3 天后再进", "其他"]
CHECK_ORDER = ["做了检查", "提醒了还下", "没做"]
# 名单：核心自选股、交易计划、观察仓、次选观察仓、"事件分组：<名字>"，其余是扫描的筛选条件（第一版没有名单，这一栏是空的）。
# 开仓前写了计划的不管还在哪个名单里都算「交易计划」，好和临时起意的比
CORE_LIST, PLAN_LIST, EVENT_LIST = "核心自选股", "交易计划", "事件分组："
LONG_TERM_LISTS = [CORE_LIST, "观察仓", "次选观察仓"]
LISTS_ORDER = [PLAN_LIST, *LONG_TERM_LISTS, "事件分组", "扫描入选", "不在名单里", "当时还没有名单"]
SECTOR_NAMES = {"Information Technology": "信息技术", "Communication Services": "通信服务", "Consumer Discretionary": "可选消费",
                "Consumer Staples": "必需消费", "Health Care": "医疗保健", "Financials": "金融", "Industrials": "工业", "Energy": "能源",
                "Materials": "原材料", "Utilities": "公用事业", "Real Estate": "房地产"}
MIN_SAMPLE = 30       # 一组少于这么多笔，页面上标灰：差异多半只是碰巧
ROLLING = 30          # 滚动统计的笔数
PIVOT_ROWS, PIVOT_COLS = 30, 12    # 透视表最多几行几列
FACET_ORDER = {key: order for key, _, order in FACETS}
TIMING_DAYS = ("5", "20")


def names(buckets) -> list[str]:
    return [name for name, _ in buckets]


def up_to(buckets, x) -> str | None:
    """分档，含上限。"""
    return next(name for name, high in buckets if x <= high) if _is_num(x) else None


def weekday_name(day: str) -> str:
    return WEEKDAYS[(date.fromisoformat(day).weekday() + 1) % 7]


def facet(t: dict, key: str) -> str | None:
    """交易标签的一个面（trade_tags.FACETS）的值；现金类没有标签，是 None。"""
    return (t.get("facets") or {}).get(key)


def violations_of(t: dict) -> list[str]:
    """违规清单（trade_tags 按规则打的，C2）。"""
    return list(t.get("violations") or [])


def mistakes_of(t: dict) -> list[str]:
    """笔记里自己写的错误。"""
    return list((t.get("note") or {}).get("mistakes") or [])


def averaged_down(t: dict) -> bool:
    return t.get("scaling") in ("摊低成本", "摊低又加仓")


def strategy_of(t: dict) -> str:
    return t.get("strategy") or DIRECTION[t["direction"]]


def previous_label(t: dict) -> str:
    pnl = t.get("previous_day_pnl")
    if not _is_num(pnl):
        return "前几天没有平仓"
    return "前一个交易日亏损" if pnl < 0 else "前一个交易日盈利" if pnl > 0 else "前一个交易日持平"


def streak_label(t: dict) -> str:
    n = t.get("streak") or 0
    return "之前连亏 3 笔以上" if n <= -3 else "之前连亏 1–2 笔" if n < 0 else "之前没有交易或持平" if n == 0 \
        else "之前连赚 1–2 笔" if n < 3 else "之前连赚 3 笔以上"


def check_label(t: dict) -> str | None:
    """开仓前的下单前检查（trade_checks）：查过、「要停下来想一想」那一栏是空的是「做了检查」，有提醒还是开了是「提醒了还下」。
    检查记录以前开的、期权、做空的不知道查没查过，不分进这一栏。"""
    c = t.get("check")
    if c is None:
        return None
    return ("提醒了还下" if c["warnings"] else "做了检查") if c["done"] else "没做"


def sector_of(t: dict) -> str | None:
    return SECTOR_NAMES.get(t["sector"], t["sector"]) if t.get("sector") else None


def is_watch_list(name: str) -> bool:
    return name == PLAN_LIST or name in LONG_TERM_LISTS or name.startswith(EVENT_LIST)


def lists_label(t: dict) -> str:
    lists = t.get("lists")
    if lists is None:
        return "当时还没有名单"
    if PLAN_LIST in lists:
        return PLAN_LIST
    long_term = next((x for x in LONG_TERM_LISTS if x in lists), None)
    if long_term:
        return long_term
    if any(x.startswith(EVENT_LIST) for x in lists):
        return "事件分组"
    return "扫描入选" if lists else "不在名单里"


def average(values) -> float | None:
    v = [x for x in values if _is_num(x)]
    return _sum(v) / len(v) if v else None


def median(values) -> float | None:
    return quantile(values, 0.5)


def ratio_of(items: list, test) -> float | None:
    return share(len([x for x in items if test(x)]), len(items)) if items else None


def nice_step(span: float) -> float:
    """刻度间隔：约分成 4 段，取 1、2、5、10 乘 10 的整数次方。"""
    raw = span / 4
    magnitude = 10 ** math.floor(math.log10(raw or 1))
    ratio = raw / magnitude
    return (1 if ratio < 1.5 else 2 if ratio < 3 else 5 if ratio < 7 else 10) * magnitude


def group_trades(trades: list[dict], key, order: list[str] | None = None) -> list[dict]:
    """交易分组：美元的数之外，每笔平均占净值和区间、和其余的差、BH 校正后的 q 值（grouped）。"""
    return grouped(trades, key, lambda t: t["pnl"], order, nav=nav_of, cluster=week_of)


def ordered(rows: list[dict], order: list[str] | None) -> list[dict]:
    """按给定的顺序排（不在里面的排最后）；没给顺序时按净盈亏从高到低。"""
    if order:
        return sorted(rows, key=lambda r: order.index(r["name"]) + 1 if r["name"] in order else 99)
    return sorted(rows, key=lambda r: r["pnl"], reverse=True)


def by_pnl(rows: list[dict], reverse: bool = True) -> list[dict]:
    return sorted(rows, key=lambda r: r["pnl"], reverse=reverse)


def table(rows: list[dict]) -> list[dict]:
    """分组表的行（JSON 里没有无穷大）。"""
    return [{**r, "profit_factor": finite(r.get("profit_factor"))} for r in rows]


def histogram(values, width: float, low: float, high: float) -> dict:
    """直方图：按 width 分档，low、high 以外的并进两端的档。"""
    start = math.floor(low / width) * width
    count = max(1, math.ceil((high - start) / width))
    bins = [{"low": start + i * width, "high": start + (i + 1) * width, "n": 0} for i in range(count)]
    numbers = [v for v in values if _is_num(v)]
    for v in numbers:
        bins[min(count - 1, max(0, math.floor((v - start) / width)))]["n"] += 1
    return {"start": start, "width": width, "bins": bins, "total": len(numbers)}


def dimensions(system_start: str | None) -> list[tuple[str, str, object, list[str] | None]]:
    """对比和透视表能选的维度：(键, 名字, 取值, 顺序)。交易标签的每个面（trade_tags.FACETS）都是一个维度，键就是面的键。"""
    return [
        ("period", "系统上线前后", lambda t: ("上线后" if t["entry_date"] >= system_start else "上线前") if system_start else None,
         ["上线前", "上线后"]),
        ("asset", "股票还是期权", lambda t: "期权" if t.get("asset") == "option" else "股票", ["股票", "期权"]),
        ("strategy", "品种和方向", strategy_of, None),
        ("hold", "持仓时长（日历日）", lambda t: up_to(HOLD_BUCKETS, t["days"]), names(HOLD_BUCKETS)),
        *[(key, name, lambda t, key=key: facet(t, key), order) for key, name, order in FACETS],
        ("exit_style", "平仓方式", lambda t: t.get("exit_style"), ["一次平仓", "分批平仓"]),
        ("check", "开仓前的下单前检查", check_label, CHECK_ORDER),
        ("previous", "开仓前一个交易日", previous_label, PREVIOUS_ORDER),
        ("size_ratio", "仓位倍数（占净值，相对之前 20 笔同类）", lambda t: below(SIZE_RATIO_BUCKETS, t.get("size_ratio")),
         names(SIZE_RATIO_BUCKETS)),
        ("weekday", "平仓星期", lambda t: weekday_name(t["exit_date"]), WEEKDAYS),
        ("month", "平仓月份", lambda t: t["exit_date"][:7], None),
        ("vix", "入场时 VIX", lambda t: below(VIX_BUCKETS, t.get("vix")), names(VIX_BUCKETS)),
        ("location", "入场位置（当天区间里）", lambda t: below(LOCATION_BUCKETS, t.get("entry_location")), names(LOCATION_BUCKETS)),
        ("volume", "入场当天的相对成交量", lambda t: below(VOLUME_BUCKETS, t.get("rel_volume")), names(VOLUME_BUCKETS)),
        ("sector", "行业", sector_of, None),
        ("lists", "入场时的系统名单", lists_label, LISTS_ORDER),
        ("day_entries", "当天开仓笔数", lambda t: up_to(DAY_ENTRY_BUCKETS, t.get("day_entries")), names(DAY_ENTRY_BUCKETS)),
    ]


DIMENSION_KEYS = [key for key, *_ in dimensions(None)]


# ---------- 报表：极值、回撤、分布、去掉极端值、滚动、蒙特卡洛、分组统计、按标的 ----------

def reports_part(s: dict, trades: list[dict], size, checks_since: str | None = None, sizes: list[dict] | None = None) -> dict:
    """size 是交易 → 开仓时的账户规模（account_sizes）；checks_since 是下单前检查的记录从哪天起才有（交易日志的 checks_since），
    按开仓前做没做检查分组的那张表写明。sizes 是按仓位（B5）分好的组。"""
    stocks = [t for t in trades if t.get("asset") == "stock"]
    symbols = by_pnl(group_trades(trades, lambda t: t["underlying"]))
    return {
        "distribution": distribution(s, trades, symbols),
        "rolling": rolling(trades),
        "monte_carlo": monte_carlo(s["days"], s["drawdown"]),
        "groups": {
            "weekday": table(group_trades(trades, lambda t: weekday_name(t["exit_date"]), WEEKDAYS)),
            "hold": table(group_trades(trades, lambda t: up_to(HOLD_BUCKETS, t["days"]), names(HOLD_BUCKETS))),
            "day_count": table(grouped(s["days"], lambda d: up_to(DAY_COUNT_BUCKETS, len(d["trades"])), lambda d: d["pnl"],
                                       names(DAY_COUNT_BUCKETS))),
            "strategy": table(by_pnl(group_trades(trades, strategy_of))),
            "price": table(group_trades(stocks, lambda t: below(PRICE_BUCKETS, t.get("avg_entry")), names(PRICE_BUCKETS))),
            "size": table(sizes if sizes is not None else group_trades(trades, lambda t: facet(t, "size"), FACET_ORDER["size"])),
            "ai": table(group_trades(trades, lambda t: facet(t, "ai"), FACET_ORDER["ai"])),
            "check": table(group_trades(trades, check_label, CHECK_ORDER)),
            "month": table(sorted(group_trades(trades, lambda t: t["exit_date"][:7]), key=lambda r: r["name"], reverse=True)),
        },
        "checks_since": checks_since,
        "symbols": table(symbols),
    }


def distribution(s: dict, trades: list[dict], symbols: list[dict]) -> dict:
    """每笔盈亏占净值的分布，和去掉最好、最差几笔以后的合计：结果是不是靠一两笔撑着、被一两笔拖垮。"""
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


def rolling(trades: list[dict]) -> dict | None:
    """滚动 ROLLING 笔的胜率和每笔平均占净值：每个点是截至那一笔（按平仓日从早到晚）的最近 ROLLING 笔。"""
    chrono = trades[::-1]
    if len(chrono) < ROLLING + 5:
        return None
    win_rate, expectancy = [], []
    for i in range(ROLLING - 1, len(chrono)):
        recent = chrono[i - ROLLING + 1:i + 1]
        win_rate.append([chrono[i]["exit_date"], share(len([t for t in recent if t["pnl"] > 0]), ROLLING)])
        expectancy.append([chrono[i]["exit_date"], average(nav_of(t) for t in recent)])
    return {"n": ROLLING, "win_rate": win_rate, "expectancy": expectancy}


def monte_carlo(days: list[dict], drawdown: list) -> dict | None:
    """回撤有多少是运气：每天的盈亏占净值（平仓那天的合计）按 MC_BLOCK 个交易日一块有放回地重抽 MC_RUNS 次（保留连着几天
    的相关），看最大回撤和最长连亏天数的分布。实际的回撤（占净值累加）落在分布的哪里。有平仓的日子不到 30 天时是 None。"""
    values = np.array([d["nav"] for d in days], dtype=np.float64)
    n = len(values)
    if n < 30:
        return None
    rng = np.random.default_rng(MC_SEED)
    blocks = math.ceil(n / MC_BLOCK)
    starts = rng.integers(0, n - MC_BLOCK + 1, size=(MC_RUNS, blocks))
    picks = (starts[:, :, None] + np.arange(MC_BLOCK)).reshape(MC_RUNS, -1)[:, :n]
    runs = values[picks]
    curve = np.cumsum(runs, axis=1)
    drawdowns = np.minimum((curve - np.maximum.accumulate(np.maximum(curve, 0), axis=1)).min(axis=1), 0)
    losing = runs < 0
    counts = np.cumsum(losing, axis=1)
    longest = (counts - np.maximum.accumulate(np.where(losing, 0, counts), axis=1)).max(axis=1)
    actual_curve = np.cumsum(values)
    actual = float(min((actual_curve - np.maximum.accumulate(np.maximum(actual_curve, 0))).min(), 0))
    return {"runs": MC_RUNS, "block": MC_BLOCK, "days": n, "actual": actual,
            "worse": share(int((drawdowns < actual).sum()), MC_RUNS),
            "median": float(np.median(drawdowns)), "p05": float(np.quantile(drawdowns, 0.05)),
            "streak_median": float(np.median(longest)), "streak_p95": float(np.quantile(longest, 0.95))}


# ---------- 行为与纪律：违规清单、加仓、亏损之后、仓位、处置效应、择时 ----------

def behavior_part(s: dict, trades: list[dict], disposition: dict | None = None) -> dict:
    down, rest = [t for t in trades if averaged_down(t)], [t for t in trades if not averaged_down(t)]
    after_loss = [t for t in trades if _is_num(t.get("previous_day_pnl")) and t["previous_day_pnl"] < 0]
    after_win = [t for t in trades if _is_num(t.get("previous_day_pnl")) and t["previous_day_pnl"] > 0]
    reentry = [t for t in trades if t.get("reentry_days") is not None]
    violated, clean = [t for t in trades if violations_of(t)], [t for t in trades if t.get("facets") and not violations_of(t)]
    winners, losers = [t for t in trades if t["pnl"] > 0], [t for t in trades if t["pnl"] < 0]
    win_days, loss_days = [d for d in s["days"] if d["pnl"] > 0], [d for d in s["days"] if d["pnl"] < 0]
    position = {id(d): i for i, d in enumerate(s["days"])}
    after_red = lambda d: position[id(d)] > 0 and s["days"][position[id(d)] - 1]["pnl"] < 0  # noqa: E731
    in_days = lambda days: [t for d in days for t in d["trades"]]  # noqa: E731
    contrast_of = lambda group, others: stats.cluster_diff(  # noqa: E731
        [nav_of(t) for t in [*group, *others]], [True] * len(group) + [False] * len(others),
        [week_of(t) for t in [*group, *others]])

    def reentry_label(t: dict) -> str:
        n = t.get("reentry_days")
        return "其他" if n is None else "当天就再进" if n == 0 else f"{n} 天后再进"

    def side(items: list[dict]) -> dict:
        low, high = nav_interval(items)
        return {"count": len(items), "nav_avg": average(nav_of(t) for t in items), "nav_low": low, "nav_high": high,
                "pnl": _sum(t["pnl"] for t in items)}

    alone = {name: len([t for t in violated if violations_of(t) == [name]]) for name in VIOLATIONS}
    violations = table(group_trades(trades, lambda t: violations_of(t) or ("合规" if t.get("facets") else None),
                                    ["合规", *VIOLATIONS]))
    for row in violations:
        row["alone"] = alone.get(row["name"])
    return {
        "tiles": {
            "averaged_down": {**side(down), "rest": side(rest), "test": contrast_of(down, rest)},
            "after_loss": {**side(after_loss), "after_win": side(after_win)},
            "reentry": side(reentry),
            "violated": {**side(violated), "clean": side(clean), "test": contrast_of(violated, clean)},
            "days": {"median": median(t["days"] for t in trades), "same_day": ratio_of(trades, lambda t: t["days"] == 0),
                     "long": ratio_of(trades, lambda t: t["days"] >= 14)},
            "size": {"median": median((t.get("measures") or {}).get("share_pct") for t in trades),
                     "winners": median((t.get("measures") or {}).get("share_pct") for t in winners),
                     "losers": median((t.get("measures") or {}).get("share_pct") for t in losers)},
        },
        "violations": violations,
        "mistakes": table(by_pnl(group_trades([t for t in trades if mistakes_of(t)], mistakes_of), reverse=False)),
        "groups": {
            "scaling": table(group_trades(trades, lambda t: facet(t, "scaling"), FACET_ORDER["scaling"])),
            "exit": table(group_trades(trades, lambda t: t.get("exit_style"))),
            "previous": table(ordered(group_trades(trades, previous_label), PREVIOUS_ORDER)),
            "streak": table(ordered(group_trades(trades, streak_label), STREAK_ORDER)),
            "size_ratio": table(group_trades(trades, lambda t: below(SIZE_RATIO_BUCKETS, t.get("size_ratio")),
                                             names(SIZE_RATIO_BUCKETS))),
            "size": table(group_trades(trades, lambda t: facet(t, "size"))),
            "risk": table(group_trades(trades, lambda t: facet(t, "risk"))),
            "drawdown": table(group_trades(trades, lambda t: facet(t, "drawdown"))),
            "recent": table(group_trades(trades, lambda t: facet(t, "recent"), FACET_ORDER["recent"])),
            "reentry": table(ordered(group_trades(trades, reentry_label), REENTRY_ORDER)),
        },
        "trade_contrast": contrast([("盈利单", winners), ("亏损单", losers)], [
            ("平均持仓天数", "num1", lambda items: average(t["days"] for t in items)),
            ("仓位占净值（中位数）", "pct", lambda items: median((t.get("measures") or {}).get("share_pct") for t in items)),
            ("开仓风险占净值（中位数）", "pct2", lambda items: median((t.get("measures") or {}).get("risk_pct") for t in items)),
            ("仓位倍数（中位数）", "times", lambda items: median(t.get("size_ratio") for t in items)),
            ("摊低成本的比例", "rate", lambda items: ratio_of(items, averaged_down)),
            ("分批平仓的比例", "rate", lambda items: ratio_of(items, lambda t: t.get("exit_style") == "分批平仓")),
            ("前一天亏损的比例", "rate", lambda items: ratio_of(items, lambda t: _is_num(t.get("previous_day_pnl")) and t["previous_day_pnl"] < 0)),
            ("有违规的比例", "rate", lambda items: ratio_of(items, violations_of)),
            ("平均最大浮亏（2ATR 单位）", "unit", lambda items: average(t.get("mae_unit") for t in items)),
            ("平均最大浮盈（2ATR 单位）", "unit", lambda items: average(t.get("mfe_unit") for t in items)),
        ]),
        "day_contrast": contrast([("盈利日", win_days), ("亏损日", loss_days)], [
            ("平均平仓笔数", "num1", lambda days: average(len(d["trades"]) for d in days)),
            ("平均开仓金额（当天合计）", "money", lambda days: average(d["cost"] for d in days)),
            ("当天平仓的比例", "rate", lambda days: ratio_of(in_days(days), lambda t: t["days"] == 0)),
            ("摊低成本的比例", "rate", lambda days: ratio_of(in_days(days), averaged_down)),
            ("有违规的比例", "rate", lambda days: ratio_of(in_days(days), violations_of)),
            ("前一天也亏损的比例", "rate", lambda days: ratio_of(days, after_red)),
        ]),
        "disposition": disposition,
        "timing": timing(trades),
    }


def timing(trades: list[dict]) -> dict:
    """择时：开仓后 5、20 个交易日按交易方向的涨跌，减去同一只在开仓前一年里任意一天买入拿同样天数的平均（基线）。差是正的
    说明挑的时候比随便哪天买好；卖出后同样减卖出前一年的基线（正数是卖了以后它照样走，卖早了）；每一笔加仓之后的走势同样
    减基线，按摊低、顺势分开（只看加仓这个动作本身，不看整笔赚没赚）。
    区间按开仓那一周整块重抽。只算正股（期权没有标的以外的日线）。"""
    stocks = [t for t in trades if t.get("asset") == "stock"]

    def edge(items: list[tuple[float, str]]) -> dict | None:
        values, weeks = [v for v, _ in items], [w for _, w in items]
        if len(values) < NAV_MIN:
            return {"count": len(values), "avg": average(values), "low": None, "high": None}
        found = stats.block_bootstrap_ci(values, weeks, runs=NAV_RUNS)
        low, high = found or (None, None)
        return {"count": len(values), "avg": average(values), "low": low, "high": high, "verdict": verdict(low, high)}

    out = {"entry": {}, "exit": {}, "adds": {}}
    for days in TIMING_DAYS:
        rows = []
        for t in stocks:
            after, base = (t.get("entry_after_pct") or {}).get(days), (t.get("baseline_pct") or {}).get(days)
            if _is_num(after) and _is_num(base):
                rows.append((after - base, week_of(t)))
        out["entry"][days] = edge(rows)
        # 卖出以后：标的按原方向又走了多少，减同一只卖出前一年的基线；正数说明卖了以后它照样涨（卖早了的倾向）
        rows = []
        for t in stocks:
            after, base = (t.get("after_pct") or {}).get(days), (t.get("exit_baseline_pct") or {}).get(days)
            if _is_num(after) and _is_num(base):
                rows.append((after - base, week_of(t)))
        out["exit"][days] = edge(rows)
        for kind in ("摊低", "顺势"):
            rows = []
            for t in stocks:
                base = (t.get("baseline_pct") or {}).get(days)
                for add in t.get("adds") or []:
                    after = (add.get("after_pct") or {}).get(days)
                    if add["kind"] == kind and _is_num(after) and _is_num(base):
                        rows.append((after - base, monday_of(add["date"])))
            out["adds"].setdefault(kind, {})[days] = edge(rows)
    return out


def contrast(columns: list[tuple[str, list]], rows: list[tuple[str, str, object]]) -> dict:
    """两组各算一列：rows 是 (名字, 显示格式, 由一组算出值的函数)；没有的那一组不算。"""
    return {"columns": [{"name": name, "count": len(items)} for name, items in columns],
            "rows": [{"label": label, "kind": kind, "values": [f(items) if items else None for _, items in columns]}
                     for label, kind, f in rows]}


# ---------- 进出场质量：R、2ATR 波动单位、MAE/MFE、出场效率、平仓之后、入场位置（只算股票） ----------

def fmt_r(x, unit: str = "R") -> str:
    return f"{'+' if x > 0 else ''}{num(x)}{unit}" if _is_num(x) else "—"


def signed(x, digits: int = 1, suffix: str = "%") -> str:
    if not _is_num(x):
        return "—"
    value = Decimal(x).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    return f"{'+' if value > 0 else ''}{num(float(value), digits)}{suffix}"


def execution_part(trades: list[dict]) -> dict:
    """进出场质量（只算股票）。量出场用 2×ATR 波动单位（unit_r：盈亏 ÷ 首日仓位按开仓前一天 2 倍 ATR 算的风险），每笔都有；
    写了止损的另有真正的 R（按首日仓位的初始风险，trades 里的 r）。MAE、MFE 以首日开仓价为基准，当天开当天平的没有。"""
    stocks = [t for t in trades if t.get("asset") == "stock"]
    measured = [t for t in stocks if _is_num(t.get("unit_r"))]
    with_stop = [t for t in stocks if _is_num(t.get("r"))]
    if not measured:
        return {"measured": 0, "with_stop": len(with_stop)}
    units = [t["unit_r"] for t in measured]
    n, avg_unit = len(units), average(units)
    sd = math.sqrt(_sum((r - avg_unit) ** 2 for r in units) / max(1, n - 1))
    winners, losers = [t for t in measured if t["pnl"] > 0], [t for t in measured if t["pnl"] < 0]
    beyond = [t for t in measured if t["unit_r"] <= -1]
    after = lambda items, days: [v for t in items if _is_num(v := (t.get("after_pct") or {}).get(days))]  # noqa: E731
    lines = []
    win_mae = [t["mae_unit"] for t in winners if _is_num(t.get("mae_unit"))]
    if len(win_mae) >= 10:
        lines.append(f"拿过夜的盈利单里 80% 的最大浮亏没超过 {fmt_r(quantile(win_mae, 0.2), ' 个 2ATR')}，90% 没超过 "
                     f"{fmt_r(quantile(win_mae, 0.1), ' 个 2ATR')}：止损放得比这更宽，多扛的那部分很少换来盈利。")
    loser_mfe = [t["mfe_unit"] for t in losers if _is_num(t.get("mfe_unit"))]
    if len(loser_mfe) >= 10:
        lines.append(f"拿过夜的亏损单持仓期间平均曾经浮盈 {fmt_r(average(loser_mfe), ' 个 2ATR')}，"
                     f"其中 {rate(share(len([x for x in loser_mfe if x >= 1]), len(loser_mfe)))} 曾经浮盈一个 2ATR 以上。")

    def after_row(name: str, items: list[dict]) -> dict:
        cells = {}
        for days in ("1", "5", "20"):
            values = after(items, days)
            cells[days] = {"avg": average(values), "continued": share(len([x for x in values if x > 0]), len(values))} if values else None
        return {"name": name, "count": len(items), "days": cells}

    loss_sum = _sum(t["pnl"] for t in losers)
    residuals = [v for t in stocks if (v := _residual(t)) is not None]
    return {
        "measured": n, "with_stop": len(with_stop),
        "tiles": {"avg_unit": avg_unit, "median_unit": median(units),
                  "sqn": avg_unit / sd * math.sqrt(min(n, 100)) if sd else None,
                  "avg_r": average(t["r"] for t in with_stop), "efficiency": average(t.get("efficiency_pct") for t in winners),
                  "beyond": {"count": len(beyond), "pnl": _sum(t["pnl"] for t in beyond),
                             "share": share(-_sum(t["pnl"] for t in beyond), -loss_sum)},
                  "residual": average(residuals), "residual_count": len(residuals)},
        "insights": lines,
        "histogram": histogram(units, 0.25, -3, 3),
        "leftover": leftover_part(stocks),
        "after": [after_row("盈利单", winners), after_row("亏损单", losers), after_row("全部", measured)],
        "spy_after": {days: average((t.get("spy_after_pct") or {}).get(days) for t in measured) for days in ("1", "5", "20")},
        "groups": {
            "location": table(group_trades(stocks, lambda t: below(LOCATION_BUCKETS, t.get("entry_location")), names(LOCATION_BUCKETS))),
            "move": table(group_trades(stocks, lambda t: below(MOVE_BUCKETS, t.get("entry_move_pct")), names(MOVE_BUCKETS))),
            "gap": table(group_trades(stocks, lambda t: below(GAP_BUCKETS, t.get("entry_gap_pct")), names(GAP_BUCKETS))),
            "exit_location": table(group_trades(stocks, lambda t: below(LOCATION_BUCKETS, t.get("exit_location")), names(LOCATION_BUCKETS))),
            "efficiency": table(group_trades(stocks, lambda t: below(EFFICIENCY_BUCKETS, t.get("efficiency_pct")), names(EFFICIENCY_BUCKETS))),
            "exit": table(group_trades(stocks, lambda t: facet(t, "exit"), FACET_ORDER["exit"])),
            "stop": table(group_trades(stocks, lambda t: facet(t, "stop"), FACET_ORDER["stop"])),
            "after": table(group_trades(stocks, lambda t: facet(t, "after"), FACET_ORDER["after"])),
        },
    }


GIVEBACK_HALF = 50   # 回吐超过最大浮盈的这么多（%）算「回吐过半」
EARLY_ATR = 1.0      # 卖出后又朝持仓方向走出这么多个 ATR 算「走早了」


def leftover_part(stocks: list[dict]) -> dict | None:
    """没拿到的钱（trade_context.leftover）：持仓期间从最大浮盈回吐了多少、卖出后 5 个交易日又走出多少，分盈利单和亏损单。
    只算有 MFE 的（隔夜持有的股票）。两个都是事后看的上限，加起来的金额比实际盈亏大得多（随便哪天卖，之后几天的最高价都比
    卖价高），所以按每笔平均的百分比看：

    - 回吐：平均最大浮盈、平均回吐（都占首日开仓价）；盈利单另看回吐占最大浮盈的比例（中位数）和回吐过半的比例，亏损单
      按定义回吐都超过最大浮盈，不算这两个
    - 走早：卖出后 5 天平均又走多少（%），按平仓那天的 ATR 折算后和同一只平时任意一天卖出的基线（early_base_atr）比，
      多出来的才是卖早；全部交易的「多出」带 95% 区间（按平仓那一周整块重抽），区间包含 0 就是看不出卖早

    金额（giveback、early）只放在说明里。"""
    items = [t for t in stocks if _is_num(t.get("mfe_pct"))]
    if not items:
        return None

    def row(name: str, group: list[dict], winners: bool) -> dict:
        gave = [t for t in group if _is_num(t.get("giveback_pct"))]
        early = [t for t in group if _is_num(t.get("early_pct"))]
        based = [t for t in early if _is_num(t.get("early_atr")) and _is_num(t.get("early_base_atr"))]
        won = [t for t in gave if t["pnl"] > 0 and _is_num(t.get("giveback_share"))] if winners else []
        return {
            "name": name, "count": len(group), "nav_avg": average(nav_of(t) for t in group),
            "mfe_avg": average(t["mfe_pct"] for t in group),
            "giveback_count": len(gave), "giveback_avg": average(t["giveback_pct"] for t in gave),
            "giveback_share": median(t["giveback_share"] for t in won) if won else None,
            "giveback_half": share(len([t for t in won if t["giveback_share"] > GIVEBACK_HALF]), len(won)) if won else None,
            "giveback": _sum(t.get("giveback_usd") or 0 for t in gave),
            "early_count": len(early), "early_avg": average(t["early_pct"] for t in early),
            "early_atr": average(t["early_atr"] for t in based), "early_base": average(t["early_base_atr"] for t in based),
            "early_excess": average(t["early_atr"] - t["early_base_atr"] for t in based),
            "early_far": share(len([t for t in early if (t.get("early_atr") or 0) >= EARLY_ATR]), len(early)),
            "early": _sum(t.get("early_usd") or 0 for t in early),
        }

    rows = [row("盈利单", [t for t in items if t["pnl"] > 0], True), row("亏损单", [t for t in items if t["pnl"] < 0], False),
            row("全部", items, True)]
    based = [t for t in items if _is_num(t.get("early_atr")) and _is_num(t.get("early_base_atr"))]
    found = stats.block_bootstrap_ci([t["early_atr"] - t["early_base_atr"] for t in based],
                                     [monday_of(t["exit_date"]) for t in based], runs=NAV_RUNS) if len(based) >= NAV_MIN else None
    low, high = found or (None, None)
    return {"rows": rows, "half": GIVEBACK_HALF, "atr": EARLY_ATR, "excess_low": low, "excess_high": high,
            "verdict": verdict(low, high)}


def _residual(t: dict) -> float | None:
    """持有期间这笔的收益扣掉 Beta × 同期 SPY（%，做空的 SPY 反过来）。"""
    ret, spy = t.get("return_pct"), t.get("spy_pct")
    if not _is_num(ret) or not _is_num(spy):
        return None
    sign = 1 if t.get("direction") == "long" else -1
    return ret - sign * (t["beta"] if _is_num(t.get("beta")) else 1.0) * spy


# ---------- 入场时的环境：大盘、个股、行业、财报、名单（都用开仓前一个交易日收盘的数据） ----------

def context_part(trades: list[dict]) -> dict:
    return {
        "covered": len([t for t in trades if _is_num(t.get("rsi"))]),
        "groups": {
            "spy": table(group_trades(trades, lambda t: facet(t, "market"), FACET_ORDER["market"])),
            "vix": table(group_trades(trades, lambda t: below(VIX_BUCKETS, t.get("vix")), names(VIX_BUCKETS))),
            "stock": table(group_trades(trades, lambda t: t.get("stock_trend"), TREND_ORDER)),
            "rsi": table(group_trades(trades, lambda t: below(RSI_BUCKETS, t.get("rsi")), names(RSI_BUCKETS))),
            "ma50": table(group_trades(trades, lambda t: below(MA50_BUCKETS, t.get("vs_ma50_atr")), names(MA50_BUCKETS))),
            "from_high": table(group_trades(trades, lambda t: below(FROM_HIGH_BUCKETS, t.get("from_high_pct")), names(FROM_HIGH_BUCKETS))),
            "atr": table(group_trades(trades, lambda t: below(ATR_BUCKETS, t.get("atr_pct")), names(ATR_BUCKETS))),
            "volume": table(group_trades(trades, lambda t: below(VOLUME_BUCKETS, t.get("rel_volume")), names(VOLUME_BUCKETS))),
            "earnings": table(group_trades(trades, lambda t: facet(t, "earnings"), FACET_ORDER["earnings"])),
            "sector": table(by_pnl(group_trades(trades, sector_of))),
            "lists": table(ordered(group_trades(trades, lists_label), LISTS_ORDER)),
            "scans": table(by_pnl(group_trades(trades, lambda t: [x for x in t.get("lists") or [] if not is_watch_list(x)]))),
        },
    }


# ---------- 对比：按一个维度分出 A、B 两组并排比；透视表：两个维度交叉 ----------

@dataclass(frozen=True)
class Choice:
    """对比和透视表选的维度：key 空着时按 default_comparison；a、b 不在这个维度的取值里时换成笔数最多的两个。"""
    key: str = ""
    a: str = ""
    b: str = ""
    rows: str = "hold"
    cols: str = "scaling"

    def __post_init__(self):
        for value in (self.key or "hold", self.rows, self.cols):
            if value not in DIMENSION_KEYS:
                raise ValueError(f"没有 {value} 这个维度")


def _values(trades: list[dict], f, order: list[str] | None) -> tuple[list[str], dict[str, int]]:
    """一个维度在这组交易里的取值和笔数：有顺序的按顺序（不在里面的排最后），没有的按笔数从多到少。"""
    counts: dict[str, int] = {}
    for t in trades:
        v = f(t)
        if v is not None:
            counts[v] = counts.get(v, 0) + 1
    rank = (lambda v: order.index(v) + 1 if v in order else 99) if order else (lambda v: -counts[v])
    return sorted(counts, key=rank), counts


# 第一版没有下单前检查、名单、AI 观点：这几个维度全是「没有」，不列
MAYBE_EMPTY = {"check", "lists", "prep", "source", "ai"}
NO_DATA_VALUES = {"检查记录还没有", "检查只管做多正股", "当时还没有名单", "当时没有 AI 结论", "上线前"}


def _varies(trades: list[dict], value) -> bool:
    """这个维度在这些交易里有没有两种以上有数的取值：只有一种的比不了。"""
    seen = set()
    for t in trades:
        v = value(t)
        if v is not None and v not in NO_DATA_VALUES:
            seen.add(v)
            if len(seen) > 1:
                return True
    return False


def compare_part(trades: list[dict], system_start: str | None, choice: Choice) -> dict:
    dims = {key: (name, f, order) for key, name, f, order in dimensions(system_start)}
    key, a, b = choice.key, choice.a, choice.b
    if not key:  # 默认先看系统上线前后，这组交易里没有两边的再看守没守规矩
        key, a, b = ("period", "上线前", "上线后") if system_start else ("discipline", "合规", "1 项")
        values = {dims[key][1](t) for t in trades}
        if a not in values or b not in values:
            key, a, b = "discipline", "合规", "1 项"
    name, f, order = dims[key]
    values, counts = _values(trades, f, order)
    a = a if a in values else (values[0] if values else None)
    b = b if b in values else (values[1] if len(values) > 1 else values[0] if values else None)
    group_a, group_b = [t for t in trades if f(t) == a], [t for t in trades if f(t) == b]
    return {
        "dimensions": [[k, v[0]] for k, v in dims.items() if k not in MAYBE_EMPTY or k in (key, choice.rows, choice.cols) or _varies(trades, v[1])],
        "key": key, "a": a, "b": b, "options": [{"value": v, "count": counts[v]} for v in values],
        "body": _compare_body(group_a, group_b) if group_a and group_b else None,
        "pivot": pivot(trades, dims, choice.rows, choice.cols),
    }


def _compare_body(group_a: list[dict], group_b: list[dict]) -> dict:
    sa, sb = summary(group_a), summary(group_b)
    fin = lambda x: x if _is_num(x) else None  # noqa: E731  利润因子没有亏损时是无穷大，不算差
    test = stats.cluster_diff([nav_of(t) for t in [*group_b, *group_a]], [True] * len(group_b) + [False] * len(group_a),
                              [week_of(t) for t in [*group_b, *group_a]])
    rows = []
    for label, va, vb, kind, better in [
        ("笔数", sa["count"], sb["count"], "count", 0),
        ("每笔平均占净值", sa["nav_avg"], sb["nav_avg"], "pct3", 1),
        ("合计占净值", sa["nav"], sb["nav"], "pct", 1),
        ("净盈亏", sa["net"], sb["net"], "money", 1),
        ("交易胜率", sa["win_rate"], sb["win_rate"], "rate", 1),
        ("利润因子", fin(sa["profit_factor"]), fin(sb["profit_factor"]), "num", 1),
        ("盈亏比", sa["payoff"], sb["payoff"], "num", 1),
        ("大亏（亏损超过净值 1%）", sa["big_losses"], sb["big_losses"], "count", -1),
        ("平均 2ATR 单位（股票）", average(t.get("unit_r") for t in group_a), average(t.get("unit_r") for t in group_b), "unit", 1),
        ("盈利单平均持仓天数", sa["hold_win"], sb["hold_win"], "num1", 0),
        ("亏损单平均持仓天数", sa["hold_loss"], sb["hold_loss"], "num1", -1),
        ("仓位占净值（中位数）", median((t.get("measures") or {}).get("share_pct") for t in group_a),
         median((t.get("measures") or {}).get("share_pct") for t in group_b), "pct", 0),
        ("摊低成本的比例", ratio_of(group_a, averaged_down), ratio_of(group_b, averaged_down), "rate", -1),
        ("有违规的比例", ratio_of(group_a, violations_of), ratio_of(group_b, violations_of), "rate", -1),
        ("手续费", sa["fees"], sb["fees"], "money", 0),
    ]:
        rows.append({"label": label, "kind": kind, "better": better, "a": va, "b": vb,
                     "diff": vb - va if _is_num(va) and _is_num(vb) else None})

    def cumulative(items: list[dict]) -> list[float]:  # 交易是平仓日新的在前；按占净值累加
        total, out = 0, []
        for t in reversed(items):
            total += nav_of(t) or 0
            out.append(total)
        return out

    intervals = [nav_interval(group_a), nav_interval(group_b)]
    return {"counts": [len(group_a), len(group_b)], "rows": rows, "series": [cumulative(group_a), cumulative(group_b)],
            "intervals": [list(i) for i in intervals],
            "test": {"diff": test["diff"], "t": test["t"], "p": test["p"]} if test else None}


def pivot(trades: list[dict], dims: dict, rows_key: str, cols_key: str) -> dict:
    """透视表：行、列各一个维度，格子是交叉那组交易的笔数、胜率、净盈亏、每笔平均占净值；最多 PIVOT_ROWS 行、PIVOT_COLS 列，
    合计按全部取值算（不只是列出来的）。max_abs 是列出来的格子里每笔平均占净值绝对值最大的，格子的颜色按它。"""
    (row_name, row_of, row_order), (col_name, col_of, col_order) = dims[rows_key], dims[cols_key]
    row_counts: dict[str, int] = {}
    col_counts: dict[str, int] = {}
    cells: dict[tuple[str, str], list[dict]] = {}
    for t in trades:
        r, c = row_of(t), col_of(t)
        if r is None or c is None:
            continue
        row_counts[r] = row_counts.get(r, 0) + 1
        col_counts[c] = col_counts.get(c, 0) + 1
        cells.setdefault((r, c), []).append(t)

    def rank(order, counts):
        return (lambda v: order.index(v) + 1 if v in order else 99) if order else (lambda v: -counts[v])

    rows = sorted(row_counts, key=rank(row_order, row_counts))[:PIVOT_ROWS]
    cols = sorted(col_counts, key=rank(col_order, col_counts))[:PIVOT_COLS]
    cell = lambda items: table(grouped(items, lambda t: "x", lambda t: t["pnl"], nav=nav_of))[0] if items else None  # noqa: E731
    grid = [[cell(cells.get((r, c), [])) for c in cols] for r in rows]
    listed = [g["nav_avg"] for line in grid for g in line if g and _is_num(g.get("nav_avg"))]
    return {
        "rows_key": rows_key, "cols_key": cols_key, "row_name": row_name, "col_name": col_name, "rows": rows, "cols": cols,
        "cells": grid,
        "row_totals": [cell([t for t in trades if row_of(t) == r and col_of(t) is not None]) for r in rows],
        "col_totals": [cell([t for t in trades if col_of(t) == c and row_of(t) is not None]) for c in cols],
        "max_abs": max([abs(x) for x in listed] + [0.01]),
    }


# ---------- 策略与复盘：打法（Playbook）、手工错误、情绪、R ----------

def playbook_part(trades: list[dict], notes: dict) -> dict:
    """按打法（交易标签的 A1：笔记、交易计划、下单前检查记的）分组；写了止损的交易有真正的 R（按首日仓位的初始风险）。"""
    setups = notes.get("setups") or {}
    note = lambda t: t.get("note") or {}  # noqa: E731
    setup_of = lambda t: facet(t, "setup") or "没写打法"  # noqa: E731
    with_stop = [t for t in trades if _is_num(t.get("r"))]
    rows = by_pnl(group_trades(trades, setup_of))
    rows += [{"name": name, "count": 0} for name in setups if not any(r["name"] == name for r in rows)]
    for r in rows:
        items = [t for t in trades if setup_of(t) == r["name"]]
        r["avg_r"] = average(t.get("r") for t in items)
        r["avg_unit"] = average(t.get("unit_r") for t in items)
    beyond = [t for t in with_stop if t["r"] < -1]
    return {
        "noted": len([t for t in trades if t.get("note")]), "with_setup": len([t for t in trades if setup_of(t) not in ("没写打法", "上线前")]),
        "planned": len(with_stop),
        "setups": table(rows),
        "mistakes": table(by_pnl(group_trades([t for t in trades if mistakes_of(t)], mistakes_of), reverse=False)),
        "emotions": table(by_pnl(group_trades(trades, lambda t: note(t).get("emotion")))),
        "plan": {"avg_r": average(t["r"] for t in with_stop), "beyond": len(beyond), "beyond_pnl": _sum(t["pnl"] for t in beyond),
                 "avg_rr": average(note(t).get("plan_rr") for t in with_stop)} if with_stop else None,
    }


# ---------- 账户：净值、收益率、风险、回撤、敞口、资金流水、对比基准（不受顶部筛选影响，有自己的时间范围） ----------

SERIES_FIELDS = ("day", "equity", "cash", "deposits", "flow", "pnl", "index", "bench", "shadow", "long", "short", "count", "rf")


def _benchmarks(account: dict, series: list[dict]) -> list[dict]:
    """几组对比基准每天收盘的指数，和 series 一天对一天（account.account_view 的 benchmarks、bench_index，第一天 = 1）。
    以前导入的没有 bench_index：用 series 里 config.benchmark 的收盘价当唯一的一组。"""
    rows = {row[0]: row[1:] for row in account.get("bench_index") or []}
    found = []
    for k, meta in enumerate(account.get("benchmarks") or []):
        index = [rows[p["day"]][k] if p["day"] in rows else None for p in series]
        if index and _is_num(index[0]):
            found.append({**meta, "index": index})
    if found:
        return found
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


def _returns(values: list) -> list[float | None]:
    """逐日的指数 → 第 2 天起每天的收益，前后有缺的是 None。"""
    return [b / a - 1 if _is_num(a) and _is_num(b) and a else None for a, b in zip(values, values[1:])]


def _versus(points: list[dict], whole: bool, ret: float | None, index: list, riskfree: list[float], bench: dict) -> dict:
    """区间里账户对一组基准（performance.py 的口径）：基准的收益和最大回撤、几何超额、Beta 和 Alpha、相关、跟踪误差、
    信息比率、上行下行捕获，以及「同样的出入金都买它」的期末市值、盈亏、和账户差多少、资金加权收益。index 是这组基准
    从区间起点起每天的指数。"""
    bench_ret = growth(index[-1], index[0]) if _is_num(index[-1]) and _is_num(index[0]) else None
    value, flows, length = _cashflows(points, whole)
    shadow = None
    if all(_is_num(x) for x in index):
        shadow = performance.same_flows(index, [p["flow"] or 0.0 for p in points], 0, value)[-1]
    invested = value + _sum(a for _, a in flows)
    rel = performance.relative(_returns([p["index"] for p in points]), _returns(index), riskfree[1:]) or {}
    return {
        "key": bench["key"], "name": bench["name"], "ret": bench_ret,
        "excess": performance.geometric_excess(ret, bench_ret),
        "drawdown": performance.max_drawdown([x for x in index if _is_num(x)]),
        "shadow_end": shadow, "shadow_pnl": shadow - invested if shadow is not None else None,
        "gap": points[-1]["equity"] - shadow if shadow is not None else None,
        "shadow_mwr": _pct(performance.money_weighted(value, flows, shadow, length)) if shadow is not None else None,
        **{k: rel.get(k) for k in ("beta", "alpha_bp", "alpha_t", "alpha_annual", "correlation", "tracking_error",
                                   "info_ratio", "active_t", "up_capture", "down_capture")},
        "paired_days": rel.get("days"),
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
    """会影响账户数字的提醒（记录有缺口、导出不是最新）放最上面，估算了哪些持仓之类的写成一行小字。"""
    coverage, estimated = account.get("coverage") or {}, account.get("estimated") or {}
    warnings = list(account.get("warnings") or [])
    for start, end in coverage.get("gaps") or []:
        warnings.append(f"{start} – {end} 没有被任何一份 JSON 导出覆盖。这几天如果有成交或出入金，现金和持仓会算错：在嘉信导出这段时间的"
                        "交易历史放进 inbox，再运行一次。")
    if coverage.get("to") and coverage["to"] < (account.get("as_of") or ""):
        warnings.append(f"导出的交易历史截至 {coverage['to']}，之后的成交和出入金还没算进去，最近几天的净值按那时的持仓估算。")
    notes = []
    if estimated.get("days"):
        symbols = estimated.get("symbols") or []
        notes.append(f"{estimated['days']} 个交易日有持仓拿不到收盘价，按最近一次成交价估算："
                     f"{'、'.join(option_label(s) for s in symbols[:8])}{f' 等 {len(symbols)} 个' if len(symbols) > 8 else ''}。")
    if coverage.get("csv_files"):
        notes.append(f"inbox 里有 {coverage['csv_files']} 份 CSV：CSV 不带导出的起止日期，检查不了缺口，以后建议导出 JSON。")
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
                       "versus": [_versus(points, period["all"], period["ret"], b["index"][start:], riskfree[start:], b)
                                  for b in benches],
                       **_drawdowns(points), "flows": _flows(account, period["from"], period["to"])}
    holdings = [{"name": p.get("label") or p["symbol"], "estimated": p.get("source") == "fill", "asset": p.get("asset"),
                 "quantity": p.get("quantity"), "price": p.get("price"), "value": p.get("value"),
                 "share": share(p.get("value"), last["equity"])} for p in account.get("positions") or []]
    holdings.append({"name": "现金", "estimated": False, "asset": None, "quantity": None, "price": None, "value": last["cash"],
                     "share": share(last["cash"], last["equity"])})
    primary = account.get("primary")
    return {
        "benchmark": account.get("benchmark") or "SPY",
        # 几组对比基准（每天收盘的指数，第一天 = 1，页面按选中的范围从 start 起截）；primary 是主动仓的主基准
        "benchmarks": [{k: b[k] for k in ("key", "name", "weights", "missing", "index")} for b in benches],
        "primary": primary if any(b["key"] == primary for b in benches) else None,
        "series": {key: [p[key] for p in series]
                   for key in ("day", "equity", "deposits", "flow", "pnl", "shadow", "long", "short", "count")}
        | {"exposure": [share(p["long"] - p["short"], p["equity"]) if _is_num(p["long"]) else None for p in series]},
        "last": {"day": last["day"], "equity": last["equity"], "cash": last["cash"], "invested": last["equity"] - last["cash"],
                 "deposits": last["deposits"], "pnl": last["pnl"],
                 "change": growth(last["index"], previous["index"]) if previous else None},
        "ranges": ranges,
        "months": _period_table(series, "month", benches), "years": _period_table(series, "year", benches),
        "holdings": holdings, "notices": _notices(account),
    }


# ---------- 单笔交易的 K 线 ----------

def trade_chart(data: dict, trade_id: str) -> dict | None:
    """单笔交易展开时的 K 线：标的从开仓前 CHART_BEFORE 根到平仓后 CHART_AFTER 根的日线、持仓期间的阴影和价位线
    （股票才画入场、出场、首日开仓价往下 2 倍 ATR 的波动单位、写下的止损和目标）。没有这笔交易时是 None，没有标的的日线时 bars 是空的。"""
    t = next((t for t in [*(data.get("open_trades") or []), *(data.get("trades") or [])] if t["id"] == trade_id), None)
    if t is None:
        return None
    every = (data.get("bars") or {}).get(t["underlying"]) or []
    first = next((i for i, b in enumerate(every) if b[0] >= t["entry_date"]), None)
    until = t.get("exit_date") or data["as_of"]
    stock, long = t.get("asset") == "stock", t.get("direction") == "long"
    if first is None:
        return {"bars": [], "shade": None, "lines": [], "fills_at_price": stock}
    last = first
    while last + 1 < len(every) and every[last + 1][0] <= until:
        last += 1
    note = t.get("note") or {}
    opened = t.get("first_price") or t["fills"][0][3]
    unit = opened * (1 - (1 if long else -1) * 2 * t["atr_pct"] / 100) if stock and _is_num(t.get("atr_pct")) else None
    stop = t.get("stop") or {}
    # 入场线和入场那一侧的买卖点同色：做多是买入的蓝，做空是卖出的橙
    lines = [
        {"price": t.get("avg_entry"), "title": "入场", "tone": "buy" if long else "sell", "style": "solid"},
        {"price": t.get("avg_exit"), "title": "已平部分" if t.get("open") else "出场", "tone": "sell" if long else "buy", "style": "solid"},
        {"price": unit, "title": "2ATR（波动单位）", "tone": "text2", "style": "dotted"},
        {"price": stop.get("price"), "title": f"止损（{stop['source']}）" if stop else "止损", "tone": "warn", "style": "dashed"},
        {"price": note.get("target") or (t.get("plan") or {}).get("target"), "title": "计划目标", "tone": "text2", "style": "dashed"},
    ] if stock else []
    return {"bars": every[max(0, first - CHART_BEFORE):min(len(every), last + CHART_AFTER + 1)],
            "shade": {"from": t["entry_date"], "to": until},
            "lines": [line for line in lines if _is_num(line["price"])], "fills_at_price": stock}


def attach(data: dict) -> dict:
    """交易日志的数据加上不筛选的统计（stats）和账户页签的数字（account_view），存之前调用。"""
    return {**data, "stats": trade_stats(data), "account_view": account_view(data.get("account") or {})}
