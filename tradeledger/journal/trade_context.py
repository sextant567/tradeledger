"""每笔交易的进出场质量和入场时的环境，用日线算，粒度是一天。

券商导出只有成交日期、没有时间，所以：

- MAE / MFE（持仓期间最大浮亏、最大浮盈）以首日开仓均价为基准（不被之后的加仓摊薄），用持仓期间每天的最高最低价；
  开仓、平仓当天的高低点可能出现在成交之前或之后，所以是上限；当天开当天平的不算（日线看不出日内的路径）
- 入场时的环境（大盘趋势、VIX、个股的 RSI、离均线多远、离 52 周高点多远、Beta）一律用开仓前一个交易日收盘的数据，不会偷看到当天
- 波动单位 = 开仓前一个交易日 ATR(14) 的 RISK_ATR 倍，unit_r = 盈亏 ÷ 首日仓位按一个波动单位算的风险。它不是 R：
  R 要有写下的止损（笔记），在 journal 里按首日仓位的初始风险算

指标在拆股复权的日线上算，成交价除以成交那天的拆股因子换到同一口径；大盘和 VIX 用复权价。期权没有历史行情，只算入场时
的环境（看标的），不算波动单位、MAE 这些。还没平仓的交易也只算入场这一侧（环境、入场位置、加仓之后的走势）。交易标签
（trade_tags）按这里算的字段打。
"""
from __future__ import annotations

import logging
import time
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import yfinance as yf

from . import renames, store
from .indicators import TRADING_DAYS_PER_YEAR, atr, beta, rsi, sma
from .journal import Trade
from .market import FILL_WORKERS, PAUSE, fetch_prices, split_adjusted
from .util import clean, div, num

log = logging.getLogger(__name__)

BENCHMARK, VOLATILITY_INDEX = "SPY", "^VIX"  # 算入场时大盘环境的基准、波动指数
# Yahoo 的行业换算成 GICS 的行业名
YAHOO_GICS = {
    "Technology": "Information Technology", "Communication Services": "Communication Services",
    "Consumer Cyclical": "Consumer Discretionary", "Consumer Defensive": "Consumer Staples", "Energy": "Energy",
    "Financial Services": "Financials", "Healthcare": "Health Care", "Industrials": "Industrials",
    "Basic Materials": "Materials", "Real Estate": "Real Estate", "Utilities": "Utilities",
}

RISK_ATR = 2.0              # 一个波动单位是几倍 ATR（没写止损时的 1R 代用）
AFTER_DAYS = (1, 5, 20)     # 平仓后几个交易日的走势
EARLY_DAYS = 5              # 走早：卖出后这么多个交易日里又朝持仓方向走出多远
VOLUME_DAYS = 50            # 相对成交量和之前这么多个交易日的平均比
TIMING_DAYS = (5, 20)       # 开仓、加仓之后几个交易日的走势（和同一只的基线比，看择时）
BASELINE_DAYS = 250         # 基线：开仓前这么多个交易日里，任意一天买入、拿 N 天的平均涨跌
CHART_BEFORE, CHART_AFTER = 30, 15  # 单笔 K 线开仓前、平仓后各显示几根
RECENT_EARNINGS_DAYS = 14   # 财报后几天内入场算"刚发完财报"
LIST_DAYS = 5               # 开仓前几天内的自选股和扫描名单算"当时的名单"


# ---------- 计算（纯函数） ----------

