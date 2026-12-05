"""每月存档（方案第 22 节）：过完的月份存一份，之后变了写差多少、为什么。数都是编的。"""
from datetime import date

import pytest

from tradeledger import archive, db, monthly

from .conftest import add, rate

NOV_3 = date(2026, 11, 3)
NOV_11 = date(2026, 11, 11)
DEC_1 = date(2026, 12, 1)


def bank(conn):
    a = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-08-31", amount="50000", is_opening=True)
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-09-30", amount="51000")
    return a


def started(conn, month="2026-10"):
    db.set_setting(conn, archive.FROM_KEY, month)


def sync(conn, today):
    return archive.sync(conn, db.load_all(conn), today)


def report(conn, today, base="CNY"):
    return archive.attach(conn, monthly.build_monthly(db.load_all(conn), today, base))


def month(r, key):
    return next(m for m in r["months"] if m["month"] == key)


def test_first_run_only_remembers_where_to_start(conn):
    bank(conn)
    assert sync(conn, NOV_3) == []
    assert db.setting(conn, archive.FROM_KEY) == "2026-11"
    assert sync(conn, NOV_3) == []  # 上线那个月还没过完，以前的不存
    assert conn.execute("SELECT count(*) FROM monthly_archive").fetchone()[0] == 0


def test_a_finished_month_waits_for_its_balances_or_for_the_tenth(conn):
    a = bank(conn)
    started(conn)
    assert sync(conn, NOV_3) == []  # 10 月底的余额还没填
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-31", amount="52000")
    assert sync(conn, NOV_3) == ["2026-10"]
    assert conn.execute("SELECT count(*) FROM monthly_archive WHERE month = '2026-10'").fetchone()[0] == 3  # 三种本位币


def test_after_the_tenth_it_is_stored_even_if_not_filled(conn):
    bank(conn)
    started(conn)
    assert sync(conn, date(2026, 11, 10)) == []
    assert sync(conn, NOV_11) == ["2026-10"]
    assert sync(conn, NOV_11) == []  # 存过的不再存


def test_nothing_is_said_when_it_is_the_same(conn):
    bank(conn)
    started(conn)
    sync(conn, NOV_11)
    assert "archive" not in month(report(conn, NOV_11), "2026-10")


def test_a_changed_record_shows_the_difference_and_which_record(conn):
    a = bank(conn)
    started(conn)
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-31", amount="52000")
    sync(conn, NOV_11)
    conn.execute("UPDATE monthly_archive SET archived_at = '2026-11-01T00:00:00+08:00'")
    conn.execute("UPDATE changes SET at = '2026-10-31T00:00:00+08:00'")
    conn.commit()
    add(conn, "moves", on_date="2026-10-15", from_account=None, from_currency="CNY", from_amount="1000",
        to_account=a, to_currency="CNY", to_amount="1000", income_name="工资")
    got = month(report(conn, NOV_11), "2026-10")["archive"]
    assert got["net_end"] == 0  # 月底填的余额没变，收入多了、花销也多了
    assert got["components"] == {"income": 1000, "spend": -1000}
    assert got["records_total"] == 1 and got["records"][0] == {"table": "流水", "date": "2026-10-15", "op": "加了"}
    assert not got["market"] and not got["imported"]


def test_later_records_do_not_blame_an_earlier_month(conn):
    a = bank(conn)
    started(conn)
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-31", amount="52000")
    sync(conn, NOV_11)
    conn.execute("UPDATE monthly_archive SET archived_at = '2026-11-01T00:00:00+08:00'")
    conn.commit()
    add(conn, "moves", on_date="2026-11-05", from_account=None, from_currency="CNY", from_amount="1000",
        to_account=a, to_currency="CNY", to_amount="1000", income_name="工资")
    assert "archive" not in month(report(conn, NOV_11), "2026-10")


def test_with_no_record_changed_it_says_the_market_moved(conn):
    a = bank(conn)
    add(conn, "balances", account_id=a, currency="USD", on_date="2026-08-31", amount="1000", is_opening=True)
    add(conn, "balances", account_id=a, currency="USD", on_date="2026-10-31", amount="1000")
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-31", amount="52000")
    rate(conn, "2026-08-31", "USD", "7")
    rate(conn, "2026-10-31", "USD", "7")
    started(conn)
    assert sync(conn, NOV_11) == ["2026-10"]
    rate(conn, "2026-10-31", "USD", "7.5")  # 补了 10 月底的汇率
    got = month(report(conn, NOV_11), "2026-10")["archive"]
    assert got["market"] and got["net_end"] == 500 and got["records_total"] == 0


def test_a_new_import_is_named(conn):
    a = bank(conn)
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-31", amount="52000")
    started(conn)
    sync(conn, NOV_11)
    schwab = db.journal_account(conn)["id"]
    conn.execute("UPDATE monthly_archive SET body = replace(body, '52000', '51000'), archived_at = '2026-11-01T00:00:00+08:00'")
    conn.execute("INSERT INTO journal_files (account_id, name, sha256, content, uploaded_at) VALUES (%s, 'x', 'y', 'z', '2026-11-02T00:00:00+08:00')", (schwab,))
    conn.commit()
    got = month(report(conn, NOV_11), "2026-10")["archive"]
    assert got["imported"] and not got["market"]


def test_accept_stores_what_it_is_now(conn):
    a = bank(conn)
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-31", amount="52000")
    started(conn)
    sync(conn, NOV_11)
    add(conn, "moves", on_date="2026-10-15", from_account=None, from_currency="CNY", from_amount="1000",
        to_account=a, to_currency="CNY", to_amount="1000", income_name="工资")
    assert "archive" in month(report(conn, NOV_11), "2026-10")
    archive.accept(conn, db.load_all(conn), NOV_11, "2026-10")
    assert "archive" not in month(report(conn, NOV_11), "2026-10")
    with pytest.raises(db.NotFound):
        archive.accept(conn, db.load_all(conn), NOV_11, "2026-09")


def test_each_base_compares_with_its_own(conn):
    a = bank(conn)
    add(conn, "balances", account_id=a, currency="CNY", on_date="2026-10-31", amount="52000")
    rate(conn, "2026-08-31", "USD", "7")
    started(conn)
    sync(conn, NOV_11)
    assert "archive" not in month(report(conn, NOV_11, "USD"), "2026-10")
    assert "archive" not in month(report(conn, DEC_1, "CNY"), "2026-10")
