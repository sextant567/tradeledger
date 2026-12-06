"""取数（方案第 9 节）：汇率从中国外汇交易中心取，价格从 Yahoo 取，定投买的场外基金的单位净值和申购状态从天天基金取。

汇率取外汇交易中心的人民币外汇即期报价（10-28 定的），报的每一种都存，买价和卖价的中间；常用的几种（calc.RATE_PAIRS，
能当本位币）没报算没取到。它只给现在的，存成报价那天（北京时间）的；以前每天的它不给，也不拿 Yahoo 补，缺的天用之前最近的一个。

价格是今天的最新价，过去缺的从 Yahoo 的日线补。批量取时控制节奏：最多 3 个一起，
每个之间隔 1 秒（4 个一起取大约 4000 次以后会被封，被封时返回空数据、不报错，所以空数据也当失败）。

场外基金（xxxxxx.OF，第 7 节「场外基金」）：天天基金的历史净值一页 20 天，带每天的申购状态；单位净值存进 prices（人民币），
暂停申购的日子存进 fund_status，取到的那几天里不再暂停的删掉；名称存进 symbol_profiles（没存过的才问）。
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Callable
from zoneinfo import ZoneInfo

import httpx

from . import calc, db, dca

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
RATES_URL = "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/fx/rfx-sp-quot.json"
FUND_NAV_URL = "https://api.fund.eastmoney.com/f10/lsjz"  # 历史净值，要带 Referer
FUND_REFERER = "https://fundf10.eastmoney.com/"
FUND_SEARCH_URL = "https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx"
FUND_PAGE = 20  # 一页最多给 20 天，多要也是 20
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


def fetch_fund(symbol: str, start: date, end: date, name: bool = False) -> dict:
    """场外基金 [start, end] 每天的单位净值和申购状态，一页一页取完。返回 currency、bars（[(日期, 单位净值)]）、status（{日期: 申购状态}）；
    name：顺便问名称（没存过的）。"""
    code = symbol.removesuffix(calc.FUND_SUFFIX)
    rows, total, page = [], None, 1
    while total is None or len(rows) < total:
        r = httpx.get(FUND_NAV_URL, params={"fundCode": code, "pageIndex": page, "pageSize": FUND_PAGE,
                                            "startDate": start.isoformat(), "endDate": end.isoformat()},
                      headers={**HEADERS, "Referer": FUND_REFERER}, timeout=15)
        r.raise_for_status()
        got = parse_fund_page(r.json())
        total = got["total"]
        if not got["rows"]:
            break
        rows += got["rows"]
        page += 1
    out = {"currency": "CNY", "bars": [(d, v) for d, v, _ in rows], "status": {d: st for d, _, st in rows}, "price": None, "price_date": None}
    if name:
        try:  # 名称没问到不耽误净值，下次再问
            r = httpx.get(FUND_SEARCH_URL, params={"m": 1, "key": code}, headers=HEADERS, timeout=15)
            r.raise_for_status()
            out["name"] = parse_fund_name(r.json(), code)
        except (httpx.HTTPError, ValueError):
            pass
    return out


def parse_fund_page(payload: dict) -> dict:
    """天天基金历史净值的一页：[(日期, 单位净值, 申购状态)] 和一共几天。代码不对的给空的、FundType 也是空的，当没给数据；
    代码对、这几天没净值（放假）的是空的，不算错。"""
    data = payload.get("Data") or {}
    if payload.get("ErrCode") not in (0, None) or not data.get("FundType"):
        raise Empty("天天基金没有这只基金")
    rows = []
    for x in data.get("LSJZList") or []:
        try:
            nav = Decimal(x["DWJZ"])
        except (KeyError, TypeError, InvalidOperation):
            continue  # 没公布单位净值的那天（写的 ---）
        rows.append((date.fromisoformat(x["FSRQ"]), nav, x.get("SGZT") or ""))
    return {"rows": rows, "total": int(payload.get("TotalCount") or 0)}


def parse_fund_name(payload: dict, code: str) -> str | None:
    for x in payload.get("Datas") or []:
        if x.get("CODE") == code and x.get("CATEGORYDESC") == "基金":
            return x.get("NAME")
    return None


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
FetchFund = Callable[..., dict]


def refresh(conn: db.Connection, today: date | None = None, fetch: Fetch = fetch_chart,
            pause: float = PAUSE, fetch_rates: FetchRates = fetch_rates, fetch_fund: FetchFund = fetch_fund) -> dict:
    """汇率取外汇交易中心现在的报价，每个代码的价格补到今天（场外基金从天天基金取）。返回取到了哪些、哪些没取到。"""
    today = today or calc.today_bj()
    data = db.load_all(conn)
    jobs = [(sym, _start(conn, sym, first, today)) for sym, first in calc.symbols_in_use(data, today).items()]
    named = {r["symbol"] for r in data["symbol_profiles"] if r.get("name")}

    def run(job):
        symbol, start = job
        try:
            if symbol.endswith(calc.FUND_SUFFIX):
                return job, fetch_fund(symbol, start, today, name=symbol not in named), None
            return job, fetch(symbol, start, today), None
        except Exception as e:  # 一个取不到不影响别的
            return job, None, f"{_label(symbol)}：{e}"
        finally:
            time.sleep(pause)

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        results = list(ex.map(run, jobs))
    try:
        quotes, rates_error = fetch_rates(), None
    except Exception as e:
        quotes, rates_error = None, f"外汇交易中心：{e}"

    ok, errors = [], []
    with conn.transaction():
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
        suspended = False
        for (symbol, start), res, err in results:
            if err:
                errors.append(err)
                continue
            rows = list(res["bars"])
            if res.get("price") is not None and res.get("price_date"):
                rows = [r for r in rows if r[0] != res["price_date"]] + [(res["price_date"], res["price"])]
            for d, v in rows:
                upsert_price(conn, d, symbol, res.get("currency") or "", v)
            if "status" in res:
                suspended |= store_fund_status(conn, symbol, start, today, res["status"])
            if res.get("name"):
                conn.execute("INSERT INTO symbol_profiles (symbol, type, name) VALUES (%s, 'fund', %s) "
                             "ON CONFLICT (symbol) DO UPDATE SET name = excluded.name, type = excluded.type", (symbol, res["name"]))
            ok.append(symbol)
    if suspended:  # 暂停申购的日子变了：自动入账的定投那天删掉（或者恢复了的记上）
        dca.sync(conn, today)
    stamp = db.now_bj().strftime("%Y-%m-%d %H:%M")
    db.set_setting(conn, "market_refreshed_at", stamp if ok else db.setting(conn, "market_refreshed_at"))
    db.set_setting(conn, "market_error", "；".join(errors) if errors else None)
    return {"ok": ok, "errors": errors, "at": stamp}


def _label(symbol: str) -> str:
    """没取到时写的：场外基金写 6 位代码，别的照 Yahoo 的写法。"""
    return symbol.removesuffix(calc.FUND_SUFFIX)


def store_fund_status(conn: db.Connection, symbol: str, start: date, end: date, status: dict[date, str]) -> bool:
    """[start, end] 里暂停申购的日子存成取到的这样（不暂停了的删掉）；返回变了没有。"""
    want = {d.isoformat(): st for d, st in status.items() if "暂停" in st}
    have = {r[0]: r[1] for r in conn.execute("SELECT on_date, status FROM fund_status WHERE symbol = %s AND on_date BETWEEN %s AND %s",
                                              (symbol, start.isoformat(), end.isoformat()))}
    if want == have:
        return False
    conn.execute("DELETE FROM fund_status WHERE symbol = %s AND on_date BETWEEN %s AND %s", (symbol, start.isoformat(), end.isoformat()))
    for d, st in want.items():
        conn.execute("INSERT INTO fund_status (symbol, on_date, status) VALUES (%s, %s, %s)", (symbol, d, st))
    return True


def _start(conn, symbol: str, first: date, today: date) -> date:
    """从库里最后一天重取；库里没有，或者最早的一天比 first 晚（first 往前挪了），从 first 起补；
    往前多取几天，周末节假日也有个数。"""
    r = conn.execute("SELECT min(on_date), max(on_date) FROM prices WHERE symbol = %s", (symbol,)).fetchone()
    covered = r and r[0] and calc.dayn(r[0]) <= first
    start = (calc.dayn(r[1]) if covered else first) - timedelta(days=7)
    return min(start, today - timedelta(days=7))


def upsert_rate(conn: db.Connection, d: date, currency: str, quote: str, value) -> None:
    """一天存一个，那天后来取到的盖掉先存的（先存的是 Yahoo 的也盖掉）。"""
    conn.execute(
        "INSERT INTO rates (on_date, currency, quote, rate, source) VALUES (%s, %s, %s, %s, 'cfets') "
        "ON CONFLICT (on_date, currency, quote) DO UPDATE SET rate = excluded.rate, source = excluded.source",
        (d.isoformat(), currency, quote, _num(value)))


def upsert_price(conn: db.Connection, d: date, symbol: str, currency: str, value) -> None:
    conn.execute(
        "INSERT INTO prices (on_date, symbol, currency, close) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (on_date, symbol) DO UPDATE SET close = excluded.close, currency = excluded.currency",
        (d.isoformat(), symbol, currency, _num(value)))


def _num(v) -> str:
    # Yahoo 给的是浮点数（6.660600185394287），留 6 位小数够用；外汇交易中心的按十进制算（买价和卖价的中间、100 日元折成
    # 1 日元），除得尽，原样存
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")
    return str(round(float(v), 6))
