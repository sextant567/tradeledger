"""每笔交易的进出场质量和单笔 K 线要的日线，粒度是一天。

券商导出只有成交日期、没有时间，所以 MAE / MFE（持仓期间最大浮亏、最大浮盈）以首日开仓均价为基准（不被之后的加仓摊薄），
用持仓期间每天的最高最低价；开仓、平仓当天的高低点可能出现在成交之前或之后，所以是上限；当天开当天平的不算（日线看不出
日内先后）。价格在拆股复权的日线上比，成交价除以成交那天的拆股因子换到同一口径。期权和还没平仓的不算这些。

入场环境（大盘、VIX、RSI、均线、52 周高点、财报、行业）11-04 删了：见 docs/tradezella-replace.md 第 3.4 节。
"""
from __future__ import annotations

import logging
import math
import time
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf

from . import renames, store
from .journal import Trade
from .market import PAUSE, expected_session, split_adjusted
from .util import clean, num

log = logging.getLogger(__name__)


CHART_BEFORE, CHART_AFTER = 30, 15  # 单笔 K 线开仓前、平仓后各显示几根
CHART_MARGIN_DAYS = 60              # 第一次取日线往最早一笔交易前多取几天：够开仓前那 30 根


# ---------- 计算（纯函数） ----------

def prepare_bars(df: pd.DataFrame) -> pd.DataFrame:
    """实际成交价日线（store.BarCache）换成拆股复权的口径，另带 factor（实际成交价 = 复权价 × factor），成交价除以成交那天的
    factor 才和高低点比得上。"""
    return split_adjusted(df)[["Open", "High", "Low", "Close", "factor"]].copy()


def _factor(bars: pd.DataFrame, day: date) -> float:
    """那天的拆股因子：成交价 ÷ 它 = 复权口径的价格。拆股当天生效（当天的成交已经是拆股后的价格）。"""
    if "factor" not in bars or not len(bars):
        return 1.0
    stamp = pd.Timestamp(day)
    if stamp < bars.index[0]:
        return float(bars["factor"].iloc[0])
    return float(bars["factor"].asof(stamp))


def _adjusted_average(fills: list, bars: pd.DataFrame) -> tuple[float, float] | None:
    """一组成交在复权口径下的 (平均价, 股数)：金额不变，股数 × 因子。"""
    shares = sum(f.quantity * _factor(bars, f.date) for f in fills)
    if shares <= 0:
        return None
    return sum(f.quantity * f.price for f in fills) / shares, shares


def trade_fields(trade: Trade, bars: pd.DataFrame | None, *, profile: dict | None = None) -> dict:
    """一笔交易的类别和进出场质量。bars 是标的经过 prepare_bars 的日线。还没平仓的、期权只有类别。"""
    fields: dict = {"kind": (profile or {}).get("kind")}
    if bars is None or not trade.closed or trade.option is not None:
        return fields
    entry, leave = pd.Timestamp(trade.entry_date), pd.Timestamp(trade.exit_date)
    sign = 1 if trade.direction == "long" else -1
    entry_side, exit_side = ("buy", "sell") if sign > 0 else ("sell", "buy")
    started = _adjusted_average([f for f in trade.fills if f.side == entry_side and f.date == trade.entry_date], bars)
    left = _adjusted_average([f for f in trade.fills if f.side == exit_side], bars)
    held = bars[(bars.index >= entry) & (bars.index <= leave)]
    if not started or not left or not len(held) or leave <= entry:
        return fields
    p0, avg_exit = started[0], left[0]
    low, high = held["Low"].min() / p0 - 1, held["High"].max() / p0 - 1
    # 盘前盘后的成交可能在常规时段的高低点之外，截到 0
    mae, mfe = min(0.0, low if sign > 0 else -high), max(0.0, high if sign > 0 else -low)
    fields["mae_pct"], fields["mfe_pct"] = num(mae * 100), num(mfe * 100)
    move = sign * (avg_exit / p0 - 1)
    fields["efficiency_pct"] = num(min(1.0, move / mfe) * 100, 0) if mfe > 0 else None
    return fields


