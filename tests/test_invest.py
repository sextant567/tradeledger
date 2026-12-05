"""所有投资账户合起来（方案第 22 节）：算的钱、合起来的收益率、回撤、对话里问的持仓。数都是编的。"""
from datetime import date
from decimal import Decimal as D

import pytest

from tradeledger import db, invest, monthly

from .conftest import add, price, rate

TODAY = date(2026, 11, 3)


def world(conn):
    for d, usd, hkd in (("2026-08-31", "7", "0.9"), ("2026-09-30", "7.1", "0.91"), ("2026-10-31", "7.2", "0.92")):
        rate(conn, d, "USD", usd)
        rate(conn, d, "HKD", hkd)
    bank = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")["id"]
    add(conn, "balances", account_id=bank, currency="HKD", on_date="2026-08-31", amount="10000", is_opening=True)
    add(conn, "positions", account_id=bank, on_date="2026-08-31", symbol="AAPL", quantity="10", avg_cost="100")
    futu = add(conn, "accounts", name="富途", region="hk", kind="broker", method="balance")["id"]
    add(conn, "balances", account_id=futu, currency="USD", on_date="2026-08-31", amount="1000", is_opening=True)
    add(conn, "positions", account_id=futu, on_date="2026-08-31", symbol="AAPL", quantity="5", avg_cost="110")
    fund = add(conn, "accounts", name="蚂蚁", region="cn", kind="fund", method="balance")["id"]
    add(conn, "balances", account_id=fund, currency="CNY", on_date="2026-08-31", amount="5000", is_opening=True)
    add(conn, "dca_plans", account_id=fund, name="沪深300", amount="100", currency="CNY", from_account=None, freq="monthly", day=8, start_on="2026-09-01")
    for d, close in (("2026-08-31", "100"), ("2026-09-30", "110"), ("2026-10-31", "120")):
        price(conn, d, "AAPL", "USD", close)
    # 换汇：市场价 7.1，成交 7.2（点差 ¥0.1 × 1000），另外付 ¥50；再汇到富途
    add(conn, "moves", on_date="2026-09-30", from_account=None, from_currency="CNY", from_amount="7200", to_account=futu,
        to_currency="USD", to_amount="1000", arrived_on="2026-09-30", fees=[{"kind": "汇出行", "currency": "CNY", "amount": "50"}])
    add(conn, "moves", on_date="2026-10-08", from_account=None, from_currency="CNY", from_amount="100", to_account=fund, to_currency="CNY", to_amount="100")
    add(conn, "balances", account_id=fund, currency="CNY", on_date="2026-10-31", amount="5300")
    return bank, futu, fund


def report(conn, base="CNY"):
    return invest.build(db.load_all(conn), TODAY, base)


def test_holdings_merge_one_symbol_across_accounts_and_leave_bank_cash_out(conn):
    world(conn)
    h = invest.holdings(db.load_all(conn), TODAY, "CNY")
    r = {x["key"]: x for x in h["rows"]}["AAPL"]
    assert r["quantity"] == 15 and r["accounts"] == ["汇丰", "富途"]
    assert r["value"] == 15 * 120 and r["cost"] == 10 * 100 + 5 * 110 and r["gain"] == 15 * 120 - 1550
    names = {b["name"] for b in h["balances"]}
    assert names == {"富途", "蚂蚁"}  # 汇丰的现金不算投资
    assert h["total"] == sum(x["value_base"] for x in h["rows"]) + sum(b["value_base"] for b in h["balances"])
    assert h["top1"] == r["share"] == h["top5"]


def test_period_gain_is_the_sum_of_monthly_invest_and_items_add_up(conn):
    world(conn)
    data = db.load_all(conn)
    months = monthly.build_monthly(data, TODAY)["months"]
    r = report(conn)["periods"]["all"]
    total = sum(m["components"]["invest"] for m in months)
    assert r["gain"] == total
    assert abs(sum(c["value"] for c in r["by_class"]) - total) < 1e-9
    assert abs(sum(a["value"] for a in r["by_account"]) - total) < 1e-9
    # 汇丰 10 股、富途 5 股 AAPL 从 100 涨到 120：$300；按月折人民币（9 月按 7.1 的 $150，10 月按 7.2 的 $150）
    assert {c["key"]: c["value"] for c in r["by_class"]}["stock"] == 150 * D("7.1") + 150 * D("7.2")


