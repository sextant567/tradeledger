"""技术指标。输入是按日期升序的日线 DataFrame（列 Open/High/Low/Close/Volume），全部为纯函数。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .util import div

TRADING_DAYS_PER_YEAR = 252
BETA_WEEKS = 104
BETA_MIN_WEEKS = 52
BLUME = (0.67, 0.33)


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def wilder(s: pd.Series, n: int) -> pd.Series:
    """Wilder 平滑，RSI、ATR、ADX 的标准算法。"""
    return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = wilder(delta.clip(lower=0), n)
    loss = wilder(-delta.clip(upper=0), n)
    value = 100 - 100 / (1 + gain / loss)
    # 窗口内没有下跌时 RSI=100；完全横盘时取中性值 50
    return value.where(loss != 0, np.where(gain > 0, 100.0, 50.0))


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["Close"].shift(1)
    return pd.concat(
        [df["High"] - df["Low"], (df["High"] - prev_close).abs(), (df["Low"] - prev_close).abs()],
        axis=1,
    ).max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return wilder(true_range(df), n)


def raw_beta(close: pd.Series, benchmark: pd.Series, weeks: int = BETA_WEEKS) -> float | None:
    """最近 weeks 周的周收益（周五收盘，那周周五休市按那周最后一个交易日）对基准回归的斜率：基准涨跌 1%，平均涨跌多少。
    共同的周不到 BETA_MIN_WEEKS 时是 None。"""
    weekly = pd.concat([close.resample("W-FRI").last(), benchmark.resample("W-FRI").last()], axis=1)
    returns = weekly.pct_change(fill_method=None).dropna().tail(weeks)
    if len(returns) < BETA_MIN_WEEKS or not returns.iloc[:, 1].var():
        return None
    return div(returns.iloc[:, 0].cov(returns.iloc[:, 1]), returns.iloc[:, 1].var())


def beta(close: pd.Series, benchmark: pd.Series, weeks: int = BETA_WEEKS) -> float | None:
    """相对基准的 Beta（Blume 调整后，见 BLUME）。账户风险页、下单前检查的规矩闸门、数据档案、卖出看跌都用它。"""
    raw = raw_beta(close, benchmark, weeks)
    return None if raw is None else BLUME[0] * raw + BLUME[1]


def to_weekly(df: pd.DataFrame) -> pd.DataFrame:
    """日线合成周线（周五为一周结束；本周还没过完时，最后一根是当周至今）。"""
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    return df.resample("W-FRI").agg(agg).dropna(subset=["Close"])
