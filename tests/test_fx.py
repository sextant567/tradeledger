"""外币成本（方案第 8 节）：换汇链的成本、中途扣款、换回人民币的实现盈亏、换出的比持有的多；期初；点差和费用（第 7 节）。"""

from decimal import Decimal

import pytest

from ledger import calc, db

from .conftest import add, d, rate, summary


@pytest.fixture
def setup(conn):
    rate(conn, "2026-10-01", "USD", "6.66")
    rate(conn, "2026-10-01", "HKD", "0.849")
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    hsbc = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")
    schwab = add(conn, "accounts", name="嘉信", region="us", kind="broker", method="polaris")
    return conn, cmb["id"], hsbc["id"], schwab["id"]


def mv(conn, on, fa, fc, famt, ta, tc, tamt, **kw):
    return add(conn, "moves", on_date=on, from_account=fa, from_currency=fc, from_amount=famt,
               to_account=ta, to_currency=tc, to_amount=tamt, **kw)


def pools(conn):
    data = db.load_all(conn)
    return calc.fx_pools(data["moves"], calc.Converter(calc.Market(data["rates"], data["prices"])))


def test_chain_cny_hkd_usd(setup):
    conn, cmb, hsbc, _ = setup
    mv(conn, "2026-10-02", cmb, "CNY", "100000", cmb, "HKD", "117600")
    p = pools(conn)["pools"]
    assert p["HKD"]["cost"] == 100000
    assert round(p["HKD"]["cost"] / p["HKD"]["qty"], 4) == Decimal("0.8503")
    mv(conn, "2026-10-03", cmb, "HKD", "117600", cmb, "USD", "15000")
    p = pools(conn)["pools"]
    assert p["USD"]["cost"] == 100000 and p["HKD"]["qty"] == 0
    assert round(p["USD"]["cost"] / p["USD"]["qty"], 4) == Decimal("6.6667")


def test_half_hkd_to_usd(setup):
    conn, cmb, *_ = setup
    mv(conn, "2026-10-02", cmb, "CNY", "100000", cmb, "HKD", "117600")
    mv(conn, "2026-10-03", cmb, "HKD", "58800", cmb, "USD", "7500")
    p = pools(conn)["pools"]
    assert p["USD"]["cost"] == 50000
    assert p["HKD"]["qty"] == 58800 and p["HKD"]["cost"] == 50000


def test_unrealized_at_660(setup):
    conn, cmb, *_ = setup
    mv(conn, "2026-10-02", cmb, "CNY", "100000", cmb, "HKD", "117600")
    mv(conn, "2026-10-03", cmb, "HKD", "117600", cmb, "USD", "15000")
    rate(conn, "2026-10-24", "USD", "6.60")
    usd = next(p for p in summary(conn)["fx_pools"] if p["currency"] == "USD")
    assert round(usd["unrealized"], 2) == Decimal("-1000.00")


def test_remit_example_cost_spread_fees(setup):
    """10-10 招行购汇 ¥66,800 → $10,000（中间价 6.66），10-11 电汇到嘉信，汇出行 ¥150，中转行扣 $15，10-14 到账 $9,985。"""
    conn, cmb, _, schwab = setup
    rate(conn, "2026-10-10", "USD", "6.66")
    fx = mv(conn, "2026-10-10", cmb, "CNY", "66800", cmb, "USD", "10000")
    wire = mv(conn, "2026-10-11", cmb, "USD", "10000", schwab, "USD", "9985", arrived_on="2026-10-14",
              fees=[{"kind": "汇出行", "currency": "CNY", "amount": "150"}])
    s = summary(conn)
    rows = {m["id"]: m for m in s["moves"]}
    assert rows[fx["id"]]["kind"] == "exchange"
    assert rows[fx["id"]]["costs"]["spread_cny"] == Decimal("200.00")
    assert rows[fx["id"]]["costs"]["deal_rate"] == Decimal("6.68")
    w = rows[wire["id"]]
    assert w["kind"] == "remit"
    assert w["costs"]["fees_cny"] == 150
    assert w["costs"]["deducted"] == 15
    assert w["costs"]["deducted_cny"] == Decimal("99.90")
    # 一共 ¥200 + ¥150 + $15 ≈ ¥450，占付出的 ¥66,800 的 0.67%
    total = rows[fx["id"]]["costs"]["total_cny"] + w["costs"]["total_cny"]
    assert round(total) == 450
    assert round(total / Decimal("66800") * 100, 2) == Decimal("0.67")
    # 这 $9,985 的成本：(¥66,800 + ¥150) ÷ 9,985
    assert round(w["avg_cost_after"], 4) == Decimal("6.7051")
    assert s["fees_year"]["spread_cny"] == 200


def test_sell_back_realizes_and_overdraw_uses_day_rate(setup):
    conn, cmb, *_ = setup
    mv(conn, "2026-10-02", cmb, "CNY", "68000", cmb, "USD", "10000")  # 成本 6.80
    sell = mv(conn, "2026-10-05", cmb, "USD", "4000", cmb, "CNY", "26640")  # 按 6.66 换回
    r = pools(conn)
    assert r["realized"][0]["move_id"] == sell["id"]
    assert r["realized"][0]["amount"] == Decimal("-560")  # 26,640 − 4,000 × 6.80
    assert r["pools"]["USD"]["qty"] == 6000 and r["pools"]["USD"]["cost"] == 40800
    # 换出去的比池子里的多（赚的美元换回来）：多出来的 $1,000 成本按当天估值汇率，汇率上不算赚亏
    mv(conn, "2026-10-06", cmb, "USD", "7000", cmb, "CNY", "46620")
    r = pools(conn)
    assert r["realized"][1]["amount"] == Decimal("46620") - Decimal("40800") - Decimal("1000") * Decimal("6.66")
    assert r["pools"]["USD"]["qty"] == 0


def test_spend_outside_and_income_from_outside(setup):
    conn, _, hsbc, _ = setup
    add(conn, "moves", on_date="2026-10-02", from_account=None, from_currency="HKD", from_amount="10000",
        to_account=hsbc, to_currency="HKD", to_amount="10000", note="港币工资")
    p = pools(conn)["pools"]
    assert p["HKD"]["cost"] == Decimal("8490")  # 外面进来的按当天估值汇率
    add(conn, "moves", on_date="2026-10-03", from_account=hsbc, from_currency="HKD", from_amount="5000",
        to_account=None, to_currency="HKD", to_amount="5000")
    r = pools(conn)
    assert r["pools"]["HKD"]["qty"] == 5000 and r["realized"][0]["amount"] == 0


def test_opening_lot(setup):
    conn, cmb, _, schwab = setup
    add(conn, "moves", on_date="2026-10-01", from_account=None, from_currency="CNY", from_amount="272000",
        to_account=schwab, to_currency="USD", to_amount="40000", is_opening=True, note="期初：按嘉信累计入金")
    r = pools(conn)
    assert r["pools"]["USD"]["cost"] / r["pools"]["USD"]["qty"] == Decimal("6.8")
    s = summary(conn)
    assert s["moves"][0]["kind"] == "opening"
    assert s["fees_year"]["total_cny"] == 0  # 期初不算费用
