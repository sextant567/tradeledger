"""点开账户看到的（方案第 5 节）：每笔流水算没算进现值、每次填余额和流水算的差；期初投入不填时怎么算。"""

from datetime import date

from .conftest import add, d, price, rate, summary


def acct(conn, name, region, kind, method):
    return add(conn, "accounts", name=name, region=region, kind=kind, method=method)["id"]


def account(s, aid):
    return next(a for a in s["accounts"] if a["id"] == aid)


def test_flow_events_status(conn):
    """招行 10-01 填 ¥80,000；10-05 换汇（在 10-20 填的数里）、10-21 转出（算进现值）、10-22 汇到香港还在路上。"""
    rate(conn, "2026-10-01", "HKD", "0.849")
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    hsbc = acct(conn, "汇丰", "hk", "bank", "balance")
    add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-10-01", amount="80000", is_opening=True)
    add(conn, "balances", account_id=hsbc, currency="HKD", on_date="2026-10-01", amount="0", is_opening=True)
    ex = add(conn, "moves", on_date="2026-10-05", from_account=cmb, from_currency="CNY", from_amount="8490",
             to_account=None, to_currency="CNY", to_amount="8490")["id"]
    add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-10-20", amount="70000")
    out = add(conn, "moves", on_date="2026-10-21", from_account=cmb, from_currency="CNY", from_amount="1000",
              to_account=None, to_currency="CNY", to_amount="1000", fees=[{"kind": "其他", "currency": "CNY", "amount": "5"}])["id"]
    remit = add(conn, "moves", on_date="2026-10-22", from_account=cmb, from_currency="CNY", from_amount="8490",
                to_account=hsbc, to_currency="HKD", to_amount="10000")["id"]
    s = summary(conn)
    ev = {(e["move_id"], e["role"]): e for e in account(s, cmb)["flow_events"]}
    assert ev[(ex, "out")]["status"] == "in_fill" and ev[(ex, "out")]["since"] == date(2026, 10, 20)
    assert ev[(out, "out")]["status"] == "counted" and ev[(out, "fee")]["amount"] == -5
    assert ev[(remit, "out")]["status"] == "counted"
    # 新的在前
    assert [e["move_id"] for e in account(s, cmb)["flow_events"]][0] == remit
    # 收款那边还在路上
    (e,) = account(s, hsbc)["flow_events"]
    assert e["status"] == "transit" and e["date"] is None
    assert account(s, cmb)["rows"][0]["cash"] == 70000 - 1000 - 5 - 8490


def test_fill_checks(conn):
    """每次填余额和「上次填的 + 之间的流水」比；填那天的流水算在填的数里；一种货币第一次填的从账户第一次记那天算。"""
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    first = add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-10-01", amount="10000", is_opening=True)["id"]
    add(conn, "moves", on_date="2026-10-01", from_account=cmb, from_currency="CNY", from_amount="999",
        to_account=None, to_currency="CNY", to_amount="999")
    add(conn, "moves", on_date="2026-10-05", from_account=cmb, from_currency="CNY", from_amount="6680",
        to_account=cmb, to_currency="USD", to_amount="1000")
    add(conn, "moves", on_date="2026-10-10", from_account=None, from_currency="CNY", from_amount="2000",
        to_account=cmb, to_currency="CNY", to_amount="2000")
    second = add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-10-10", amount="5400")["id"]
    usd = add(conn, "balances", account_id=cmb, currency="USD", on_date="2026-10-12", amount="1001.5")["id"]
    checks = {b["id"]: b["check"] for b in account(summary(conn), cmb)["balances"]}
    assert checks[first] is None  # 期初不比
    # 10000 − 6680 + 2000 = 5320，填了 5400：多 80（比如利息）
    assert checks[second]["expected"] == 5320 and checks[second]["diff"] == 80
    assert checks[second]["since"] == date(2026, 10, 1)
    assert checks[usd]["expected"] == 1000 and checks[usd]["diff"] == 1.5