def prepare_bars(df: pd.DataFrame) -> pd.DataFrame:
    """实际成交价日线（store.BarCache）换成拆股复权的口径，加上入场环境要用的指标：ATR(14)、RSI(14)、MA50、
    MA200、52 周最高价，另带 factor（实际成交价 = 复权价 × factor），成交价除以成交那天的 factor 才和这些价位比。

    指标不能直接在实际成交价上算：拆股那天价格断层，10 拆 1 以后按实际价格算的 ATR 会比股价还大、离 52 周高点差九成，
    1R 是股价的两倍，R 恒约等于 0。"""
    adjusted = split_adjusted(df)
    out = adjusted[["Open", "High", "Low", "Close", "factor"]].copy()
    out["atr"] = atr(adjusted)
    out["rsi"] = rsi(adjusted["Close"])
    out["ma50"] = sma(adjusted["Close"], 50)
    out["ma200"] = sma(adjusted["Close"], 200)
    out["high52w"] = adjusted["High"].rolling(TRADING_DAYS_PER_YEAR, min_periods=50).max()
    if "Volume" in adjusted:  # 相对成交量：当天的量 ÷ 之前 VOLUME_DAYS 个交易日的平均（不含当天）
        out["Volume"] = adjusted["Volume"]
        out["volume_avg"] = adjusted["Volume"].shift(1).rolling(VOLUME_DAYS, min_periods=VOLUME_DAYS).mean()
    # 之后 EARLY_DAYS 个交易日（不含当天）的最高价、最低价：走早和它的基线用
    out["next_high"] = adjusted["High"].rolling(EARLY_DAYS).max().shift(-EARLY_DAYS)
    out["next_low"] = adjusted["Low"].rolling(EARLY_DAYS).min().shift(-EARLY_DAYS)
    return out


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


def trend_label(close: float | None, ma50: float | None, ma200: float | None) -> str | None:
    if close is None or ma200 is None or ma50 is None:
        return None
    if close > ma200:
        return "MA50 和 MA200 上方" if close > ma50 else "MA200 上方、MA50 下方"
    return "MA200 下方"


def _forward(close: pd.Series, day: pd.Timestamp, price: float, sign: int) -> dict[str, float | None]:
    """day 那天以 price 买进（做空是卖出），之后第 TIMING_DAYS 个交易日收盘时按交易方向的涨跌（%）；日线不够的是 None。"""
    later = close[close.index > day]
    return {str(n): num(sign * (later.iloc[n - 1] / price - 1) * 100) if len(later) >= n else None for n in TIMING_DAYS}


def _baseline(close: pd.Series, day: pd.Timestamp, sign: int) -> dict[str, float | None]:
    """基线：day 之前 BASELINE_DAYS 个交易日里，每天收盘买入（做空是卖出）、拿 TIMING_DAYS 天的平均涨跌（%）。开仓后的走势减它
    才是择时：一只一直在涨的股票，什么时候买都赚，不算会挑时候。"""
    before = close[close.index < day].tail(BASELINE_DAYS + max(TIMING_DAYS))
    out = {}
    for n in TIMING_DAYS:
        moves = (before.shift(-n) / before - 1).dropna().tail(BASELINE_DAYS)
        out[str(n)] = num(sign * moves.mean() * 100) if len(moves) >= 60 else None
    return out