def chart_bars(trades: list[Trade], bars: dict[str, pd.DataFrame]) -> dict[str, list[list]]:
    """单笔 K 线用的日线：每个标的只留各笔交易开仓前 CHART_BEFORE 根到平仓后 CHART_AFTER 根，还没平仓的留到最新一根。"""
    keep: dict[str, set[int]] = defaultdict(set)
    for t in trades:
        df = bars.get(t.underlying)
        if df is None:
            continue
        start = bisect_left(df.index, pd.Timestamp(t.entry_date))
        end = bisect_left(df.index, pd.Timestamp(t.exit_date) + pd.Timedelta(days=1)) if t.closed else len(df)
        keep[t.underlying].update(range(max(0, start - CHART_BEFORE), min(len(df), end + CHART_AFTER)))
    out = {}
    for symbol, rows in keep.items():
        df = bars[symbol]
        out[symbol] = [[df.index[i].date().isoformat(), *(_price(df.iloc[i][c]) for c in ("Open", "High", "Low", "Close"))]
                       for i in sorted(rows)]
    return out


def build_context(trades: list[Trade], ids: list[str], bars: dict[str, pd.DataFrame], profiles: dict[str, dict]) -> dict:
    """交易日志要的行情部分：{"trades": {编号: 字段}, "bars": 单笔 K 线的日线}。bars 是标的的实际成交价日线（store.BarCache）。"""
    prepared = {symbol: prepare_bars(df) for symbol, df in bars.items() if len(df)}
    fields = {trade_id: trade_fields(t, prepared.get(t.underlying), profile=profiles.get(t.underlying)) for trade_id, t in zip(ids, trades)}
    return {"trades": fields, "bars": chart_bars(trades, bars)}


def _price(x) -> float | None:
    value = clean(x)
    return None if value is None else round(value, 2 if abs(value) >= 1 else 4)


# ---------- 取数 ----------

