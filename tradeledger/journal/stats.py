"""统计检验的几个小工具（不引 scipy）：重叠持有期的 Newey–West t、t 分布和正态分布、按组整块重抽的自助法区间、
Benjamini–Hochberg 多重比较校正、二项检验、秩相关、Brier 分数、资金加权收益（XIRR）。

为什么要这些：
- 每天一条信号、持有 20 天，相邻两天的收益重叠 19 天，按天平均以后的序列强自相关，普通 t 值会被放大好几倍。方差用
  Newey–West（1987，Bartlett 核）估，滞后取持有期 − 1 个交易日；序列要按交易日排好，没有信号的日子留空，不能删掉
- 交易之间不独立（同一周、同一只、同一种行情），区间按组（例如开仓那一周）整块重抽
- 二十多个分组同时比，总有几组看着「显著」：按 Benjamini–Hochberg（1995）控制错误发现率
- 命中率要和同期的基准率比，不是和 50% 比：二项检验
"""
from __future__ import annotations

import math
from collections.abc import Hashable, Sequence
from datetime import date

import numpy as np

T_CONFIDENCE = 0.95


# ---------- 分布 ----------

def normal_cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


def _betacf(a: float, b: float, x: float) -> float:
    """不完全 Beta 函数的连分式（Numerical Recipes 6.4）。"""
    tiny, eps = 1e-300, 3e-16
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1) < eps:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """正则化的不完全 Beta 函数 I_x(a, b)。"""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1 - front * _betacf(b, a, 1 - x) / b


def t_cdf(t: float, df: float) -> float:
    """自由度 df 的 t 分布的分布函数。"""
    if df <= 0:
        raise ValueError("自由度要大于 0")
    tail = 0.5 * betainc(df / 2, 0.5, df / (df + t * t))
    return 1 - tail if t >= 0 else tail


def t_two_sided_p(t: float, df: float) -> float:
    return 2 * (1 - t_cdf(abs(t), df))


def t_critical(df: float, confidence: float = T_CONFIDENCE) -> float:
    """双侧检验的临界值：|t| 超过它才在 confidence 下显著（df = 2 时是 4.30，df = 30 时是 2.04）。"""
    target = 1 - (1 - confidence) / 2
    low, high = 0.0, 1000.0
    for _ in range(200):
        mid = (low + high) / 2
        low, high = (mid, high) if t_cdf(mid, df) < target else (low, mid)
    return (low + high) / 2


# ---------- 重叠样本的 t 值 ----------

def newey_west(values: Sequence[float | None], lag: int) -> dict | None:
    """按交易日排好的序列（没有观测的日子是 None）的均值、Newey–West t 和近似独立的样本数。

    滞后按交易日算：持有 h 天的收益，lag = h − 1。没有观测的日子不参与自协方差（成对都有才算）。独立样本约等于
    交易日数 ÷ (lag + 1)，t 值按这个自由度判断显著不显著；独立样本不到 3 个时不给 t。"""
    x = np.array([np.nan if v is None else float(v) for v in values], dtype=float)
    ok = np.isfinite(x)
    n = int(ok.sum())
    if n < 3:
        return None
    mean = float(x[ok].mean())
    e = np.where(ok, x - mean, 0.0)
    var = float(e @ e) / n
    for k in range(1, min(lag, len(x) - 1) + 1):
        var += 2 * (1 - k / (lag + 1)) * float(e[k:] @ e[:-k]) / n
    span = int(np.flatnonzero(ok)[-1] - np.flatnonzero(ok)[0] + 1)
    independent = span / (lag + 1)
    t = mean / math.sqrt(var / n) if var > 0 and independent >= 3 else None
    df = max(independent - 1, 1.0)
    return {"mean": mean, "t": t, "observations": n, "independent": round(independent, 1),
            "p": t_two_sided_p(t, df) if t is not None else None,
            "critical": t_critical(df) if independent >= 3 else None}


# ---------- 自助法、多重比较、二项检验 ----------

def block_bootstrap_ci(values: Sequence[float], groups: Sequence[Hashable], *, runs: int = 2000, seed: int = 0,
                       confidence: float = T_CONFIDENCE) -> tuple[float, float] | None:
    """均值的区间：按组整块有放回地重抽（组内的观测一起抽），每次算 Σ值 ÷ 个数。组不到 5 个时是 None。"""
    pairs = [(g, float(v)) for v, g in zip(values, groups) if v is not None and math.isfinite(v)]
    keys = sorted({g for g, _ in pairs}, key=str)
    if len(keys) < 5:
        return None
    index = {k: i for i, k in enumerate(keys)}
    sums, counts = np.zeros(len(keys)), np.zeros(len(keys))
    for g, v in pairs:
        sums[index[g]] += v
        counts[index[g]] += 1
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(keys), size=(runs, len(keys)))
    means = sums[picks].sum(axis=1) / counts[picks].sum(axis=1)
    tail = (1 - confidence) / 2
    return float(np.quantile(means, tail)), float(np.quantile(means, 1 - tail))


