"""汇率只从外汇交易中心取、价格缺天补（方案第 9 节）；Polaris 没开时用上次的数（第 2 节）。"""

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from ledger import calc, db, market, polaris

from .conftest import add, fake_rates, rate, summary


def fake_fetch(series: dict):
    calls = []

    def fetch(symbol, start, end):
        calls.append((symbol, start, end))
        if symbol not in series:
            raise market.Empty("Yahoo 没给数据")
        bars = [(d, v) for d, v in series[symbol] if start <= d <= end]
        return {"currency": "CNY", "bars": bars, "price": None, "price_date": None}

    fetch.calls = calls
    return fetch


def test_rates_all_from_cfets(conn):
    """汇率只从外汇交易中心取（10-28 定的）：报的每一种都存，照它的写法，存成报价那天的；Yahoo 一个汇率都不取。
    记了欧元、澳门元的账户就按它折，它没报的货币写缺汇率。"""
    a = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")["id"]
    for cur, amt in (("HKD", "1000"), ("EUR", "10"), ("MOP", "100"), ("TWD", "500")):
        add(conn, "balances", account_id=a, currency=cur, on_date="2026-10-01", amount=amt)
    fetch = fake_fetch({})
    rates = fake_rates("6.6650", "0.84985", more={("EUR", "CNY"): "7.4190", ("CNY", "MOP"): "1.2120"})
    r = market.refresh(conn, date(2026, 10, 24), fetch=fetch, pause=0, fetch_rates=rates)
    assert r["ok"] == ["USD/CNY", "HKD/CNY", "EUR/CNY", "CNY/MOP"] and not r["errors"] and fetch.calls == []
    assert db.rows(conn, "SELECT currency, quote, rate, source FROM rates ORDER BY currency, quote") == [
        {"currency": "CNY", "quote": "MOP", "rate": "1.212", "source": "cfets"},
        {"currency": "EUR", "quote": "CNY", "rate": "7.419", "source": "cfets"},
        {"currency": "HKD", "quote": "CNY", "rate": "0.84985", "source": "cfets"},
        {"currency": "USD", "quote": "CNY", "rate": "6.665", "source": "cfets"}]
    s = summary(conn)
    assert s["missing_rates"] == ["TWD"]
    assert round(s["top"]["assets"], 2) == round(1000 * Decimal("0.84985") + 10 * Decimal("7.419") + 100 / Decimal("1.212"), 2)


def test_rates_one_a_day_and_no_backfill(conn):
    """一天存一个：同一天后来取到的盖掉先存的，那天原来是 Yahoo 的也盖掉；以前的日子不动；服务没开的日子不补，
    用之前最近的一个。"""
    rate(conn, "2026-10-20", "USD", "6.70")
    rate(conn, "2026-10-24", "USD", "6.6553")
    usd = lambda: [(x["on_date"], x["rate"], x["source"]) for x in
                   db.rows(conn, "SELECT * FROM rates WHERE currency = 'USD' ORDER BY on_date")]
    for v in ("6.6670", "6.6680"):
        market.refresh(conn, date(2026, 10, 24), fetch=fake_fetch({}), pause=0, fetch_rates=fake_rates(v))
    assert usd() == [("2026-10-20", "6.70", "yahoo"), ("2026-10-24", "6.668", "cfets")]
    market.refresh(conn, date(2026, 10, 27), fetch=fake_fetch({}), pause=0,
                   fetch_rates=fake_rates("6.66", at=datetime(2026, 10, 27, 9, 45)))
    assert usd()[1:] == [("2026-10-24", "6.668", "cfets"), ("2026-10-27", "6.66", "cfets")]
    m = calc.Market(db.load_all(conn)["rates"], [])
    assert m.rate_info("USD", date(2026, 10, 26)) == {"rate": Decimal("6.668"), "date": date(2026, 10, 24), "source": "cfets"}


