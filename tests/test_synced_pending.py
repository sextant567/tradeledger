"""券商记录还没到的转账：钱从对面账户出去了，嘉信的净值还没算，不能从净资产里消失（方案第 5、7 节）。数都是编的。"""
from datetime import date
from decimal import Decimal as D

from tradeledger import assets, calc, db, invest, monthly
from tradeledger.journal import pipeline

from .conftest import add, rate


def read(conn, day_, equity, deposits, source="journal"):
    conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES ('2026-10-01T00:00:00', %s, %s, %s, %s)",
                 (day_, equity, deposits, source))
    conn.commit()


def flow(conn, schwab, day_, amount, action="MoneyLink Transfer"):
    n = conn.execute("SELECT count(*) FROM cash_flows").fetchone()[0]
    conn.execute("INSERT INTO cash_flows (id, account_id, flow_date, action, symbol, description, amount, source, imported_at) "
                 "VALUES (%s, %s, %s, %s, '', '', %s, 'test', '2026-10-01')", (f"f{n}", schwab, day_, action, amount))
    conn.commit()


def world(conn):
    """一个美国银行和嘉信：9 月底嘉信 $10,000、银行 $30,000，10-20 嘉信涨到 $10,500，汇率一直是 7。"""
    schwab = db.polaris_account(conn)["id"]
    bank = add(conn, "accounts", name="美国银行", region="us", kind="bank", method="balance")["id"]
    for d in ("2026-09-30", "2026-10-31", "2026-11-30"):
        rate(conn, d, "USD", "7")
    add(conn, "balances", account_id=bank, currency="USD", on_date="2026-09-30", amount="30000", is_opening=True)
    read(conn, "2026-09-30", "10000", "10000")
    read(conn, "2026-10-20", "10500", "10000")
    db.set_setting(conn, pipeline.CHECK_FROM, "2026-10-01")
    return schwab, bank


def transfer(conn, bank, schwab, on, amount="5000"):
    return add(conn, "moves", on_date=on, from_account=bank, from_currency="USD", from_amount=amount,
               to_account=schwab, to_currency="USD", to_amount=amount)["id"]


def report(conn, today, base="USD"):
    return monthly.build_monthly(db.load_all(conn), today, base)


def month(r, key):
    return next(m for m in r["months"] if m["month"] == key)


def row(m, account):
    return next(a for a in m["accounts"] if a["account_id"] == account)


def state(conn, aid, as_of):
    data = db.load_all(conn)
    ix = calc.index(data)
    return calc.account_state(ix["accounts"][aid], ix, calc.Market(data["rates"], data["prices"]), as_of)


def test_transfer_newer_than_records_stays_in_net_worth(conn):
    schwab, bank = world(conn)
    transfer(conn, bank, schwab, "2026-10-25")
    st = state(conn, schwab, date(2026, 10, 31))
    assert (st["values"]["USD"], st["invested"]["USD"], st["pending"]) == (15500, 15000, 5000)
    m = month(report(conn, date(2026, 11, 3)), "2026-10")
    assert m["net_end"] == 10500 + 5000 + 25000  # 钱没少：净值 + 还没进记录的 + 银行剩的
    assert m["opening"] == 0 and m["unexplained"] == 0
    s = row(m, schwab)
    assert (s["internal"], s["opening"], s["residual_invest"], s["pending"]) == (5000, 0, 500, 5000)
    assert m["components"]["invest"] == 500  # 转账不算投资涨跌


def test_withdrawal_newer_than_records(conn):
    schwab, bank = world(conn)
    add(conn, "moves", on_date="2026-10-25", from_account=schwab, from_currency="USD", from_amount="2000",
        to_account=bank, to_currency="USD", to_amount="2000")
    st = state(conn, schwab, date(2026, 10, 31))
    assert (st["values"]["USD"], st["invested"]["USD"], st["pending"]) == (8500, 8000, -2000)
    m = month(report(conn, date(2026, 11, 3)), "2026-10")
    assert m["net_end"] == 10500 + 30000 and m["opening"] == 0 and m["unexplained"] == 0


def test_records_catch_up_in_next_month(conn):
    """10 月底券商还没记，11 月记了（日子比流水晚）：两个月都没有新记的，11 月的涨跌只有行情。"""
    schwab, bank = world(conn)
    transfer(conn, bank, schwab, "2026-10-30")
    flow(conn, schwab, "2026-11-02", "5000")
    read(conn, "2026-10-31", "10500", "10000")
    read(conn, "2026-11-03", "15700", "15000")
    r = report(conn, date(2026, 11, 3))
    oct_, nov = month(r, "2026-10"), month(r, "2026-11")
    assert oct_["net_end"] == 40500 and oct_["opening"] == 0 and row(oct_, schwab)["pending"] == 5000
    assert nov["net_end"] == 40700 and nov["opening"] == 0 and row(nov, schwab)["pending"] == 0
    assert nov["components"]["invest"] == 200 and nov["unexplained"] == 0
    assert state(conn, schwab, date(2026, 11, 3))["values"]["USD"] == 15700


def test_broker_dated_a_day_earlier_is_not_counted_twice(conn):
    """券商记的日子比流水早一天，净值已经含这笔：不再加一次。"""
    schwab, bank = world(conn)
    flow(conn, schwab, "2026-10-24", "5000")
    read(conn, "2026-10-24", "15600", "15000")
    transfer(conn, bank, schwab, "2026-10-25")
    st = state(conn, schwab, date(2026, 10, 31))
    assert (st["values"]["USD"], st["invested"]["USD"], st["pending"]) == (15600, 15000, 0)


