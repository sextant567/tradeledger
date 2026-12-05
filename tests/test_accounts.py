"""账户的投入和收益（方案第 5 节）；期初；在途和对上嘉信入金（第 7 节）；按币种的港币说明（第 10 节）。"""

from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException

from tradeledger import calc, db, importer, monthly, transfers
from tradeledger.server import to_row

from .conftest import add, journal_read, price, rate, summary
from . import pgtest


def acct(conn, name, region, kind, method):
    return add(conn, "accounts", name=name, region=region, kind=kind, method=method)["id"]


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
    """净值从交易日志算的那条建库就有：加不了第二条、删不了、记法改不了，别的账户也改不成；换了账户能改名称、机构。"""
    sync = db.journal_account(conn)
    assert (sync["name"], sync["institution"], sync["region"], sync["kind"]) == ("嘉信", "schwab", "us", "broker")
    with pytest.raises(db.Refused):
        add(conn, "accounts", name="又一个", region="us", kind="broker", method="journal")
    with pytest.raises(db.Refused):
        db.delete(conn, "accounts", sync["id"])
    cols = lambda a: {k: a[k] for k in db.COLUMNS["accounts"]}
    with pytest.raises(db.Refused):
        db.update(conn, "accounts", sync["id"], {**cols(sync), "method": "holdings"}, sync["version"])
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    with pytest.raises(db.Refused):
        db.update(conn, "accounts", cmb["id"], {**cols(cmb), "method": "journal"}, cmb["version"])
    after = db.update(conn, "accounts", sync["id"], {**cols(sync), "name": "盈透", "institution": "ibkr_us"}, sync["version"])
    assert (after["name"], after["method"]) == ("盈透", "journal")
    # 再挑嘉信加的是另一个户头：记法不分了（10-28），以前的「按持仓」也存成 balance，持仓照样能记
    assert add(conn, "accounts", institution="schwab")["method"] == "balance"
    assert add(conn, "accounts", name="富途", region="hk", kind="broker", method="holdings")["method"] == "balance"


def test_upgrade_drops_the_copied_reads_and_renames_the_method(conn):
    """第 7 版升级：抄过去的 polaris_reads 删掉，嘉信那条的记法 polaris 改叫 journal；净值照旧从交易日志的快照读。"""
    journal_read(conn, "2026-10-23", "50000", "40000")
    conn.execute("ALTER TABLE accounts DROP CONSTRAINT accounts_method_check")
    conn.execute("UPDATE accounts SET method = 'polaris' WHERE method = 'journal'")
    conn.execute("ALTER TABLE accounts ADD CONSTRAINT accounts_method_check CHECK (method IN ('polaris', 'holdings', 'balance'))")
    conn.execute("CREATE TABLE polaris_reads (id bigint PRIMARY KEY, fetched_at text, day text, equity text, deposits text, source text)")
    conn.execute("INSERT INTO polaris_reads VALUES (1, 'x', '2026-10-23', '50000', '40000', 'journal')")
    conn.execute("DELETE FROM schema_migrations WHERE version = 7")
    db.migrate(conn)
    assert conn.execute("SELECT to_regclass('polaris_reads')").fetchone()[0] is None
    assert db.journal_account(conn)["name"] == "嘉信"
    assert db.rows(conn, "SELECT method FROM accounts WHERE method NOT IN ('journal', 'holdings', 'balance')") == []
    with pytest.raises(Exception):
        conn.execute("UPDATE accounts SET method = 'polaris'")
    assert [(r["day"], r["equity"], r["deposits"]) for r in db.load_all(conn)["journal_reads"]] == [("2026-10-23", 50000, 40000)]


