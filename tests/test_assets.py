"""资产类别、资产在哪、自然年汇总、一个账户一个月的明细（方案第 22 节）。数都是编的。"""
import json
from datetime import date
from types import SimpleNamespace

from tradeledger import assets, db, invest, monthly
from tradeledger.journal import fake_market, trade_context

from .conftest import add, price, rate

TODAY = date(2026, 11, 3)


def profile(conn, symbol, type_="EQUITY", country="United States"):
    conn.execute("INSERT INTO symbol_profiles (symbol, type, country) VALUES (%s, %s, %s)", (symbol, type_, country))
    conn.commit()


def sync(conn, account, day_, equity, cash, positions, source="journal"):
    conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES ('2026-11-01T00:00:00', %s, %s, %s, %s)",
                 (day_, equity, equity, source))
    conn.execute("INSERT INTO account_snapshots (account_id, day, equity, cash, net_deposits, positions, updated_at) "
                 "VALUES (%s, %s, %s, %s, %s, %s, '2026-11-01')", (account, day_, float(equity), cash, float(equity), json.dumps(positions)))
    conn.commit()


def setup(conn):
    rate(conn, "2026-09-30", "USD", "7")
    rate(conn, "2026-09-30", "HKD", "0.9")
    bank = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")["id"]
    fund = add(conn, "accounts", name="蚂蚁", region="cn", kind="fund", method="balance")["id"]
    add(conn, "balances", account_id=bank, currency="HKD", on_date="2026-09-30", amount="1000", is_opening=True)
    add(conn, "balances", account_id=fund, currency="CNY", on_date="2026-09-30", amount="5000", is_opening=True)
    # 香港银行里的美股：钱放在香港，资产在美国，类别是股票
    add(conn, "positions", account_id=bank, on_date="2026-09-30", symbol="AAPL", quantity="10", avg_cost="100")
    price(conn, "2026-09-30", "AAPL", "USD", "200")
    profile(conn, "AAPL")
    schwab = db.polaris_account(conn)["id"]
    sync(conn, schwab, "2026-10-30", "10000", 2000.0, [
        {"symbol": "NVDA", "quantity": 10, "price": 500, "value": 5000.0, "source": "close"},
        {"symbol": "SGOV", "quantity": 20, "price": 100, "value": 2000.0, "source": "close"},  # 当现金用的短债 ETF
        {"symbol": "SPY", "quantity": 2, "price": 600, "value": 1200.0, "source": "close"},
        {"symbol": "NVDA261121P00100000", "quantity": -1, "price": 2, "value": -200.0, "source": "close"},  # 卖出的看跌
    ])
    profile(conn, "NVDA")
    profile(conn, "SPY", "ETF", "")
    return bank, fund, schwab


def by(rows):
    return {r["key"]: r["value"] for r in rows}


def test_classes_add_up_to_total_assets_and_follow_what_the_money_is(conn):
    setup(conn)
    b = assets.breakdown(db.load_all(conn), TODAY)
    c = by(b["by_class"])
    # 汇丰现金 HK$1,000 = ¥900、嘉信现金 $2,000 加 SGOV $2,000 = ¥28,000
    assert c["cash"] == 900 + 28000
    assert c["stock"] == 10 * 200 * 7 + 5000 * 7  # 银行里的股票算股票
    assert c["fund"] == 5000 + 1200 * 7  # 蚂蚁的余额和 SPY
    assert c["option"] == -200 * 7
    assert sum(c.values()) == 900 + 5000 + 14000 + 70000


def test_place_follows_the_account_unless_tagged(conn):
    """资产在哪跟账户的地区走（12-05 改的，不看 Yahoo 的所在国）；手动标了的按标的，期权跟着标的。"""
    bank, fund, _ = setup(conn)
    data = db.load_all(conn)
    b = assets.breakdown(data, TODAY)
    p = by(b["by_place"])
    assert p["us"] == 35000 - 1400 + 14000 + 14000 + 8400  # 嘉信的 NVDA、看跌、SGOV、现金、SPY
    assert p["hk"] == 900 + 14000  # 汇丰的现金和美股：Yahoo 说 AAPL 在美国，也跟账户算香港
    assert p["cn"] == 5000
    items = {r["key"]: r for r in b["tag_items"]}
    assert items["SPY"]["places"] == ["us"] and items[f"a{fund}"]["places"] == ["cn"] and items["AAPL"]["places"] == ["hk"]
    assert "SGOV" not in items  # 当现金用的不用标

    add(conn, "asset_tags", key=f"a{fund}", region="us")
    add(conn, "asset_tags", key="SPY", region="hk")
    add(conn, "asset_tags", key="AAPL", region="us")
    add(conn, "asset_tags", key="NVDA", region="sg")
    b = assets.breakdown(db.load_all(conn), TODAY)
    p = by(b["by_place"])
    assert "cn" not in p and p["us"] == 14000 + 14000 + 5000 + 14000 and p["hk"] == 900 + 8400
    assert p["sg"] == 35000 - 1400  # 看跌跟着 NVDA 的标
    tagged = [r["tag"] is not None for r in b["tag_items"]]
    assert tagged == sorted(tagged)  # 没标的排在前面