def test_two_same_amounts_one_record(conn):
    """同样金额两笔、券商只记了一笔：另一笔还在等。"""
    schwab, bank = world(conn)
    flow(conn, schwab, "2026-10-24", "5000")
    read(conn, "2026-10-24", "15600", "15000")
    transfer(conn, bank, schwab, "2026-10-24")
    transfer(conn, bank, schwab, "2026-10-26")
    assert state(conn, schwab, date(2026, 10, 31))["pending"] == 5000


def test_unmatched_stops_after_the_wait(conn):
    """金额记错这种一直对不上的：等够 7 天不再算，transfers.py 列成没对上。"""
    schwab, bank = world(conn)
    transfer(conn, bank, schwab, "2026-10-25")
    read(conn, "2026-10-31", "10500", "10000")
    assert state(conn, schwab, date(2026, 10, 31))["pending"] == 5000
    read(conn, "2026-11-02", "10500", "10000")
    assert state(conn, schwab, date(2026, 11, 3))["pending"] == 0


def test_before_check_start_is_new_records_as_before(conn):
    """开始对汇款以前的流水不等券商记录，还是算新记的（第 7 节）。"""
    schwab, bank = world(conn)
    conn.execute("DELETE FROM polaris_reads")
    conn.commit()
    read(conn, "2026-09-25", "9900", "10000", "history")
    transfer(conn, bank, schwab, "2026-09-30")  # 比最后一天净值新，但在开始对汇款以前
    assert state(conn, schwab, date(2026, 10, 3))["pending"] == 0


def test_without_import_only_after_the_last_read(conn):
    """还没导入过（没有 journal_check_from）：只看最后一天净值以后的，以前的流水不动。"""
    schwab = db.polaris_account(conn)["id"]
    bank = add(conn, "accounts", name="美国银行", region="us", kind="bank", method="balance")["id"]
    rate(conn, "2026-09-30", "USD", "7")
    add(conn, "balances", account_id=bank, currency="USD", on_date="2026-09-01", amount="30000", is_opening=True)
    read(conn, "2026-09-01", "10000", "10000", "polaris")
    read(conn, "2026-09-30", "10400", "10000", "polaris")
    transfer(conn, bank, schwab, "2026-09-10")  # 净值那边已经过了这天：不等
    transfer(conn, bank, schwab, "2026-10-05", "3000")  # 比最后一天净值新：等
    st = state(conn, schwab, date(2026, 10, 10))
    assert (st["values"]["USD"], st["pending"]) == (13400, 3000)


def test_still_in_transit_remit_stays_in_transit(conn):
    """跨境汇款还没到账的算在途，不重复算；到账了比券商记录新的才等。"""
    schwab, _ = world(conn)
    hk = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")["id"]
    add(conn, "balances", account_id=hk, currency="USD", on_date="2026-09-30", amount="9000", is_opening=True)
    mid = add(conn, "moves", on_date="2026-10-22", from_account=hk, from_currency="USD", from_amount="4000",
              to_account=schwab, to_currency="USD", to_amount="4000")["id"]
    assert calc.move_kind(next(m for m in db.load_all(conn)["moves"] if m["id"] == mid), {a["id"]: a for a in db.load_all(conn)["accounts"]}) == "remit"
    assert state(conn, schwab, date(2026, 10, 25))["pending"] == 0
    r = report(conn, date(2026, 10, 25))
    assert month(r, "2026-10")["unexplained"] == 0
    conn.execute("UPDATE moves SET arrived_on = '2026-10-24' WHERE id = %s", (mid,))
    conn.commit()
    assert state(conn, schwab, date(2026, 10, 25))["pending"] == 4000


def test_items_and_invest_page_follow(conn):
    schwab, bank = world(conn)
    conn.execute("INSERT INTO account_snapshots (account_id, day, equity, cash, net_deposits, positions, updated_at) "
                 "VALUES (%s, '2026-10-20', 10500, 500, 10000, '[{\"symbol\": \"AAPL\", \"quantity\": 10, \"value\": 10000}]', '2026-10-20')", (schwab,))
    conn.commit()
    transfer(conn, bank, schwab, "2026-10-25")
    data = db.load_all(conn)
    today = date(2026, 10, 31)
    ix = calc.index(data)
    st = calc.account_state(ix["accounts"][schwab], ix, calc.Market(data["rates"], data["prices"]), today)
    items = assets.account_items(ix["accounts"][schwab], st, ix, assets.Tags(data), today)
    assert sum((x["value"] for x in items), D(0)) == st["values"]["USD"] == 15500
    assert next(x for x in items if x["class"] == "cash")["value"] == 5500

    r = invest.build(data, today, "USD")
    assert r["periods"]["all"]["gain"] == 500  # 总收益不含这笔转账，和每月对得上
    active = next(g for g in r["groups"] if g["key"] == "active")
    assert active["value"] == 15500 and active["invested"] == 15000 and active["gain"] == 500


def test_summary_marks_the_pending_move(conn):
    schwab, bank = world(conn)
    mid = transfer(conn, bank, schwab, "2026-10-25")
    s = calc.build_summary(db.load_all(conn), date(2026, 10, 31), base="USD")
    a = next(x for x in s["accounts"] if x["id"] == schwab)
    assert a["pending"] == 5000
    assert next(e for e in a["flow_events"] if e["move_id"] == mid)["status"] == "pending"
    assert s["top"]["net_worth"] == 40500
