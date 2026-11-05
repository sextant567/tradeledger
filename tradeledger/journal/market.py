"""行情：日线来自 Yahoo Finance（yfinance），代码变更来自 Nasdaq 网站的接口。

yfinance 是非官方接口，偶尔会限流或改版。批量取数最多 3 只一批、批和批之间隔 1 秒（4 并发取几千次以后会被封，被封时
返回空数据、不报错，所以空数据也当没取到）。
"""
from __future__ import annotations

import logging
import threading
import warnings
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from functools import partial
from time import monotonic, sleep
from typing import TypeVar
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
from curl_cffi import requests as curl_requests
from pandas.errors import Pandas4Warning

log = logging.getLogger(__name__)

# yfinance 导入时把自己模块里的 DeprecationWarning 设成要显示，它内部还在用 pandas 4.0 要去掉的 inplace=True，每取一次
# 行情就刷十几行 Pandas4Warning。改不了它的代码，这里关掉。要加在它那条后面
# （后加的排在前面先生效），所以放在 import yfinance 之后；用 yfinance 的模块都会导入这个模块
warnings.filterwarnings("ignore", category=Pandas4Warning, module="^yfinance")

NEW_YORK = ZoneInfo("America/New_York")
PRICE_COLUMNS = ["Open", "High", "Low", "Close", "Volume"]
SPLIT_COLUMN = "Split"  # 实际成交价日线（as_traded）多存的一列：每天的拆股比例，没有拆股是 1
T = TypeVar("T")
PROGRESS_SECONDS = 15  # fetch_many 多久报一次进度
# 嘉信的 A / B 股代码直接连写（BRKB），Yahoo 用连字符（BRK-B）；别的写法（BRK/B、BRK.B）统一换成连字符
SCHWAB_CLASS_SHARES = {"BRKA": "BRK-A", "BRKB": "BRK-B", "BFA": "BF-A", "BFB": "BF-B"}


def yahoo_symbol(symbol: str) -> str:
    """券商记录里的股票代码 → Yahoo 的代码。期权的 OCC 代码两边一样。"""
    return SCHWAB_CLASS_SHARES.get(symbol, symbol.replace("/", "-").replace(".", "-"))


def fetch_many(fn: Callable[[str], T], symbols: list[str], max_workers: int = 4,
               progress: str | None = None) -> dict[str, T]:
    """并发地对每个代码调用 fn（fn 自己负责吞掉异常）。给了 progress（这一步叫什么，比如「公司数据」）时，每过
    PROGRESS_SECONDS 秒在日志里报一次做完了几只：很快做完的不报。"""
    lock, done, reported = threading.Lock(), 0, monotonic()

    def call(symbol: str) -> T:
        nonlocal done, reported
        try:
            return fn(symbol)
        finally:
            with lock:
                done += 1
                if progress and done < len(symbols) and monotonic() - reported >= PROGRESS_SECONDS:
                    reported = monotonic()
                    log.info("%s %d/%d", progress, done, len(symbols))

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        return dict(zip(symbols, pool.map(call, symbols)))


# ---------- 行情 ----------