def cluster_diff(values: Sequence[float], inside: Sequence[bool], clusters: Sequence[Hashable]) -> dict | None:
    """一组（inside 为真的）和其余的均值之差，t 值按组（clusters，例如开仓那一周）聚类的稳健标准误（对 [1, 组内] 回归的
    三明治估计，小样本校正 G/(G−1)·(n−1)/(n−2)），自由度 G − 1；se 是这个差的标准误。两边都要有观测、组不到 5 个时是 None。"""
    keep = [(float(v), bool(d), c) for v, d, c in zip(values, inside, clusters) if v is not None and math.isfinite(v)]
    n = len(keep)
    if n < 3:
        return None
    y = np.array([v for v, _, _ in keep])
    d = np.array([1.0 if flag else 0.0 for _, flag, _ in keep])
    ones = int(d.sum())
    _, index = np.unique(np.array([str(c) for _, _, c in keep]), return_inverse=True)
    g = int(index.max()) + 1
    if g < 5 or ones == 0 or ones == n:
        return None
    m1, m0 = y[d == 1].mean(), y[d == 0].mean()
    resid = y - np.where(d == 1, m1, m0)
    x = np.column_stack([np.ones(n), d])
    xtx_inv = np.linalg.inv(x.T @ x)
    scores = np.zeros((g, 2))
    np.add.at(scores, index, x * resid[:, None])
    cov = xtx_inv @ (scores.T @ scores) @ xtx_inv * g / (g - 1) * (n - 1) / max(n - 2, 1)
    se = math.sqrt(cov[1, 1]) if cov[1, 1] > 0 else 0.0
    t = float((m1 - m0) / se) if se else None
    return {"diff": float(m1 - m0), "se": se or None, "t": t, "p": t_two_sided_p(t, g - 1) if t is not None else None,
            "clusters": g}


def bh_fdr(pvalues: Sequence[float | None]) -> list[float | None]:
    """Benjamini–Hochberg 校正后的 q 值，和输入一一对应（None 原样留着、不算进检验的个数）。"""
    present = [(i, p) for i, p in enumerate(pvalues) if p is not None]
    m = len(present)
    out: list[float | None] = [None] * len(pvalues)
    running = 1.0
    for rank, (i, p) in reversed(list(enumerate(sorted(present, key=lambda x: x[1]), start=1))):
        running = min(running, p * m / rank)
        out[i] = min(running, 1.0)
    return out


def binom_two_sided(k: int, n: int, p: float) -> float | None:
    """精确的二项检验（双侧，按「不比观测到的结果更可能」的结果求和）：n 次里 k 次成功，基准概率 p。"""
    if n <= 0 or not 0 < p < 1:
        return None
    logs = [math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p) + (n - i) * math.log(1 - p)
            for i in range(n + 1)]
    observed = logs[k]
    total = sum(math.exp(v) for v in logs if v <= observed + 1e-7)
    return min(1.0, total)


def spearman(xs: Sequence[float], ys: Sequence[float]) -> dict | None:
    """秩相关（Spearman，同值取平均名次）和按 t = ρ√((n−2)/(1−ρ²))、自由度 n − 2 的双侧 p（当作独立样本，相关时偏乐观）。
    不到 3 对、或有一边全一样时是 None。"""
    pairs = [(float(x), float(y)) for x, y in zip(xs, ys) if x is not None and y is not None and math.isfinite(x) and math.isfinite(y)]
    n = len(pairs)
    if n < 3:
        return None
    rx = _ranks([x for x, _ in pairs])
    ry = _ranks([y for _, y in pairs])
    if not rx.std() or not ry.std():
        return None
    rho = float(np.corrcoef(rx, ry)[0, 1])
    if abs(rho) >= 1 - 1e-12:  # 名次完全一致（或完全相反）：n! 种排列里只有 2 种，精确的 p
        return {"rho": round(rho), "n": n, "p": min(1.0, 2 / math.factorial(n))}
    t = rho * math.sqrt((n - 2) / (1 - rho * rho))
    return {"rho": rho, "n": n, "p": t_two_sided_p(t, n - 2)}


def _ranks(values: Sequence[float]) -> np.ndarray:
    """名次（从 1 起），同值取平均名次。"""
    x = np.asarray(values, dtype=float)
    order = np.argsort(x, kind="mergesort")
    ranks = np.empty(len(x))
    ranks[order] = np.arange(1, len(x) + 1)
    for value in np.unique(x):
        tied = x == value
        if tied.sum() > 1:
            ranks[tied] = ranks[tied].mean()
    return ranks


def brier(probs: Sequence[float], outcomes: Sequence[bool]) -> float | None:
    """Brier 分数：(说的概率 − 实际 0/1)² 的平均，越小越好；一律说 50% 是 0.25。"""
    pairs = [(p, 1.0 if o else 0.0) for p, o in zip(probs, outcomes) if p is not None and o is not None]
    return sum((p - o) ** 2 for p, o in pairs) / len(pairs) if pairs else None


# ---------- 资金加权收益 ----------

def xirr(flows: Sequence[tuple[date, float]]) -> float | None:
    """资金加权收益（年化的内部收益率）：flows 是 (日期, 金额)，投入为负、取回为正，最后一笔放期末市值（正）。
    按日历日 / 365 折现；解不出（现金流全同号、或在 −99.9% ~ 1000% 之外）时是 None。"""
    rows = sorted((d, float(a)) for d, a in flows if a)
    if len(rows) < 2 or all(a > 0 for _, a in rows) or all(a < 0 for _, a in rows):
        return None
    start = rows[0][0]
    years = np.array([(d - start).days / 365 for d, _ in rows])
    amounts = np.array([a for _, a in rows])

    def npv(rate: float) -> float:
        return float((amounts / (1 + rate) ** years).sum())

    low, high = -0.999, 10.0
    f_low, f_high = npv(low), npv(high)
    if f_low * f_high > 0:
        return None
    for _ in range(200):
        mid = (low + high) / 2
        f_mid = npv(mid)
        if f_low * f_mid <= 0:
            high, f_high = mid, f_mid
        else:
            low, f_low = mid, f_mid
    return (low + high) / 2


def period_from_annual(rate: float | None, days: int) -> float | None:
    """年化收益换回 days 个日历日的区间收益（不满一年的资金加权收益只给区间数，不年化）。"""
    return None if rate is None else (1 + rate) ** (days / 365) - 1
