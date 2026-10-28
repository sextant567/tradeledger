"""Yahoo 取数（方案第 9 节）：今天的最新价，过去缺的从日线补。

不 import Polaris 的代码，自己写一份。批量取时控制节奏：最多 3 个一起，每个之间隔 1 秒
（4 个一起取大约 4000 次以后会被封，被封时返回空数据、不报错，所以空数据也当失败）。
"""

from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

import httpx

from . import calc, db

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko)"}
WORKERS = 3
PAUSE = 1.0


class Empty(Exception):
    """Yahoo 没给数据（代码不对，或者被限流）。"""


def fx_symbol(currency: str, quote: str = "CNY") -> str:
    return f"{currency}{quote}=X"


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


Fetch = Callable[[str, date, date], dict]


def refresh(conn: sqlite3.Connection, today: date | None = None, fetch: Fetch = fetch_chart,
            pause: float = PAUSE) -> dict:
    """把常用的几个汇率、用到的每种外币对人民币的汇率、每个代码的价格补到今天。返回取到了哪些、哪些没取到。"""
    today = today or calc.today_bj()
    data = db.load_all(conn)
    jobs = []  # (类型, 货币对或代码, Yahoo 代码, 从哪天补)
    for (cur, quote), first in calc.rate_pairs_in_use(data).items():
        jobs.append(("rate", (cur, quote), fx_symbol(cur, quote),
                     _start(conn, "rates", {"currency": cur, "quote": quote}, first, today)))
    for sym, first in calc.symbols_in_use(data, today).items():
        jobs.append(("price", sym, sym, _start(conn, "prices", {"symbol": sym}, first, today)))

    def run(job):
        kind, key, symbol, start = job
        try:
            return job, fetch(symbol, start, today), None
        except Exception as e:  # 一个取不到不影响别的
            return job, None, f"{symbol}：{e}"
        finally:
            time.sleep(pause)

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        results = list(ex.map(run, jobs))

    ok, errors = [], []
    with conn:
        for (kind, key, symbol, start), res, err in results:
            if err:
                errors.append(err)
                continue
            rows = list(res["bars"])
            if res.get("price") is not None and res.get("price_date"):
                rows = [r for r in rows if r[0] != res["price_date"]] + [(res["price_date"], res["price"])]
            for d, v in rows:
                if kind == "rate":
                    upsert_rate(conn, d, *key, v)
                else:
                    upsert_price(conn, d, key, res.get("currency") or "", v)
            ok.append(symbol)
    stamp = db.now_bj().strftime("%Y-%m-%d %H:%M")
    db.set_setting(conn, "market_refreshed_at", stamp if ok or not jobs else db.setting(conn, "market_refreshed_at"))
    db.set_setting(conn, "market_error", "；".join(errors) if errors else None)
    return {"ok": ok, "errors": errors, "at": stamp}


def _start(conn, table: str, key: dict, first: date, today: date) -> date:
    """从库里最后一天重取；库里没有，或者最早的一天比 first 晚（first 往前挪了），从 first 起补；
    往前多取几天，周末节假日也有个数。表名、列名只从代码里来。"""
    where = " AND ".join(f"{col} = ?" for col in key)
    r = conn.execute(f"SELECT min(on_date), max(on_date) FROM {table} WHERE {where}", tuple(key.values())).fetchone()
    covered = r and r[0] and calc.dayn(r[0]) <= first
    start = (calc.dayn(r[1]) if covered else first) - timedelta(days=7)
    return min(start, today - timedelta(days=7))


def upsert_rate(conn: sqlite3.Connection, d: date, currency: str, quote: str, value) -> None:
    conn.execute(
        "INSERT INTO rates (on_date, currency, quote, rate, source) VALUES (?, ?, ?, ?, 'yahoo') "
        "ON CONFLICT (on_date, currency, quote) DO UPDATE SET rate = excluded.rate",
        (d.isoformat(), currency, quote, _num(value)))


def upsert_price(conn: sqlite3.Connection, d: date, symbol: str, currency: str, value) -> None:
    conn.execute(
        "INSERT INTO prices (on_date, symbol, currency, close) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (on_date, symbol) DO UPDATE SET close = excluded.close, currency = excluded.currency",
        (d.isoformat(), symbol, currency, _num(value)))


def _num(v) -> str:
    # Yahoo 给的是浮点数（6.660600185394287），留 6 位小数够用
    return str(round(float(v), 6))