def fetch_prices(
    symbols: list[str],
    *,
    period: str | None = None,
    start: date | None = None,
    as_traded: bool = False,
    fill_empty: bool = True,
) -> dict[str, pd.DataFrame]:
    """批量下载日线。只保留已经收盘的 K 线；拿不到数据的代码会跳过并记录警告。

    默认按拆股和分红复权，算指标用。as_traded=True 时是当天实际的成交价格：不按分红调整，拆股之前的日子
    也还原成拆股前的价格（成交量也还原），和券商成交记录里的股数对得上，给账户估值用；另多一列 Split（每天的拆股
    比例），算指标前用 split_adjusted 换回拆股复权的口径。

    最多 FILL_WORKERS 只一批、批和批之间隔 PAUSE 秒。偶尔有一两只的请求失败（超时、连接断开），yfinance 一律报成
    possibly delisted，所以没拿到的隔 RETRY_SECONDS 秒再下一次，还没有才跳过。

    收盘后几个小时里 Yahoo 偶尔把当天的日线只给成交量、价格是空的，直接丢掉的话数据日期会悄悄退回前一天。
    fill_empty 时用当天的 1 分钟线和正式收盘价补上（fill_bar），每只多一次请求。
    """
    download = partial(yf.download, period=period, start=start, interval="1d", auto_adjust=not as_traded,
                       actions=as_traded, group_by="ticker", progress=False, threads=FILL_WORKERS,
                       multi_level_index=True)

    def batches(wanted: list[str]) -> dict[str, pd.DataFrame | None]:
        """最多 FILL_WORKERS 只一批，批和批之间隔 PAUSE 秒。"""
        out: dict[str, pd.DataFrame | None] = {}
        for i in range(0, len(wanted), FILL_WORKERS):
            if i:
                sleep(PAUSE)
            chunk = wanted[i:i + FILL_WORKERS]
            raw = download(chunk)
            out |= {symbol: _ticker_frame(raw, symbol) for symbol in chunk}
        return out

    frames = batches(symbols)
    failed = [s for s, df in frames.items() if not _priced(df)]
    if 0 < len(failed) <= RETRY_LIMIT:
        log.info("%s 没拿到行情，%d 秒后再下一次", "、".join(failed), RETRY_SECONDS)
        sleep(RETRY_SECONDS)
        frames |= batches(failed)
        if got := [s for s in failed if _priced(frames[s])]:
            log.info("重下拿到了：%s", "、".join(got))
    now = datetime.now(NEW_YORK)
    prices, empty, empty_split = {}, {}, {}
    for symbol in symbols:
        df = frames[symbol]
        if df is None:
            log.warning("没有拿到 %s 的行情", symbol)
            continue
        splits = df["Stock Splits"] if as_traded and "Stock Splits" in df else None
        df = df[PRICE_COLUMNS].copy()
        if splits is not None:
            factor = splits_after(splits)
            df[["Open", "High", "Low", "Close"]] = df[["Open", "High", "Low", "Close"]].mul(factor, axis=0)
            df["Volume"] = df["Volume"].div(factor)
        if as_traded:
            # 每天的拆股比例也存下来（拆股那天是比例，其余是 1），交易日志算指标、账户跨拆股调整股数要用；存比例不存
            # 累计因子：以后再拆股时累计因子会变，缓存增量拼接时旧的行不会跟着改。没有这一列的（期权）全是 1
            df[SPLIT_COLUMN] = splits.fillna(0).replace(0, 1.0) if splits is not None else 1.0
        index = pd.DatetimeIndex(df.index)
        if index.tz is not None:
            index = index.tz_localize(None)
        df.index = index.normalize()
        day = empty_bar_day(df, now)
        volume = df["Volume"].iloc[-1] if day else None
        split = df[SPLIT_COLUMN].iloc[-1] if day and as_traded else None
        df = df.dropna(subset=["Close"])
        df["Volume"] = df["Volume"].fillna(0)
        df = drop_unfinished_bar(df, now)
        if df.empty:
            log.warning("%s 的行情为空", symbol)
            continue
        prices[symbol] = df
        if day:
            empty[symbol] = (day, volume)
            empty_split[symbol] = split
    if empty:
        day = next(iter(empty.values()))[0]
        if not fill_empty:
            log.debug("Yahoo 的 %s 日线只有成交量、价格是空的，%d 只没补，停在前一天", day, len(empty))
            return prices
        bars = fetch_many(lambda s: fill_bar(s, *empty[s]), list(empty), max_workers=FILL_WORKERS)
        for symbol, bar in bars.items():
            if bar is not None:
                if as_traded:  # 拆股比例用空日线那行的：1 分钟线没有，这一天也可能正好拆股
                    bar[SPLIT_COLUMN] = empty_split[symbol]
                prices[symbol] = pd.concat([prices[symbol][prices[symbol].index < bar.index[0]], bar])
        missed = [s for s, bar in bars.items() if bar is None]
        log.warning("Yahoo 的 %s 日线只有成交量、价格是空的：%d 只用 1 分钟线和正式收盘价补上了%s", day,
                    len(empty) - len(missed), f"，{len(missed)} 只没补上、停在前一天：{'、'.join(missed[:10])}"
                    if missed else "")
    return prices


FILL_WORKERS = 3  # 一批几只、补空日线的并发数（4 并发几千次请求会被封）
PAUSE = 1.0  # 批和批之间隔几秒
RETRY_SECONDS = 2  # 批量下载里没拿到的隔几秒再下一次，并发也按 FILL_WORKERS
RETRY_LIMIT = 10  # 没拿到的超过这么多只不重试：一大片没拿到多半是被限流或断网了，隔两秒再下也拿不到，还多出一大批请求


def expected_session(now: datetime | None = None) -> date:
    """最近一个应该已经收盘的交易日：交易日 16:15 以后是今天，否则（和周末、休市日）是上一个交易日。"""
    from .trading_calendar import last_closed_session  # trading_calendar 用到这个模块的 NEW_YORK，避免循环导入
    return last_closed_session(now)