def test_importer_points_schwab_at_sync_account(conn):
    """导入清单里不用加嘉信，流水直接用 schwab 指建库就有的那条；再加一个 ref 叫 schwab 的不收。"""
    importer.run(conn, {"moves": [{"on_date": "2026-10-10", "from_account": None, "from_currency": "USD", "from_amount": "100",
                                   "to_account": "schwab", "to_currency": "USD", "to_amount": "100", "fees": []}]})
    assert db.rows(conn, "SELECT to_account FROM moves")[0]["to_account"] == db.journal_account(conn)["id"]
    with pytest.raises(importer.ImportError_, match="建库就有"):
        importer.run(conn, {"accounts": [{"ref": "schwab", "institution": "schwab"}]})


def test_schwab_in_base(conn):
    """累计入金 $40,000，平均成本 6.80，净值 $50,000，现在 6.66：本位币是人民币时投进去 ¥272,000，现值 ¥333,000，
    赚 ¥61,000（投资 +¥66,600、汇率 −¥5,600）。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    schwab = db.journal_account(conn)["id"]
    add(conn, "moves", on_date="2026-10-01", from_account=None, from_currency="CNY", from_amount="272000",
        to_account=schwab, to_currency="USD", to_amount="40000", is_opening=True)
    journal_read(conn, "2026-10-23", "50000", "40000")
    a = next(a for a in summary(conn)["accounts"] if a["id"] == schwab)
    v = a["rows"][0]["in_base"]
    assert v["invested"] == 272000 and v["value"] == 333000 and v["gain"] == 61000
    assert v["investment_gain"] == 66600 and v["fx_gain"] == -5600
    assert a["rows"][0]["invested_base"] == 272000  # 账户表最下面那行加的投入：和 in_base 一样按平均成本


def test_invested_base(conn):
    """投入折本位币：人民币的就是投入，没换过的外币按现在的汇率，银行的没有。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    fund = acct(conn, "基金", "cn", "fund", "balance")
    ib = acct(conn, "盈透", "us", "broker", "balance")
    bank = acct(conn, "招行", "cn", "bank", "balance")
    add(conn, "balances", account_id=fund, currency="CNY", on_date="2026-10-01", amount="5000", is_opening=True)
    add(conn, "balances", account_id=ib, currency="USD", on_date="2026-10-01", amount="1000", is_opening=True)
    add(conn, "balances", account_id=bank, currency="CNY", on_date="2026-10-01", amount="3000", is_opening=True)
    rows = {a["id"]: a["rows"][0] for a in summary(conn)["accounts"] if a["id"] in (fund, ib, bank)}
    assert rows[fund]["invested_base"] == 5000
    assert rows[ib]["invested_base"] == 6660
    assert rows[bank]["invested_base"] is None



def test_in_transit_counts_as_asset_and_alerts(conn):
    rate(conn, "2026-10-01", "USD", "6.66")
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    schwab = db.journal_account(conn)["id"]
    add(conn, "moves", on_date="2026-10-14", from_account=cmb, from_currency="USD", from_amount="10000",
        to_account=schwab, to_currency="USD", to_amount="9985")
    s = summary(conn, today=date(2026, 10, 16))
    assert s["top"]["in_transit"] == Decimal("66600")
    assert s["moves"][0]["in_transit"] and not s["moves"][0]["transit_overdue"]
    # 超过 5 个工作日没到账标出来（10-14 周三汇出，10-22 周四是第 6 个工作日）
    s = summary(conn, today=date(2026, 10, 22))
    assert s["moves"][0]["transit_overdue"]
    assert any(a["text"].startswith("在途超时 · ") for a in s["alerts"])


def flow(conn, account, day_, amount, action="Wire Funds", id_=None):
    conn.execute("INSERT INTO cash_flows (account_id, id, flow_date, action, symbol, description, amount, source, imported_at) "
                 "VALUES (%s, %s, %s, %s, '', '', %s, 'x', '2026-10-30')", (account, id_ or f"{day_}-{amount}", day_, action, amount))
    conn.commit()


def transfer_setup(conn):
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    schwab = db.journal_account(conn)["id"]
    db.set_setting(conn, "journal_check_from", "2026-10-01")
    return cmb, schwab


