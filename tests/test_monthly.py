"""每月对账：收入、每个账户每月的账、净资产的变化拆开（方案第 10 节）。数都是编的。"""

import sqlite3
from datetime import date

import pytest
from fastapi.testclient import TestClient

from tradeledger import db, monthly
from tradeledger.calc import index
from tradeledger.server import create_app

from .conftest import add, d, rate


def report(conn, today=date(2026, 11, 3)):
    return monthly.build_monthly(db.load_all(conn), today)


def month(r, key):
    return next(m for m in r["months"] if m["month"] == key)


def row(m, name, cur="CNY"):
    return next(x for x in m["accounts"] if x["name"] == name and x["currency"] == cur)


def adds_up(m):
    """几块加起来正好是净资产的变化，月底 = 上月底 + 新记的 + 变化。"""
    assert sum(m["components"].values()) == m["change"]
    assert m["unexplained"] == 0
    assert m["net_prev"] + m["opening"] + m["change"] == m["net_end"]


def bank(conn, name="招行", region="cn"):
    return add(conn, "accounts", name=name, region=region, kind="bank", method="balance")


def test_income_is_a_move_from_outside_with_a_name(tmp_path):
    db_file = tmp_path / "t.db"
    client = TestClient(create_app(db_file, static_dir=None), base_url="http://127.0.0.1:8100")
    j = lambda r: (r.raise_for_status(), r.json())[1]
    cmb = j(client.post("/api/accounts", json={"name": "招行", "region": "cn", "kind": "bank", "method": "balance"}))
    ant = j(client.post("/api/accounts", json={"name": "蚂蚁", "region": "cn", "kind": "fund", "method": "balance"}))
    inc = lambda on, amt, name: j(client.post("/api/moves", json={
        "on_date": on, "from_account": None, "from_currency": "CNY", "from_amount": amt,
        "to_account": cmb["id"], "to_currency": "CNY", "to_amount": amt, "income_name": name}))
    # 每月到手的不一样，到一次记一次税后的
    assert inc("2026-09-15", "18200", " 工资 ")["income_name"] == "工资"
    inc("2026-10-15", "19650", "工资")
    inc("2026-10-20", "5000", "奖金")
    inc("2026-10-22", "300", "")
    # 账户之间的流水不带名目
    mv = j(client.post("/api/moves", json={"on_date": "2026-10-08", "from_account": cmb["id"], "from_currency": "CNY",
                                           "from_amount": "1000", "to_account": ant["id"], "to_currency": "CNY",
                                           "to_amount": "1000", "income_name": "工资"}))
    assert mv["income_name"] is None

    r = j(client.get("/api/monthly"))
    oct_ = next(m for m in r["months"] if m["month"] == "2026-10")
    # 名目空着的不算收入，是其他进来的（第 22 节）
    assert [(i["name"], i["amount"]) for i in oct_["income_items"]] == [("工资", 19650), ("奖金", 5000)]
    assert oct_["components"]["income"] == 24650 and oct_["components"]["other_in"] == 300
    assert next(a for a in oct_["accounts"] if a["name"] == "招行")["other_in"] == 300
    s = j(client.get("/api/summary"))
    assert "income" not in s["this_month"] and "income_plans" not in s


def test_income_alert_when_last_month_has_none(conn):
    cmb = bank(conn)
    inc = lambda on, amt: add(conn, "moves", on_date=on, from_account=None, from_currency="CNY", from_amount=amt,
                              to_account=cmb["id"], to_currency="CNY", to_amount=amt, income_name="工资")
    inc("2026-09-15", "18200")
    data = db.load_all(conn)
    assert monthly.income_alerts(data, date(2026, 11, 3))[0]["text"] == "10 月还没记收入（9 月记了工资）；税后到手的数到「每月」里记一笔"
    assert monthly.income_alerts(data, date(2026, 11, 12)) == []  # 过了 10 号不提醒
    assert monthly.income_alerts(data, date(2026, 10, 3)) == []  # 9 月记了
    assert monthly.income_alerts(data, date(2026, 9, 3)) == []  # 7 月也没有：不知道该有，不提醒
    inc("2026-10-15", "19650")
    assert monthly.income_alerts(db.load_all(conn), date(2026, 11, 3)) == []