def empty_bar_day(df: pd.DataFrame, now: datetime) -> date | None:
    """日线的最后一根价格是空的、比最后一根有价格的还晚、正好是最近一个已经收盘的交易日（expected_session）时，
    返回它的日期，否则 None。多只一起下载时，没有数据的日子也是一行空值（比如债市休市的 ^TNX），只认最近这一天。"""
    if df.empty or pd.notna(df["Close"].iloc[-1]):
        return None
    day = df.index[-1].date()
    valid = df.index[df["Close"].notna()]
    if day != expected_session(now) or (len(valid) and valid[-1].date() >= day):
        return None
    return day


def fill_bar(symbol: str, day: date, volume: float | None = None) -> pd.DataFrame | None:
    """用 day 的 1 分钟线和 Yahoo 的正式收盘价拼出这根日线（一行，索引是 day），拿不到时返回 None。

    收盘价用 chart 接口的 regularMarketPrice，只认 regularMarketTime 是 day 的：1 分钟线最后一根的收盘价和正式
    收盘价能差十几个基点。成交量也差很多，用空日线自带的（为 0 或空时才
    用分钟线加总）。开盘是第一根的开盘价，最高最低取全天，再和收盘价比一下。不按 9:30–16:00 截：^VIX、^TNX 的
    分钟线时段不一样（03:15–16:14、08:20–14:59）。"""
    try:
        ticker = yf.Ticker(symbol)
        bars = ticker.history(start=day, end=day + timedelta(days=1), interval="1m", prepost=False, auto_adjust=False)
        meta = ticker.history_metadata or {}
    except Exception as e:
        log.debug("%s 的 1 分钟线获取失败：%s", symbol, e)
        return None
    close, when = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if bars is None or bars.empty or close is None or when is None or _new_york_date(when) != day:
        return None
    index = pd.DatetimeIndex(bars.index)
    bars = bars[(index.tz_convert(NEW_YORK) if index.tz is not None else index).date == day].dropna(subset=["Close"])
    if bars.empty:
        return None
    volume = volume if volume is not None and pd.notna(volume) and volume > 0 else float(bars["Volume"].sum())
    return pd.DataFrame({"Open": [float(bars["Open"].iloc[0])], "High": [max(float(bars["High"].max()), close)],
                         "Low": [min(float(bars["Low"].min()), close)], "Close": [float(close)], "Volume": [volume]},
                        index=pd.DatetimeIndex([pd.Timestamp(day)]))


def _new_york_date(when) -> date:
    """regularMarketTime 的美东日期：yfinance 给的是带时区的时间，老版本是 Unix 秒数。"""
    ts = pd.Timestamp(when, unit="s", tz="UTC") if isinstance(when, (int, float)) else pd.Timestamp(when)
    return (ts.tz_localize(NEW_YORK) if ts.tzinfo is None else ts.tz_convert(NEW_YORK)).date()


def _ticker_frame(raw: pd.DataFrame, symbol: str) -> pd.DataFrame | None:
    """yf.download(group_by="ticker") 结果里一只股票的那几列；没有这只股票时为 None。"""
    if isinstance(raw.columns, pd.MultiIndex):
        return raw[symbol] if symbol in raw.columns.get_level_values(0) else None
    return raw


def _priced(df: pd.DataFrame | None) -> bool:
    """_ticker_frame 拿到的这只有没有价格：请求失败的代码在批量结果里是全空的几列（只下它一只时是空表）。"""
    return df is not None and bool(df["Close"].notna().any())


def splits_after(splits: pd.Series) -> pd.Series:
    """每一天之后（不含当天）所有拆股比例的乘积。Yahoo 的价格已经按拆股调整过，乘回去就是拆股前当天的实际价格。

    splits 是 Yahoo 的 Stock Splits 列：拆股当天是比例（10 拆 1 为 10，合股 1 拆 10 为 0.1），其余是 0（或 1）。
    """
    ratio = splits.fillna(0).replace(0, 1.0)
    return ratio[::-1].cumprod()[::-1].shift(-1, fill_value=1.0)


def split_factor(df: pd.DataFrame) -> pd.Series:
    """实际成交价日线（fetch_prices as_traded）每天的拆股因子 F：实际成交价 = 拆股复权价 × F。拆股之前的日子是之后
    所有拆股比例的乘积，之后是 1。没有 Split 列（复权日线）时全是 1。"""
    if SPLIT_COLUMN not in df:
        return pd.Series(1.0, index=df.index)
    return splits_after(df[SPLIT_COLUMN])


