"""账户的投入和收益（方案第 5 节）；期初；在途和对上嘉信入金（第 7 节）；按币种的港币说明（第 10 节）。"""

from datetime import date
from decimal import Decimal

from ledger import calc, db

from .conftest import add, price, rate, summary


def acct(conn, name, region, kind, method):
    return add(conn, "accounts", name=name, region=region, kind=kind, method=method)["id"]


def polaris_read(conn, day, equity, deposits, id_=None):
    conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES (?, ?, ?, ?, 'polaris')",
                 (day + "T09:00:00+08:00", day, str(equity), str(deposits)))
    conn.commit()


def test_holdings_example(conn):
    """富途（港币）转进 HK$100,000；0700.HK 200 股按 386，现金 HK$25,000：现值 HK$102,200，赚 HK$2,200（+2.2%）。"""
    rate(conn, "2026-10-01", "HKD", "0.849")
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    futu = acct(conn, "富途", "hk", "broker", "holdings")
    add(conn, "moves", on_date="2026-10-02", from_account=cmb, from_currency="CNY", from_amount="84900",
        to_account=futu, to_currency="HKD", to_amount="100000", arrived_on="2026-10-03")
    add(conn, "positions", account_id=futu, on_date="2026-10-05", symbol="0700.hk", quantity="200")
    add(conn, "balances", account_id=futu, currency="HKD", on_date="2026-10-05", amount="25000")
    price(conn, "2026-10-23", "0700.HK", "HKD", "386")
    a = next(a for a in summary(conn)["accounts"] if a["id"] == futu)
    row = a["rows"][0]
    assert (row["currency"], row["value"], row["invested"], row["gain"]) == ("HKD", 102200, 100000, 2200)
    assert row["gain_pct"] == Decimal("2.2")
    assert a["positions"][0]["symbol"] == "0700.HK"


def test_opening_invested_defaults_to_balance(conn):
    ant = acct(conn, "蚂蚁基金", "cn", "fund", "balance")
    add(conn, "balances", account_id=ant, currency="CNY", on_date="2026-10-01", amount="52000", is_opening=True)
    add(conn, "balances", account_id=ant, currency="CNY", on_date="2026-10-20", amount="53000")
    bank = acct(conn, "招行理财", "cn", "wealth", "balance")
    add(conn, "balances", account_id=bank, currency="CNY", on_date="2026-10-01", amount="30000", is_opening=True,
        opening_invested="28000")
    rows = {a["id"]: a["rows"][0] for a in summary(conn)["accounts"]}
    assert rows[ant]["invested"] == 52000 and rows[ant]["gain"] == 1000
    assert rows[bank]["gain"] == 2000


def test_schwab_cny_view(conn):
    """累计入金 $40,000，平均成本 6.80，净值 $50,000，现在 6.66：投进去 ¥272,000，现值 ¥333,000，赚 ¥61,000（投资 +¥66,600、汇率 −¥5,600）。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    schwab = acct(conn, "嘉信", "us", "broker", "polaris")
    add(conn, "moves", on_date="2026-10-01", from_account=None, from_currency="CNY", from_amount="272000",
        to_account=schwab, to_currency="USD", to_amount="40000", is_opening=True)
    polaris_read(conn, "2026-10-23", "50000", "40000")
    a = next(a for a in summary(conn)["accounts"] if a["id"] == schwab)
    v = a["cny_view"]
    assert v["invested_cny"] == 272000 and v["value_cny"] == 333000 and v["gain_cny"] == 61000
    assert v["investment_gain"] == 66600 and v["fx_gain"] == -5600


def test_in_transit_counts_as_asset_and_alerts(conn):
    rate(conn, "2026-10-01", "USD", "6.66")
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    schwab = acct(conn, "嘉信", "us", "broker", "polaris")
    add(conn, "moves", on_date="2026-10-14", from_account=cmb, from_currency="USD", from_amount="10000",
        to_account=schwab, to_currency="USD", to_amount="9985")
    s = summary(conn, today=date(2026, 10, 16))
    assert s["top"]["in_transit"] == Decimal("66600")
    assert s["moves"][0]["in_transit"] and not s["moves"][0]["transit_overdue"]
    # 超过 5 个工作日没到账标出来（10-14 周三汇出，10-22 周四是第 6 个工作日）
    s = summary(conn, today=date(2026, 10, 22))
    assert s["moves"][0]["transit_overdue"]
    assert any("没到账" in a["text"] for a in s["alerts"])


def test_polaris_deposit_check(conn):
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    schwab = acct(conn, "嘉信", "us", "broker", "polaris")
    polaris_read(conn, "2026-10-01", "45000", "40000")
    add(conn, "moves", on_date="2026-10-11", from_account=cmb, from_currency="USD", from_amount="10000",
        to_account=schwab, to_currency="USD", to_amount="9985", arrived_on="2026-10-14")
    polaris_read(conn, "2026-10-16", "55000", "49985")
    data = db.load_all(conn)
    assert calc.polaris_check(data["polaris_reads"], data["moves"], {schwab})["ok"]
    # 日期差 3 天以内也算对上：Polaris 10-12 就记了入金
    conn.execute("UPDATE polaris_reads SET day = '2026-10-12' WHERE deposits = '49985'")
    data = db.load_all(conn)
    assert calc.polaris_check(data["polaris_reads"], data["moves"], {schwab})["ok"]
    # 入金只涨了 $9,000：对不上
    conn.execute("UPDATE polaris_reads SET deposits = '49000', day = '2026-10-16' WHERE deposits = '49985'")
    conn.commit()
    s = summary(conn)
    assert not s["polaris_check"]["ok"]
    assert any("嘉信入金对不上" in a["text"] for a in s["alerts"])


def test_usd_hkd_pegged_group(conn):
    """嘉信 $50,000、富途 HK$102,200，按 6.66 和 0.849 合约 ¥419,800；美元、港币一起跌 5%，净资产少约 ¥21,000。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    rate(conn, "2026-10-01", "HKD", "0.849")
    schwab = acct(conn, "嘉信", "us", "broker", "polaris")
    futu = acct(conn, "富途", "hk", "broker", "balance")
    polaris_read(conn, "2026-10-23", "50000", "40000")
    add(conn, "balances", account_id=futu, currency="HKD", on_date="2026-10-20", amount="102200")
    add(conn, "loans", name="消费贷", currency="CNY", principal="100000", annual_rate_pct="3.6", months=12,
        first_due="2026-11-15", method="annuity")
    s = summary(conn)
    g = s["usd_hkd"]
    assert g["net_cny"] == Decimal("419767.8")
    assert round(g["per_5pct"]) == 20988
    cny = next(x for x in s["by_currency"] if x["currency"] == "CNY")
    assert cny["liabilities"] == 100000  # 人民币的贷款不跟着变
    assert s["schwab_share"] == Decimal("333000") / Decimal("419767.8") * 100
