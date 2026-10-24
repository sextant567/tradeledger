"""汇率缺天补、手填不覆盖（方案第 9 节）；Polaris 没开时用上次的数（第 2 节）。"""

from datetime import date, datetime, timedelta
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


def test_backfills_missing_days_and_keeps_manual(conn):
    add(conn, "balances", account_id=add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")["id"],
        currency="HKD", on_date="2026-10-01", amount="1000")
    days = [date(2026, 9, 24) + timedelta(days=k) for k in range(31)]
    fetch = fake_fetch({"HKDCNY=X": [(x, 0.85 + k / 10000) for k, x in enumerate(days)]})
    db.set_manual_rate(conn, "2026-10-10", "HKD", "0.8400")
    r = market.refresh(conn, date(2026, 10, 24), fetch=fetch, pause=0)
    assert r["ok"] == ["HKDCNY=X"] and not r["errors"]
    # 从最早那条记录往前几天开始补
    assert fetch.calls[0][1] <= date(2026, 10, 1)
    got = {x["on_date"]: x for x in db.rows(conn, "SELECT * FROM rates WHERE currency = 'HKD'")}
    assert "2026-10-01" in got and "2026-10-24" in got
    assert (got["2026-10-10"]["cny"], got["2026-10-10"]["source"]) == ("0.8400", "manual")  # 手填的不覆盖
    # 第二次只从库里最后一天往前几天重取
    fetch2 = fake_fetch({"HKDCNY=X": [(x, 0.86) for x in days]})
    market.refresh(conn, date(2026, 10, 24), fetch=fetch2, pause=0)
    assert fetch2.calls[0][1] >= date(2026, 10, 10)
    assert db.rows(conn, "SELECT cny FROM rates WHERE on_date = '2026-10-10'")[0]["cny"] == "0.8400"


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
    assert m.rate_info("USD", date(2026, 10, 1), before_only=True) is None


def test_polaris_down_uses_last(conn):
    add(conn, "accounts", name="嘉信", region="us", kind="broker", method="polaris")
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


def test_polaris_not_called_without_schwab_account(conn):
    called = []
    r = polaris.refresh(conn, fetch=lambda: called.append(1))
    assert r["skipped"] and called == []


def test_polaris_manual(conn):
    add(conn, "accounts", name="嘉信", region="us", kind="broker", method="polaris")
    polaris.add_manual(conn, "2026-10-20", "48000", "40000")
    assert summary(conn)["polaris"]["source"] == "manual"
