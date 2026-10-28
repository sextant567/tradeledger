"""取数（方案第 9 节）：汇率从中国外汇交易中心取，价格从 Yahoo 取。

汇率取外汇交易中心的人民币外汇即期报价（10-28 定的），报的每一种都存，买价和卖价的中间；美元、港币（calc.RATE_PAIRS）
没报算没取到。它只给现在的，存成报价那天（北京时间）的；以前每天的它不给，也不拿 Yahoo 补，缺的天用之前最近的一个。

价格是今天的最新价，过去缺的从 Yahoo 的日线补。不 import Polaris 的代码，自己写一份。批量取时控制节奏：最多 3 个一起，
每个之间隔 1 秒（4 个一起取大约 4000 次以后会被封，被封时返回空数据、不报错，所以空数据也当失败）。
"""

from __future__ import annotations

import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Callable
from zoneinfo import ZoneInfo

import httpx

from . import calc, db

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
RATES_URL = "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/fx/rfx-sp-quot.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko)"}
WORKERS = 3
PAUSE = 1.0


class Empty(Exception):
    """没给数据：Yahoo 的代码不对或者被限流，外汇交易中心一种都没报。"""


# 外汇交易中心的货币对：USD/CNY、100JPY/CNY、CNY/MOP 这样，前面那种（日元是 100 日元）合多少后面那种
PAIR = re.compile(r"(\d*)([A-Z]{3})/([A-Z]{3})")


def fetch_chart(symbol: str, start: date, end: date) -> dict:
    """日线加最新价。返回 currency、bars（[(交易所当地日期, 收盘价)]）、price、price_date。"""
    p1 = int(datetime(start.year, start.month, start.day, tzinfo=ZoneInfo("UTC")).timestamp())
    p2 = int(datetime(end.year, end.month, end.day, tzinfo=ZoneInfo("UTC")).timestamp()) + 2 * 86400
    r = httpx.get(CHART_URL.format(symbol=symbol), params={"period1": p1, "period2": p2, "interval": "1d"},
                  headers=HEADERS, timeout=15)
    r.raise_for_status()
    return parse_chart(r.json())