def test_upgrade_from_income_plans_keeps_the_name(tmp_path):
    """第 3 版的库（有收入计划）升级以后：按计划确认过的流水名目用计划的名称，计划那张表没了，定投一期一条还管用。"""
    path = tmp_path / "v3.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for v, sql in db.MIGRATIONS[:3]:
        old.executescript(sql)
        old.execute("INSERT INTO schema_migrations VALUES (?, 'x')", (v,))
    old.execute("INSERT INTO accounts (id, name, region, kind, method) VALUES (1, '招行', 'cn', 'bank', 'balance')")
    old.execute("INSERT INTO income_plans (id, account_id, name, amount, currency, freq, day, start_on) "
                "VALUES (5, 1, '工资', '20000', 'CNY', 'monthly', 15, '2026-09-01')")
    old.execute("INSERT INTO dca_plans (id, account_id, name, amount, currency, freq, day, start_on) "
                "VALUES (3, 1, '沪深300', '1000', 'CNY', 'monthly', 8, '2026-09-01')")
    old.execute("INSERT INTO moves (id, on_date, from_currency, from_amount, to_account, to_currency, to_amount, "
                "income_plan_id, income_due, version) VALUES (9, '2026-09-15', 'CNY', '18200', 1, 'CNY', '18200', 5, '2026-09-15', 2)")
    old.execute("INSERT INTO moves (on_date, from_currency, from_amount, to_account, to_currency, to_amount, note) "
                "VALUES ('2026-09-20', 'CNY', '300', 1, 'CNY', '300', '退款')")
    old.execute("INSERT INTO moves (on_date, from_account, from_currency, from_amount, to_account, to_currency, to_amount, "
                "dca_plan_id, dca_due) VALUES ('2026-09-08', 1, 'CNY', '1000', 1, 'CNY', '1000', 3, '2026-09-08')")
    old.execute("INSERT INTO changes (tbl, pk, op, before, after, at) VALUES ('income_plans', '5', 'insert', NULL, '{}', 'x')")
    old.commit()
    old.close()

    conn = db.connect(path)
    try:
        mv = db.get(conn, "moves", 9)
        assert (mv["income_name"], mv["to_amount"], mv["version"]) == ("工资", "18200", 2)
        assert "income_plan_id" not in mv
        assert [m["income_name"] for m in db.rows(conn, "SELECT * FROM moves ORDER BY id")] == ["工资", None, None]
        assert not db.rows(conn, "SELECT name FROM sqlite_master WHERE name = 'income_plans'")
        assert db.list_changes(conn) == []
        with pytest.raises(sqlite3.IntegrityError):
            with conn:
                conn.execute("INSERT INTO moves (on_date, from_account, from_currency, from_amount, to_account, to_currency, "
                             "to_amount, dca_plan_id, dca_due) VALUES ('2026-09-08', 1, 'CNY', '1', 1, 'CNY', '1', 3, '2026-09-08')")
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()


