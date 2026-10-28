"""本位币切换（方案第 9 节）：汇总按人民币、美元、港币折，美元和港币之间用直接取的美元兑港币，没取到的用两种对人民币的相除；
外币成本跟着本位币算；汇率、价格一小时取一次。"""

import time
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from ledger import calc, db, server
from ledger.server import create_app

from .conftest import add, rate, summary


def polaris_read(conn, day, equity, deposits):
    conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES (?, ?, ?, ?, 'polaris')",
                 (day + "T09:00:00+08:00", day, str(equity), str(deposits)))
    conn.commit()


@pytest.fixture
def book(conn):
    """招行 ¥66,600、汇丰 HK$10,000、嘉信净值 $50,000（入金 $40,000，按 6.80 换的）、消费贷 ¥100,000。
    按 6.66 和 0.849：资产 ¥408,090，净资产 ¥308,090。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    rate(conn, "2026-10-01", "HKD", "0.849")
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    hsbc = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")["id"]
    schwab = db.polaris_account(conn)["id"]
    add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-10-01", amount="66600", is_opening=True)
    add(conn, "balances", account_id=hsbc, currency="HKD", on_date="2026-10-01", amount="10000", is_opening=True)
    add(conn, "moves", on_date="2026-10-01", from_account=None, from_currency="CNY", from_amount="272000",
        to_account=schwab, to_currency="USD", to_amount="40000", is_opening=True)
    polaris_read(conn, "2026-10-23", "50000", "40000")
    add(conn, "loans", name="消费贷", currency="CNY", principal="100000", annual_rate_pct="3.6", months=12,
        first_due="2026-11-15", method="annuity")
    return conn, schwab


def in_base(base):
    return lambda conn: calc.build_summary(db.load_all(conn), date(2026, 10, 24), base=base)


def test_top_follows_base(book):
    conn, _ = book
    cny, usd, hkd = summary(conn), in_base("USD")(conn), in_base("HKD")(conn)
    assert cny["base"] == "CNY" and cny["top"]["assets"] == Decimal("408090") and cny["top"]["net_worth"] == 308090
    assert usd["base"] == "USD" and round(usd["top"]["net_worth"], 2) == round(Decimal("308090") / Decimal("6.66"), 2)
    assert round(hkd["top"]["net_worth"], 2) == round(Decimal("308090") / Decimal("0.849"), 2)
    assert round(usd["top"]["debt"], 2) == round(Decimal("100000") / Decimal("6.66"), 2)
    # 走势这个月的点也跟着本位币
    now = next(p for p in usd["trend"] if p["kind"] == "now")
    assert now["net"] == usd["top"]["net_worth"]
    assert usd["missing_rates"] == [] and hkd["missing_rates"] == []


def test_by_currency_in_usd(book):
    """本位币是美元时美元排第一、汇率变 1% 不算它；港币挂钩美元，不再和美元合成一行。"""
    conn, _ = book
    s = in_base("USD")(conn)
    rows = {x["currency"]: x for x in s["by_currency"]}
    assert s["by_currency"][0]["currency"] == "USD" and rows["USD"]["per_1pct"] is None
    assert round(rows["CNY"]["net_base"], 2) == round(Decimal("-33400") / Decimal("6.66"), 2)
    assert s["usd_hkd"] is None
    assert summary(conn)["usd_hkd"] is not None


def test_schwab_split_follows_base(book):
    conn, schwab = book
    row = lambda s: next(a for a in s["accounts"] if a["id"] == schwab)["rows"][0]
    assert row(in_base("USD")(conn))["in_base"] is None  # 本位币是美元：嘉信的投入、收益就是美元的数，不用拆
    v = row(in_base("HKD")(conn))["in_base"]
    usd_hkd = Decimal("6.66") / Decimal("0.849")
    assert round(v["rate"], 4) == round(usd_hkd, 4)
    assert round(v["invested"], 2) == round(Decimal("272000") / Decimal("0.849"), 2)  # 期初的人民币成本按那天折港币
    assert round(v["investment_gain"], 2) == round(10000 * usd_hkd, 2)
    assert round(v["gain"], 6) == round(v["investment_gain"] + v["fx_gain"], 6)


def test_fx_pools_in_usd(book):
    """按美元看：用人民币买美元是把「外币」人民币换回本位币，点差 ¥200 就是实现的汇兑亏损（约 $30.03）；美元的期初不记成本。"""
    conn, _ = book
    cmb = next(a for a in db.load_all(conn)["accounts"] if a["name"] == "招行")["id"]
    rate(conn, "2026-10-10", "USD", "6.66")
    add(conn, "moves", on_date="2026-10-10", from_account=cmb, from_currency="CNY", from_amount="66800",
        to_account=cmb, to_currency="USD", to_amount="10000")
    usd = in_base("USD")(conn)
    assert all(p["qty"] == 0 for p in usd["fx_pools"])
    loss = Decimal("200") / Decimal("6.66")
    assert round(usd["top"]["fx_realized_year"], 2) == round(-loss, 2)
    assert round(usd["moves"][0]["costs"]["spread_base"], 2) == round(loss, 2)
    # 按人民币看：买美元不算实现，美元的平均成本 (272,000 + 66,800) ÷ 50,000
    cny = summary(conn)
    assert cny["top"]["fx_realized_year"] == 0
    assert next(p for p in cny["fx_pools"] if p["currency"] == "USD")["avg_cost"] == Decimal("6.776")
    assert cny["moves"][0]["costs"]["spread_base"] == 200


def test_usd_hkd_uses_direct_rate(book):
    """存了直接取的美元兑港币就用它（10-28 起），不用两种对人民币的相除（6.66 ÷ 0.849 ≈ 7.8445）：
    按港币看，嘉信的美元按 7.85 折；人民币、贷款还是按 1 港币合 0.849 人民币折。"""
    conn, schwab = book
    rate(conn, "2026-10-01", "USD", "7.85", quote="HKD")
    hkd = in_base("HKD")(conn)
    assert next(a for a in hkd["accounts"] if a["id"] == schwab)["rows"][0]["in_base"]["rate"] == Decimal("7.85")
    assert round(hkd["top"]["net_worth"], 2) == round(
        50000 * Decimal("7.85") + 10000 + Decimal("-33400") / Decimal("0.849"), 2)
    usd = in_base("USD")(conn)
    assert round(usd["top"]["assets"], 2) == round(50000 + 10000 / Decimal("7.85") + Decimal("66600") / Decimal("6.66"), 2)


def test_rate_tiles_and_history(book):
    """汇率页签：最上面是常用的三个（人民币、美元、港币两两之间，不跟着本位币变），再是本位币和别的外币之间，
    照习惯的写法哪种在前；下面的图是存着的每一对，美元兑港币也有每天的。"""
    conn, _ = book
    cmb = next(a for a in db.load_all(conn)["accounts"] if a["name"] == "招行")["id"]
    rate(conn, "2026-10-01", "USD", "7.85", quote="HKD")
    rate(conn, "2026-10-01", "JPY", "0.048")
    add(conn, "balances", account_id=cmb, currency="JPY", on_date="2026-10-01", amount="100000")
    tiles = lambda s: [(x["currency"], x["quote"], x["rate"]) for x in s["rates_now"]]
    common = [("USD", "CNY", Decimal("6.66")), ("HKD", "CNY", Decimal("0.849")), ("USD", "HKD", Decimal("7.85"))]
    assert tiles(summary(conn)) == [*common, ("CNY", "JPY", 1 / Decimal("0.048"))]
    # 美元和日元之间没直接取，用两种对人民币的相除
    assert tiles(in_base("USD")(conn)) == [*common, ("USD", "JPY", Decimal("6.66") / Decimal("0.048"))]
    hist = {(h["currency"], h["quote"]): h["points"] for h in summary(conn)["rate_history"]}
    assert list(hist) == [("USD", "CNY"), ("HKD", "CNY"), ("USD", "HKD"), ("JPY", "CNY")]
    assert [p["rate"] for p in hist[("USD", "HKD")]] == [Decimal("7.85")]


def test_missing_base_rate(conn):
    a = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-01", amount="1000")
    s = in_base("USD")(conn)
    # 缺汇率写在页面标题下面（每个页签都看得到），提醒里不再写一遍
    assert s["missing_rates"] == ["USD"] and not any("汇率" in x["text"] for x in s["alerts"])
    with pytest.raises(ValueError):
        in_base("EUR")(conn)


def test_usd_hkd_always_fetched(conn):
    """汇率至少从 2025-01-01 起取；美元、港币能当本位币，什么都没记也取；比 01-01 早的记录从那天起。"""
    jan1 = {"USD": date(2025, 1, 1), "HKD": date(2025, 1, 1)}
    assert calc.currencies_in_use(db.load_all(conn)) == jan1
    a = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-09-01", amount="1000")
    add(conn, "balances", account_id=a, currency="EUR", on_date="2026-09-01", amount="10")
    assert calc.currencies_in_use(db.load_all(conn)) == {**jan1, "EUR": date(2025, 1, 1)}
    add(conn, "balances", account_id=a, currency="CNY", on_date="2024-06-01", amount="1000")
    assert calc.currencies_in_use(db.load_all(conn)) == {"USD": date(2024, 6, 1), "HKD": date(2024, 6, 1), "EUR": date(2025, 1, 1)}


# ---------- 一小时取一次 ----------

def counting_fetch():
    calls = []
    quotes = {"USDCNY=X": 6.66, "HKDCNY=X": 0.849, "USDHKD=X": 7.84}

    def fetch(symbol, start, end):
        calls.append(symbol)
        return {"currency": "CNY", "bars": [(end, quotes.get(symbol, 1))], "price": None, "price_date": None}

    fetch.calls = calls
    return fetch


def make_client(tmp_path, fetch, **kw):
    path = tmp_path / "t.db"
    c = db.connect(path)
    cmb = add(c, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    add(c, "balances", account_id=cmb, currency="CNY", on_date="2026-10-01", amount="1000")
    c.close()
    app = create_app(path, static_dir=None, fetch_chart=fetch, fetch_polaris=lambda: {"day": "2026-10-23", "equity": "1000", "deposits": "1000"}, **kw)
    return TestClient(app, base_url="http://127.0.0.1:8100")


def test_summary_endpoint_takes_base(tmp_path):
    client = make_client(tmp_path, counting_fetch())
    assert client.get("/api/summary?base=HKD").json()["base"] == "HKD"
    assert client.get("/api/summary").json()["base"] == "CNY"
    assert client.get("/api/summary?base=EUR").status_code == 422


def test_refresh_at_most_hourly(tmp_path, monkeypatch):
    fetch = counting_fetch()
    client = make_client(tmp_path, fetch)
    post = lambda q="": client.post("/api/refresh" + q, json={}).json()
    first = post()
    assert sorted(first["market"]["ok"]) == ["HKDCNY=X", "USDCNY=X", "USDHKD=X"] and len(fetch.calls) == 3
    assert post()["cached"] and len(fetch.calls) == 3  # 一小时内再问，用上次的
    assert "cached" not in post("?force=true") and len(fetch.calls) == 6  # 点了「刷新汇率」
    monkeypatch.setattr(server, "REFRESH_SECONDS", 0)
    post()
    assert len(fetch.calls) == 9


def test_refresh_retries_sooner_after_failure(tmp_path, monkeypatch):
    def down(symbol, start, end):
        down.calls.append(symbol)
        raise RuntimeError("断网")

    down.calls = []
    client = make_client(tmp_path, down)
    client.post("/api/refresh", json={})
    monkeypatch.setattr(server, "RETRY_SECONDS", 0)  # 没取到的不用等一小时
    client.post("/api/refresh", json={})
    assert len(down.calls) == 6


def add_daily_plan(client):
    j = lambda r: (r.raise_for_status(), r.json())[1]
    cmb = j(client.get("/api/summary"))["accounts"][0]["id"]
    fund = j(client.post("/api/accounts", json={"name": "华夏基金", "region": "cn", "kind": "fund", "method": "balance"}))
    j(client.post("/api/dca_plans", json={"account_id": fund["id"], "name": "沪深300", "amount": "300", "currency": "CNY",
                                          "from_account": cmb, "freq": "daily", "start_on": "2026-09-07"}))


def test_refresh_right_away_when_needs_change(tmp_path):
    """一小时内加了每个交易日扣的定投：要取的多了放假安排和上证指数，马上取，不等到一小时（10-25：刚取过就加了计划，
    一小时里页面一直写放假安排没取到）。"""
    fetch, years = counting_fetch(), []
    client = make_client(tmp_path, fetch, fetch_holidays=lambda y: years.append(y) or [])
    post = lambda: client.post("/api/refresh", json={}).json()
    post()
    assert post()["cached"] and len(fetch.calls) == 3 and years == []
    add_daily_plan(client)
    assert "cached" not in post() and calc.SSE_INDEX in fetch.calls and 2026 in years
    assert post()["cached"]  # 取过了，要取的没再变


def test_refresh_retries_sooner_when_holidays_fail(tmp_path, monkeypatch):
    def down(year):
        down.calls.append(year)
        raise RuntimeError("断网")

    down.calls = []
    client = make_client(tmp_path, counting_fetch(), fetch_holidays=down)
    add_daily_plan(client)
    client.post("/api/refresh", json={})
    n = len(down.calls)
    assert n and client.post("/api/refresh", json={}).json()["cached"]
    monkeypatch.setattr(server, "RETRY_SECONDS", 0)  # 放假安排没取到也 5 分钟以后再试，不等一小时
    client.post("/api/refresh", json={})
    assert len(down.calls) == 2 * n


def test_background_refresh_runs_while_served(tmp_path):
    """常驻的服务起来就在后台取，页面没开也取；测试默认不开。"""
    fetch = counting_fetch()
    make_client(tmp_path, fetch)
    assert fetch.calls == []
    (tmp_path / "bg").mkdir()
    with make_client(tmp_path / "bg", fetch, auto_refresh=True):
        deadline = time.time() + 10
        while len(fetch.calls) < 3 and time.time() < deadline:
            time.sleep(0.05)
    assert sorted(fetch.calls[:3]) == ["HKDCNY=X", "USDCNY=X", "USDHKD=X"]