def trade_fields(trade: Trade, bars: pd.DataFrame | None, market: pd.DataFrame | None, *,
                 profile: dict | None = None, earnings: list[dict] | None = None,
                 lists: list[str] | None = None, today: date | None = None) -> dict:
    """一笔交易的进出场质量和入场环境。bars 是标的经过 prepare_bars 的日线，market 是 market_frame 的结果。

    还没平仓的只算入场这一侧，财报按拿到 today 算。首日开仓（开仓那天的几笔成交）的均价和股数 journal 另算一份不复权的
    （first_price、first_quantity），按写下的止损算 R 用。
    """
    entry, leave = pd.Timestamp(trade.entry_date), pd.Timestamp(trade.exit_date) if trade.closed else None
    fields: dict = {"sector": (profile or {}).get("sector"), "kind": (profile or {}).get("kind"),
                    "earnings": earnings_label(earnings, trade.entry_date, trade.exit_date or today or date.today()),
                    "lists": lists}
    if market is not None and len(market):
        before = market[market.index < entry]
        if len(before):
            row = before.iloc[-1]
            fields["spy_trend"] = trend_label(clean(row["close"]), clean(row["ma50"]), clean(row["ma200"]))
            fields["vix"] = num(row["vix"])
        if len(before) and leave is not None:
            until = market[market.index <= leave]
            fields["spy_pct"] = num((until["close"].iloc[-1] / row["close"] - 1) * 100)
            # 平仓后同样几天 SPY 的涨跌，给"平仓后标的怎么走"作参照：大盘在涨的时候，平仓后继续涨不全是平早了
            later = market.loc[market.index > leave, "close"]
            fields["spy_after_pct"] = {str(n): num((later.iloc[n - 1] / until["close"].iloc[-1] - 1) * 100) if len(later) >= n else None
                                       for n in AFTER_DAYS}
    if bars is None:
        return fields
    before = bars[bars.index < entry]
    if not len(before):
        return fields
    row = before.iloc[-1]
    close, risk = float(row["Close"]), clean(row["atr"])
    fields.update({
        "atr_pct": num(div(risk, close) * 100) if risk else None,
        "rsi": num(row["rsi"], 1),
        "vs_ma50_atr": num(div(close - row["ma50"], risk)) if risk and clean(row["ma50"]) else None,
        "from_high_pct": num((close / row["high52w"] - 1) * 100) if clean(row["high52w"]) else None,
        "stock_trend": trend_label(close, clean(row["ma50"]), clean(row["ma200"])),
    })
    if market is not None and len(market):
        # 两年周线、Blume 调整（indicators.beta），只用开仓前的数据：平仓后的走势按它扣掉大盘带的那部分
        span = 2 * TRADING_DAYS_PER_YEAR + 10
        fields["beta"] = num(beta(before["Close"].tail(span), market.loc[market.index < entry, "close"].tail(span)))
    entry_bar = bars.loc[entry] if entry in bars.index else None
    if entry_bar is not None and "volume_avg" in bars and clean(entry_bar["volume_avg"]):
        # 开仓那天的成交量 ÷ 之前 50 个交易日的平均（期权看标的）。当天的量含成交以后的，只作参考
        fields["rel_volume"] = num(div(entry_bar["Volume"], entry_bar["volume_avg"]))
    if trade.option is not None:
        return fields

    sign = 1 if trade.direction == "long" else -1
    entry_side, exit_side = ("buy", "sell") if sign > 0 else ("sell", "buy")
    first = trade.fills[0].price / _factor(bars, trade.fills[0].date)
    fields["entry_move_pct"] = num((first / close - 1) * 100)
    if clean(row["high52w"]):
        fields["entry_vs_high_pct"] = num((first / row["high52w"] - 1) * 100)  # 第一笔成交价比前一天为止的 52 周最高价高多少
    if entry_bar is not None:
        fields["entry_gap_pct"] = num((entry_bar["Open"] / close - 1) * 100)
        fields["entry_location"] = location(first, entry_bar)
    started = _adjusted_average([f for f in trade.fills if f.side == entry_side and f.date == trade.entry_date], bars)
    closes = bars["Close"]
    fields["entry_after_pct"] = _forward(closes, entry, first, sign)
    fields["baseline_pct"] = _baseline(closes, entry, sign)
    adds, lots = [], []
    for f in trade.fills:  # 首日以后的每一笔加仓，和当时剩下的持仓均价比是摊低还是顺势，之后几天怎么走
        price = f.price / _factor(bars, f.date)
        if f.side == entry_side:
            if f.date > trade.entry_date and lots:
                held = sum(q for q, _ in lots)
                kind = "摊低" if sign * (price / (sum(q * p for q, p in lots) / held) - 1) < 0 else "顺势"
                adds.append({"date": f.date.isoformat(), "kind": kind,
                             "after_pct": _forward(closes, pd.Timestamp(f.date), price, sign)})
            lots.append([f.quantity * _factor(bars, f.date), price])
        else:
            remaining = f.quantity * _factor(bars, f.date)
            while remaining > 1e-9 and lots:
                taken = min(remaining, lots[0][0])
                lots[0][0] -= taken
                remaining -= taken
                if lots[0][0] <= 1e-9:
                    lots.pop(0)
    if adds:
        fields["adds"] = adds
    if leave is None:
        return fields

    exits = [f for f in trade.fills if f.side == exit_side]
    exit_bar = bars.loc[leave] if leave in bars.index else None
    if exit_bar is not None:
        fields["exit_location"] = location(exits[-1].price / _factor(bars, exits[-1].date), exit_bar)
    left = _adjusted_average(exits, bars)
    if started and left:
        (p0, shares0), (avg_exit, sold) = started, left
        unit = RISK_ATR * risk if risk else None
        if unit:  # 首日仓位按一个波动单位算的风险；不是 R（没有写下的止损）
            fields["unit_r"] = num(trade.realized_pnl / (shares0 * unit * trade.multiplier))
        held = bars[(bars.index >= entry) & (bars.index <= leave)]
        if len(held) and leave > entry:
            low, high = held["Low"].min() / p0 - 1, held["High"].max() / p0 - 1
            # 盘前盘后的成交可能在常规时段的高低点之外，截到 0
            mae, mfe = min(0.0, low if sign > 0 else -high), max(0.0, high if sign > 0 else -low)
            fields["mae_pct"], fields["mfe_pct"] = num(mae * 100), num(mfe * 100)
            if unit:
                fields["mae_unit"] = num(mae * p0 / unit)
                fields["mfe_unit"] = num(mfe * p0 / unit)
            move = sign * (avg_exit / p0 - 1)
            fields["efficiency_pct"] = num(min(1.0, move / mfe) * 100, 0) if mfe > 0 else None
            fields.update(leftover(bars, leave, sign, p0, avg_exit, sold * trade.multiplier, mfe, move))
        later = bars.loc[bars.index > leave, "Close"]
        fields["after_pct"] = {str(n): num(sign * (later.iloc[n - 1] / avg_exit - 1) * 100) if len(later) >= n else None
                               for n in AFTER_DAYS}
        fields["exit_baseline_pct"] = _baseline(closes, leave, sign)  # 卖出后的走势也减同一只平时的走势
    if fields.get("spy_pct") is not None and trade.return_pct is not None:
        fields["excess_pct"] = num(trade.return_pct - sign * fields["spy_pct"])
    return fields