def test_bank_left_over_is_spending_and_fund_is_investment(conn):
    cmb = bank(conn)
    ant = add(conn, "accounts", name="蚂蚁", region="cn", kind="fund", method="balance")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-09-30", amount="50000", is_opening=True)
    add(conn, "balances", account_id=ant["id"], currency="CNY", on_date="2026-09-30", amount="10000", is_opening=True)
    add(conn, "moves", on_date="2026-10-15", from_account=None, from_currency="CNY", from_amount="20000",
        to_account=cmb["id"], to_currency="CNY", to_amount="20000", income_name="工资")
    add(conn, "moves", on_date="2026-10-08", from_account=cmb["id"], from_currency="CNY", from_amount="1000",
        to_account=ant["id"], to_currency="CNY", to_amount="1000")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-10-31", amount="55000")
    add(conn, "balances", account_id=ant["id"], currency="CNY", on_date="2026-10-31", amount="11200")

    oct_ = month(report(conn), "2026-10")
    c = row(oct_, "招行")
    assert (c["start"], c["income"], c["internal"], c["expected"], c["end"], c["residual"]) == (50000, 20000, -1000, 69000, 55000, -14000)
    assert (c["residual_spend"], c["residual_invest"]) == (-14000, 0) and c["filled_on"] == date(2026, 10, 31)
    assert c["fill_row"]["amount"] == "55000"
    a = row(oct_, "蚂蚁")
    assert (a["internal"], a["residual"], a["residual_spend"], a["residual_invest"]) == (1000, 200, 0, 200)
    assert oct_["components"] == {"income": 20000, "other_in": 0, "spend": -14000, "invest": 200, "fx": 0, "interest": 0, "costs": 0}
    assert (oct_["net_prev"], oct_["net_end"], oct_["opening"]) == (60000, 66200, 0)
    assert oct_["income_items"] == [{"name": "工资", "currency": "CNY", "amount": 20000, "base": 20000}]
    assert oct_["missing_fills"] == []
    adds_up(oct_)
    # 11 月才过了几天：到今天，没填的按流水算，没记的是 0
    nov = month(report(conn), "2026-11")
    assert nov["partial"] and row(nov, "招行")["residual"] == 0 and nov["change"] == 0


def test_loan_payment_comes_out_of_the_account_and_only_interest_is_lost(conn):
    cmb = bank(conn)
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-09-30", amount="50000", is_opening=True)
    loan = add(conn, "loans", name="消费贷", currency="CNY", principal="100000", annual_rate_pct="3.6", months=12,
               first_due="2026-10-15", method="annuity", account_id=cmb["id"])
    add(conn, "loan_payments", loan_id=loan["id"], period=1, paid_on="2026-10-15", amount="8496.73", kind="scheduled")

    oct_ = month(report(conn), "2026-10")
    c = row(oct_, "招行")
    # 10-31 没填余额：按 09-30 的数减掉这笔还款，没记的是 0
    assert (c["loans"], c["end"], c["residual"], c["filled_on"]) == (d("-8496.73"), d("41503.27"), 0, None)
    assert oct_["components"]["interest"] == -300 and oct_["components"]["spend"] == 0
    assert (oct_["net_prev"], oct_["change"]) == (-50000, -300)
    adds_up(oct_)

    # 月底填了实际的：差的是花销
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-10-31", amount="41000")
    oct_ = month(report(conn), "2026-10")
    assert row(oct_, "招行")["residual"] == d("-503.27")
    assert oct_["components"]["spend"] == d("-503.27")
    adds_up(oct_)


def test_loan_without_account_and_new_loan(conn):
    """没填扣款账户的还款，钱从银行出去，算在银行没记的里，这里把它挪回来；没填扣款账户的新借的钱，到了没记的地方，
    欠的这块算新记的，不算花掉了。"""
    cmb = bank(conn)
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-09-30", amount="50000", is_opening=True)
    loan = add(conn, "loans", name="车贷", currency="CNY", principal="100000", annual_rate_pct="3.6", months=12,
               first_due="2026-10-15", method="annuity")
    add(conn, "loan_payments", loan_id=loan["id"], period=1, paid_on="2026-10-15", amount="8496.73", kind="scheduled")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-10-31", amount="41503.27")
    oct_ = month(report(conn), "2026-10")
    assert oct_["components"]["spend"] == 0 and oct_["components"]["interest"] == -300
    adds_up(oct_)

    # 11 月借了一笔、11-15 放款（第一期 12-15），没填扣款账户：负债多了，是新记的
    add(conn, "loans", name="装修贷", currency="CNY", principal="30000", annual_rate_pct="3.6", months=12,
        first_due="2026-12-15", method="annuity")
    nov = month(report(conn, date(2026, 12, 1)), "2026-11")
    assert nov["components"]["spend"] == 0 and nov["opening"] == -30000 and nov["change"] == 0
    adds_up(nov)