def wire(conn, cmb, schwab, on, arrived, amount):
    return add(conn, "moves", on_date=on, from_account=cmb, from_currency="USD", from_amount=amount,
               to_account=schwab, to_currency="USD", to_amount=amount, arrived_on=arrived)


def test_a_wire_is_paired_with_the_deposit_of_the_same_amount_on_the_nearest_day(conn):
    cmb, schwab = transfer_setup(conn)
    m = wire(conn, cmb, schwab, "2026-10-11", "2026-10-14", "9985")
    flow(conn, schwab, "2026-10-12", "9985")
    flow(conn, schwab, "2026-10-28", "9985")
    r = transfers.reconcile(db.load_all(conn))
    assert [(p["move_id"], p["flow_id"]) for p in r["pairs"]] == [(m["id"], "2026-10-12-9985")]
    assert r["open_moves"] == []
    assert [f["id"] for f in r["open_flows"]] == ["2026-10-28-9985"]  # 另一笔流水里没记


def test_a_wire_with_no_matching_deposit_is_listed_and_alerted(conn):
    cmb, schwab = transfer_setup(conn)
    m = wire(conn, cmb, schwab, "2026-10-11", "2026-10-14", "9985")
    flow(conn, schwab, "2026-10-16", "9000")  # 金额不一样：不猜，摆出来
    r = transfers.reconcile(db.load_all(conn))
    assert [x["move_id"] for x in r["open_moves"]] == [m["id"]]
    assert [c["id"] for c in r["open_moves"][0]["candidates"]] == ["2026-10-16-9000"]
    s = transfers.add_to_summary({"alerts": []}, db.load_all(conn))
    assert s["alerts"][0]["text"] == "待对账 2 笔"
    assert (s["alerts"][0]["kind"], s["alerts"][0]["level"]) == ("unmatched", "info")  # 等你记一笔的：不上色，飞书每天不推
    # 手动配上就不再列（金额不一样也行：人认的）
    add(conn, "transfer_links", move_id=m["id"], account_id=schwab, flow_id="2026-10-16-9000")
    r = transfers.reconcile(db.load_all(conn))
    assert r["open_moves"] == [] and r["open_flows"] == [] and r["pairs"][0]["manual"]
    assert transfers.add_to_summary({"alerts": []}, db.load_all(conn))["alerts"] == []


def test_two_deposits_equally_near_are_left_for_a_person(conn):
    cmb, schwab = transfer_setup(conn)
    wire(conn, cmb, schwab, "2026-10-11", "2026-10-14", "5000")
    flow(conn, schwab, "2026-10-12", "5000")
    flow(conn, schwab, "2026-10-16", "5000")
    r = transfers.reconcile(db.load_all(conn))
    assert r["pairs"] == [] and len(r["open_moves"][0]["candidates"]) == 2


def test_transfers_before_the_ledger_started_or_after_the_last_import_are_not_checked(conn):
    cmb, schwab = transfer_setup(conn)
    flow(conn, schwab, "2026-09-20", "7000")  # 开始用账本以前券商之间来回转的
    wire(conn, cmb, schwab, "2026-09-15", "2026-09-18", "3000")
    flow(conn, schwab, "2026-10-05", "100")
    add(conn, "transfer_links", account_id=schwab, flow_id="2026-10-05-100")
    wire(conn, cmb, schwab, "2026-10-11", "2026-10-14", "9985")  # 比导入的记录新：还没导入，不算没对上
    wire(conn, cmb, schwab, "2026-10-01", None, "2000")  # 还在路上
    r = transfers.reconcile(db.load_all(conn))
    assert r["open_moves"] == [] and r["open_flows"] == []


def test_a_transfer_between_two_imported_accounts_pairs_their_records(conn):
    cmb, schwab = transfer_setup(conn)
    other = acct(conn, "嘉信二号", "us", "broker", "balance")
    flow(conn, schwab, "2026-10-12", "-2000", "Journal", "out")
    flow(conn, other, "2026-10-12", "2000", "Journal", "in")
    r = transfers.reconcile(db.load_all(conn))
    assert r["open_flows"] == [] and r["pairs"][0]["other_flow_id"] == "in"


