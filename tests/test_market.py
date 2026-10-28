"""汇率缺天补、常用的几个直接取（方案第 9 节）；Polaris 没开时用上次的数（第 2 节）。"""

import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from ledger import calc, db, market, polaris

from .conftest import add, rate, summary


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


def test_backfills_missing_days(conn):
    add(conn, "balances", account_id=add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")["id"],
        currency="HKD", on_date="2026-10-01", amount="1000")
    days = [date(2024, 12, 20) + timedelta(days=k) for k in range(674)]
    fetch = fake_fetch({"HKDCNY=X": [(x, 0.85 + k / 100000) for k, x in enumerate(days)], "USDCNY=X": [(x, 6.66) for x in days],
                        "USDHKD=X": [(x, 7.83) for x in days]})
    r = market.refresh(conn, date(2026, 10, 24), fetch=fetch, pause=0)
    assert sorted(r["ok"]) == ["HKDCNY=X", "USDCNY=X", "USDHKD=X"] and not r["errors"]  # 美元能当本位币，没用到也取
    # 记录是 10-01 的，汇率也从 2025-01-01 往前几天开始补
    assert all(start <= date(2025, 1, 1) for _, start, _ in fetch.calls)
    got = {x["on_date"]: x for x in db.rows(conn, "SELECT * FROM rates WHERE currency = 'HKD' AND quote = 'CNY'")}
    assert "2025-01-01" in got and "2026-10-01" in got and "2026-10-24" in got
    # 美元兑港币直接取，存成美元对港币的那一对
    assert db.rows(conn, "SELECT rate FROM rates WHERE currency = 'USD' AND quote = 'HKD' AND on_date = '2026-10-24'") == [
        {"rate": "7.83"}]
    # 第二次只从库里最后一天往前几天重取，重取到的盖掉原来的
    fetch2 = fake_fetch({"HKDCNY=X": [(x, 0.86) for x in days], "USDCNY=X": [(x, 6.66) for x in days],
                         "USDHKD=X": [(x, 7.83) for x in days]})
    market.refresh(conn, date(2026, 10, 24), fetch=fetch2, pause=0)
    assert all(start >= date(2026, 10, 10) for _, start, _ in fetch2.calls)
    hkd = {x["on_date"]: x["rate"] for x in db.rows(conn, "SELECT * FROM rates WHERE currency = 'HKD' AND quote = 'CNY'")}
    assert hkd["2026-10-24"] == "0.86" and hkd["2026-10-01"] != "0.86"


def test_backfills_to_jan1_when_stored_starts_later(conn):
    """库里的汇率是从 10 月才开始存的（以前只从最早那条记录起取）：往前补到 2025-01-01，之后只取最近几天。"""
    for d in ("2026-10-20", "2026-10-23"):
        rate(conn, d, "USD", "6.66")
        rate(conn, d, "HKD", "0.85")
        rate(conn, d, "USD", "7.83", quote="HKD")
    days = [date(2024, 12, 20) + timedelta(days=k) for k in range(674)]
    series = {"HKDCNY=X": [(x, 0.85) for x in days], "USDCNY=X": [(x, 6.66) for x in days], "USDHKD=X": [(x, 7.83) for x in days]}
    fetch = fake_fetch(series)
    market.refresh(conn, date(2026, 10, 24), fetch=fetch, pause=0)
    assert len(fetch.calls) == 3 and all(start <= date(2025, 1, 1) for _, start, _ in fetch.calls)
    for cur, quote in (("USD", "CNY"), ("USD", "HKD")):
        assert db.rows(conn, "SELECT min(on_date) AS d FROM rates WHERE currency = ? AND quote = ?", (cur, quote))[0]["d"] <= "2025-01-01"
    fetch2 = fake_fetch(series)
    market.refresh(conn, date(2026, 10, 24), fetch=fetch2, pause=0)
    assert all(start >= date(2026, 10, 10) for _, start, _ in fetch2.calls)


def test_empty_response_counts_as_failure_and_keeps_old(conn):
    a = add(conn, "accounts", name="富途", region="hk", kind="broker", method="holdings")
    add(conn, "positions", account_id=a["id"], on_date="2026-10-01", symbol="0700.HK", quantity="100")
    conn.execute("INSERT INTO prices VALUES ('2026-10-20', '0700.HK', 'HKD', '380')")
    conn.commit()
    r = market.refresh(conn, date(2026, 10, 24), fetch=fake_fetch({}), pause=0)
    assert r["ok"] == [] and any("0700.HK" in e for e in r["errors"])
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
    fetch = fake_fetch({"HKDCNY=X": [(today, 0.85)], "USDCNY=X": [(today, 6.66)], "USDHKD=X": [(today, 7.83)], "0700.HK": [(today, 380)],
                        "2800.HK": [(today, 25)], "AAPL": [(today, 200)]})
    r = market.refresh(conn, today, fetch=fetch, pause=0)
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


def test_direct_pair_before_cross(conn):
    """两种货币之间存了直接取的就用它，反过来查用倒数；没存的（欧元合多少美元）用两种对人民币的相除，日期写两种里旧的那个。"""
    rate(conn, "2026-10-20", "USD", "6.66")
    rate(conn, "2026-10-23", "HKD", "0.849")
    rate(conn, "2026-10-20", "EUR", "7.70")
    m = lambda: calc.Market(db.load_all(conn)["rates"], [])
    d = date(2026, 10, 24)
    assert m().rate_info("USD", d, "HKD") == {"rate": Decimal("6.66") / Decimal("0.849"), "date": date(2026, 10, 20),
                                              "source": "cross"}
    rate(conn, "2026-10-22", "USD", "7.85", quote="HKD")
    assert m().rate_info("USD", d, "HKD") == {"rate": Decimal("7.85"), "date": date(2026, 10, 22), "source": "yahoo"}
    assert m().rate("HKD", d, "USD") == 1 / Decimal("7.85")
    assert m().rate("CNY", d, "USD") == 1 / Decimal("6.66")
    assert m().rate("EUR", d, "USD") == Decimal("7.70") / Decimal("6.66")
    assert m().rate("EUR", d, "JPY") is None  # 日元没存，相除也除不了


def test_rates_upgrade_keeps_stored(tmp_path):
    """第 12 版的库升级：以前存的汇率都是对人民币的，一条不少地变成对人民币的那一对；同一天还能再存美元对港币的。"""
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
        rate(conn, "2026-10-20", "USD", "7.84", quote="HKD")
        m = calc.Market(db.load_all(conn)["rates"], [])
        assert m.rate("USD", date(2026, 10, 20)) == Decimal("6.66") and m.rate("USD", date(2026, 10, 20), "HKD") == Decimal("7.84")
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
