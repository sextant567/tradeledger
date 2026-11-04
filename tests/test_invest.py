"""投资页（方案第 22 节）：算的钱、合起来的收益率、本位币拆解、定投和主动。数都是编的。"""
from datetime import date
from decimal import Decimal as D

import pytest

from tradeledger import db, invest, monthly
from tradeledger.calc import Converter, Market, fx_pools, gain_in_base, index, account_state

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
    h = report(conn)["holdings"]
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
    assert abs(sum(g["value"] for g in r["by_group"]) - total) < 1e-9
    assert abs(sum(c["value"] for c in r["by_class"]) - total) < 1e-9
    assert abs(sum(a["value"] for a in r["by_account"]) - total) < 1e-9
    # 汇丰 10 股、富途 5 股 AAPL 从 100 涨到 120：$300；按月折人民币（9 月按 7.1 的 $150，10 月按 7.2 的 $150）
    assert {g["key"]: g["value"] for g in r["by_group"]}["AAPL"] == 150 * D("7.1") + 150 * D("7.2")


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


def test_pure_fx_minus_road_is_the_fx_gain_of_section_5(conn):
    bank, futu, fund = world(conn)
    r = report(conn)
    usd = next(x for x in r["fx"]["rows"] if x["currency"] == "USD")
    data = db.load_all(conn)
    ix = index(data)
    market = Market(data["rates"], data["prices"])
    conv = Converter(market, "CNY")
    pools = fx_pools(data["moves"], conv)["pools"]
    avg = {c: p["cost"] / p["qty"] for c, p in pools.items() if p["qty"] > 0}
    st = account_state(ix["accounts"][futu], ix, market, TODAY)
    g = gain_in_base(st["values"]["USD"], st["invested"]["USD"], "USD", avg, conv, TODAY)
    assert abs((usd["pure_fx"] - usd["road"]) - g["fx_gain"]) < 1e-9
    # 投进去 $1,000（到账）：平均成本 (7200 + 50) / 1000 = 7.25，不含费用和点差 7.1，路费 ¥150
    assert usd["avg_cost"] == D("7.25") and usd["pure_cost"] == D("7.1")
    assert usd["road"] == st["invested"]["USD"] * (usd["avg_cost"] - usd["pure_cost"])


def test_groups_split_dca_and_active_and_purpose_overrides(conn):
    bank, futu, fund = world(conn)
    rows = {g["key"]: g for g in report(conn)["groups"]}
    assert rows["dca"]["accounts"] == ["蚂蚁"]
    assert set(rows["active"]["accounts"]) == {"汇丰", "富途"}
    assert rows["dca"]["invested"] == 5100 and rows["dca"]["value"] == 5300 and rows["dca"]["gain"] == 200
    assert rows["dca"]["shadow"] is None  # 没导入过交易记录，没有基准
    db.update(conn, "accounts", futu, {c: db.rows(conn, "SELECT * FROM accounts WHERE id = ?", (futu,))[0][c] for c in db.COLUMNS["accounts"]} | {"purpose": "dca"}, 1)
    rows = {g["key"]: g for g in report(conn)["groups"]}
    assert set(rows["dca"]["accounts"]) == {"蚂蚁", "富途"}


def test_same_money_in_the_benchmark(conn):
    bank, futu, fund = world(conn)
    conn.execute("INSERT INTO journal_cache (account_id, part, built_at, body) VALUES (?, 'ledger', 'x', ?)",
                 (futu, '{"days": [], "open": [], "benchmark": [["2026-08-31", 100], ["2026-10-30", 110]], "benchmark_name": "SPY"}'))
    conn.commit()
    g = {x["key"]: x for x in report(conn)["groups"]}["dca"]
    # ¥5,000 按 7 折美元买 100 的、¥100 按 7.1 折买（10-08 之前最近的价 100），现在 110
    expect = (5000 / 7 + 100 / 7.1) / 100 * 110 * 7.2  # 汇率都取之前最近的那天
    assert float(g["shadow"]) == pytest.approx(expect, rel=1e-3)
    assert g["diff"] == g["value"] - g["shadow"] and g["bench"] == "SPY"


def test_empty_book_gives_an_empty_page(conn):
    r = report(conn)
    assert r["holdings"]["rows"] == [] and r["periods"]["all"]["series"] == [] and r["groups"] == []
