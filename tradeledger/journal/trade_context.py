"""交易日志要的行情：交易过的标的的实际成交价日线（拆股、行权那天的收盘价、找改过的代码用）和类别（个股 / ETF）。

单笔 K 线、MAE / MFE、出场效率、按天的盈亏 11-27 删了（这个账本不做日线分析）；入场环境（大盘、VIX、RSI、均线、52 周高点、
财报、行业）11-04 删了：见 docs/tradezella-replace.md 第 3.4 节。
"""
from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf

from . import renames, store
from .journal import Trade
from .market import PAUSE, expected_session

log = logging.getLogger(__name__)


# ---------- 取数 ----------

def trade_bars(conn, trades: list[Trade], last_day: date) -> dict[str, pd.DataFrame]:
    """交易的标的的实际成交价日线（和账户估值共用 store.BarCache）：拆股比例、行权那天的收盘价从这里读，取不到的拿去找是不是改了代码。

    已平仓的要覆盖到平仓那天，还拿着的到 last_day；缓存从这只第一笔成交那天起（store.BarCache.first_days，所有账户），开头比它晚的
    （后来导入了更早的成交）和不够新的才联网取，取过没取到的记下来，同一天不再重试。
    """
    cache = store.BarCache(conn)
    missing = cache.missing()
    first, until = {}, {}
    for t in trades:
        first[t.underlying] = min(first.get(t.underlying, t.entry_date), t.entry_date)
        wanted = min(last_day, t.exit_date) if t.closed else last_day
        until[t.underlying] = max(until.get(t.underlying, wanted), wanted)
    tickers = renames.tickers(store.load_renames(conn), first)
    bars, need = {}, []
    for symbol in sorted(first):
        ticker = tickers[symbol]
        cached = cache.load(ticker)
        # 要到最近一个交易日的不放宽：刚拆的股，比例就在最新那几根里
        grace = timedelta(days=0 if until[symbol] >= last_day else 4)
        fresh = (cached is not None and len(cached) and cached.index[-1].date() >= until[symbol] - grace
                 and not cache.starts_late(ticker, cached))
        if fresh or missing.get(ticker, "") >= last_day.isoformat():
            if cached is not None and len(cached):
                bars[symbol] = cached
        else:
            need.append(symbol)
    if need:
        log.info("交易日志：获取 %d 个标的的日线（拆股、行权、净值用）…", len(need))
        got = cache.update(sorted({tickers[s] for s in need}), start=min(first[s] for s in need))
        for symbol in need:
            ticker = tickers[symbol]
            df = got.get(ticker)
            if df is not None and len(df):
                bars[symbol] = df
            if df is None or not len(df) or df.index[-1].date() < until[symbol] or cache.starts_late(ticker, df):  # 这次取过了，今天不再问
                missing[ticker] = last_day.isoformat()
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
    """取齐日线和类别：{"trades": {编号: {"kind": 个股 / ETF}}, "note": 改过代码、取不到日线的说明}。任何一步取不到数据都不影响
    交易日志的其他部分。

    names 是成交记录里的公司名（券商的代码 → Description），取不到日线的股票用它找是不是改了代码（renames）。
    """
    if not trades:
        return {}
    symbols = sorted({t.underlying for t in trades})
    bars = fetch_bars(conn, cache_dir, trades, names, expected_session())
    profiles = symbol_profiles(conn, symbols, today)
    context: dict = {"trades": {trade_id: {"kind": (profiles.get(t.underlying) or {}).get("kind")} for trade_id, t in zip(ids, trades)}}
    notes = []
    renamed = [r for s, r in sorted(store.load_renames(conn).items()) if s in bars]
    if renamed:
        notes.append("改过代码的按新代码取行情：" + "、".join(
            f"{r.old} → {r.new}" + (f"（{r.effective} 起）" if r.effective else "") for r in renamed) + "。")
    without = sorted(set(symbols) - set(bars))
    if without:
        notes.append(f"{len(without)} 个标的拿不到日线，拆股补不上，账户估值退回用成交价，行权、被指派按导出的价格分账："
                     + "、".join(without[:12]) + (" 等" if len(without) > 12 else ""))
    if notes:
        context["note"] = "".join(notes)
    return context