def test_new_loan_goes_into_paying_account(conn):
    """10-10 放款进招行（扣款账户）：钱多了、欠的也多了同样多，不算花销也不算新记的；月底填的比流水算的少的才是花销。"""
    cmb = bank(conn)
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-09-30", amount="50000", is_opening=True)
    add(conn, "loans", name="装修贷", currency="CNY", principal="30000", annual_rate_pct="3.6", months=12,
        disbursed_on="2026-10-10", first_due="2026-11-10", method="annuity", account_id=cmb["id"])
    oct_ = month(report(conn), "2026-10")
    c = row(oct_, "招行")
    assert (c["loans"], c["end"], c["residual"]) == (30000, 80000, 0)
    assert oct_["components"]["spend"] == 0 and oct_["opening"] == 0 and oct_["change"] == 0
    adds_up(oct_)

    # 月底填了实际的：借来的花掉了一部分
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-10-31", amount="72000")
    oct_ = month(report(conn), "2026-10")
    assert row(oct_, "招行")["residual"] == -8000 and oct_["components"]["spend"] == -8000
    adds_up(oct_)


def test_new_loan_before_paying_account_starts_is_opening(conn):
    """刚开始用：05-10 放款进中信、钱转走了，10-18 又放了一笔；中信 10-18 才第一次填余额。借的钱到了还没开始记的
    账户（放款那天就是开始那天的也算），欠的这块和中信那天的数一样是新记的，不算花销。"""
    cmb = bank(conn)
    citic = bank(conn, "中信")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-04-30", amount="50000", is_opening=True)
    for amt, on, due in (("80000", "2026-05-10", "2026-06-10"), ("30000", "2026-10-18", "2026-11-18")):
        add(conn, "loans", name="装修贷", currency="CNY", principal=amt, annual_rate_pct="3.6", months=24,
            disbursed_on=on, first_due=due, method="linear", account_id=citic["id"])
    add(conn, "balances", account_id=citic["id"], currency="CNY", on_date="2026-10-18", amount="31500", is_opening=True)
    r = report(conn)
    may = month(r, "2026-05")
    assert may["components"]["spend"] == 0 and may["opening"] == -80000 and may["change"] == 0
    adds_up(may)
    oct_ = month(r, "2026-10")
    assert oct_["components"]["spend"] == 0 and oct_["opening"] == 1500 and oct_["new_accounts"] == ["中信"]
    adds_up(oct_)


def test_loan_paid_before_the_account_starts_is_opening(conn):
    """刚开始用：10-15 从招行还了一期，招行 10-24 才第一次填余额；负债少的那块不算增长。"""
    cmb = bank(conn)
    loan = add(conn, "loans", name="消费贷", currency="CNY", principal="100000", annual_rate_pct="3.6", months=12,
               first_due="2026-10-15", method="annuity", account_id=cmb["id"])
    add(conn, "loan_payments", loan_id=loan["id"], period=1, paid_on="2026-10-15", amount="8496.73", kind="scheduled")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-10-24", amount="50000", is_opening=True)
    oct_ = month(report(conn), "2026-10")
    assert oct_["components"]["spend"] == 0 and oct_["components"]["interest"] == -300
    assert oct_["opening"] == d("58496.73")
    adds_up(oct_)


