"""还款计划对上方案第 6 节的表；少还、多还、两种提前还款；按天计息、首末两期不满一个月；加计息以前的库升级。"""

import json
import sqlite3
from datetime import date
from decimal import Decimal

from tradeledger import db
from tradeledger.calc import due_date, loan_schedule, loan_status, remaining_as_of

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


# 10 万、年利率 3.6% 按天计息是每天 10 元
DAILY = {"months": 6, "disbursed_on": "2026-01-10", "first_due": "2026-03-15", "matures_on": "2026-08-01",
         "interest_basis": "daily"}


def test_daily_interest_counts_days():
    """按天计息：每期利息 = 剩余本金 × 年利率 ÷ 360 × 天数；第一期从放款日起，最后一期是到期日。"""
    s = loan_schedule(loan("interest_only", **DAILY), [])
    assert [p["due"] for p in s["periods"]] == [date(2026, 3, 15), date(2026, 4, 15), date(2026, 5, 15),
                                                date(2026, 6, 15), date(2026, 7, 15), date(2026, 8, 1)]
    # 64 天、31、30、31、30 天，最后 17 天
    assert [p["interest"] for p in s["periods"]] == [Decimal(x) for x in ("640.00", "310.00", "300.00", "310.00",
                                                                         "300.00", "170.00")]
    assert payments(s)[-1] == Decimal("100170.00")
    assert s["interest_total"] == Decimal("2030.00")
    assert s["payoff_due"] == date(2026, 8, 1)


def test_daily_confirmed_at_plan_is_not_extra():
    """按天计息的按计划确认：大月多出来的利息不算多还，本金不动。"""
    pays = [pay(1, "640.00", "2026-03-15"), pay(2, "310.00", "2026-04-15")]
    s = loan_schedule(loan("interest_only", **DAILY), pays)
    assert s["remaining"] == Decimal("100000")
    assert all(p["short"] == 0 and p["extra"] == 0 for p in s["periods"][:2])


def test_daily_annuity_principal_is_payment_minus_interest():
    """按天计息的等额本息：每期还一样的月供，本金 = 月供 − 这一期按天的利息。"""
    s = loan_schedule(loan("annuity", interest_basis="daily"), [])
    p1, p2 = s["periods"][:2]
    assert (p1["interest"], p1["principal"]) == (Decimal("310.00"), Decimal("8186.73"))  # 12-15 到 01-15，31 天
    assert (p2["interest"], p2["principal"]) == (Decimal("284.62"), Decimal("8212.11"))
    assert all(p == Decimal("8496.73") for p in payments(s)[:11])
    assert s["periods"][-1]["remaining"] == 0


def test_monthly_basis_odd_first_and_last_periods_by_days():
    """按月计息、放款日离第一期 43 天、到期日比每月那天早：这两期利息按天，本金还是月供减按月的利息，中间各期不变。"""
    plain = loan_schedule(loan("annuity"), [])
    s = loan_schedule(loan("annuity", disbursed_on="2025-12-03", matures_on="2026-12-03"), [])
    p1 = s["periods"][0]
    assert (p1["interest"], p1["principal"], p1["payment"]) == (Decimal("430.00"), Decimal("8196.73"),
                                                                Decimal("8626.73"))
    assert s["periods"][1:11] == plain["periods"][1:11]
    last = s["periods"][-1]
    assert last["due"] == date(2026, 12, 3)
    assert last["principal"] == plain["periods"][-1]["principal"]
    assert last["interest"] == Decimal("15.25")  # 剩 8,471.27，11-15 到 12-03 共 18 天
    assert last["remaining"] == 0


def test_disbursed_a_month_before_is_plain():
    """放款日正好在第一期前一个月（月底的按月底）和没填一样。"""
    assert loan_schedule(loan("linear", disbursed_on="2025-12-15"), [])["periods"] == \
        loan_schedule(loan("linear"), [])["periods"]
    feb = {"first_due": "2026-02-28"}
    assert loan_schedule(loan("linear", disbursed_on="2026-01-31", **feb), [])["periods"] == \
        loan_schedule(loan("linear", **feb), [])["periods"]