def test_rates_dated_by_quote_time(conn):
    """存成报价那天（北京时间）的：周六取到的是周五夜里的报价，存成周五的；报价的日子比今天晚（电脑的钟慢了）、
    报价没写时间的，都算今天的。"""
    dates = lambda: [x["on_date"] for x in db.rows(conn, "SELECT on_date FROM rates WHERE currency = 'USD' ORDER BY on_date")]
    market.refresh(conn, date(2026, 10, 24), fetch=fake_fetch({}), pause=0,
                   fetch_rates=fake_rates(at=datetime(2026, 10, 23, 23, 50)))
    assert dates() == ["2026-10-23"]
    market.refresh(conn, date(2026, 10, 26), fetch=fake_fetch({}), pause=0,
                   fetch_rates=fake_rates(at=datetime(2026, 10, 27, 0, 5)))
    market.refresh(conn, date(2026, 10, 28), fetch=fake_fetch({}), pause=0, fetch_rates=fake_rates(at=None))
    assert dates() == ["2026-10-23", "2026-10-26", "2026-10-28"]


def test_rates_down_keeps_old_and_no_yahoo(conn):
    """外汇交易中心取不到：不拿 Yahoo 补，用之前最近的一个，写明是哪天的；记下没取到（5 分钟以后再试）。
    只报了一个的，另一个也记下没取到。"""
    rate(conn, "2026-10-20", "USD", "6.70")
    fetch = fake_fetch({"USDCNY=X": [(date(2026, 10, 24), 6.66)]})

    def down():
        raise RuntimeError("连不上")

    r = market.refresh(conn, date(2026, 10, 24), fetch=fetch, pause=0, fetch_rates=down)
    assert r["ok"] == [] and r["errors"] == ["外汇交易中心：连不上"] and fetch.calls == []
    assert db.setting(conn, "market_error") == "外汇交易中心：连不上"
    assert summary(conn)["rates_now"] == [
        {"currency": "USD", "quote": "CNY", "rate": Decimal("6.70"), "date": date(2026, 10, 20), "source": "yahoo"}]

    def usd_only():
        return {"at": datetime(2026, 10, 24, 10, 0), "rates": {("USD", "CNY"): Decimal("6.66")}}

    r = market.refresh(conn, date(2026, 10, 24), fetch=fetch, pause=0, fetch_rates=usd_only)
    assert r["ok"] == ["USD/CNY"] and r["errors"] == ["外汇交易中心：没报港币"]


def test_parse_rates_takes_middle_of_bid_and_ask():
    """报的每一对都要，照它的写法：人民币在前面的是 1 人民币合多少外币；日元报的是 100 日元的，折成 1 日元的。"""
    payload = {"data": {"showDateCN": "2026-10-23 16:30:00"}, "records": [
        {"bidPrc": "6.6650", "askPrc": "6.6655", "midprice": "---", "ccyPair": "USD/CNY"},
        {"bidPrc": "7.1000", "askPrc": "7.1010", "midprice": "---", "ccyPair": "EUR/CNY"},
        {"bidPrc": "4.3011", "askPrc": "4.3014", "midprice": "---", "ccyPair": "100JPY/CNY"},
        {"bidPrc": "0.84980", "askPrc": "0.84990", "midprice": "---", "ccyPair": "HKD/CNY"},
        {"bidPrc": "1.2150", "askPrc": "1.2156", "midprice": "---", "ccyPair": "CNY/MOP"},
        {"bidPrc": "---", "askPrc": "---", "midprice": "---", "ccyPair": "CNY/THB"},
        {"bidPrc": "7.84", "askPrc": "7.85", "midprice": "---", "ccyPair": "USD/HKD"}]}
    assert market.parse_rates(payload) == {"at": datetime(2026, 10, 23, 16, 30), "rates": {
        ("USD", "CNY"): Decimal("6.66525"), ("EUR", "CNY"): Decimal("7.1005"), ("JPY", "CNY"): Decimal("0.0430125"),
        ("HKD", "CNY"): Decimal("0.84985"), ("CNY", "MOP"): Decimal("1.2153")}}
    assert market.parse_rates({"records": payload["records"][:1]})["at"] is None
    # 没报的写 ---；要的两个都没报算没取到
    with pytest.raises(market.Empty):
        market.parse_rates({"data": {}, "records": [{"bidPrc": "---", "askPrc": "---", "ccyPair": "USD/CNY"}]})