def test_a_symbol_in_two_regions_follows_each_account(conn):
    """汇丰里也买了 SPY：嘉信那份算美国、汇丰那份算香港；合并持仓写两个地区，标了就只有一个。"""
    bank, _, _ = setup(conn)
    add(conn, "positions", account_id=bank, on_date="2026-09-30", symbol="SPY", quantity="1", avg_cost="500")
    price(conn, "2026-09-30", "SPY", "USD", "600")
    data = db.load_all(conn)
    assert by(assets.breakdown(data, TODAY)["by_place"])["hk"] == 900 + 14000 + 600 * 7
    spy = next(r for r in invest.holdings(data, TODAY, "CNY")["rows"] if r["key"] == "SPY")
    assert sorted(spy["places"]) == ["hk", "us"]
    add(conn, "asset_tags", key="SPY", region="us")
    spy = next(r for r in invest.holdings(db.load_all(conn), TODAY, "CNY")["rows"] if r["key"] == "SPY")
    assert spy["places"] == ["us"]


def test_a_synced_account_without_a_journal_snapshot_stays_in_one_piece(conn):
    _, _, schwab = setup(conn)
    conn.execute("UPDATE polaris_reads SET source = 'manual'")
    conn.commit()
    c = by(assets.breakdown(db.load_all(conn), TODAY)["by_class"])
    assert c["other"] == 70000 and "option" not in c


def test_monthly_end_by_class_adds_up_to_assets_end(conn):
    setup(conn)
    for m in monthly.build_monthly(db.load_all(conn), TODAY)["months"]:
        assert sum(m["by_class_end"].values()) == m["assets_end"], m["month"]


def adds_up_over_time(months):
    """累计图：最初记的 + 收入 + 花销 + 投资 + 汇率 + 利息和路费，每个月都等于净资产。"""
    started = months[0]["net_prev"]
    totals = {k: 0 for k in months[0]["components"]}
    for m in months:
        started += m["opening"]
        for k, v in m["components"].items():
            totals[k] += v
        assert abs(started + sum(totals.values()) - m["net_end"]) < 1e-9, m["month"]


def test_years_sum_their_months_and_end_on_the_last_one(conn):
    bank, fund, schwab = setup(conn)
    add(conn, "moves", on_date="2026-10-15", from_account=None, from_currency="CNY", from_amount="100",
        to_account=fund, to_currency="CNY", to_amount="100", income_name="工资")
    add(conn, "moves", on_date="2026-10-16", from_account=None, from_currency="CNY", from_amount="50",
        to_account=fund, to_currency="CNY", to_amount="50")
    r = monthly.build_monthly(db.load_all(conn), TODAY)
    adds_up_over_time(r["months"])
    y = r["years"][-1]
    assert y["year"] == "2026" and y["net_end"] == r["months"][-1]["net_end"]
    assert y["components"]["income"] == 100 and y["components"]["other_in"] == 50
    assert y["change"] == sum(m["change"] for m in r["months"] if m["month"].startswith("2026"))
    assert [i["name"] for i in y["income_items"]] == ["工资"]
    assert sum(a["invest_base"] for a in y["accounts"]) == y["components"]["invest"]


