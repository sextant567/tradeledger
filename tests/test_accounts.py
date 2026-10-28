"""账户的投入和收益（方案第 5 节）；期初；在途和对上嘉信入金（第 7 节）；按币种的港币说明（第 10 节）。"""

from datetime import date
from decimal import Decimal

import pytest

from ledger import calc, db, importer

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
    rows = {a["id"]: a["rows"][0] for a in summary(conn)["accounts"] if a["rows"]}
    assert rows[ant]["invested"] == 52000 and rows[ant]["gain"] == 1000
    assert rows[bank]["gain"] == 2000


def test_sync_account_is_fixed(conn):
    """自动同步（读 Polaris）的那条建库就有：加不了第二条、删不了、记法改不了，别的账户也改不成；换了账户能改名称、机构。"""
    sync = db.polaris_account(conn)
    assert (sync["name"], sync["institution"], sync["region"], sync["kind"]) == ("嘉信", "schwab", "us", "broker")
    with pytest.raises(db.Refused):
        add(conn, "accounts", name="又一个", region="us", kind="broker", method="polaris")
    with pytest.raises(db.Refused):
        db.delete(conn, "accounts", sync["id"])
    cols = lambda a: {k: a[k] for k in db.COLUMNS["accounts"]}
    with pytest.raises(db.Refused):
        db.update(conn, "accounts", sync["id"], {**cols(sync), "method": "holdings"}, sync["version"])
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    with pytest.raises(db.Refused):
        db.update(conn, "accounts", cmb["id"], {**cols(cmb), "method": "polaris"}, cmb["version"])
    after = db.update(conn, "accounts", sync["id"], {**cols(sync), "name": "盈透", "institution": "ibkr_us"}, sync["version"])
    assert (after["name"], after["method"]) == ("盈透", "polaris")
    # 再挑嘉信加的是另一个户头：记法不分了（10-28），以前的「按持仓」也存成 balance，持仓照样能记
    assert add(conn, "accounts", institution="schwab")["method"] == "balance"
    assert add(conn, "accounts", name="富途", region="hk", kind="broker", method="holdings")["method"] == "balance"


def test_importer_points_schwab_at_sync_account(conn):
    """导入清单里不用加嘉信，流水直接用 schwab 指自动同步的那条；再加一个 ref 叫 schwab 的不收。"""
    importer.run(conn, {"moves": [{"on_date": "2026-10-10", "from_account": None, "from_currency": "USD", "from_amount": "100",
                                   "to_account": "schwab", "to_currency": "USD", "to_amount": "100", "fees": []}]})
    assert db.rows(conn, "SELECT to_account FROM moves")[0]["to_account"] == db.polaris_account(conn)["id"]
    with pytest.raises(importer.ImportError_, match="建库就有"):
        importer.run(conn, {"accounts": [{"ref": "schwab", "institution": "schwab"}]})


def test_schwab_in_base(conn):
    """累计入金 $40,000，平均成本 6.80，净值 $50,000，现在 6.66：本位币是人民币时投进去 ¥272,000，现值 ¥333,000，
    赚 ¥61,000（投资 +¥66,600、汇率 −¥5,600）。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    schwab = db.polaris_account(conn)["id"]
    add(conn, "moves", on_date="2026-10-01", from_account=None, from_currency="CNY", from_amount="272000",
        to_account=schwab, to_currency="USD", to_amount="40000", is_opening=True)
    polaris_read(conn, "2026-10-23", "50000", "40000")
    a = next(a for a in summary(conn)["accounts"] if a["id"] == schwab)
    v = a["rows"][0]["in_base"]
    assert v["invested"] == 272000 and v["value"] == 333000 and v["gain"] == 61000
    assert v["investment_gain"] == 66600 and v["fx_gain"] == -5600



def test_in_transit_counts_as_asset_and_alerts(conn):
    rate(conn, "2026-10-01", "USD", "6.66")
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    schwab = db.polaris_account(conn)["id"]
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
    schwab = db.polaris_account(conn)["id"]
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


def test_polaris_check_ignores_history(conn):
    """从 Polaris 补过来的以前每天的数不拿来对：那时候券商之间来回转的钱没记成流水，对不上是正常的。"""
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    schwab = db.polaris_account(conn)["id"]
    conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES (?, ?, ?, ?, 'history')",
                 ("2026-10-23T09:00:00+08:00", "2026-09-01", "12000", "10000"))
    polaris_read(conn, "2026-10-01", "45000", "40000")
    add(conn, "moves", on_date="2026-10-11", from_account=cmb, from_currency="USD", from_amount="10000",
        to_account=schwab, to_currency="USD", to_amount="9985", arrived_on="2026-10-14")
    polaris_read(conn, "2026-10-16", "55000", "49985")
    data = db.load_all(conn)
    check = calc.polaris_check(data["polaris_reads"], data["moves"], {schwab})
    assert check["ok"] and check["expected"] == 49985


def test_usd_hkd_pegged_group(conn):
    """嘉信 $50,000、富途 HK$102,200，按 6.66 和 0.849 合约 ¥419,800；美元、港币一起跌 5%，净资产少约 ¥21,000。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    rate(conn, "2026-10-01", "HKD", "0.849")
    schwab = db.polaris_account(conn)["id"]
    futu = acct(conn, "富途", "hk", "broker", "balance")
    polaris_read(conn, "2026-10-23", "50000", "40000")
    add(conn, "balances", account_id=futu, currency="HKD", on_date="2026-10-20", amount="102200")
    add(conn, "loans", name="消费贷", currency="CNY", principal="100000", annual_rate_pct="3.6", months=12,
        first_due="2026-11-15", method="annuity")
    s = summary(conn)
    g = s["usd_hkd"]
    assert g["net_base"] == Decimal("419767.8")
    assert round(g["per_5pct"]) == 20988
    cny = next(x for x in s["by_currency"] if x["currency"] == "CNY")
    assert cny["liabilities"] == 100000  # 人民币的贷款不跟着变
    assert s["schwab_share"] == Decimal("333000") / Decimal("419767.8") * 100