def split_adjusted(df: pd.DataFrame) -> pd.DataFrame:
    """实际成交价日线换成拆股复权（按现在的股数）的日线：开高低收 ÷ F、成交量 × F，另加一列 factor（F）。

    指标（ATR、均线、RSI、52 周高点）要在这上面算：实际成交价在拆股那天断层，10 拆 1 以后按实际价格算的
    ATR 会比股价还大、离 52 周高点差九成。不按分红调整。"""
    factor = split_factor(df)
    out = df[[c for c in PRICE_COLUMNS if c in df]].copy()
    out[["Open", "High", "Low", "Close"]] = out[["Open", "High", "Low", "Close"]].div(factor, axis=0)
    if "Volume" in out:
        out["Volume"] = out["Volume"].mul(factor)
    out["factor"] = factor
    return out


def split_events(df: pd.DataFrame | None) -> list[tuple[date, float]]:
    """实际成交价日线里的拆股：[(生效日, 比例)]，比例是 10 拆 1 为 10、1 合 10 为 0.1。"""
    if df is None or SPLIT_COLUMN not in df:
        return []
    ratio = df[SPLIT_COLUMN].fillna(1.0)
    return [(d.date(), float(r)) for d, r in ratio[(ratio != 1.0) & (ratio > 0)].items()]


def drop_unfinished_bar(df: pd.DataFrame, now: datetime | None = None) -> pd.DataFrame:
    """丢掉还没收盘的 K 线，避免把盘中价当成收盘价分析：美东 16:15 之前当天的那根，以及日期晚于今天的。

    后一种是给交易所夜盘准备的：夜盘的成交算下一个交易日，数据源也按这个口径的话，晚上会多出一根下一个交易日的
    K 线，不丢掉的话数据日期就成了明天。
    """
    now = now or datetime.now(NEW_YORK)
    df = df[df.index.date <= now.date()]
    if len(df) and df.index[-1].date() == now.date() and now.time() < time(16, 15):
        return df.iloc[:-1]
    return df

# ---------- Nasdaq ----------

NASDAQ_HEADERS = {"Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"}
_nasdaq = threading.local()


def _nasdaq_json(url: str) -> dict:
    """Nasdaq 的接口只认像浏览器的请求，用 curl_cffi 模拟 Chrome（yfinance 也靠它）。每个线程一个会话复用连接：
    新建连接要等六七秒，复用的不到一秒。"""
    session = getattr(_nasdaq, "session", None)
    if session is None:
        session = _nasdaq.session = curl_requests.Session(impersonate="chrome")
    response = session.get(url, headers=NASDAQ_HEADERS, timeout=20)
    response.raise_for_status()
    return response.json()


NASDAQ_SYMBOL_CHANGES_URL = "https://api.nasdaq.com/api/quote/list-type-extended/symbolchangehistory"


def fetch_symbol_changes() -> list[dict]:
    """Nasdaq 网站的代码变更记录（近半年，纽交所和纳斯达克上市的都有）：[{old, new, effective, name}]。
    非官方接口，拿不到时返回空列表。"""
    try:
        data = _nasdaq_json(NASDAQ_SYMBOL_CHANGES_URL)["data"]
    except Exception as e:
        log.warning("代码变更记录（Nasdaq）取不到，下次导入再查：%s", e)
        return []
    return parse_symbol_changes(data)


def parse_symbol_changes(data: dict | None) -> list[dict]:
    """Nasdaq 代码变更接口的 data → [{old, new, effective（生效日）, name}]，日期不对或缺代码的行跳过。"""
    rows = ((data or {}).get("symbolChangeHistoryTable") or {}).get("rows") or []
    changes = []
    for row in rows:
        old, new = (row.get("oldSymbol") or "").strip().upper(), (row.get("newSymbol") or "").strip().upper()
        try:
            effective = datetime.strptime(row.get("effective") or "", "%m/%d/%Y").date()
        except ValueError:
            continue
        if old and new and old != new:
            changes.append({"old": old, "new": new, "effective": effective, "name": (row.get("companyName") or "").strip()})
    return changes


# ---------- 新闻 ----------

GOOGLE_NEWS_URL = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
# 公司名末尾的法律形式和"控股"，按名字搜新闻时去掉（比较时去掉标点、不分大小写）
LEGAL_FORMS = {"inc", "incorporated", "corporation", "corp", "company", "companies", "co", "limited", "ltd", "plc",
               "holding", "holdings", "nv", "sa", "se", "ag"}
