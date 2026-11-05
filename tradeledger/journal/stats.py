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

import numpy as np

T_CONFIDENCE = 0.95


# ---------- 分布 ----------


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


# ---------- 资金加权收益 ----------


