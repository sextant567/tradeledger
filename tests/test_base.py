"""本位币切换（方案第 9 节）：汇总按人民币、美元、港币或常用的几种外币折，外币之间用两种对人民币的汇率相除；
外币成本跟着本位币算；汇率、价格一小时取一次。"""

import json
import time
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from tradeledger import assets, calc, db, feishu, server
from tradeledger.server import create_app

from .conftest import add, fake_rates, journal_read, rate, summary
from tests.pgtest import testdb


@pytest.fixture
def book(conn):
    """招行 ¥66,600、汇丰 HK$10,000、嘉信净值 $50,000（入金 $40,000，按 6.80 换的）、消费贷 ¥100,000。
    按 6.66 和 0.849：资产 ¥408,090，净资产 ¥308,090。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    rate(conn, "2026-10-01", "HKD", "0.849")
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    hsbc = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")["id"]
    schwab = db.journal_account(conn)["id"]
    add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-10-01", amount="66600", is_opening=True)
    add(conn, "balances", account_id=hsbc, currency="HKD", on_date="2026-10-01", amount="10000", is_opening=True)
    add(conn, "moves", on_date="2026-10-01", from_account=None, from_currency="CNY", from_amount="272000",
        to_account=schwab, to_currency="USD", to_amount="40000", is_opening=True)
    journal_read(conn, "2026-10-23", "50000", "40000")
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


def test_rate_tiles_and_history(book):
    """汇率页签：最上面、图上是常用的几种对人民币的（12-05 从美元、港币两种加到八种），日元按 100 日元写，取到过的才写，
    不跟着本位币变；用到别的货币也不取、不写，缺它的汇率写出来。"""
    conn, _ = book
    rate(conn, "2026-10-01", "JPY", "0.0463")
    rate(conn, "2026-10-01", "CHF", "8.2")  # 不是常用的：不写在最上面
    cmb = next(a for a in db.load_all(conn)["accounts"] if a["name"] == "招行")["id"]
    add(conn, "balances", account_id=cmb, currency="TWD", on_date="2026-10-01", amount="100000")
    tiles = lambda s: [(x["currency"], x["quote"], x["unit"], x["rate"]) for x in s["rates_now"]]
    want = [("USD", "CNY", 1, Decimal("6.66")), ("HKD", "CNY", 1, Decimal("0.849")), ("JPY", "CNY", 100, Decimal("0.0463"))]
    assert tiles(summary(conn)) == tiles(in_base("USD")(conn)) == tiles(in_base("JPY")(conn)) == want
    hist = {(h["currency"], h["quote"]): h["unit"] for h in summary(conn)["rate_history"]}
    assert hist == {("USD", "CNY"): 1, ("HKD", "CNY"): 1, ("JPY", "CNY"): 100}
    assert summary(conn)["missing_rates"] == ["TWD"]


def test_rates_market_table(book):
    """汇率页签下面是外汇交易中心报的全部：照它的先后和写法，日元按 100 日元；只写从它那取到过的。"""
    conn, _ = book
    for cur, quote, v in (("HKD", "CNY", "0.8498"), ("CNY", "MOP", "1.2153"), ("JPY", "CNY", "0.0430125"),
                          ("EUR", "CNY", "7.4190"), ("USD", "CNY", "6.6670")):
        rate(conn, "2026-10-24", cur, v, source="cfets", quote=quote)
    rate(conn, "2026-10-01", "GBP", "8.86")  # Yahoo 的，不写
    got = [(x["currency"], x["quote"], x["unit"], x["rate"]) for x in summary(conn)["rates_market"]]
    assert got == [("USD", "CNY", 1, Decimal("6.6670")), ("EUR", "CNY", 1, Decimal("7.4190")),
                   ("JPY", "CNY", 100, Decimal("0.0430125")), ("HKD", "CNY", 1, Decimal("0.8498")),
                   ("CNY", "MOP", 1, Decimal("1.2153"))]


def test_missing_base_rate(conn):
    a = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-01", amount="1000")
    s = in_base("USD")(conn)
    # 缺汇率写在页面标题下面（每个页签都看得到），提醒里不再写一遍
    assert s["missing_rates"] == ["USD"] and not any("汇率" in x["text"] for x in s["alerts"])
    assert in_base("EUR")(conn)["missing_rates"] == ["EUR"]
    with pytest.raises(ValueError):
        in_base("MOP")(conn)  # 澳门元不在能挑的里面


# ---------- 一小时取一次 ----------

def counting_fetch():
    """编的 Yahoo，calls 是取了哪些代码。汇率不从这里取。"""
    calls = []

    def fetch(symbol, start, end):
        calls.append(symbol)
        return {"currency": "CNY", "bars": [(end, 1)], "price": None, "price_date": None}

    fetch.calls = calls
    return fetch


def make_client(tmp_path, fetch, rates=None, **kw):
    path = testdb(tmp_path / "t.db")
    c = db.connect(path)
    cmb = add(c, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    add(c, "balances", account_id=cmb, currency="CNY", on_date="2026-10-01", amount="1000")
    c.close()
    app = create_app(path, static_dir=None, fetch_chart=fetch, fetch_rates=rates or fake_rates(),
                     **kw)
    return TestClient(app, base_url="http://127.0.0.1:8100")


def test_summary_endpoint_takes_base(tmp_path):
    client = make_client(tmp_path, counting_fetch())
    assert client.get("/api/summary?base=HKD").json()["base"] == "HKD"
    assert client.get("/api/summary").json()["base"] == "CNY"
    assert client.get("/api/summary?base=EUR").json()["base"] == "EUR"
    assert client.get("/api/summary?base=MOP").status_code == 422


def test_summary_is_split_for_the_overview(tmp_path):
    """总览拆成几个接口（12-05）：卡片、提醒、账户、资产构成这些在 /api/summary；走势和以后每个月、汇率历史各自另取，
    数和对话、飞书用的整份（build_summary）一样。"""
    client = make_client(tmp_path, counting_fetch())
    with client.app.state.feishu.open_conn() as conn:
        rate(conn, "2026-10-01", "USD", "6.66")
        rate(conn, "2026-10-01", "HKD", "0.849")
        add(conn, "loans", name="消费贷", currency="CNY", principal="12000", annual_rate_pct="3.6", months=12,
            first_due="2026-11-15", method="annuity")
        data, today = db.load_all(conn), calc.today_bj()
    full = calc.plain(calc.build_summary(data, today, base="HKD"))
    s = client.get("/api/summary?base=HKD").json()
    assert not {"trend", "future", "rate_history"} & set(s)
    assert s["top"] == full["top"] and s["loans"] == full["loans"]
    assert s["assets"] == calc.plain(assets.breakdown(data, today, "HKD"))
    got = client.get("/api/trend?base=HKD").json()
    assert got == {"trend": full["trend"], "future": full["future"]} and got["future"]
    assert client.get("/api/rates").json() == full["rate_history"] != []
    assert client.get("/api/trend?base=MOP").status_code == 422


def test_base_is_picked_on_settings_page_and_every_page_follows(tmp_path):
    """本位币在设置页上挑（存在库里 settings 的 base，12-05 从侧栏挪过来）：没给 base 的接口、飞书都按它。"""
    client = make_client(tmp_path, counting_fetch())
    assert client.get("/api/settings").json()["base"] == "CNY"
    assert client.put("/api/settings/base", json={"base": "USD"}).json()["base"] == "USD"
    for url in ("/api/summary", "/api/monthly", "/api/invest"):
        assert client.get(url).json()["base"] == "USD", url
    assert client.get("/api/summary?base=HKD").json()["base"] == "HKD"  # 给了的照给的
    assert client.put("/api/settings/base", json={"base": "MOP"}).status_code == 422
    with client.app.state.feishu.open_conn() as conn:
        assert feishu.config(conn)["base"] == "USD"
        assert "base" not in json.loads(db.setting(conn, "feishu") or "{}")


def test_upgrade_takes_base_from_feishu(conn):
    """第 5 版升级：以前飞书那份本位币（settings 的 feishu 里的 base）带到 settings 的 base，飞书那份里删掉；App ID 这些不动。"""
    conn.execute("DELETE FROM schema_migrations WHERE version = 5")
    db.set_setting(conn, "feishu", json.dumps({"app_id": "cli_0000000000000001", "base": "HKD", "push": False}))
    db.migrate(conn)
    assert db.base(conn) == "HKD"
    assert json.loads(db.setting(conn, "feishu")) == {"app_id": "cli_0000000000000001", "push": False}
    # 飞书那份不是 JSON、没挑过的：不动，还是人民币
    conn.execute("DELETE FROM schema_migrations WHERE version = 5")
    conn.execute("DELETE FROM settings WHERE key = 'base'")
    db.set_setting(conn, "feishu", "不是 JSON")
    db.migrate(conn)
    assert db.base(conn) == "CNY" and db.setting(conn, "feishu") == "不是 JSON"


def test_refresh_at_most_hourly(tmp_path, monkeypatch):
    rates = fake_rates()
    client = make_client(tmp_path, counting_fetch(), rates)
    post = lambda q="": client.post("/api/refresh" + q, json={}).json()
    first = post()
    assert first["market"]["ok"] == [f"{c}/CNY" for c in calc.MAJORS] and rates.calls == 1
    assert post()["cached"] and rates.calls == 1  # 一小时内再问，用上次的
    assert "cached" not in post("?force=true") and rates.calls == 2  # 点了汇率页签的「刷新」
    monkeypatch.setattr(server, "REFRESH_SECONDS", 0)
    post()
    assert rates.calls == 3


def test_refresh_retries_sooner_after_failure(tmp_path, monkeypatch):
    def down():
        down.calls += 1
        raise RuntimeError("断网")

    down.calls = 0
    client = make_client(tmp_path, counting_fetch(), down)
    client.post("/api/refresh", json={})
    monkeypatch.setattr(server, "RETRY_SECONDS", 0)  # 没取到的不用等一小时
    client.post("/api/refresh", json={})
    assert down.calls == 2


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
    assert post()["cached"] and fetch.calls == [] and years == []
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
    rates = fake_rates()
    make_client(tmp_path, counting_fetch(), rates)
    assert rates.calls == 0
    (tmp_path / "bg").mkdir()
    with make_client(tmp_path / "bg", counting_fetch(), rates, auto_refresh=True):
        deadline = time.time() + 10
        while rates.calls < 1 and time.time() < deadline:
            time.sleep(0.05)
    assert rates.calls >= 1