def test_month_detail_says_where_each_number_came_from(conn):
    bank, fund, schwab = setup(conn)
    plan = add(conn, "dca_plans", account_id=fund, name="沪深300", amount="10", currency="CNY", from_account=None, freq="daily",
               start_on="2026-10-01")
    add(conn, "moves", on_date="2026-10-15", from_account=None, from_currency="CNY", from_amount="100",
        to_account=fund, to_currency="CNY", to_amount="100", income_name="工资")
    typed = add(conn, "moves", on_date="2026-10-16", from_account=None, from_currency="CNY", from_amount="50",
                to_account=fund, to_currency="CNY", to_amount="50", note="朋友还的钱")
    auto = add(conn, "moves", on_date="2026-10-17", from_account=None, from_currency="CNY", from_amount="10",
               to_account=fund, to_currency="CNY", to_amount="10", dca_plan_id=plan["id"], dca_due="2026-10-17")
    add(conn, "balances", account_id=fund, currency="CNY", on_date="2026-10-31", amount="5300")
    r = monthly.account_detail(db.load_all(conn), TODAY, "2026-10", fund, "CNY", "CNY", {("moves", typed["id"])})
    got = {x["what"]: (x["amount"], x["source"]) for x in r["rows"]}
    assert got["工资"] == (100, "手填")
    assert got["朋友还的钱"] == (50, "对话")
    assert got["其他进来的"] == (10, "自动记") and auto
    assert got["没记的（月底的数减应剩）"] == (140, "倒算")


def test_month_detail_of_an_imported_account_comes_from_the_broker(conn):
    _, _, schwab = setup(conn)
    conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES ('2026-11-01', '2026-09-30', '9000', '10000', 'journal')")
    conn.execute("INSERT INTO journal_cache (account_id, part, built_at, body) VALUES (%s, 'ledger', 'x', %s)", (schwab, json.dumps({"days": [
        {"date": "2026-10-20", "moves": [["NVDA", 990.0]], "income": [["dividend", "NVDA", 11.0], ["tax", "NVDA", -1.0]], "fees": 0.0, "realized": 0.0}]})))
    conn.commit()
    r = monthly.account_detail(db.load_all(conn), TODAY, "2026-10", schwab, "USD")
    got = {x["what"]: (x["amount"], x["source"]) for x in r["rows"]}
    assert got["NVDA 的盈亏（含手续费）"] == (990, "券商导出")
    assert got["股息"] == (11, "券商导出") and got["预扣税"] == (-1, "券商导出")


def test_no_detail_for_an_account_with_nothing_that_month(conn):
    _, fund, _ = setup(conn)
    assert monthly.account_detail(db.load_all(conn), TODAY, "2026-10", 999, "CNY")["rows"] == []
    assert monthly.account_detail(db.load_all(conn), TODAY, "2026-10", fund, "JPY")["rows"] == []


def test_hand_kept_codes_are_asked_as_they_are(conn, monkeypatch):
    """账本手记的代码已经是 Yahoo 的写法：0700.HK 不能按嘉信的写法转成 0700-HK；ETF 没有所在国也算问过了，当天不再问。"""
    fake_market.install(monkeypatch.setattr)
    asked = []
    real = fake_market._Ticker

    def ticker(symbol):
        asked.append(symbol)
        return real(symbol)

    monkeypatch.setattr(trade_context, "yf", SimpleNamespace(Ticker=ticker))
    trade_context.symbol_profiles(conn, ["0700.HK", "SPY"], TODAY, yahoo_codes=True)
    assert asked == ["0700.HK", "SPY"]
    rows = {r["symbol"]: r for r in db.rows(conn, "SELECT symbol, type, country FROM symbol_profiles")}
    assert rows["0700.HK"]["country"] == "China" and rows["SPY"]["country"] == ""
    trade_context.symbol_profiles(conn, ["0700.HK", "SPY"], TODAY, yahoo_codes=True)
    assert asked == ["0700.HK", "SPY"]


def test_an_old_profile_keeps_its_type_when_asking_for_the_country_fails(conn, monkeypatch):
    """第 19 版以前存的没有所在国：再问一次，被限流时 info 是空的，以前的类别、行业不能丢。"""
    fake_market.install(monkeypatch.setattr)
    conn.execute("INSERT INTO symbol_profiles (symbol, type, name) VALUES ('AMD', 'EQUITY', 'AMD')")
    conn.commit()
    monkeypatch.setattr(trade_context, "yf", SimpleNamespace(Ticker=lambda s: SimpleNamespace(info={})))
    trade_context.symbol_profiles(conn, ["AMD"], TODAY)
    row = db.rows(conn, "SELECT type, name, country, missing_on FROM symbol_profiles")[0]
    assert (row["type"], row["country"]) == ("EQUITY", None) and row["missing_on"] == TODAY.isoformat()

