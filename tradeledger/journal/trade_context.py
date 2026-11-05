"""每笔交易的进出场质量、按天的盈亏和单笔 K 线要的日线，粒度是一天。

券商导出只有成交日期、没有时间，所以 MAE / MFE（持仓期间最大浮亏、最大浮盈）以首日开仓均价为基准（不被之后的加仓摊薄），
用持仓期间每天的最高最低价；开仓、平仓当天的高低点可能出现在成交之前或之后，所以是上限；当天开当天平的不算（日线看不出
日内先后）。价格在拆股复权的日线上比，成交价除以成交那天的拆股因子换到同一口径。还没平仓的算到最新一根，期权不算这些
（日线是标的的，不是合约的）。Running P&L 是每天收盘算一次（running_pnl）。

入场环境（大盘、VIX、RSI、均线、52 周高点、财报、行业）11-04 删了：见 docs/tradezella-replace.md 第 3.4 节。
"""
from __future__ import annotations

import logging
import math
import time
from bisect import bisect_left
from collections import defaultdict, deque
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
    """一笔交易的类别和进出场质量。bars 是标的经过 prepare_bars 的日线。期权只有类别；还没平仓的算到最新一根，没有出场效率。
    mae_price、mfe_price 是持仓期间朝不利、有利方向走到的价位，写实际成交价（那天的价，不按后来的拆股调）。"""
    fields: dict = {"kind": (profile or {}).get("kind")}
    if bars is None or trade.option is not None or not len(bars):
        return fields
    entry, leave = pd.Timestamp(trade.entry_date), pd.Timestamp(trade.exit_date) if trade.closed else bars.index[-1]
    sign = 1 if trade.direction == "long" else -1
    entry_side, exit_side = ("buy", "sell") if sign > 0 else ("sell", "buy")
    started = _adjusted_average([f for f in trade.fills if f.side == entry_side and f.date == trade.entry_date], bars)
    held = bars[(bars.index >= entry) & (bars.index <= leave)]
    if not started or not len(held) or leave <= entry:
        return fields
    p0 = started[0]
    low, high = held["Low"].min() / p0 - 1, held["High"].max() / p0 - 1
    # 盘前盘后的成交可能在常规时段的高低点之外，截到 0
    mae, mfe = min(0.0, low if sign > 0 else -high), max(0.0, high if sign > 0 else -low)
    fields["mae_pct"], fields["mfe_pct"] = num(mae * 100), num(mfe * 100)
    lowest, highest = _as_traded(held, "Low", held["Low"].idxmin()), _as_traded(held, "High", held["High"].idxmax())
    fields["mae_price"], fields["mfe_price"] = (lowest, highest) if sign > 0 else (highest, lowest)
    left = _adjusted_average([f for f in trade.fills if f.side == exit_side], bars) if trade.closed else None
    if left:
        move = sign * (left[0] / p0 - 1)
        fields["efficiency_pct"] = num(min(1.0, move / mfe) * 100, 0) if mfe > 0 else None
    return fields


def _as_traded(held: pd.DataFrame, column: str, day: pd.Timestamp) -> float | None:
    return _price(held.loc[day, column] * held.loc[day, "factor"])


def running_pnl(trade: Trade, closes: pd.Series | None) -> list[list]:
    """按天的盈亏：每个收盘时，已实现（含手续费）+ 当时还拿着的 ×（收盘价 − 成本价）。[[日期, 盈亏]]，已平仓的最后一个点就是这笔的
    盈亏。closes 是这笔自己的实际成交价收盘（期权是合约的，取不到的日子没有点）。当天开当天平的只有一个点，不给（docs/tradezella-replace.md 4.6）。"""
    if closes is None or trade.closed and trade.exit_date == trade.entry_date:
        return []
    sign = 1 if trade.direction == "long" else -1
    entry_side = "buy" if sign > 0 else "sell"
    last = trade.exit_date if trade.closed else None
    days = closes.dropna().sort_index()
    days = days[days.index >= pd.Timestamp(trade.entry_date)]
    if last is not None:
        days = days[days.index <= pd.Timestamp(last)]
    fills, splits, lots, out = deque(trade.fills), deque(sorted(trade.splits)), deque(), []
    for stamp, close in days.items():
        day = stamp.date()
        while splits and splits[0][0] <= day:  # 拆股当天开盘前生效，先于当天的成交
            _, ratio = splits.popleft()
            for lot in lots:
                lot[0] *= ratio
                lot[1] /= ratio
        while fills and fills[0].date <= day:
            f = fills.popleft()
            if f.side == entry_side:
                lots.append([f.quantity, f.price])
                continue
            remaining = f.quantity
            while remaining > 1e-9 and lots:
                taken = min(remaining, lots[0][0])
                lots[0][0] -= taken
                remaining -= taken
                if lots[0][0] < 1e-9:
                    lots.popleft()
        realized = sum(value for when, value in trade.realized_by_date.items() if when <= day)
        floating = sign * sum(q * (float(close) - p) for q, p in lots) * trade.multiplier
        out.append([day.isoformat(), num(realized + floating)])
    if last is not None and (not out or out[-1][0] != last.isoformat()):
        out.append([last.isoformat(), num(trade.realized_pnl)])  # 平仓那天没有收盘价（期权过期）
    return out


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


def build_context(trades: list[Trade], ids: list[str], bars: dict[str, pd.DataFrame], profiles: dict[str, dict],
                  option_bars: dict[str, pd.DataFrame] | None = None) -> dict:
    """交易日志要的行情部分：{"trades": {编号: 字段}, "bars": 单笔 K 线的日线, "running": {编号: 按天的盈亏}}。bars 是标的的实际成交价
    日线（store.BarCache），option_bars 是期权合约自己的（按代码，有多少算多少）。"""
    prepared = {symbol: prepare_bars(df) for symbol, df in bars.items() if len(df)}
    fields = {trade_id: trade_fields(t, prepared.get(t.underlying), profile=profiles.get(t.underlying)) for trade_id, t in zip(ids, trades)}
    own = lambda t: (option_bars or {}).get(t.symbol) if t.option else bars.get(t.symbol)  # noqa: E731
    running = {trade_id: points for trade_id, t in zip(ids, trades)
               if (df := own(t)) is not None and len(df) and (points := running_pnl(t, df["Close"]))}
    return {"trades": fields, "bars": chart_bars(trades, bars), "running": running}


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


def option_closes(conn, trades: list[Trade]) -> dict[str, pd.DataFrame]:
    """期权合约自己的日线：只读缓存（账户估值取过的才有），过期的 Yahoo 已经删了，不去问。"""
    symbols = sorted({t.symbol for t in trades if t.option})
    tickers = renames.tickers(store.load_renames(conn), symbols)
    cache = store.BarCache(conn)
    return {s: df for s in symbols if (df := cache.load(tickers[s])) is not None and len(df)}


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
    context = build_context(trades, ids, bars, symbol_profiles(conn, symbols, today), option_closes(conn, trades))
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