def test_merged_return_chains_modified_dietz_without_fx(conn):
    world(conn)
    data = db.load_all(conn)
    months = monthly.build_monthly(data, TODAY)["months"]
    expect = D(1)
    for m in months:
        denom = m["range_base"] + m["range_flow"] / 2
        if denom > 0:
            expect *= 1 + m["components"]["invest"] / denom
    r = report(conn)["periods"]["all"]
    assert float(r["return_pct"]) == pytest.approx(float((expect - 1) * 100))
    assert r["series"][0]["index"] == 1 and r["series"][-1]["index"] == expect


def test_a_later_period_starts_from_one_at_the_month_before(conn):
    world(conn)
    r = invest.build(db.load_all(conn), date(2027, 2, 3), "CNY")
    ytd = r["periods"]["ytd"]
    start = ytd["series"][0]
    assert start["month"] == "2026-12" and start["index"] == 1 and start["drawdown"] == 0
    assert [x["month"] for x in ytd["series"][1:]] == ["2027-01", "2027-02"]
    assert ytd["gain"] == sum(m["components"]["invest"] for m in monthly.build_monthly(db.load_all(conn), date(2027, 2, 3))["months"]
                              if m["month"] >= "2027-01")


def test_drawdown_is_the_distance_from_the_highest_month_end(conn):
    bank, futu, fund = world(conn)
    # AAPL 11 月跌回 90：比 10 月底的高点低，10 月底之前一直在涨
    price(conn, "2026-11-02", "AAPL", "USD", "90")
    r = report(conn)["periods"]["all"]
    series = r["series"]
    high = max(x["index"] for x in series)
    assert series[-1]["index"] < high
    assert series[-1]["drawdown"] == series[-1]["index"] / high - 1
    assert series[-2]["drawdown"] == 0
    assert r["max_drawdown"] == series[-1]["drawdown"] * 100
    assert r["bench_max_drawdown"] is None and series[-1]["bench_drawdown"] is None


def test_no_drawdown_when_every_month_end_is_a_high(conn):
    world(conn)
    r = report(conn)["periods"]["all"]
    assert r["max_drawdown"] == 0


def test_benchmark_drawdown(conn):
    bank, futu, fund = world(conn)
    conn.execute("INSERT INTO journal_cache (account_id, part, built_at, body) VALUES (%s, 'ledger', 'x', %s)",
                 (futu, '{"days": [], "open": [], "benchmark": [["2026-08-31", 100], ["2026-09-30", 120], ["2026-10-30", 90]], "benchmark_name": "SPY"}'))
    conn.commit()
    r = report(conn)["periods"]["all"]
    assert r["bench_max_drawdown"] == pytest.approx(-25)
    assert r["series"][-1]["bench_drawdown"] == pytest.approx(-0.25)


def test_empty_book_is_empty(conn):
    r = report(conn)
    assert r["empty"] and r["periods"]["all"]["series"] == []
    assert invest.holdings(db.load_all(conn), TODAY, "CNY")["rows"] == []


def test_only_bank_cash_is_empty(conn):
    """银行的现金不算投资：只有银行账户的，总览不写今年投资收益率。"""
    bank = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    add(conn, "balances", account_id=bank, currency="CNY", on_date="2026-10-01", amount="10000", is_opening=True)
    assert report(conn)["empty"]
    world(conn)
    assert not report(conn)["empty"]


def test_no_benchmark_line_when_spy_could_not_be_fetched():
    assert invest._benchmark({"journal_ledger": {1: {"benchmark": [["2026-01-02", None]], "benchmark_name": "SPY"}}}) == (None, [])
    name, rows = invest._benchmark({"journal_ledger": {1: {"benchmark": [["2026-01-02", None], ["2026-01-03", 500.0]], "benchmark_name": "SPY"}}})
    assert name == "SPY" and [d for d, _ in rows] == ["2026-01-03"]