def test_empty_response_counts_as_failure_and_keeps_old(conn):
    a = add(conn, "accounts", name="富途", region="hk", kind="broker", method="holdings")
    add(conn, "positions", account_id=a["id"], on_date="2026-10-01", symbol="0700.HK", quantity="100")
    conn.execute("INSERT INTO prices VALUES ('2026-10-20', '0700.HK', 'HKD', '380')")
    conn.commit()
    r = market.refresh(conn, date(2026, 10, 24), fetch=fake_fetch({}), pause=0, fetch_rates=fake_rates())
    assert "0700.HK" not in r["ok"] and any("0700.HK" in e for e in r["errors"])
    assert db.setting(conn, "market_error")
    # 取不到时用最近的一个，写明是哪天的
    info = calc.Market(db.load_all(conn)["rates"], db.load_all(conn)["prices"]).price_info("0700.HK", date(2026, 10, 24))
    assert info["date"] == date(2026, 10, 20)
    with pytest.raises(market.Empty):
        market.parse_chart({"chart": {"result": None, "error": None}})


def test_only_fetches_prices_of_open_accounts(conn):
    """价格取没关掉的账户的持仓和买卖（10-28 起银行里也能有股票）：关掉的账户的不去取，取不到也不报。
    港股写成五位的（App 上的写法）存成 Yahoo 的四位，不然取不到。"""
    futu = add(conn, "accounts", name="富途", region="hk", kind="broker")
    bank = add(conn, "accounts", name="某某银行", region="hk", kind="bank")
    old = add(conn, "accounts", name="老券商", region="hk", kind="broker", closed_on="2026-09-30")
    for a, sym in ((futu, "00700.HK"), (bank, "02800.hk"), (old, "0005.HK")):
        add(conn, "positions", account_id=a["id"], on_date="2026-09-01", symbol=sym, quantity="100")
    add(conn, "trades", account_id=bank["id"], on_date="2026-10-08", symbol="aapl", side="buy", quantity="2",
        amount="400", currency="USD")
    today = date(2026, 10, 24)
    assert calc.symbols_in_use(db.load_all(conn), today) == {"0700.HK": date(2026, 9, 1), "2800.HK": date(2026, 9, 1),
                                                             "AAPL": date(2026, 10, 8)}
    fetch = fake_fetch({"0700.HK": [(today, 380)], "2800.HK": [(today, 25)], "AAPL": [(today, 200)]})
    r = market.refresh(conn, today, fetch=fetch, pause=0, fetch_rates=fake_rates())
    assert {"0700.HK", "2800.HK", "AAPL"} <= set(r["ok"]) and not r["errors"] and db.setting(conn, "market_error") is None
    assert "0005.HK" not in {s for s, _, _ in fetch.calls}
    # 关掉以前的日子照样算这个账户：关掉的日子还没到，照样取
    assert "0005.HK" in calc.symbols_in_use(db.load_all(conn), date(2026, 9, 29))


@pytest.mark.parametrize("typed, stored", [
    ("00700.HK", "0700.HK"), ("0700.hk", "0700.HK"), ("700.HK", "0700.HK"), ("02318.HK", "2318.HK"),
    ("09988.HK", "9988.HK"), ("80737.HK", "80737.HK"), (" 510300.sh ", "510300.SS"), ("000001.SZ", "000001.SZ"),
    ("msft", "MSFT"), ("BRK-B", "BRK-B"),
])
def test_symbols_stored_the_yahoo_way(typed, stored):
    """港股写 00700.HK 或 0700.HK 都行（10-28 定的），存成 Yahoo 认的四位；上海的 .SH 改成 .SS。"""
    assert calc.normalize_symbol(typed) == stored