def test_balance_follows_moves_between_fills(conn):
    """汇丰 10-01 填 HK$50,000；10-10 换 HK$40,000 成 $5,120，10-11 汇到嘉信（汇出行收 HK$100），10-14 到账 $5,105。
    下次填余额之前汇丰跟着流水变，路上和到了嘉信的不再和汇丰上次填的数重复算。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    rate(conn, "2026-10-01", "HKD", "0.849")
    hsbc = acct(conn, "汇丰", "hk", "bank", "balance")
    schwab = db.polaris_account(conn)["id"]
    add(conn, "balances", account_id=hsbc, currency="HKD", on_date="2026-10-01", amount="50000", is_opening=True)
    polaris_read(conn, "2026-10-01", "45000", "40000")
    add(conn, "moves", on_date="2026-10-10", from_account=hsbc, from_currency="HKD", from_amount="40000",
        to_account=hsbc, to_currency="USD", to_amount="5120")
    add(conn, "moves", on_date="2026-10-11", from_account=hsbc, from_currency="USD", from_amount="5120",
        to_account=schwab, to_currency="USD", to_amount="5105", arrived_on="2026-10-14",
        fees=[{"kind": "汇出行", "currency": "HKD", "amount": "100"}])
    # 10-12 在路上：汇丰 HK$9,900、$0，在途 $5,120，嘉信还是 $45,000
    s = summary(conn, today=date(2026, 10, 12))
    rows = {r["currency"]: r for r in next(a for a in s["accounts"] if a["id"] == hsbc)["rows"]}
    assert rows["HKD"]["value"] == 9900 and rows["USD"]["value"] == 0
    assert rows["HKD"]["flow"] == -40100 and rows["HKD"]["flow_since"] == date(2026, 10, 1)
    assert s["top"]["assets"] == Decimal("9900") * Decimal("0.849") + Decimal("50120") * Decimal("6.66")
    # 10-16 到了，嘉信入金涨了：汇丰还是 HK$9,900（改之前是上次填的 HK$50,000，多算约 ¥34,000）
    polaris_read(conn, "2026-10-16", "50105", "45105")
    s = summary(conn, today=date(2026, 10, 16))
    assert s["top"]["assets"] == Decimal("9900") * Decimal("0.849") + Decimal("50105") * Decimal("6.66")
    # 10-20 再填一次：以填的数为准；填那天的流水算在填的数里，之后的接着加减
    add(conn, "balances", account_id=hsbc, currency="HKD", on_date="2026-10-20", amount="9950")
    add(conn, "moves", on_date="2026-10-20", from_account=hsbc, from_currency="HKD", from_amount="1000",
        to_account=None, to_currency="HKD", to_amount="1000")
    add(conn, "moves", on_date="2026-10-21", from_account=hsbc, from_currency="HKD", from_amount="500",
        to_account=None, to_currency="HKD", to_amount="500")
    s = summary(conn)
    row = next(r for r in next(a for a in s["accounts"] if a["id"] == hsbc)["rows"] if r["currency"] == "HKD")
    assert row["value"] == 9450 and row["flow"] == -500 and row["flow_since"] == date(2026, 10, 20)
    assert s["cash"]["amount"] == Decimal("9450") * Decimal("0.849")


def test_balance_flows_start_at_first_fill_and_negative_alert(conn):
    """一种货币第一次填以前的流水不算；没填过的货币流水全算，别的货币填了不截断它；算成负数的写进提醒。"""
    rate(conn, "2026-09-01", "USD", "6.66")
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-10-01", amount="10000", is_opening=True)
    add(conn, "moves", on_date="2026-09-20", from_account=cmb, from_currency="CNY", from_amount="5000",
        to_account=None, to_currency="CNY", to_amount="5000")
    add(conn, "moves", on_date="2026-09-25", from_account=None, from_currency="USD", from_amount="300",
        to_account=cmb, to_currency="USD", to_amount="300")
    add(conn, "moves", on_date="2026-10-05", from_account=cmb, from_currency="CNY", from_amount="66800",
        to_account=cmb, to_currency="USD", to_amount="10000")
    s = summary(conn)
    rows = {r["currency"]: r for r in next(a for a in s["accounts"] if a["id"] == cmb)["rows"]}
    assert rows["CNY"]["value"] == -56800 and rows["CNY"]["cash_negative"]
    # 09-25 进来的美元在人民币期初以前，也算
    assert rows["USD"]["value"] == 10300 and rows["USD"]["flow_since"] is None
    assert not rows["USD"]["cash_negative"]
    assert any("招行的人民币余额" in a["text"] and "负数" in a["text"] for a in s["alerts"])