def test_new_account_transit_and_fx(conn):
    cmb = bank(conn)
    hsbc = bank(conn, "汇丰", "hk")
    boa = bank(conn, "美国银行", "us")
    for day_, hkd, usd in (("2026-09-30", "0.85", "7.0"), ("2026-10-10", "0.85", "7.0"), ("2026-10-31", "0.86", "7.1")):
        rate(conn, day_, "HKD", hkd)
        rate(conn, day_, "USD", usd)
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-09-30", amount="50000", is_opening=True)
    add(conn, "balances", account_id=boa["id"], currency="USD", on_date="2026-09-30", amount="1000", is_opening=True)
    # 汇丰 10-10 才开始记：那天的数是新记的，不算增长
    add(conn, "balances", account_id=hsbc["id"], currency="HKD", on_date="2026-10-10", amount="50000", is_opening=True)
    # 10-20 从汇丰汇到美国，汇出行收 HK$100，月底还在路上
    add(conn, "moves", on_date="2026-10-20", from_account=hsbc["id"], from_currency="HKD", from_amount="10000",
        to_account=boa["id"], to_currency="USD", to_amount="1280",
        fees=[{"kind": "汇出行", "currency": "HKD", "amount": "100"}])

    oct_ = month(report(conn), "2026-10")
    h = row(oct_, "汇丰", "HKD")
    assert h["new"] and (h["start"], h["internal"], h["end"]) == (50000, -10100, 39900)
    assert oct_["opening"] == d("42500.00") and oct_["new_accounts"] == ["汇丰"]
    assert oct_["components"]["costs"] == d("-86.00")  # 只有那 HK$100，在途的还算着
    assert oct_["components"]["fx"] == d("600.00")  # 汇丰 50000 × 0.01 + 美国 1000 × 0.1
    assert oct_["by_region_end"]["transit"] == d("8600.00")
    adds_up(oct_)


def test_receiving_bank_fee_comes_out_of_the_receiving_account(conn):
    """汇丰电汇 $2,500 到美国的银行，10-22 到了以后收款行扣 $12：美国的银行那边转进 $2,500、费用 −$12，算路上的花销。"""
    hsbc = bank(conn, "汇丰", "hk")
    boa = bank(conn, "美国银行", "us")
    for day_ in ("2026-09-30", "2026-10-31"):
        rate(conn, day_, "USD", "7.0")
    add(conn, "balances", account_id=hsbc["id"], currency="USD", on_date="2026-09-30", amount="3000", is_opening=True)
    add(conn, "balances", account_id=boa["id"], currency="USD", on_date="2026-09-30", amount="100", is_opening=True)
    add(conn, "moves", on_date="2026-10-20", from_account=hsbc["id"], from_currency="USD", from_amount="2500",
        to_account=boa["id"], to_currency="USD", to_amount="2500", arrived_on="2026-10-22",
        fees=[{"kind": "收款行", "currency": "USD", "amount": "12"}])

    oct_ = month(report(conn), "2026-10")
    assert (row(oct_, "汇丰", "USD")["internal"], row(oct_, "汇丰", "USD")["end"]) == (-2500, 500)
    assert (row(oct_, "美国银行", "USD")["internal"], row(oct_, "美国银行", "USD")["end"]) == (2488, 2588)
    assert oct_["components"]["costs"] == d("-84.00")  # $12 × 7.0
    adds_up(oct_)


def test_transfer_before_the_other_account_starts_is_opening(conn):
    """转到一个还没开始记的账户：钱到了那边第一次填的余额里，这笔不算花掉，也不算增长。"""
    cmb = bank(conn)
    citic = bank(conn, "中信")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-09-30", amount="50000", is_opening=True)
    add(conn, "moves", on_date="2026-10-05", from_account=cmb["id"], from_currency="CNY", from_amount="5000",
        to_account=citic["id"], to_currency="CNY", to_amount="5000")
    add(conn, "balances", account_id=citic["id"], currency="CNY", on_date="2026-10-10", amount="8000", is_opening=True)
    oct_ = month(report(conn), "2026-10")
    assert row(oct_, "招行")["opening"] == -5000
    assert oct_["opening"] == 3000 and oct_["change"] == 0
    adds_up(oct_)