def trade_bars(conn, trades: list[Trade], last_day: date) -> dict[str, pd.DataFrame]:
    """交易的标的的实际成交价日线（和账户估值共用 store.BarCache）。

    已平仓的要覆盖到平仓后 CHART_AFTER 根，还拿着的到 last_day；第一次下载取到最早一笔交易前够画图；缓存不够新的才
    联网取，取过没取到的记下来，同一天不再重试。
    """
    cache = store.BarCache(conn)
    missing = cache.missing()
    first, until = {}, {}
    for t in trades:
        first[t.underlying] = min(first.get(t.underlying, t.entry_date), t.entry_date)
        wanted = min(last_day, t.exit_date + timedelta(days=CHART_AFTER * 7 // 5 + 7)) if t.closed else last_day
        until[t.underlying] = max(until.get(t.underlying, wanted), wanted)
    tickers = renames.tickers(store.load_renames(conn), first)
    bars, need = {}, []
    for symbol in sorted(first):
        ticker = tickers[symbol]
        cached = cache.load(ticker)
        # 缓存的起点不检查：上市不满一年的股票本来就没有更早的数据，检查了会每次都重新下载。要到最近一个交易日的不放宽：
        # 刚拆的股，比例就在最新那几根里
        grace = timedelta(days=0 if until[symbol] >= last_day else 4)
        fresh = cached is not None and len(cached) and cached.index[-1].date() >= until[symbol] - grace
        if fresh or missing.get(ticker, "") >= last_day.isoformat():
            if cached is not None and len(cached):
                bars[symbol] = cached
        else:
            need.append(symbol)
    if need:
        log.info("交易日志：获取 %d 个标的的日线（拆股、净值、单笔 K 线用）…", len(need))
        years = math.ceil(((last_day - min(first[s] for s in need)).days + CHART_MARGIN_DAYS) / 365)
        got = cache.update(sorted({tickers[s] for s in need}), period=f"{years}y")
        for symbol in need:
            df = got.get(tickers[symbol])
            if df is not None and len(df):
                bars[symbol] = df
            if df is None or not len(df) or df.index[-1].date() < until[symbol]:  # 这次取过了，今天不再问
                missing[tickers[symbol]] = last_day.isoformat()
        cache.save_missing(missing)
    return bars


def symbol_profiles(conn, symbols: list[str], today: date | None = None, yahoo_codes: bool = False) -> dict[str, dict]:
    """标的的类别（个股 / ETF）：问一次 Yahoo，存在 symbol_profiles。yahoo_codes 是代码已经是 Yahoo 的写法（账本手记的 0700.HK），不按嘉信的写法转。被限流时 info 是空的、不报错：记下日期，当天不再问，
    隔天再试。"""
    today = today or date.today()
    saved = store.profiles(conn)
    tickers = {s: s for s in symbols} if yahoo_codes else renames.tickers(store.load_renames(conn), symbols)
    out, unknown = {}, []
    for symbol in symbols:
        entry = saved.get(tickers[symbol]) or {}
        if entry.get("type"):
            out[symbol] = _profile(entry)
        # 以前存的没问过所在国（第 22 节），再问一次；类别先用存着的
        if (not entry.get("type") or entry.get("country") is None) and (entry.get("missing") or "") < today.isoformat():
            unknown.append(symbol)
    if unknown:
        log.info("交易日志：查询 %d 个标的的类别…", len(unknown))
    for symbol in unknown:
        ticker = tickers[symbol]
        try:
            info = yf.Ticker(ticker).info or {}
        except Exception as e:  # 网络、限流、退市
            log.debug("%s 的类别取不到：%s", ticker, e)
            info = {}
        if info.get("quoteType"):
            row = {"type": info.get("quoteType"), "name": info.get("shortName")}
            store.save_profile(conn, ticker, **row, country=info.get("country") or "")  # '' 是问过了，这只没有（ETF 多半没有）
            out[symbol] = _profile(row)
        else:  # 退市、改名，或者被限流时 info 是空的
            store.save_profile(conn, ticker, missing=today.isoformat())
        time.sleep(PAUSE)
    return out


def _profile(info: dict) -> dict:
    if info.get("type") == "ETF":
        return {"kind": "ETF", "name": info.get("name")}
    return {"kind": "个股" if info.get("type") == "EQUITY" else None, "name": info.get("name")}


def fetch_bars(conn, cache_dir: Path, trades: list[Trade], names: dict[str, str] | None, last_day: date) -> dict[str, pd.DataFrame]:
    """这些交易的标的的日线（trade_bars）；取不到的按成交记录里的公司名找是不是改了代码（names，renames.resolve），找到了按新代码再取。"""
    bars = trade_bars(conn, trades, last_day)
    symbols = sorted({t.underlying for t in trades})
    found = {r.old: r.new for r in store.add_renames(
        conn, renames.resolve(store.load_renames(conn), cache_dir, [s for s in symbols if s not in bars],
                              trades, names or {}, last_day), last_day)}
    if found:
        bars |= trade_bars(conn, [t for t in trades if t.underlying in found], last_day)
    return bars


def gather(conn, cache_dir: Path, trades: list[Trade], ids: list[str], today: date, names: dict[str, str] | None = None) -> dict:
    """取齐日线和类别，算出每笔交易的字段。任何一步取不到数据都不影响交易日志的其他部分。

    names 是成交记录里的公司名（券商的代码 → Description），取不到日线的股票用它找是不是改了代码（renames）。
    """
    if not trades:
        return {}
    symbols = sorted({t.underlying for t in trades})
    bars = fetch_bars(conn, cache_dir, trades, names, expected_session())
    context = build_context(trades, ids, bars, symbol_profiles(conn, symbols, today))
    notes = []
    renamed = [r for s, r in sorted(store.load_renames(conn).items()) if s in bars]
    if renamed:
        notes.append("改过代码的按新代码取行情：" + "、".join(
            f"{r.old} → {r.new}" + (f"（{r.effective} 起）" if r.effective else "") for r in renamed) + "。")
    without = sorted(set(symbols) - set(bars))
    if without:
        notes.append(f"{len(without)} 个标的拿不到日线，这些交易没有 MAE/MFE 和单笔 K 线："
                     + "、".join(without[:12]) + (" 等" if len(without) > 12 else ""))
    if notes:
        context["note"] = "".join(notes)
    return context
