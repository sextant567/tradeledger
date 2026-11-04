"""账户、主动仓和基准比的几个数：account.py 逐日算净值指数，journal_stats.py 的账户页签按区间算。

口径（Bacon《Practical Portfolio Performance Measurement and Attribution》；晨星的捕获率；Lo 2002 的夏普比率标准误）：
- 每天的收益按 Modified Dietz：r = (收盘净值 − 前一天净值 − 出入金) ÷ (前一天净值 + 0.5 × 出入金)，出入金当作日中到账。
  导出里只有日期、没有钟点，日中是开盘前到账、收盘后到账两头的折中（大额出入金那天两头能差好几个百分点）。
  前一天净值是 0 的（开户那天），钱只能是到账以后才投出去，按开盘前到账
- 基准：几只按权重每天收盘再平衡，用含分红的复权收盘价
- 超额是几何的：(1 + 账户) ÷ (1 + 基准) − 1，几段能连乘
- Beta、Alpha：账户和基准每天各减无风险收益后回归；Alpha 是每天的截距，t 值用 Newey–West（滞后 4·(n/100)^(2/9)）
- 跟踪误差 = 每天的主动收益（账户 − 基准）的标准差 × √252；信息比率 = 主动收益的均值 ÷ 标准差 × √252
- 上行 / 下行捕获：基准涨（跌）的日子，账户的几何平均日收益 ÷ 基准的几何平均日收益
- 同样的出入金：区间起点那天收盘把账户净值全换成基准，之后每笔出入金当天收盘买入（出金卖出）
- 资金加权收益：区间起点的净值、区间内的出入金、终点净值的内部收益率，按整段复利（不年化）
- 不满 ANNUAL_DAYS 个交易日不给年化收益、卡玛比率、年化 Alpha（几个月的收益外推成一年没有意义）；年化波动、跟踪误差、
  夏普这类按 √252 换算单位的照给，夏普带 95% 区间
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

import pandas as pd

from .stats import newey_west

ANNUAL_DAYS = 252  # 不满这么多个交易日不年化收益
MIN_DAYS = 20      # 不满这么多个交易日不算 Beta、波动这些
FLOW_WEIGHT = 0.5  # 出入金按日中到账
Z95 = 1.959964


def dietz(previous: float, flow: float, equity: float) -> float | None:
    """一天的收益（Modified Dietz）：前一天收盘净值 previous、当天出入金 flow（入金为正）、当天收盘净值 equity。
    分母不是正数（账户还是空的）时是 None；亏到本钱没了（-100% 及以下）也是 None：净值指数只能是正数，乘不过这一天。
    导出没从开户起时最常见：开头的入金不在里面，现金少算，净值算成负的。"""
    base = previous + (FLOW_WEIGHT if previous > 0 else 1.0) * flow
    if base <= 0:
        return None
    change = (equity - previous - flow) / base
    return change if change > -1 else None


def mix_index(closes: dict[str, pd.Series], weights: dict[str, float], days: Sequence[date]) -> tuple[list[float] | None, list[str]]:
    """一组基准在 days 每天收盘的指数（第一天 = 1）：各成分含分红的复权收盘价的日收益按权重加权（每天再平衡），连乘。

    成分哪天没有收盘价（数据缺）这一天按前一个收盘价算，涨跌并到下一个有价的日子，这些日子放进返回的 missing，不再静默
    当成 0；有成分没有日线、或者 days 第一天还没有价格时是 (None, [])。"""
    if not days:
        return None, []
    stamps = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    returns = pd.Series(0.0, index=stamps)
    missing: set[str] = set()
    for symbol, weight in weights.items():
        series = closes.get(symbol)
        series = series.dropna() if series is not None else None
        if series is None or series.empty or series.index[0] > stamps[0]:
            return None, []
        series = series[~series.index.duplicated(keep="last")].sort_index()
        missing |= {d.date().isoformat() for d in stamps.difference(series.index)}
        price = series.reindex(series.index.union(stamps)).ffill().reindex(stamps)
        returns += price.pct_change().fillna(0.0) * weight
    return [float(x) for x in (1 + returns).cumprod()], sorted(missing)


def same_flows(index: Sequence[float], flows: Sequence[float], start: int, value: float) -> list[float]:
    """同样的出入金买这组基准：start 那天收盘有 value（区间起点的账户净值；从开户算就是开户那天的入金），之后每天收盘
    按 flows[i] 买入（负数卖出）。返回 start 起每天收盘的市值。"""
    units = value / index[start]
    out = [value]
    for i in range(start + 1, len(index)):
        units += flows[i] / index[i]
        out.append(units * index[i])
    return out


def money_weighted(value: float, flows: Sequence[tuple[int, float]], end: float, length: int) -> float | None:
    """整段的资金加权收益（内部收益率，按整段复利、不年化）：第 0 天值 value，第 t 天（日历日）进来 flows 里的钱（入金为正、
    出金为负），第 length 天值 end。解不出（不在 −99% ~ +1000% 之间）时是 None。"""
    if length <= 0 or value <= 0 and not any(a > 0 for _, a in flows):
        return None
    terms = [(1.0, value)] + [((length - t) / length, a) for t, a in flows if a]

    def gap(r: float) -> float:
        return sum(a * (1 + r) ** w for w, a in terms) - end

    low, high = -0.99, 10.0
    g_low, g_high = gap(low), gap(high)
    if g_low * g_high > 0:
        return None
    for _ in range(200):
        mid = (low + high) / 2
        g_mid = gap(mid)
        if g_low * g_mid <= 0:
            high = mid
        else:
            low, g_low = mid, g_mid
    return (low + high) / 2


def riskfree_daily(days: Sequence[date], annual_pct: Sequence[float | None]) -> list[float]:
    """每天的无风险收益：前一个交易日的年利率（%，国库券的债券等价收益率，单利、一年 365 天）× 中间隔的日历日 ÷ 365，
    周末的利息算在周一。第一天和没有利率的日子是 0。"""
    out = [0.0]
    for i in range(1, len(days)):
        rate = annual_pct[i - 1]
        gap = (days[i] - days[i - 1]).days
        out.append(rate / 100 * gap / 365 if rate is not None and math.isfinite(rate) else 0.0)
    return out


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


def _sd(xs: Sequence[float]) -> float:
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else 0.0


def _lag(n: int) -> int:
    return int(4 * (n / 100) ** (2 / 9))


def _geo_mean(xs: Sequence[float]) -> float | None:
    """几何平均。有一天亏到 -100% 及以下时没有定义，是 None。"""
    return math.exp(sum(math.log1p(x) for x in xs) / len(xs)) - 1 if all(x > -1 for x in xs) else None


def sharpe(excess: Sequence[float]) -> dict | None:
    """夏普比率（按 √252 年化）和 95% 区间：每天超过无风险的收益的均值 ÷ 标准差，标准误按 Lo（2002）的独立同分布近似
    √((1 + SR²/2) ÷ n)。不到 MIN_DAYS 天、或者没有波动时是 None。"""
    if len(excess) < MIN_DAYS:
        return None
    s = _sd(excess)
    if not s:
        return None
    sr = _mean(excess) / s
    se = math.sqrt((1 + sr * sr / 2) / len(excess))
    scale = math.sqrt(ANNUAL_DAYS)
    return {"value": sr * scale, "low": (sr - Z95 * se) * scale, "high": (sr + Z95 * se) * scale}


def relative(account: Sequence[float | None], bench: Sequence[float | None], riskfree: Sequence[float]) -> dict | None:
    """账户（或主动仓）每天的收益对基准：Beta、每天的 Alpha（基点）和它的 t 值、相关、跟踪误差、信息比率和主动收益的 t 值、
    上行 / 下行捕获（%）。三个序列一一对应，账户或基准是 None 的日子不算；不到 MIN_DAYS 天是 None。"""
    rows = [(a, b, f) for a, b, f in zip(account, bench, riskfree) if a is not None and b is not None]
    n = len(rows)
    if n < MIN_DAYS:
        return None
    y = [a - f for a, _, f in rows]
    x = [b - f for _, b, f in rows]
    mx, my = _mean(x), _mean(y)
    var_x = sum((v - mx) ** 2 for v in x) / (n - 1)
    var_y = sum((v - my) ** 2 for v in y) / (n - 1)
    cov = sum((u - mx) * (v - my) for u, v in zip(x, y)) / (n - 1)
    beta = cov / var_x if var_x else None
    lag = _lag(n)
    alpha = newey_west([v - beta * u for u, v in zip(x, y)], lag) if beta is not None else None
    active = [a - b for a, b, _ in rows]
    te = _sd(active)
    t_active = newey_west(active, lag)
    up = [(a, b) for a, b, _ in rows if b > 0]
    down = [(a, b) for a, b, _ in rows if b < 0]

    def capture(pairs: list[tuple[float, float]]) -> float | None:
        if not pairs:
            return None
        mean, base = _geo_mean([a for a, _ in pairs]), _geo_mean([b for _, b in pairs])
        return mean / base * 100 if mean is not None and base else None

    return {
        "days": n, "beta": beta,
        "alpha_bp": alpha["mean"] * 1e4 if alpha else None, "alpha_t": alpha["t"] if alpha else None,
        "alpha_annual": alpha["mean"] * ANNUAL_DAYS * 100 if alpha and n >= ANNUAL_DAYS else None,
        "correlation": cov / math.sqrt(var_x * var_y) if var_x and var_y else None,
        "tracking_error": te * math.sqrt(ANNUAL_DAYS) * 100,
        "info_ratio": _mean(active) / te * math.sqrt(ANNUAL_DAYS) if te else None,
        "active_t": t_active["t"] if t_active else None,
        "up_capture": capture(up), "down_capture": capture(down),
    }


def max_drawdown(index: Sequence[float]) -> float:
    """最大回撤（%，负数）：每天离之前最高点的最大距离。"""
    peak, worst = -math.inf, 0.0
    for x in index:
        peak = max(peak, x)
        if peak > 0:
            worst = min(worst, (x / peak - 1) * 100)
    return worst


def geometric_excess(account_pct: float | None, bench_pct: float | None) -> float | None:
    """几何超额（%）：(1 + 账户) ÷ (1 + 基准) − 1。"""
    if account_pct is None or bench_pct is None or bench_pct <= -100:
        return None
    return ((1 + account_pct / 100) / (1 + bench_pct / 100) - 1) * 100
