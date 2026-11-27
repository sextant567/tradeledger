"""总览：提醒、走势、这个月、现金够付几个月（方案第 10 节）。"""

from datetime import date
from decimal import Decimal

from tradeledger import calc, db

from .conftest import add, price, rate, summary

LOAN = {"currency": "CNY", "principal": "100000", "annual_rate_pct": "3.6", "months": 12}


def test_empty_book():
    data = {k: [] for k in db.COLUMNS} | {"rates": [], "prices": [], "polaris_reads": [], "settings": {}}
    s = calc.build_summary(data, date(2026, 10, 24))
    assert s["top"]["net_worth"] == 0 and s["alerts"] == []
    assert calc.plain(s)  # 能转成 JSON


def test_alerts(conn):
    car = add(conn, "loans", name="车贷", first_due="2026-01-15", method="annuity", **LOAN)
    add(conn, "loans", name="经营贷", first_due="2025-12-01", method="interest_only", **LOAN)
    bank = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    add(conn, "balances", account_id=bank["id"], currency="CNY", on_date="2026-09-01", amount="20000")
    s = summary(conn)
    texts = [a["text"] for a in s["alerts"]]
    # 车贷 1–10 期都过了日期没确认：合成一行
    assert any(t.startswith("车贷 第 1–10 期共 10 期过了还款日还没确认") for t in texts)
    # 先息后本 6 个月内到期要一次还的本金
    assert any(t == "2026-11 经营贷到期，要一次还 ¥100,000.00" for t in texts)
    assert not any("没更新" in t for t in texts)  # 很久没填余额不提醒（11-28 拿掉的）
    # 现金 ¥20,000 不够付 3 个月：车贷月供 8,496.73 + 经营贷只算利息 300
    assert s["monthly_out"]["loans"] == Decimal("8796.73")
    assert any(t.startswith("内地的现金 ¥20,000.00 不够付 3 个月") for t in texts)
    # 这个月：过了日期没确认的也列出来，能直接点「已还」
    rows = [r for r in s["this_month"]["loans"] if r["loan_id"] == car["id"]]
    assert [r["period"] for r in rows] == list(range(1, 11))
    assert rows[-1]["due"] == date(2026, 10, 15) and rows[-1]["overdue"]


def test_cash_only_mainland(conn):
    """现金够付几个月只算内地的账户（10-28 定的）：内地银行的余额（跟着之后的流水变）、券商里的现金算，券商里的股票、
    基金的余额、期货户的权益（保证金，10-29 定的）不算；香港、美国、新加坡的银行和券商都不算。"""
    rate(conn, "2026-10-01", "USD", "7.1")
    rate(conn, "2026-10-01", "HKD", "0.9")
    bank = add(conn, "accounts", name="某内地银行", region="cn", kind="bank")["id"]
    broker = add(conn, "accounts", name="某内地券商", region="cn", kind="broker")["id"]
    fund = add(conn, "accounts", name="某基金平台", region="cn", kind="fund")["id"]
    futures = add(conn, "accounts", name="某期货公司", region="cn", kind="futures")["id"]
    hk = add(conn, "accounts", name="某港银", region="hk", kind="bank")["id"]
    us = add(conn, "accounts", name="某美国银行", region="us", kind="bank")["id"]
    sg = add(conn, "accounts", name="某新加坡券商", region="sg", kind="broker")["id"]
    for aid, cur, amount in ((bank, "CNY", "30000"), (broker, "CNY", "5000"), (fund, "CNY", "20000"),
                             (futures, "CNY", "40000"), (hk, "HKD", "10000"), (us, "USD", "2000"), (sg, "USD", "1000")):
        add(conn, "balances", account_id=aid, currency=cur, on_date="2026-10-01", amount=amount)
    add(conn, "moves", on_date="2026-10-10", from_account=bank, from_currency="CNY", from_amount="1000",
        to_account=None, to_currency="CNY", to_amount="1000")
    add(conn, "trades", account_id=broker, on_date="2026-10-08", symbol="510300.SS", side="buy", quantity="1000",
        amount="4000", currency="CNY")
    price(conn, "2026-10-08", "510300.SS", "CNY", "4")
    add(conn, "loans", name="消费贷", first_due="2026-11-15", method="annuity", **LOAN)
    s = summary(conn)
    assert s["cash"]["amount"] == 29000 + 1000  # 内地银行 ¥30,000 − 花掉的 ¥1,000，券商 ¥5,000 − 买股票的 ¥4,000
    texts = [a["text"] for a in s["alerts"]]
    assert not any("不够付 3 个月" in t for t in texts)  # 月供 ¥8,496.73，¥30,000 够付 3 个月


def test_alerts_leave_this_month_rows_to_the_table(conn):
    """「这个月」表里有的（这个月的、以前过了日期没确认的）不再写进提醒；下个月头几天要还的表里没有，写进提醒。"""
    late = add(conn, "loans", name="消费贷", first_due="2026-09-10", method="annuity", **LOAN)
    car = add(conn, "loans", name="车贷", first_due="2026-08-01", method="annuity", **LOAN)
    for k in (1, 2, 3):
        conn.execute("INSERT INTO loan_payments (loan_id, period, paid_on, amount, kind) VALUES (%s, %s, %s, '8496.73', 'scheduled')",
                     (car["id"], k, f"2026-{7 + k:02d}-01"))
    conn.commit()
    s = summary(conn, date(2026, 10, 30))
    texts = [a["text"] for a in s["alerts"]]
    # 消费贷第 1、2 期过了没确认：在表里，不进提醒
    assert [r["period"] for r in s["this_month"]["loans"] if r["loan_id"] == late["id"]] == [1, 2]
    assert not any("消费贷" in t for t in texts)
    # 车贷第 4 期 11-01 要还：这个月的表里没有，三天内到期写进提醒
    assert "车贷 第 4 期 11-01 要还 ¥8,496.73" in texts


def test_trend_and_future(conn):
    rate(conn, "2026-01-01", "USD", "7.0")
    rate(conn, "2026-10-01", "USD", "6.66")
    loan = add(conn, "loans", name="消费贷", first_due="2026-08-15", method="annuity", **LOAN)
    a = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")
    add(conn, "balances", account_id=a["id"], currency="USD", on_date="2026-07-20", amount="10000", is_opening=True)
    for k in (1, 2):
        conn.execute("INSERT INTO loan_payments (loan_id, period, paid_on, amount, kind) VALUES (%s, %s, %s, '8496.73', 'scheduled')",
                     (loan["id"], k, f"2026-{7 + k:02d}-15"))
    conn.commit()
    s = summary(conn)
    t = {p["month"]: p for p in s["trend"]}
    assert t["2026-07"]["kind"] == "past" and t["2026-07"]["debt"] == 100000
    assert t["2026-07"]["assets"] == 70000  # 过去按月底的汇率
    assert t["2026-10"]["kind"] == "now" and t["2026-10"]["assets"] == Decimal("66600")
    assert t["2027-07"]["kind"] == "future" and t["2027-07"]["debt"] == 0
    assert t["2027-07"]["assets"] == Decimal("66600")  # 以后的资产不假设收益
    f = {r["month"]: r for r in s["future"]}
    assert f["2026-11"]["loan_payments"] == Decimal("8496.73")
    assert f["2027-07"]["loan_payments"] == Decimal("8496.68") and f["2027-07"]["debt_end"] == 0