def leftover(bars: pd.DataFrame, leave: pd.Timestamp, sign: int, p0: float, avg_exit: float, units: float,
             mfe: float, move: float) -> dict:
    """没拿到的钱，拆成两块（都是事后看的上限：日最高最低价事后才知道，最高点本来就卖不到）：

    - 回吐：持仓期间最大浮盈 − 最后实际赚到的（每股，按首日开仓价 p0；mfe、move 是占 p0 的比例）。有过浮盈、又没卖在最高
      的才有；从没浮盈过的是 None
    - 走早：卖出后 EARLY_DAYS 个交易日里，价格又朝持仓方向走出的最远距离（做多看最高价、做空看最低价，从平仓均价算），
      走反了记 0；卖出后还不到这么多个交易日的是 None。early_atr 是按平仓那天的 ATR(14) 算的几个 ATR
    - 走早的基线（early_base_atr）：卖出前 BASELINE_DAYS 个交易日里，每天收盘卖出、之后 EARLY_DAYS 天同样量出的距离，
      除以那天的 ATR(14) 再平均。随便哪天卖，之后几天的最高价都会比卖价高一些，这一截不算卖早；early_atr 比它大出来的
      部分才是。按 ATR 折算是因为交易多在波动大的时候，直接比百分比会把波动大当成卖早

    金额 = 每股的数 × 卖出的股数（units，复权口径，已乘合约乘数）。价格都是复权口径（p0 × 复权股数 = 实际金额）。"""
    out: dict = {}
    if mfe > 0:
        gave = max(0.0, mfe - move)
        out.update(giveback_pct=num(gave * 100), giveback_usd=num(gave * p0 * units),
                   giveback_share=num(min(1.0, gave / mfe) * 100, 0))
    after = bars[bars.index > leave].head(EARLY_DAYS)
    if len(after) >= EARLY_DAYS:
        extreme = after["High"].max() if sign > 0 else after["Low"].min()
        ran = max(0.0, sign * (extreme / avg_exit - 1))
        out.update(early_pct=num(ran * 100), early_usd=num(ran * avg_exit * units))
        risk = clean(bars.loc[leave, "atr"]) if leave in bars.index else None
        if risk:
            out["early_atr"] = num(ran * avg_exit / risk)
        if "next_high" in bars:  # 之后的几天也要在卖出之前，不碰卖出以后的行情
            before = bars[bars.index < leave].iloc[:-EARLY_DAYS].tail(BASELINE_DAYS)
            ahead = before["next_high"] if sign > 0 else before["next_low"]
            moves = ((sign * (ahead - before["Close"])).clip(lower=0) / before["atr"].where(before["atr"] > 0)).dropna()
            if len(moves) >= 60:
                out["early_base_atr"] = num(moves.mean())
    return out