def test_schwab_moves_follow_polaris_deposits(conn):
    """嘉信的进出以 Polaris 的累计入金为准：流水里没记的转出算新记的，不当成投资亏了；记了的照常算转进。"""
    schwab = db.polaris_account(conn)
    boa = bank(conn, "美国银行", "us")
    for day_, equity, deposits, source in (("2026-09-01", "10000", "10000", "history"),
                                           ("2026-09-30", "7400", "7000", "history"),  # 9 月转出 $3,000，流水里没有
                                           ("2026-10-31", "9700", "9000", "polaris")):
        conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES (?, ?, ?, ?, ?)",
                     ("2026-10-31T09:00:00+08:00", day_, equity, deposits, source))
    conn.commit()
    add(conn, "balances", account_id=boa["id"], currency="USD", on_date="2026-09-30", amount="5000", is_opening=True)
    add(conn, "moves", on_date="2026-10-10", from_account=boa["id"], from_currency="USD", from_amount="2000",
        to_account=schwab["id"], to_currency="USD", to_amount="2000")

    r = monthly.build_monthly(db.load_all(conn), date(2026, 11, 3), "USD")
    sep, oct_ = month(r, "2026-09"), month(r, "2026-10")
    s = row(sep, "嘉信", "USD")
    assert (s["start"], s["opening"], s["end"], s["residual"], s["residual_invest"]) == (10000, -3000, 7400, 400, 400)
    assert sep["components"]["invest"] == 400
    s = row(oct_, "嘉信", "USD")
    assert (s["internal"], s["opening"], s["residual"]) == (2000, 0, 300)
    assert oct_["components"]["invest"] == 300 and oct_["components"]["costs"] == 0
    adds_up(sep)
    adds_up(oct_)


def test_month_end_fill_alert(conn):
    cmb = bank(conn)
    hsbc = bank(conn, "汇丰", "hk")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-09-30", amount="50000", is_opening=True)
    add(conn, "balances", account_id=hsbc["id"], currency="HKD", on_date="2026-09-30", amount="1000", is_opening=True)
    add(conn, "balances", account_id=hsbc["id"], currency="HKD", on_date="2026-10-29", amount="1200")
    ix = index(db.load_all(conn))
    assert monthly.fill_alerts(ix, date(2026, 11, 3)) == [
        {"level": "warn", "tab": "monthly", "text": "10 月底的余额还没填：招行（到「每月」里一次填完，日期写 10-31）"}]
    assert monthly.fill_alerts(ix, date(2026, 11, 11)) == []
    assert month(report(conn), "2026-10")["missing_fills"] == [{"account_id": cmb["id"], "name": "招行"}]


def test_bank_with_stocks_splits_spending_and_investment(conn):
    """银行里有股票的（10-28）：没记的分两块，现金那块是花销，持仓那块（市值的变化减掉买的钱）是投资涨跌；
    买卖是现金换股票，两边对消，不算花销。"""
    hk = bank(conn, "某港银", "hk")["id"]
    add(conn, "balances", account_id=hk, currency="HKD", on_date="2026-09-30", amount="50000", is_opening=True)
    add(conn, "trades", account_id=hk, on_date="2026-10-10", symbol="2800.HK", side="buy", quantity="1000",
        amount="25050", currency="HKD")
    conn.execute("INSERT INTO prices (on_date, symbol, currency, close) VALUES ('2026-10-10', '2800.HK', 'HKD', '25'),"
                 " ('2026-10-30', '2800.HK', 'HKD', '26')")
    conn.commit()
    add(conn, "balances", account_id=hk, currency="HKD", on_date="2026-10-31", amount="20950")  # 另外花了 4,000

    oct_ = month(monthly.build_monthly(db.load_all(conn), date(2026, 11, 3), "HKD"), "2026-10")
    r = row(oct_, "某港银", "HKD")
    assert (r["start"], r["trade"], r["expected"], r["end"], r["cash_end"]) == (50000, -25050, 50000, 46950, 20950)
    assert (r["residual"], r["residual_spend"], r["residual_invest"], r["has_holdings"]) == (-3050, -4000, 950, True)
    assert oct_["components"]["spend"] == -4000 and oct_["components"]["invest"] == 950
    adds_up(oct_)


