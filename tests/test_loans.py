"""还款计划对上方案第 6 节的表；少还、多还、两种提前还款。"""

from datetime import date
from decimal import Decimal

from ledger.calc import due_date, loan_schedule, loan_status

LOAN = {"id": 1, "principal": "100000", "annual_rate_pct": "3.6", "months": 12, "first_due": "2026-01-15",
        "contract_payment": None}


def loan(method, **kw):
    return {**LOAN, "method": method, **kw}


def pay(period, amount, paid_on=None, id=None):
    return {"id": id or period, "version": 1, "kind": "scheduled", "period": period, "amount": str(amount),
            "paid_on": paid_on or due_date(date(2026, 1, 15), period).isoformat(), "recalc": None}


def prepay(amount, paid_on, recalc=None, id=100):
    return {"id": id, "version": 1, "kind": "prepay", "period": None, "amount": str(amount), "paid_on": paid_on,
            "recalc": recalc}


def payments(s):
    return [p["payment"] for p in s["periods"]]


def test_annuity_matches_table():
    s = loan_schedule(loan("annuity"), [])
    assert payments(s)[0] == Decimal("8496.73")
    assert all(p == Decimal("8496.73") for p in payments(s)[:11])
    # 利息算到分，尾差在最后一期
    assert payments(s)[11] == Decimal("8496.68")
    assert s["interest_total"] == Decimal("1960.71")
    assert s["periods"][-1]["remaining"] == 0


def test_linear_matches_table():
    s = loan_schedule(loan("linear"), [])
    assert payments(s)[0] == Decimal("8633.33")
    assert payments(s)[11] == Decimal("8358.37")
    assert s["interest_total"] == Decimal("1950.00")


def test_interest_only_matches_table():
    s = loan_schedule(loan("interest_only"), [])
    assert payments(s)[0] == Decimal("300.00")
    assert payments(s)[5] == Decimal("300.00")
    assert payments(s)[11] == Decimal("100300.00")
    assert s["interest_total"] == Decimal("3600.00")


def test_contract_payment_wins():
    s = loan_schedule(loan("annuity", contract_payment="8496.80"), [])
    assert payments(s)[0] == Decimal("8496.80")
    assert s["periods"][-1]["remaining"] == 0


def test_due_dates_use_month_end():
    first = date(2026, 1, 31)
    assert [due_date(first, k) for k in (1, 2, 3, 13)] == [date(2026, 1, 31), date(2026, 2, 28),
                                                           date(2026, 3, 31), date(2027, 1, 31)]


def test_remaining_counts_only_confirmed():
    s = loan_schedule(loan("annuity"), [pay(1, "8496.73"), pay(2, "8496.73")], today=date(2026, 4, 20))
    assert s["remaining"] == Decimal("83581.95")
    assert s["confirmed_count"] == 2
    # 第 3、4 期过了日期没确认：计划余额按时还了的话该剩多少，差在哪几期
    assert [p["period"] for p in s["behind"]] == [3, 4]
    assert s["planned_remaining"] == Decimal("67065.25")


def test_underpay_interest_first_and_marks_short():
    s = loan_schedule(loan("annuity"), [pay(1, "8000")], today=date(2026, 1, 20))
    p1 = s["periods"][0]
    assert p1["short"] == Decimal("496.73")
    assert p1["principal_paid"] == Decimal("7700.00")
    assert s["remaining"] == Decimal("92300.00")
    assert s["periods"][1]["interest"] == Decimal("276.90")


def test_overpay_becomes_prepay_and_shortens():
    s = loan_schedule(loan("annuity"), [pay(1, "10000")])
    p1 = s["periods"][0]
    assert p1["extra"] == Decimal("1503.27")
    assert s["remaining"] == Decimal("90300.00")
    assert s["periods"][1]["payment"] == Decimal("8496.73")  # 月供不变
    assert s["total_periods"] == 12
    assert s["periods"][-1]["payment"] < Decimal("8496.73")


def six_paid():
    return [pay(k, "8496.73") for k in range(1, 7)]


def test_prepay_shorten_example():
    pays = six_paid() + [prepay("30000", "2026-06-20")]
    s = loan_schedule(loan("annuity"), pays)
    assert s["periods"][5]["remaining"] == Decimal("50449.30")
    assert s["prepays"][0]["remaining"] == Decimal("20449.30")
    assert payments(s)[6:8] == [Decimal("8496.73"), Decimal("8496.73")]
    assert s["payoff_period"] == 9  # 第 9 期还清
    assert payments(s)[8] == Decimal("3563.89")


def test_prepay_reduce_example():
    pays = six_paid() + [prepay("30000", "2026-06-20", recalc="reduce")]
    s = loan_schedule(loan("annuity"), pays)
    assert payments(s)[6] == Decimal("3444.09")  # 后 6 期每期 3,444.09
    assert all(p == Decimal("3444.09") for p in payments(s)[6:11])
    assert s["payoff_period"] == 12


def test_prepay_linear_reduce_and_interest_only():
    s = loan_schedule(loan("linear"), [prepay("50000", "2026-01-20", recalc="reduce")])
    # 第 1 期之后还了 5 万：剩下 11 期每期本金 = 新的剩余本金 ÷ 11
    assert s["prepays"][0]["remaining"] == Decimal("41666.67")
    assert s["periods"][1]["principal"] == Decimal("3787.88")
    assert s["remaining"] == Decimal("50000")  # 余额只算确认过的：第 1 期还没确认
    # 先息后本：剩余本金变小，之后每期利息跟着变小，到期还剩下的本金
    io = loan_schedule(loan("interest_only"), [prepay("40000", "2026-03-01")])
    assert io["periods"][2]["interest"] == Decimal("180.00")
    assert io["periods"][11]["payment"] == Decimal("60180.00")


def test_status_and_full_payoff():
    pays = [pay(k, p) for k, p in enumerate(payments(loan_schedule(loan("annuity"), [])), start=1)]
    s = loan_schedule(loan("annuity"), pays, today=date(2027, 1, 1))
    assert s["remaining"] == 0 and s["settled"]
    assert s["behind"] == []
    assert loan_status(s, date(2027, 1, 1))["planned_remaining"] == 0