def test_filling_one_currency_keeps_the_other(conn):
    """汇丰 09-01 进来 $3,000；10-20 只填港币期初，美元照旧按流水算 $3,000；同一天再填美元 $3,010，和流水比多 $10。"""
    rate(conn, "2026-09-01", "HKD", "0.849")
    rate(conn, "2026-09-01", "USD", "6.66")
    hsbc = acct(conn, "汇丰", "hk", "bank", "balance")
    add(conn, "moves", on_date="2026-09-01", from_account=None, from_currency="USD", from_amount="3000",
        to_account=hsbc, to_currency="USD", to_amount="3000")
    hkd = add(conn, "balances", account_id=hsbc, currency="HKD", on_date="2026-10-20", amount="12000", is_opening=True)["id"]
    rows = {r["currency"]: r["value"] for r in account(summary(conn), hsbc)["rows"]}
    assert rows == {"HKD": 12000, "USD": 3000}
    usd = add(conn, "balances", account_id=hsbc, currency="USD", on_date="2026-10-20", amount="3010")["id"]
    s = summary(conn)
    checks = {b["id"]: b["check"] for b in account(s, hsbc)["balances"]}
    assert checks[hkd] is None
    assert checks[usd]["expected"] == 3000 and checks[usd]["diff"] == 10
    assert {r["currency"]: r["value"] for r in account(s, hsbc)["rows"]} == {"HKD": 12000, "USD": 3010}


def test_first_fill_without_flows_not_checked(conn):
    """新开的账户第一次填（没勾期初）、以前没有流水：没什么可比。"""
    za = acct(conn, "众安", "hk", "bank", "balance")
    b = add(conn, "balances", account_id=za, currency="HKD", on_date="2026-10-20", amount="500")["id"]
    assert {x["id"]: x["check"] for x in account(summary(conn), za)["balances"]}[b] is None


def test_opening_invested_per_currency(conn):
    """基金 09-05 转进 $1,000，10-01 只记人民币期初：美元的投入照算 $1,000，不当成赚的。"""
    rate(conn, "2026-09-01", "USD", "6.66")
    fund = acct(conn, "南方基金", "cn", "fund", "balance")
    add(conn, "moves", on_date="2026-09-05", from_account=None, from_currency="USD", from_amount="1000",
        to_account=fund, to_currency="USD", to_amount="1000")
    add(conn, "balances", account_id=fund, currency="CNY", on_date="2026-10-01", amount="52000", is_opening=True,
        opening_invested="50000")
    rows = {r["currency"]: r for r in account(summary(conn), fund)["rows"]}
    assert rows["CNY"]["invested"] == 50000 and rows["CNY"]["gain"] == 2000
    assert rows["USD"]["invested"] == 1000 and rows["USD"]["value"] == 1000 and rows["USD"]["gain"] == 0


def test_holdings_opening_invested_includes_positions(conn):
    """富途第一次记：0700.HK 200 股（那天 380）、现金 HK$25,000，期初投入没填：投入按那天的现值 HK$101,000，不把持仓算成收益。"""
    rate(conn, "2026-10-01", "HKD", "0.849")
    futu = acct(conn, "富途", "hk", "broker", "holdings")
    add(conn, "positions", account_id=futu, on_date="2026-10-05", symbol="0700.HK", quantity="200")
    add(conn, "balances", account_id=futu, currency="HKD", on_date="2026-10-05", amount="25000", is_opening=True)
    price(conn, "2026-10-05", "0700.HK", "HKD", "380")
    price(conn, "2026-10-23", "0700.HK", "HKD", "386")
    (row,) = account(summary(conn), futu)["rows"]
    assert row["invested"] == 101000 and row["value"] == 102200 and row["gain"] == 1200


def test_moves_before_opening_not_invested_twice(conn):
    """期初那天和以前转进来的已经在期初投入里，不再加；之后的照加。"""
    rate(conn, "2026-09-01", "HKD", "0.849")
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    ant = acct(conn, "蚂蚁基金", "cn", "fund", "balance")
    add(conn, "moves", on_date="2026-09-05", from_account=cmb, from_currency="CNY", from_amount="50000",
        to_account=ant, to_currency="CNY", to_amount="50000")
    add(conn, "balances", account_id=ant, currency="CNY", on_date="2026-10-01", amount="52000", is_opening=True,
        opening_invested="50000")
    add(conn, "moves", on_date="2026-10-08", from_account=cmb, from_currency="CNY", from_amount="1000",
        to_account=ant, to_currency="CNY", to_amount="1000")
    (row,) = account(summary(conn), ant)["rows"]
    assert row["invested"] == 51000 and row["value"] == 53000


def test_account_alerts_link_to_account(conn):
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-08-01", amount="100", is_opening=True)
    add(conn, "moves", on_date="2026-08-02", from_account=cmb, from_currency="CNY", from_amount="300",
        to_account=None, to_currency="CNY", to_amount="300")
    s = summary(conn)
    assert any(a.get("account_id") == cmb and "账面余额为负" in a["text"] for a in s["alerts"])