def location(price: float, bar: pd.Series) -> float | None:
    """成交价在当天高低区间里的位置：0 是最低价，1 是最高价。"""
    span = bar["High"] - bar["Low"]
    return num(min(1.0, max(0.0, (price - bar["Low"]) / span)), 2) if span > 0 else None


EARNINGS_UNKNOWN_DAYS = 70  # 开仓比已知最早的财报还早这么多天的，中间可能有一次不知道的财报：不判断


def earnings_label(dates: list[dict] | None, entry: date, leave: date) -> str | None:
    """持仓和财报的关系。dates 是财报日（含盘前 / 盘后），早于已知记录的交易返回 None（不知道）：季报约 91 天一次，开仓比
    最早一次已知的财报早 EARNINGS_UNKNOWN_DAYS 天以上的，持有期里可能有更早的一次没记下来。"""
    if not dates:
        return None
    days = sorted(((date.fromisoformat(d["date"]), d.get("timing")) for d in dates), key=lambda x: x[0])
    if entry < days[0][0] - timedelta(days=EARNINGS_UNKNOWN_DAYS):
        return None
    for day, timing in days:
        # 盘后公布：当天收盘以后才知道，拿过当天收盘就算跨财报；盘前公布：开仓日之后的某天开盘前
        if (entry <= day < leave) if timing == "盘后" else (entry < day <= leave):
            return "持有跨财报"
    for day, timing in days:
        since = (entry - day).days
        if (1 if timing == "盘后" else 0) <= since <= RECENT_EARNINGS_DAYS:
            return "财报后两周内入场"
    return "离财报较远"


def market_frame(benchmark: pd.Series, vix: pd.Series | None) -> pd.DataFrame:
    """大盘（SPY 复权收盘价）的 MA50、MA200 和 VIX 收盘，按日期对齐。"""
    frame = pd.DataFrame({"close": benchmark, "ma50": sma(benchmark, 50), "ma200": sma(benchmark, 200)})
    frame["vix"] = vix.reindex(frame.index).ffill() if vix is not None else None
    return frame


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


def build_context(trades: list[Trade], ids: list[str], bars: dict[str, pd.DataFrame], market: pd.DataFrame | None,
                  profiles: dict[str, dict], earnings: dict[str, list[dict]], lists: dict,
                  today: date | None = None) -> dict:
    """交易日志要的第二阶段数据：{"trades": {编号: 字段}, "bars": 单笔 K 线的日线}。bars 是标的的实际成交价日线。"""
    prepared = {symbol: prepare_bars(df) for symbol, df in bars.items() if len(df)}
    fields = {}
    for trade_id, t in zip(ids, trades):
        fields[trade_id] = trade_fields(t, prepared.get(t.underlying), market, profile=profiles.get(t.underlying),
                                        earnings=earnings.get(t.underlying),
                                        lists=lists_at(lists, t.underlying, t.entry_date), today=today)
    return {"trades": fields, "bars": chart_bars(trades, bars)}


def lists_at(lists: dict, symbol: str, day: date) -> list[str] | None:
    """开仓前 LIST_DAYS 天内的名单和扫描的筛选结果里有没有这只：返回入选的名单（空列表是都不在），那几天都没有返回 None。
    第一版没有名单（lists 是空的），每笔都是 None。
    lists 是 load_lists 的结果。"""
    found = None
    for kind in ("watchlist", "screens"):
        dated = lists.get(kind, {})
        earlier = [d for d in dated if d < day.isoformat() and (day - date.fromisoformat(d)).days <= LIST_DAYS]
        if not earlier:
            continue
        found = found or []
        entry = dated[max(earlier)]
        if kind == "watchlist":
            found += entry.get(symbol, [])
        else:
            found += [title for title, symbols in entry.items() if symbol in symbols]
    return found


def _price(x) -> float | None:
    value = clean(x)
    return None if value is None else round(value, 2 if abs(value) >= 1 else 4)


# ---------- 取数 ----------