def test_a_deposit_with_no_name_is_not_income_and_still_adds_up(conn):
    """亲友转账、退款这些：不算收入，也不算花销少了，净资产拆分还是加起来正好等于变化。"""
    cmb = bank(conn)
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-09-30", amount="50000", is_opening=True)
    add(conn, "moves", on_date="2026-10-15", from_account=None, from_currency="CNY", from_amount="20000",
        to_account=cmb["id"], to_currency="CNY", to_amount="20000", income_name="工资")
    add(conn, "moves", on_date="2026-10-18", from_account=None, from_currency="CNY", from_amount="3000",
        to_account=cmb["id"], to_currency="CNY", to_amount="3000")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-10-31", amount="60000")
    oct_ = month(report(conn), "2026-10")
    c = oct_["components"]
    assert (c["income"], c["other_in"], c["spend"]) == (20000, 3000, -13000)
    adds_up(oct_)
    # 只记过名目空着的进账，不算记过收入，不提醒
    data = db.load_all(conn)
    data["moves"] = [m for m in data["moves"] if not m["income_name"]]
    assert monthly.income_alerts(data, date(2026, 11, 3)) == []


def test_invest_split_for_a_hand_kept_account(conn):
    """手记的账户：买卖金额含佣金、股息不单独记，股票那块只分得出落袋和浮盈，余额那块是没记的；银行的余额那块不算投资。"""
    hsbc = bank(conn, "汇丰", "hk")
    futu = add(conn, "accounts", name="富途", region="hk", kind="broker", method="balance")
    rate(conn, "2026-09-30", "HKD", "1")
    rate(conn, "2026-10-31", "HKD", "1")
    for aid in (hsbc["id"], futu["id"]):
        add(conn, "balances", account_id=aid, currency="HKD", on_date="2026-09-30", amount="10000", is_opening=True)
        add(conn, "positions", account_id=aid, on_date="2026-09-30", symbol="0700.HK", quantity="100", avg_cost="100")
    for symbol_day, close in (("2026-09-30", "100"), ("2026-10-31", "120")):
        conn.execute("INSERT INTO prices (on_date, symbol, currency, close) VALUES (?, '0700.HK', 'HKD', ?)", (symbol_day, close))
    conn.commit()
    # 卖 50 股到手 5,500，转出成本 5,000，落袋 500
    add(conn, "trades", account_id=futu["id"], on_date="2026-10-10", symbol="0700.HK", side="sell", quantity="50",
        amount="5500", currency="HKD")
    # 富途月底余额比应剩多 100（利息这些），汇丰少 300（花销）
    add(conn, "balances", account_id=futu["id"], currency="HKD", on_date="2026-10-31", amount="15600")
    add(conn, "balances", account_id=hsbc["id"], currency="HKD", on_date="2026-10-31", amount="9700")
    oct_ = month(report(conn), "2026-10")
    d = oct_["invest_detail"]
    # 汇丰 100 股涨 2,000；富途 50 股市值 6,000、卖了 5,500，比月初 10,000 多 1,500
    assert d["stock"] == 3500 and d["stock_realized"] == 500 and d["stock_unrealized"] == 3000
    assert d["unrecorded"] == 100  # 汇丰的 −300 是花销，不在这里
    assert d["price"] == 0 and d["dividend"] == 0
    assert d["stock"] + d["unrecorded"] == oct_["components"]["invest"]
    assert oct_["components"]["spend"] == -300
    adds_up(oct_)