def test_usd_hkd_pegged_group(conn):
    """嘉信 $50,000、富途 HK$102,200，按 6.66 和 0.849 合约 ¥419,800；美元、港币一起跌 5%，净资产少约 ¥21,000。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    rate(conn, "2026-10-01", "HKD", "0.849")
    schwab = db.journal_account(conn)["id"]
    futu = acct(conn, "富途", "hk", "broker", "balance")
    journal_read(conn, "2026-10-23", "50000", "40000")
    add(conn, "balances", account_id=futu, currency="HKD", on_date="2026-10-20", amount="102200")
    add(conn, "loans", name="消费贷", currency="CNY", principal="100000", annual_rate_pct="3.6", months=12,
        first_due="2026-11-15", method="annuity")
    s = summary(conn)
    g = s["usd_hkd"]
    assert g["net_base"] == Decimal("419767.8")
    assert round(g["per_5pct"]) == 20988
    cny = next(x for x in s["by_currency"] if x["currency"] == "CNY")
    assert cny["liabilities"] == 100000  # 人民币的贷款不跟着变


def test_balance_follows_moves_between_fills(conn):
    """汇丰 10-01 填 HK$50,000；10-10 换 HK$40,000 成 $5,120，10-11 汇到嘉信（汇出行收 HK$100），10-14 到账 $5,105。
    下次填余额之前汇丰跟着流水变，路上和到了嘉信的不再和汇丰上次填的数重复算。"""
    rate(conn, "2026-10-01", "USD", "6.66")
    rate(conn, "2026-10-01", "HKD", "0.849")
    hsbc = acct(conn, "汇丰", "hk", "bank", "balance")
    schwab = db.journal_account(conn)["id"]
    add(conn, "balances", account_id=hsbc, currency="HKD", on_date="2026-10-01", amount="50000", is_opening=True)
    journal_read(conn, "2026-10-01", "45000", "40000")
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
    journal_read(conn, "2026-10-16", "50105", "45105")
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
    assert any(a["text"] == "招行人民币余额为负" and a["level"] == "warn" for a in s["alerts"])


def test_folded_account_still_counts_but_is_not_nagged(conn):
    """打了中转、归档的（第 28 节，以前叫折叠）：照样算进资产；月底没填不挡着存档。改账户时一起存、能改回来。"""
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank")
    boc = add(conn, "accounts", name="中转用的卡", region="cn", kind="bank", tags=["transit"])
    assert (cmb["tags"], boc["tags"]) == ([], ["transit"])
    for a in (cmb, boc):
        add(conn, "balances", account_id=a["id"], currency="CNY", on_date="2026-08-01", amount="1000", is_opening=True)
    s = summary(conn, date(2026, 10, 24))
    got = {a["id"]: a for a in s["accounts"]}
    assert got[boc["id"]]["folded"] and not got[cmb["id"]]["folded"] and got[boc["id"]]["value_base"] == 1000
    assert s["top"]["assets"] == 2000
    assert not any("中转用的卡" in x["text"] for x in s["alerts"])
    ix = calc.index(db.load_all(conn))
    assert [m["name"] for m in monthly.missing_fills(ix, date(2026, 9, 30))] == ["招行"]

    # 放回来：别的列照旧，又开始提醒
    cols = {c: boc[c] for c in db.COLUMNS["accounts"]}
    back = db.update(conn, "accounts", boc["id"], to_row("accounts", {**cols, "tags": ["frequent"]}), boc["version"])
    assert (back["tags"], back["name"]) == (["frequent"], "中转用的卡")
    ix = calc.index(db.load_all(conn))
    assert [m["name"] for m in monthly.missing_fills(ix, date(2026, 9, 30))] == ["招行", "中转用的卡"]


def test_lifetime_gains_count_closed_and_archived_accounts(conn):
    """账户页「各账户赚亏」：销户的算到销户那天，收益率按投进去的算（钱转走了不是 −100%）；以前亏掉的记成现值 0、
    期初投入是当初投进去多少的账户，收起来照样算；银行只算里面的股票（买的算投进去，卖的算拿回来）。"""
    rate(conn, "2026-10-01", "HKD", "0.849")
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    old = add(conn, "accounts", name="老券商", region="hk", kind="broker", method="balance", closed_on="2026-10-15")["id"]
    # 换 HK$100,000 转进去（平均成本 0.849），亏到 HK$80,000，转回 HK$79,800，剩 HK$200 销户
    add(conn, "moves", on_date="2026-10-02", from_account=cmb, from_currency="CNY", from_amount="84900",
        to_account=old, to_currency="HKD", to_amount="100000", arrived_on="2026-10-03")
    add(conn, "balances", account_id=old, currency="HKD", on_date="2026-10-10", amount="80000")
    add(conn, "moves", on_date="2026-10-12", from_account=old, from_currency="HKD", from_amount="79800",
        to_account=cmb, to_currency="HKD", to_amount="79800", arrived_on="2026-10-13")
    gone = add(conn, "accounts", name="以前亏掉的", region="cn", kind="other", method="balance", tags=["archived"])["id"]
    add(conn, "balances", account_id=gone, currency="CNY", on_date="2026-10-01", amount="0", is_opening=True,
        opening_invested="15000")
    hsbc = acct(conn, "汇丰", "hk", "bank", "balance")
    add(conn, "trades", account_id=hsbc, on_date="2026-10-05", symbol="0005.HK", side="buy", quantity="100",
        amount="6000", currency="HKD")
    add(conn, "trades", account_id=hsbc, on_date="2026-10-20", symbol="0005.HK", side="sell", quantity="50",
        amount="3500", currency="HKD")
    price(conn, "2026-10-23", "0005.HK", "HKD", "70")
    s = summary(conn)
    # 账户表里销户的照样一种货币一行，写销户那天的现值、投入、收益（12-05）；不算进资产，账户的折本位币是 0
    a = next(x for x in s["accounts"] if x["id"] == old)
    assert a["closed"] and a["value_base"] == 0 and a["updated_on"] == date(2026, 10, 12)
    assert [(r["currency"], r["value"], r["invested"], r["gain"], r["cash_negative"]) for r in a["rows"]] == \
        [("HKD", 200, 20200, -20000, False)]
    assert [e["move_id"] for e in a["flow_events"]]  # 点开照样有流水
    assert s["top"]["assets"] == sum((x["value_base"] for x in s["accounts"]), Decimal(0)) + s["top"]["in_transit"]
    g = s["gains"]
    rows = {r["account_id"]: r for r in g["rows"]}
    assert [r["account_id"] for r in g["rows"]] == [old, gone, hsbc]  # 招行没有股票，不列；按赚亏从亏到赚排
    r = rows[old]
    assert r["closed"] and (r["put_in"], r["taken_out"], r["value"]) == (84900, Decimal("67750.2"), Decimal("169.8"))
    assert r["gain"] == -16980 and r["gain_pct"] == -20 and r["fx_gain"] == 0
    r = rows[gone]
    assert r["folded"] and (r["put_in"], r["value"], r["gain"], r["gain_pct"]) == (15000, 0, -15000, -100)
    # 0005.HK：买 HK$6,000，卖一半拿回 HK$3,500，剩 50 股按 70 值 HK$3,500，赚 HK$1,000
    r = rows[hsbc]
    assert (r["put_in"], r["taken_out"], r["value"], r["gain"]) == (Decimal("5094"), Decimal("2971.5"), Decimal("2971.5"), Decimal("849"))
    assert g["total"]["gain"] == -16980 - 15000 + 849
    # 都不到一年：写开了多久，不年化
    assert (rows[old]["since"], rows[old]["annual_pct"]) == (date(2026, 10, 2), None)
    assert rows[old]["years"] == Decimal(13) / Decimal("365.25")  # 10-02 转进去，10-15 销户


def test_lifetime_gains_annualized_from_opened_on(conn):
    """填了开户日期的，期初投入算开户那天投进去的，开了多久、年化从那天算；年化按每笔钱的日子（xirr），
    每笔加起来就是赚亏。不填的从第一笔钱算。"""
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    fund = add(conn, "accounts", name="老基金", region="cn", kind="fund", method="balance", opened_on="2022-10-24")["id"]
    # 开户时投了 ¥10,000，开始记账那天填现值 ¥12,100（期初投入 ¥10,000）；正好两年，年化 10%
    add(conn, "balances", account_id=fund, currency="CNY", on_date="2024-10-24", amount="12100", is_opening=True,
        opening_invested="10000")
    late = add(conn, "accounts", name="没填开户日期的", region="cn", kind="fund", method="balance")["id"]
    add(conn, "balances", account_id=late, currency="CNY", on_date="2024-10-24", amount="12100", is_opening=True,
        opening_invested="10000")
    # 2025-10-24 又转进 ¥5,000，到现在没涨没跌：赚亏照旧 ¥2,100，年化摊薄
    add(conn, "moves", on_date="2025-10-24", from_account=cmb, from_currency="CNY", from_amount="5000",
        to_account=fund, to_currency="CNY", to_amount="5000")
    add(conn, "balances", account_id=fund, currency="CNY", on_date="2026-10-24", amount="17100")
    # 一样开户、一样期初，2025-10-24 全转走了：钱只在里面放过一阵，不年化
    emptied = add(conn, "accounts", name="转空了的", region="cn", kind="fund", method="balance", opened_on="2022-10-24")["id"]
    add(conn, "balances", account_id=emptied, currency="CNY", on_date="2024-10-24", amount="12100", is_opening=True,
        opening_invested="10000")
    add(conn, "moves", on_date="2025-10-24", from_account=emptied, from_currency="CNY", from_amount="12100",
        to_account=cmb, to_currency="CNY", to_amount="12100")
    # 销户的（销户那天还有钱）也不年化
    shut = add(conn, "accounts", name="销户的", region="cn", kind="fund", method="balance", opened_on="2022-10-24",
               closed_on="2026-10-01")["id"]
    add(conn, "balances", account_id=shut, currency="CNY", on_date="2024-10-24", amount="12100", is_opening=True,
        opening_invested="10000")
    rows = {r["account_id"]: r for r in summary(conn, today=date(2024, 10, 24))["gains"]["rows"]}
    r = rows[fund]
    assert (r["since"], r["gain"]) == (date(2022, 10, 24), 2100)
    assert round(r["years"], 2) == 2 and abs(r["annual_pct"] - 10) < Decimal("0.1")
    assert (rows[late]["since"], rows[late]["annual_pct"]) == (date(2024, 10, 24), None)  # 从填的那天算，不到一年
    rows = {x["account_id"]: x for x in summary(conn)["gains"]["rows"]}
    r = rows[emptied]
    assert (r["value"], r["gain"], round(r["years"]), r["annual_pct"]) == (0, 2100, 4, None)
    r = rows[shut]
    assert r["closed"] and r["years"] >= 1 and r["value"] > 0 and r["annual_pct"] is None
    r = rows[fund]
    assert r["gain"] == 2100 and round(r["years"], 2) == 4
    # 2022 投 ¥10,000、2025 投 ¥5,000，2026 值 ¥17,100
    want = calc.xirr([(date(2022, 10, 24), Decimal(-10000)), (date(2025, 10, 24), Decimal(-5000)), (date(2026, 10, 24), Decimal(17100))])
    assert r["annual_pct"] == want and 4 < want < 5


def test_opened_on_before_closed_on(conn):
    with pytest.raises(Exception, match="开户日期不能晚于销户日期"):
        add(conn, "accounts", name="反了", region="cn", kind="fund", method="balance", opened_on="2026-10-02", closed_on="2026-10-01")


def test_xirr():
    d = date
    assert abs(calc.xirr([(d(2020, 1, 1), Decimal(-100)), (d(2020, 12, 31), Decimal(110))]) - 10) < Decimal("0.01")  # 一年赚 10%
    assert calc.xirr([(d(2020, 1, 1), Decimal(-100)), (d(2023, 1, 1), Decimal(0))]) == -100  # 全亏光
    assert calc.xirr([(d(2020, 1, 1), Decimal(100))]) is None  # 只有拿回来的
    assert calc.xirr([]) is None


def test_put_in_and_taken_out_add_up_to_invested(conn):
    """投进去 − 拿回来 = 账户页的投入；嘉信按交易日志的累计入金，入金少了算拿回来。"""
    rate(conn, "2026-10-01", "USD", "7")
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    futu = acct(conn, "富途", "hk", "broker", "balance")
    add(conn, "balances", account_id=futu, currency="USD", on_date="2026-10-01", amount="10000", is_opening=True,
        opening_invested="12000")
    add(conn, "moves", on_date="2026-10-05", from_account=futu, from_currency="USD", from_amount="3000",
        to_account=cmb, to_currency="USD", to_amount="3000")
    schwab = db.journal_account(conn)["id"]
    journal_read(conn, "2026-10-10", "41000", "40000")
    journal_read(conn, "2026-10-20", "36000", "35000")
    s = summary(conn)
    rows = {r["account_id"]: r for r in s["gains"]["rows"]}
    invested = {a["id"]: a["rows"][0]["invested"] for a in s["accounts"] if a["id"] in (futu, schwab)}
    assert (rows[futu]["put_in"], rows[futu]["taken_out"]) == (12000 * 7, 3000 * 7) and invested[futu] == 9000
    assert (rows[schwab]["put_in"], rows[schwab]["taken_out"]) == (40000 * 7, 5000 * 7) and invested[schwab] == 35000
    assert rows[schwab]["gain"] == 1000 * 7


def test_tags_upgrade_from_tucked_and_old_changes_revert(tmp_path, monkeypatch):
    """第 8 版升级（12-05，第 28 节）：折叠的打「归档」，嘉信打「常用」，tucked 删掉；以前记的修改（有 tucked、没有 tags，
    嘉信的记法还是 polaris）照样放得回去。"""
    name = "t_upgrade_tags"  # 空库：模板是升级到最新的
    with pgtest.CLUSTER._admin() as admin:
        admin.execute(f"CREATE DATABASE {name} TEMPLATE template0")
    pgtest.CLUSTER.made.append(name)
    dsn = pgtest.CLUSTER.dsn(name)
    monkeypatch.setattr(db, "MIGRATIONS", [m for m in db.MIGRATIONS if m[0] < 7])
    old = db.connect(dsn)
    old.execute("INSERT INTO accounts (name, region, kind, method, tucked) VALUES ('中转用的卡', 'cn', 'bank', 'balance', 1), "
                "('招行', 'cn', 'bank', 'balance', 0)")
    box = db.rows(old, "SELECT * FROM accounts WHERE name = '中转用的卡'")[0]
    db.log_change(old, "accounts", str(box["id"]), "update", {**box, "tucked": 0}, box)  # 以前点过「折叠」
    sw = db.rows(old, "SELECT * FROM accounts WHERE method = 'polaris'")[0]
    db.log_change(old, "accounts", str(sw["id"]), "update", {**sw, "name": "嘉信以前的名字"}, sw)  # 以前改过嘉信的名字
    old.close()
    monkeypatch.undo()
    conn = db.connect(dsn, upgrade=False)
    db.migrate(conn)
    got = {r["name"]: r["tags"] for r in db.rows(conn, "SELECT name, tags FROM accounts")}
    assert got == {"嘉信": ["frequent"], "中转用的卡": ["archived"], "招行": []}
    assert "tucked" not in db.rows(conn, "SELECT * FROM accounts LIMIT 1")[0]
    change, renamed = db.rows(conn, "SELECT id FROM changes WHERE tbl = 'accounts' ORDER BY id")
    db.revert(conn, change["id"])  # 放回「没折叠」：没有标签
    assert db.get(conn, "accounts", box["id"])["tags"] == []
    db.revert(conn, renamed["id"])  # 放回以前的名字：记法照现在的叫 journal，标签照升级时的打常用
    back = db.get(conn, "accounts", sw["id"])
    assert (back["name"], back["method"], back["tags"]) == ("嘉信以前的名字", "journal", ["frequent"])
    # 标签要认得、状态（常用、归档、待销户）最多一个；只分类的八个第 14 版删了
    for bad, msg in ((["frequent", "archived"], "常用、归档、待销户只能挑一个"), (["frequent", "to_close"], "常用、归档、待销户只能挑一个"),
                     (["vip"], "没有这些标签：vip"), (["spending"], "没有这些标签：spending")):
        with pytest.raises(HTTPException) as e:
            to_row("accounts", {"name": "x", "region": "cn", "kind": "bank", "tags": bad})
        assert msg in e.value.detail
    assert to_row("accounts", {"name": "x", "region": "cn", "kind": "bank", "tags": ["salary", "frequent", "salary"]})["tags"] == \
        ["frequent", "salary"]
    conn.close()


def test_tags_upgrade_drops_plain_labels_and_keeps_one_state(monkeypatch):
    """第 14 版升级（12-05 晚上，第 28 节）：只分类、不管事的八个标签删掉；待销户以前能和常用、归档一起打，留待销户。
    以前记的修改（带着删掉的标签、两个状态）放回去也照这样。"""
    name = "t_upgrade_tags14"
    with pgtest.CLUSTER._admin() as admin:
        admin.execute(f"CREATE DATABASE {name} TEMPLATE template0")
    pgtest.CLUSTER.made.append(name)
    dsn = pgtest.CLUSTER.dsn(name)
    monkeypatch.setattr(db, "MIGRATIONS", [m for m in db.MIGRATIONS if m[0] < 14])
    old = db.connect(dsn)
    old.execute("""INSERT INTO accounts (name, region, kind, method, tags) VALUES
        ('招行', 'cn', 'bank', 'balance', '["frequent", "salary", "spending", "savings"]'),
        ('中行', 'cn', 'bank', 'balance', '["frequent", "to_close", "family"]'),
        ('老卡', 'cn', 'bank', 'balance', '["archived", "to_close"]'),
        ('养老金', 'cn', 'fund', 'balance', '["retirement", "tax_favored"]'),
        ('Wise', 'other', 'other', 'balance', '["archived", "transit", "term"]')""")
    cmb = db.rows(old, "SELECT * FROM accounts WHERE name = '招行'")[0]
    db.log_change(old, "accounts", str(cmb["id"]), "update", {**cmb, "tags": ["frequent", "to_close", "high_risk"]}, cmb)
    old.close()
    monkeypatch.undo()
    conn = db.connect(dsn, upgrade=False)
    db.migrate(conn)
    got = {r["name"]: r["tags"] for r in db.rows(conn, "SELECT name, tags FROM accounts")}
    assert got == {"嘉信": ["frequent"], "招行": ["frequent", "salary"], "中行": ["to_close"], "老卡": ["to_close"],
                   "养老金": [], "Wise": ["archived", "transit"]}
    [change] = db.rows(conn, "SELECT id FROM changes WHERE tbl = 'accounts'")
    db.revert(conn, change["id"])
    assert db.get(conn, "accounts", cmb["id"])["tags"] == ["to_close"]
    conn.close()