def trade_bars(conn, trades: list[Trade], last_day: date) -> dict[str, pd.DataFrame]:
    """交易的标的的实际成交价日线（和账户估值共用 store.BarCache）。

    已平仓的要覆盖到平仓后 AFTER_DAYS[-1] 个交易日，还拿着的到 last_day；第一次下载取到最早一笔交易的前一年多
    （算 MA200 和 52 周高点）；缓存不够新的才联网取，取过没取到的记下来，同一天不再重试。
    """
    cache = store.BarCache(conn)
    missing = cache.missing()
    first, until = {}, {}
    for t in trades:
        first[t.underlying] = min(first.get(t.underlying, t.entry_date), t.entry_date)
        wanted = min(last_day, t.exit_date + timedelta(days=AFTER_DAYS[-1] * 7 // 5 + 7)) if t.closed else last_day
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
        log.info("交易日志：获取 %d 个标的的日线（进出场质量和入场环境用）…", len(need))
        years = last_day.year - min(first[s] for s in need).year + 2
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
    """标的的行业和类别（个股 / ETF）：问一次 Yahoo，存在 symbol_profiles。yahoo_codes 是代码已经是 Yahoo 的写法（账本手记的 0700.HK），不按嘉信的写法转。被限流时 info 是空的、不报错：记下日期，当天不再问，
    隔天再试。"""
    today = today or date.today()
    saved = store.profiles(conn)
    tickers = {s: s for s in symbols} if yahoo_codes else renames.tickers(store.load_renames(conn), symbols)
    out, unknown = {}, []
    for symbol in symbols:
        entry = saved.get(tickers[symbol]) or {}
        if entry.get("type"):
            out[symbol] = _profile(entry, YAHOO_GICS)
        # 以前存的没问过所在国（第 22 节），再问一次；类别、行业先用存着的
        if (not entry.get("type") or entry.get("country") is None) and (entry.get("missing") or "") < today.isoformat():
            unknown.append(symbol)
    if unknown:
        log.info("交易日志：查询 %d 个标的的类别和行业…", len(unknown))
    for symbol in unknown:
        ticker = tickers[symbol]
        try:
            info = yf.Ticker(ticker).info or {}
        except Exception as e:  # 网络、限流、退市
            log.debug("%s 的类别取不到：%s", ticker, e)
            info = {}
        if info.get("quoteType"):
            row = {"type": info.get("quoteType"), "sector": info.get("sector"), "name": info.get("shortName")}
            store.save_profile(conn, ticker, **row, country=info.get("country") or "")  # '' 是问过了，这只没有（ETF 多半没有）
            out[symbol] = _profile(row, YAHOO_GICS)
        else:  # 退市、改名，或者被限流时 info 是空的
            store.save_profile(conn, ticker, missing=today.isoformat())
        time.sleep(PAUSE)
    return out


def _profile(info: dict, yahoo_gics: dict[str, str]) -> dict:
    if info.get("type") == "ETF":
        return {"sector": "ETF", "kind": "ETF", "name": info.get("name")}
    sector = info.get("sector")
    return {"sector": yahoo_gics.get(sector, sector) if sector else None, "kind": "个股" if info.get("type") == "EQUITY" else None}


EARNINGS_REFETCH_DAYS = 7  # 财报日多久重取一次；平仓以后过了这么久取过一次就不再取（多出来的不影响这些交易）


def fetch_earnings(ticker: str) -> list[dict]:
    """Yahoo 的最近几次财报日和下一次（Yahoo 只留最近几次）：[{date, timing}]。取不到时是空的。"""
    frame = yf.Ticker(ticker).get_earnings_dates(limit=8)
    if frame is None or frame.empty:
        return []
    out = []
    for when in frame.index:
        stamp = pd.Timestamp(when)
        timing = None if stamp.hour == 0 and stamp.minute == 0 else "盘前" if stamp.hour < 12 else "盘后"
        out.append({"date": stamp.date().isoformat(), "timing": timing})
    return out


def earnings_dates(conn, symbols: list[str], held: dict[str, date] | None = None, today: date | None = None,
                   fetch=fetch_earnings) -> dict[str, list[dict]]:
    """每个标的的财报日：只用 Yahoo（最近几次和下一次），存在 symbol_profiles，新取到的和存着的合起来，日子越攒越多。
    更早的不知道，那些交易的「和财报的关系」写不知道。ETF 不问。held 是每个标的最近一次持有的日子（还拿着的是今天）：
    只重取可能多出新财报的。"""
    today = today or date.today()
    saved = store.profiles(conn)
    tickers = renames.tickers(store.load_renames(conn), symbols)
    last: dict[str, date] = {}
    for symbol, day in (held or {}).items():
        if symbol in tickers:
            last[tickers[symbol]] = max(last.get(tickers[symbol], day), day)

    def stale(ticker: str) -> bool:
        entry = saved.get(ticker) or {}
        if entry.get("type") == "ETF":
            return False
        on = entry.get("earnings_on")
        if not on:
            return True
        due = last.get(ticker, today) + timedelta(days=EARNINGS_REFETCH_DAYS)
        return date.fromisoformat(on) < min(today - timedelta(days=EARNINGS_REFETCH_DAYS), due)

    due = sorted({t for t in tickers.values() if stale(t)})
    if due:
        log.info("交易日志：取 %d 个标的的财报日（Yahoo）…", len(due))
    for i in range(0, len(due), FILL_WORKERS):
        if i:
            time.sleep(PAUSE)
        chunk = due[i:i + FILL_WORKERS]
        with ThreadPoolExecutor(max_workers=FILL_WORKERS) as pool:
            results = list(pool.map(lambda t: _try_earnings(fetch, t), chunk))
        for ticker, found in zip(chunk, results):
            merged = {d["date"]: d.get("timing") for d in (saved.get(ticker) or {}).get("earnings") or []}
            for d in found:
                merged[d["date"]] = d.get("timing") or merged.get(d["date"])
            rows = [{"date": day, "timing": timing} for day, timing in sorted(merged.items())]
            store.save_earnings(conn, ticker, rows, today.isoformat())
            saved.setdefault(ticker, {})["earnings"] = rows
    out = {}
    for symbol in symbols:
        rows = (saved.get(tickers[symbol]) or {}).get("earnings")
        if rows:
            out[symbol] = rows
    return out


def _try_earnings(fetch, ticker: str) -> list[dict]:
    try:
        return fetch(ticker)
    except Exception as e:  # noqa: BLE001  网络、限流、没有财报（ETF、外国公司）
        log.debug("%s 的财报日取不到：%s", ticker, e)
        return []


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
    """取齐行情、行业、财报日，算出每笔交易的字段。任何一步取不到数据都不影响交易日志的其他部分。

    names 是成交记录里的公司名（券商的代码 → Description），取不到日线的股票用它找是不是改了代码（renames）。
    """
    if not trades:
        return {}
    first = min(t.entry_date for t in trades)
    got = fetch_prices([BENCHMARK, VOLATILITY_INDEX], start=first - timedelta(days=420))
    if BENCHMARK not in got:
        log.warning("拿不到 %s 的行情，交易日志不算入场时的大盘环境", BENCHMARK)
        market, last_day = None, today
    else:
        vix = got.get(VOLATILITY_INDEX)
        market = market_frame(got[BENCHMARK]["Close"], vix["Close"] if vix is not None else None)
        last_day = got[BENCHMARK].index[-1].date()
    symbols = sorted({t.underlying for t in trades})
    bars = fetch_bars(conn, cache_dir, trades, names, last_day)
    held: dict[str, date] = {}  # 每个标的最近一次持有的日子，还拿着的是今天：财报日只重取这之后可能多出来的
    for t in trades:
        day = today if not t.closed else (t.exit_date or today)
        held[t.underlying] = max(held.get(t.underlying, day), day)
    context = build_context(trades, ids, bars, market, symbol_profiles(conn, symbols, today),
                            earnings_dates(conn, symbols, held=held, today=today), {}, today=last_day)
    notes = []
    renamed = [r for s, r in sorted(store.load_renames(conn).items()) if s in bars]
    if renamed:
        notes.append("改过代码的按新代码取行情：" + "、".join(
            f"{r.old} → {r.new}" + (f"（{r.effective} 起）" if r.effective else "") for r in renamed) + "。")
    without = sorted(set(symbols) - set(bars))
    if without:
        notes.append(f"{len(without)} 个标的拿不到日线，这些交易没有 R、MAE/MFE 和入场位置："
                     + "、".join(without[:12]) + (" 等" if len(without) > 12 else ""))
    if notes:
        context["note"] = "".join(notes)
    return context