def test_loan_payments_come_out_of_paying_account(conn):
    """车贷从招行扣：招行 10-01 填 ¥50,000；09-15 那期在填的数里，10-15 那期和 10-20 提前还的 ¥5,000 从招行减（方案第 6 节）。
    没填扣款账户的贷款不碰任何账户。"""
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-10-01", amount="50000", is_opening=True)
    car = add(conn, "loans", name="车贷", currency="CNY", principal="100000", annual_rate_pct="3.6", months=12,
              first_due="2026-01-15", method="annuity", account_id=cmb)["id"]
    other = add(conn, "loans", name="消费贷", currency="CNY", principal="10000", annual_rate_pct="4", months=12,
                first_due="2026-01-08", method="linear")["id"]
    p9 = add(conn, "loan_payments", loan_id=car, period=9, paid_on="2026-09-15", amount="8496.73", kind="scheduled")["id"]
    p10 = add(conn, "loan_payments", loan_id=car, period=10, paid_on="2026-10-15", amount="8496.73", kind="scheduled")["id"]
    pre = add(conn, "loan_payments", loan_id=car, paid_on="2026-10-20", amount="5000", kind="prepay", recalc="shorten")["id"]
    add(conn, "loan_payments", loan_id=other, period=10, paid_on="2026-10-08", amount="900", kind="scheduled")
    s = summary(conn)
    a = account(s, cmb)
    assert a["rows"][0]["cash"] == d("36503.27") == a["rows"][0]["value"]
    assert a["rows"][0]["flow"] == d("-13496.73")
    ev = {e["payment_id"]: e for e in a["flow_events"] if e["role"] == "loan"}
    assert set(ev) == {None, p9, p10, pre}
    assert ev[None]["loan_kind"] == "disburse" and ev[None]["status"] == "in_fill"  # 去年放款，在填的数里
    assert ev[p9]["status"] == "in_fill" and ev[p10]["status"] == "counted" and ev[pre]["status"] == "counted"
    assert ev[pre]["loan_kind"] == "prepay" and ev[p10]["period"] == 10 and ev[p10]["loan_id"] == car
    assert a["flow_events"][0]["payment_id"] == pre  # 新的在前
    # 再填一次：和「上次填的 + 之间的还款」比
    b = add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-10-22", amount="36500")["id"]
    check = next(x for x in account(summary(conn), cmb)["balances"] if x["id"] == b)["check"]
    assert check["expected"] == d("36503.27") and check["diff"] == d("-3.27")


def test_loan_paid_from_investment_account_reduces_invested(conn):
    """从基金账户扣的还款和转出去一样，投入跟着少，不算成亏。"""
    ant = acct(conn, "蚂蚁基金", "cn", "fund", "balance")
    add(conn, "balances", account_id=ant, currency="CNY", on_date="2026-10-01", amount="10000", is_opening=True)
    loan = add(conn, "loans", name="消费贷", currency="CNY", principal="10000", annual_rate_pct="4", months=12,
               first_due="2026-01-10", method="linear", account_id=ant)["id"]
    add(conn, "loan_payments", loan_id=loan, period=10, paid_on="2026-10-10", amount="1000", kind="scheduled")
    (row,) = account(summary(conn), ant)["rows"]
    assert row["value"] == 9000 and row["invested"] == 9000 and row["gain"] == 0


def test_loan_disbursed_into_paying_account(conn):
    """借的钱放款那天进扣款账户：10-01 填了以后 10-10 放款的，余额跟着多；放进基金账户的，投入也跟着多，不算成赚的。"""
    cmb = acct(conn, "招行", "cn", "bank", "balance")
    ant = acct(conn, "蚂蚁基金", "cn", "fund", "balance")
    for a in (cmb, ant):
        add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-01", amount="10000", is_opening=True)
    loan = add(conn, "loans", name="装修贷", currency="CNY", principal="30000", annual_rate_pct="3.6", months=12,
               disbursed_on="2026-10-10", first_due="2026-11-10", method="annuity", account_id=cmb)["id"]
    add(conn, "loans", name="消费贷", currency="CNY", principal="5000", annual_rate_pct="4", months=12,
        disbursed_on="2026-10-12", first_due="2026-11-12", method="linear", account_id=ant)
    s = summary(conn)
    c = account(s, cmb)
    assert c["rows"][0]["cash"] == 40000
    (e,) = [e for e in c["flow_events"] if e["role"] == "loan"]
    assert (e["loan_kind"], e["loan_id"], e["amount"], e["status"]) == ("disburse", loan, 30000, "counted")
    (row,) = account(s, ant)["rows"]
    assert row["value"] == 15000 and row["invested"] == 15000 and row["gain"] == 0