def test_remaining_starts_on_disbursed_on():
    """填了放款日的从那天起算欠着；没填的按第一期往前一个月。"""
    l = loan("annuity", disbursed_on="2025-11-20")
    s = loan_schedule(l, [])
    assert remaining_as_of(l, s, date(2025, 11, 19)) == 0
    assert remaining_as_of(l, s, date(2025, 11, 30)) == Decimal("100000")
    plain = loan("annuity")
    assert remaining_as_of(plain, loan_schedule(plain, []), date(2025, 11, 30)) == 0


def test_upgrade_old_loans_count_monthly(tmp_path):
    """加计息以前的库：升级以后贷款的计息是空的，按月算；以前记的修改还能放回去。"""
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for v, sql in db.MIGRATIONS:
        if v < 8:
            old.executescript(sql)
            old.execute("INSERT INTO schema_migrations VALUES (?, 'x')", (v,))
    cols = ("name", "currency", "principal", "annual_rate_pct", "months", "first_due", "method")
    vals = ("车贷", "CNY", "100000", "3.6", 12, "2026-01-15", "annuity")
    old.execute(f"INSERT INTO loans (id, {', '.join(cols)}, version) VALUES (3, ?, ?, ?, ?, ?, ?, ?, 2)", vals)
    before = {"id": 3, **dict(zip(cols, vals)), "contract_payment": None, "account_id": None, "note": None,
              "settled_on": None, "version": 1}
    old.execute("INSERT INTO changes (tbl, pk, op, before, after, at) VALUES ('loans', '3', 'update', ?, ?, 'x')",
                (json.dumps({**before, "name": "老名字"}, ensure_ascii=False),
                 json.dumps({**before, "version": 2}, ensure_ascii=False)))
    old.commit()
    old.close()

    conn = db.connect(path)
    try:
        l = db.get(conn, "loans", 3)
        assert (l["disbursed_on"], l["matures_on"], l["interest_basis"]) == (None, None, None)
        assert loan_schedule(l, [])["periods"] == loan_schedule(loan("annuity"), [])["periods"]
        db.revert(conn, next(c["id"] for c in db.list_changes(conn) if c["tbl"] == "loans"))
        assert db.get(conn, "loans", 3)["name"] == "老名字"
    finally:
        conn.close()


def test_given_principal_splits_payment():
    """还款填了其中本金：本金照填的，剩下的都是利息，利息差的不算少还多还；本金比计划少的标少还。"""
    pays = [{**pay(1, "8400.00", "2026-01-10"), "principal": "8333.33"},
            {**pay(2, "8000.00"), "principal": "7700.00"}]
    s = loan_schedule(loan("linear"), pays)
    p1, p2 = s["periods"][:2]
    assert (p1["payment"], p1["interest"], p1["principal"], p1["short"], p1["extra"]) == \
        (Decimal("8400.00"), Decimal("66.67"), Decimal("8333.33"), 0, 0)
    assert (p2["principal_paid"], p2["short"], p2["extra"]) == (Decimal("7700.00"), Decimal("633.33"), 0)
    assert s["remaining"] == Decimal("100000") - Decimal("8333.33") - Decimal("7700.00")


def test_prepay_after_period_paid_early():
    """当期提前还了以后再提前还一笔：排在那一期后面；下一期补上提前还款那天到上一期还款日的利息；一起付的利息算进利息合计。"""
    pays = [{**pay(1, "8600.00", "2026-01-10"), "principal": "8333.33"},
            {**prepay("10010.00", "2026-01-12", "reduce"), "principal": "10000"}]
    s = loan_schedule(loan("linear"), pays)
    pp = s["prepays"][0]
    assert (pp["after_period"], pp["principal"], pp["interest"]) == (1, Decimal("10000"), Decimal("10.00"))
    # 剩 81,666.67 分 11 期；第 2 期利息 = 01-12 到 01-15 三天 24.50 + 一个月 245.00
    p2 = s["periods"][1]
    assert (p2["principal"], p2["interest"], p2["payment"]) == (Decimal("7424.24"), Decimal("269.50"), Decimal("7693.74"))
    assert s["periods"][2]["interest"] == Decimal("222.73")  # 以后各期回到按月
    assert s["periods"][-1]["remaining"] == 0
    assert s["interest_total"] == Decimal("1771.17")