def parse_chart(payload: dict) -> dict:
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        raise Empty("Yahoo 没给数据")
    res = result[0]
    meta = res.get("meta") or {}
    tz = ZoneInfo(meta.get("exchangeTimezoneName") or "UTC")
    closes = (((res.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
    bars = []
    for ts, c in zip(res.get("timestamp") or [], closes):
        if c is not None:
            bars.append((datetime.fromtimestamp(ts, tz).date(), c))
    price = meta.get("regularMarketPrice")
    price_date = datetime.fromtimestamp(meta["regularMarketTime"], tz).date() if meta.get("regularMarketTime") else None
    if not bars and price is None:
        raise Empty("Yahoo 没给数据")
    return {"currency": meta.get("currency"), "bars": bars, "price": price, "price_date": price_date}


def fetch_rates() -> dict:
    """外汇交易中心现在的人民币外汇即期报价。"""
    r = httpx.get(RATES_URL, headers=HEADERS, timeout=15)
    r.raise_for_status()
    return parse_rates(r.json())


def parse_rates(payload: dict) -> dict:
    """返回 at（报价的北京时间，没写就是空的）和 rates：报的每一对买价和卖价的中间，照它的写法
    （{("USD", "CNY"): 1 美元合多少人民币, ("CNY", "MOP"): 1 人民币合多少澳门元, ...}），100 日元的折成 1 日元的。"""
    try:
        at = datetime.strptime((payload.get("data") or {}).get("showDateCN") or "", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        at = None
    rates = {}
    for rec in payload.get("records") or []:
        m = PAIR.fullmatch(rec.get("ccyPair") or "")
        if not m or "CNY" not in (m[2], m[3]):
            continue
        try:
            bid, ask = Decimal(rec["bidPrc"]), Decimal(rec["askPrc"])  # 没报的写 ---
        except (KeyError, TypeError, InvalidOperation):
            continue
        if bid > 0 and ask > 0:
            rates[(m[2], m[3])] = (bid + ask) / 2 / int(m[1] or 1)
    if not rates:
        raise Empty("外汇交易中心没给数据")
    return {"at": at, "rates": rates}


Fetch = Callable[[str, date, date], dict]
FetchRates = Callable[[], dict]


def refresh(conn: sqlite3.Connection, today: date | None = None, fetch: Fetch = fetch_chart,
            pause: float = PAUSE, fetch_rates: FetchRates = fetch_rates) -> dict:
    """汇率取外汇交易中心现在的报价，每个代码的价格补到今天。返回取到了哪些、哪些没取到。"""
    today = today or calc.today_bj()
    data = db.load_all(conn)
    jobs = [(sym, _start(conn, sym, first, today)) for sym, first in calc.symbols_in_use(data, today).items()]

    def run(job):
        symbol, start = job
        try:
            return job, fetch(symbol, start, today), None
        except Exception as e:  # 一个取不到不影响别的
            return job, None, f"{symbol}：{e}"
        finally:
            time.sleep(pause)

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        results = list(ex.map(run, jobs))
    try:
        quotes, rates_error = fetch_rates(), None
    except Exception as e:
        quotes, rates_error = None, f"外汇交易中心：{e}"

    ok, errors = [], []
    with conn:
        if quotes:
            # 报价那天的；比今天晚的（电脑的钟慢了）算今天的
            on = min(quotes["at"].date(), today) if quotes["at"] else today
            for (cur, quote), v in quotes["rates"].items():
                upsert_rate(conn, on, cur, quote, v)
                ok.append(f"{cur}/{quote}")
            errors += [f"外汇交易中心：没报{calc.CURRENCY_NAMES[cur]}" for cur, quote in calc.RATE_PAIRS
                       if (cur, quote) not in quotes["rates"]]
        else:
            errors.append(rates_error)
        for (symbol, start), res, err in results:
            if err:
                errors.append(err)
                continue
            rows = list(res["bars"])
            if res.get("price") is not None and res.get("price_date"):
                rows = [r for r in rows if r[0] != res["price_date"]] + [(res["price_date"], res["price"])]
            for d, v in rows:
                upsert_price(conn, d, symbol, res.get("currency") or "", v)
            ok.append(symbol)
    stamp = db.now_bj().strftime("%Y-%m-%d %H:%M")
    db.set_setting(conn, "market_refreshed_at", stamp if ok else db.setting(conn, "market_refreshed_at"))
    db.set_setting(conn, "market_error", "；".join(errors) if errors else None)
    return {"ok": ok, "errors": errors, "at": stamp}


def _start(conn, symbol: str, first: date, today: date) -> date:
    """从库里最后一天重取；库里没有，或者最早的一天比 first 晚（first 往前挪了），从 first 起补；
    往前多取几天，周末节假日也有个数。"""
    r = conn.execute("SELECT min(on_date), max(on_date) FROM prices WHERE symbol = ?", (symbol,)).fetchone()
    covered = r and r[0] and calc.dayn(r[0]) <= first
    start = (calc.dayn(r[1]) if covered else first) - timedelta(days=7)
    return min(start, today - timedelta(days=7))


def upsert_rate(conn: sqlite3.Connection, d: date, currency: str, quote: str, value) -> None:
    """一天存一个，那天后来取到的盖掉先存的（先存的是 Yahoo 的也盖掉）。"""
    conn.execute(
        "INSERT INTO rates (on_date, currency, quote, rate, source) VALUES (?, ?, ?, ?, 'cfets') "
        "ON CONFLICT (on_date, currency, quote) DO UPDATE SET rate = excluded.rate, source = excluded.source",
        (d.isoformat(), currency, quote, _num(value)))


def upsert_price(conn: sqlite3.Connection, d: date, symbol: str, currency: str, value) -> None:
    conn.execute(
        "INSERT INTO prices (on_date, symbol, currency, close) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (on_date, symbol) DO UPDATE SET close = excluded.close, currency = excluded.currency",
        (d.isoformat(), symbol, currency, _num(value)))


def _num(v) -> str:
    # Yahoo 给的是浮点数（6.660600185394287），留 6 位小数够用；外汇交易中心的按十进制算（买价和卖价的中间、100 日元折成
    # 1 日元），除得尽，原样存
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")
    return str(round(float(v), 6))