def test_parse_chart_dates_follow_exchange_timezone():
    utc = ZoneInfo("UTC")
    ts = [int(datetime(2026, 10, 18, 23, tzinfo=utc).timestamp()),  # 10-18 23:00 UTC 是伦敦（夏令时）10-19 00:00
          int(datetime(2026, 10, 19, 23, tzinfo=utc).timestamp())]
    payload = {"chart": {"result": [{
        "meta": {"currency": "CNY", "exchangeTimezoneName": "Europe/London", "regularMarketPrice": 6.6606,
                 "regularMarketTime": int(datetime(2026, 10, 24, 16, 4, tzinfo=utc).timestamp())},
        "timestamp": ts,
        "indicators": {"quote": [{"close": [6.6909, None]}]}}]}}
    r = market.parse_chart(payload)
    assert r["bars"] == [(date(2026, 10, 19), 6.6909)]
    assert r["price"] == 6.6606 and r["price_date"] == date(2026, 10, 24)


def test_rate_lookup_uses_nearest_earlier(conn):
    rate(conn, "2026-10-20", "USD", "6.70")
    rate(conn, "2026-10-23", "USD", "6.66")
    m = calc.Market(db.load_all(conn)["rates"], [])
    assert m.rate_info("USD", date(2026, 10, 22))["date"] == date(2026, 10, 20)
    assert m.rate_info("USD", date(2026, 10, 1))["date"] == date(2026, 10, 20)  # 再没有用之后最近的


def test_usd_hkd_divides(conn):
    """美元和港币之间用两种对人民币的相除（10-28 起不另外存），日期写两种里旧的那个；反过来查用倒数。
    只存了美元、港币，别的货币查不到。"""
    rate(conn, "2026-10-20", "USD", "6.66", source="cfets")
    rate(conn, "2026-10-23", "HKD", "0.849", source="cfets")
    m = calc.Market(db.load_all(conn)["rates"], [])
    d = date(2026, 10, 24)
    assert m.rate_info("USD", d, "HKD") == {"rate": Decimal("6.66") / Decimal("0.849"), "date": date(2026, 10, 20),
                                            "source": "cross"}
    assert m.rate("HKD", d, "USD") == Decimal("0.849") / Decimal("6.66")
    assert m.rate("CNY", d, "USD") == 1 / Decimal("6.66")
    assert m.rate("EUR", d, "USD") is None
    # 照外汇交易中心的写法存的「1 人民币合多少澳门元」，查澳门元的用倒数
    rate(conn, "2026-10-23", "CNY", "1.2153", source="cfets", quote="MOP")
    m = calc.Market(db.load_all(conn)["rates"], [])
    assert m.rate("MOP", d) == 1 / Decimal("1.2153") and m.rate("MOP", d, "USD") == 1 / Decimal("1.2153") / Decimal("6.66")


def test_rates_upgrade_keeps_stored(tmp_path):
    """第 12 版的库升级：以前存的汇率都是对人民币的，一条不少地变成对人民币的那一对。"""
    path = tmp_path / "v12.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for v, sql in db.MIGRATIONS[:12]:
        old.executescript(sql)
        old.execute("INSERT INTO schema_migrations VALUES (?, 'x')", (v,))
    old.execute("INSERT INTO rates VALUES ('2026-10-20', 'USD', '6.66', 'yahoo')")
    old.execute("INSERT INTO rates VALUES ('2026-10-20', 'HKD', '0.849', 'manual')")
    old.commit()
    old.close()

    conn = db.connect(path)
    try:
        assert db.rows(conn, "SELECT * FROM rates ORDER BY currency") == [
            {"on_date": "2026-10-20", "currency": "HKD", "quote": "CNY", "rate": "0.849", "source": "manual"},
            {"on_date": "2026-10-20", "currency": "USD", "quote": "CNY", "rate": "6.66", "source": "yahoo"}]
        assert calc.Market(db.load_all(conn)["rates"], []).rate("USD", date(2026, 10, 20)) == Decimal("6.66")
    finally:
        conn.close()


