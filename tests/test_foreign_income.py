"""境外收益按 12-31 的汇率折、那天没有往前找、只算境外账户（方案第 11 节）。"""

from datetime import date
from decimal import Decimal

from ledger import calc, db

from .conftest import add, rate, summary


def accounts(conn):
    schwab = add(conn, "accounts", name="嘉信", region="us", kind="broker", method="polaris")["id"]
    futu = add(conn, "accounts", name="富途", region="hk", kind="broker", method="holdings")["id"]
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    return schwab, futu, cmb


def year(conn, y):
    data = db.load_all(conn)
    return calc.foreign_income_year(y, calc.index(data), calc.Market(data["rates"], data["prices"]))


def test_example_from_design(conn):
    schwab, futu, _ = accounts(conn)
    rate(conn, "2026-12-31", "USD", "6.66")
    rate(conn, "2026-12-31", "HKD", "0.849")
    rate(conn, "2027-01-04", "USD", "7.00")
    add(conn, "foreign_income", account_id=schwab, year=2026, currency="USD", realized="3000", dividends="800",
        tax_withheld="80", source="1042-S.pdf 第 1 页")
    add(conn, "foreign_income", account_id=futu, year=2026, currency="HKD", realized="-5000", dividends="1200")
    y = year(conn, 2026)
    assert y["totals"]["realized_cny"] == Decimal("15735")
    assert y["totals"]["dividends_cny"] == Decimal("6346.80")
    assert y["totals"]["tax_withheld_cny"] == Decimal("532.80")
    assert y["rate_used"]["USD"]["date"] == date(2026, 12, 31)


def test_missing_year_end_rate_looks_back_not_forward(conn):
    schwab, _, _ = accounts(conn)
    rate(conn, "2026-12-30", "USD", "6.70")
    rate(conn, "2027-01-04", "USD", "7.00")
    add(conn, "foreign_income", account_id=schwab, year=2026, currency="USD", dividends="100")
    y = year(conn, 2026)
    assert y["rows"][0]["rate_date"] == date(2026, 12, 30)
    assert y["totals"]["dividends_cny"] == Decimal("670.00")


def test_no_rate_before_year_end_is_reported(conn):
    schwab, _, _ = accounts(conn)
    rate(conn, "2027-01-04", "USD", "7.00")
    add(conn, "foreign_income", account_id=schwab, year=2026, currency="USD", dividends="100")
    y = year(conn, 2026)
    assert y["rows"][0]["dividends_cny"] is None and y["rate_missing"] == ["USD"]


def test_only_foreign_accounts(conn):
    schwab, futu, cmb = accounts(conn)
    rate(conn, "2026-12-31", "USD", "6.66")
    add(conn, "foreign_income", account_id=cmb, year=2026, currency="CNY", dividends="999")
    add(conn, "balances", account_id=futu, currency="HKD", on_date="2026-05-01", amount="1000")
    y = year(conn, 2026)
    assert y["rows"] == [] and len(y["skipped"]) == 1
    # 那年有记录、还没记年度收益的境外账户列出来
    assert [m["account"] for m in y["missing"]] == ["富途"]


def test_reminder_during_filing_season(conn):
    _, futu, _ = accounts(conn)
    add(conn, "balances", account_id=futu, currency="HKD", on_date="2026-05-01", amount="1000")
    s = summary(conn, today=date(2027, 4, 1))
    assert any("2026 年境外账户还没记年度收益：富途" in a["text"] for a in s["alerts"])
    s = summary(conn, today=date(2027, 7, 1))
    assert not any("年度收益" in a["text"] for a in s["alerts"])