def test_rates_upgrade_drops_other_pairs(tmp_path):
    """第 13 版的库升级：只留和人民币之间的（以前从 Yahoo 取的留着），美元兑港币删掉；来源能存 cfets。"""
    path = tmp_path / "v13.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for v, sql in db.MIGRATIONS[:13]:
        old.executescript(sql)
        old.execute("INSERT INTO schema_migrations VALUES (?, 'x')", (v,))
    for cur, quote, v in (("USD", "CNY", "6.66"), ("HKD", "CNY", "0.849"), ("USD", "HKD", "7.84"), ("EUR", "CNY", "7.7"),
                          ("CNY", "MOP", "1.21")):
        old.execute("INSERT INTO rates VALUES ('2026-10-20', ?, ?, ?, 'yahoo')", (cur, quote, v))
    old.commit()
    old.close()

    conn = db.connect(path)
    try:
        assert [(r["currency"], r["quote"]) for r in db.rows(conn, "SELECT * FROM rates ORDER BY currency, quote")] == [
            ("CNY", "MOP"), ("EUR", "CNY"), ("HKD", "CNY"), ("USD", "CNY")]
        with conn:
            market.upsert_rate(conn, date(2026, 10, 20), "USD", "CNY", Decimal("6.6670"))
        assert db.rows(conn, "SELECT rate, source FROM rates WHERE currency = 'USD'") == [{"rate": "6.667", "source": "cfets"}]
    finally:
        conn.close()


def test_polaris_down_uses_last(conn):
    ok = polaris.refresh(conn, fetch=lambda: {"day": "2026-10-23", "equity": "50000", "deposits": "40000"})
    assert ok["ok"] and ok["latest"]["equity"] == "50000"

    def down():
        raise ConnectionError("连不上 127.0.0.1:8000")

    r = polaris.refresh(conn, fetch=down)
    assert not r["ok"] and r["latest"]["day"] == "2026-10-23"
    assert "用上次的数" in db.setting(conn, "polaris_error")
    s = summary(conn)
    assert s["polaris"]["day"] == "2026-10-23" and s["polaris_error"]
    # 同样的数再取一次只改取的时间，不多存一行
    polaris.refresh(conn, fetch=lambda: {"day": "2026-10-23", "equity": "50000", "deposits": "40000"})
    assert len(db.rows(conn, "SELECT * FROM polaris_reads")) == 1
    assert db.setting(conn, "polaris_error") is None


def test_polaris_history_follows_polaris(conn):
    """Polaris 返回里以前每天的数存成 history：没有的补上，变了的跟着改；那天已经有取到的最新数就不动。"""
    hist = [{"day": "2026-10-21", "equity": "48000", "deposits": "40000"},
            {"day": "2026-10-22", "equity": "49000", "deposits": "40000"},
            {"day": "bad", "equity": "?", "deposits": "40000"},  # 格式不对的那天不要，别的照存
            {"day": "2026-10-23", "equity": "50000", "deposits": "40000"}]
    got = lambda last, h: (lambda: {"day": last, "equity": "50000", "deposits": "40000", "history": h})
    assert polaris.refresh(conn, fetch=got("2026-10-23", hist))["ok"]
    stored = lambda: [(r["day"], r["equity"], r["source"]) for r in
                      db.rows(conn, "SELECT * FROM polaris_reads ORDER BY day, id")]
    assert stored() == [("2026-10-21", "48000", "history"), ("2026-10-22", "49000", "history"),
                        ("2026-10-23", "50000", "polaris")]
    # 再取一次一样的不多存；Polaris 改了以前的数就跟着改
    hist[0] = {"day": "2026-10-21", "equity": "47000", "deposits": "40000"}
    polaris.refresh(conn, fetch=got("2026-10-23", hist))
    assert stored()[0] == ("2026-10-21", "47000", "history") and len(stored()) == 3
    # 第二天 10-23 也成了历史，那天已经有取到的最新数，不再补一条
    polaris.refresh(conn, fetch=got("2026-10-24", hist))
    assert [s for _, _, s in stored()] == ["history", "history", "polaris", "polaris"]
    assert polaris.latest(conn)["day"] == "2026-10-24"


def test_polaris_not_called_when_sync_closed(conn):
    """自动同步的那条填了关掉的日期就不再去读 Polaris。"""
    conn.execute("UPDATE accounts SET closed_on = '2026-10-01' WHERE method = 'polaris'")
    conn.commit()
    called = []
    r = polaris.refresh(conn, fetch=lambda: called.append(1))
    assert r["skipped"] and called == []
