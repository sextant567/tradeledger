"""外币成本（方案第 8 节）：换汇链的成本、中途扣款、收款行扣的费用、换回人民币的实现盈亏、换出的比持有的多；期初；点差和费用（第 7 节）。"""

from datetime import date
from decimal import Decimal

import pytest

from tradeledger import calc, db

from .conftest import add, d, rate, summary


@pytest.fixture
def setup(conn):
    rate(conn, "2026-10-01", "USD", "6.66")
    rate(conn, "2026-10-01", "HKD", "0.849")
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    hsbc = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")
    schwab = db.journal_account(conn)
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
    assert rows[fx["id"]]["costs"]["spread_base"] == Decimal("200.00")
    assert rows[fx["id"]]["costs"]["deal_rate"] == Decimal("6.68")
    w = rows[wire["id"]]
    assert w["kind"] == "remit"
    assert w["costs"]["fees_base"] == 150
    assert w["costs"]["deducted"] == 15
    assert w["costs"]["deducted_base"] == Decimal("99.90")
    # 一共 ¥200 + ¥150 + $15 ≈ ¥450，占付出的 ¥66,800 的 0.67%
    total = rows[fx["id"]]["costs"]["total_base"] + w["costs"]["total_base"]
    assert round(total) == 450
    assert round(total / Decimal("66800") * 100, 2) == Decimal("0.67")
    # 这 $9,985 的成本：(¥66,800 + ¥150) ÷ 9,985
    assert round(w["avg_cost_after"], 4) == Decimal("6.7051")
    assert s["fees_year"]["spread_base"] == 200


def test_usd_to_hkd_spread_divides(setup):
    """美元换港币的市场价用两种对人民币的相除（10-28 起只存对人民币的）：当天 1 美元合 6.66 ÷ 0.849 ≈ 7.8445 港币，
    $1,000 换到 HK$7,800，点差约 $5.68，折 ¥37.80。"""
    conn, _, hsbc, _ = setup
    x = mv(conn, "2026-10-05", hsbc, "USD", "1000", hsbc, "HKD", "7800")
    c = next(m for m in summary(conn)["moves"] if m["id"] == x["id"])["costs"]
    assert c["mid_rate"] == Decimal("0.849") / Decimal("6.66")
    assert round(c["spread_base"], 2) == Decimal("37.80")


def test_receiving_bank_fee_in_one_move(setup):
    """招行汇 ¥17,000 到汇丰成 HK$20,000，换 HK$19,500 成 $2,500，10-05 电汇到美国的银行，汇出行收 HK$60，
    10-07 到了以后收款行扣 $12：一笔流水，到账写全额、$12 写进费用。不算中途扣的；美元少 $12、成本不变，
    港币少 HK$60、它的成本转给美元；$12 到账那天从美国的银行扣，在路上时不扣。"""
    conn, cmb, hsbc, _ = setup
    us = add(conn, "accounts", name="美国银行", region="us", kind="bank", method="balance")["id"]
    mv(conn, "2026-10-02", cmb, "CNY", "17000", hsbc, "HKD", "20000", arrived_on="2026-10-02")
    mv(conn, "2026-10-03", hsbc, "HKD", "19500", hsbc, "USD", "2500")
    wire = mv(conn, "2026-10-05", hsbc, "USD", "2500", us, "USD", "2500", arrived_on="2026-10-07",
              fees=[{"kind": "汇出行", "currency": "HKD", "amount": "60"}, {"kind": "收款行", "currency": "USD", "amount": "12"}])
    p = pools(conn)["pools"]
    assert (p["HKD"]["qty"], p["HKD"]["cost"]) == (440, 374)  # 每港币 0.85
    assert (p["USD"]["qty"], p["USD"]["cost"]) == (2488, 16626)  # 19,500 × 0.85 + 60 × 0.85
    s = summary(conn, today=date(2026, 10, 8))
    w = next(m for m in s["moves"] if m["id"] == wire["id"])
    assert w["costs"]["deducted"] == 0
    assert w["costs"]["fees_base"] == Decimal("60") * Decimal("0.849") + Decimal("12") * Decimal("6.66")
    assert s["fees_year"]["by_kind"]["收款行"] == Decimal("79.92") and s["fees_year"]["deducted_base"] == 0

    def value(today, aid, cur):
        accounts = summary(conn, today=today)["accounts"]
        return next(r for r in next(a for a in accounts if a["id"] == aid)["rows"] if r["currency"] == cur)["value"]

    assert value(date(2026, 10, 6), hsbc, "HKD") == 440 and value(date(2026, 10, 6), hsbc, "USD") == 0
    assert all(r["value"] == 0 for r in next(a for a in summary(conn, today=date(2026, 10, 6))["accounts"]
                                             if a["id"] == us)["rows"])
    assert value(date(2026, 10, 8), us, "USD") == 2488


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
    assert r["pools"]["HKD"]["qty"] == 5000 and r["realized"] == []


def test_spend_foreign_outside_does_not_realize(setup):
    """外币直接花到外面（订阅扣美元）：没换成本位币，汇率跌了也不算实现；成本按比例转出，平均成本不变，费用不进池子。
    对方收人民币的（拿美元卡在国内刷）是换成了本位币，照样算。"""
    conn, cmb, *_ = setup
    mv(conn, "2026-10-02", cmb, "CNY", "68000", cmb, "USD", "10000")  # 成本 6.80，2026-10-01 起估值 6.66
    spend = mv(conn, "2026-10-03", cmb, "USD", "252", None, "USD", "252", fees=[{"kind": "手续费", "amount": "5", "currency": "CNY"}])
    r = pools(conn)
    assert r["realized"] == [] and r["after"].get(spend["id"]) is None
    assert r["pools"]["USD"]["qty"] == 9748 and r["pools"]["USD"]["cost"] == Decimal("9748") * Decimal("6.8")
    card = mv(conn, "2026-10-04", cmb, "USD", "100", None, "CNY", "666")
    r = pools(conn)
    assert [(x["move_id"], x["amount"]) for x in r["realized"]] == [(card["id"], Decimal("666") - Decimal("680"))]


def test_opening_lot(setup):
    conn, cmb, _, schwab = setup
    add(conn, "moves", on_date="2026-10-01", from_account=None, from_currency="CNY", from_amount="272000",
        to_account=schwab, to_currency="USD", to_amount="40000", is_opening=True, note="期初：按嘉信累计入金")
    r = pools(conn)
    assert r["pools"]["USD"]["cost"] / r["pools"]["USD"]["qty"] == Decimal("6.8")
    s = summary(conn)
    assert s["moves"][0]["kind"] == "opening"
    assert s["fees_year"]["total_base"] == 0  # 期初不算费用


def test_bought_totals(setup):
    """累计换入（总览按币种，12-05）：换汇换进来的数量和本位币成本，费用算进成本；港币换成美元的，美元的成本是那些港币的成本。
    换回人民币、花掉的不减；外面进来的、花到外面的、同币种转账不算；记账前换的期初算。"""
    conn, cmb, hsbc, schwab = setup
    add(conn, "moves", on_date="2026-10-01", from_account=None, from_currency="CNY", from_amount="68000",
        to_account=schwab, to_currency="USD", to_amount="10000", is_opening=True)
    mv(conn, "2026-10-02", cmb, "CNY", "100000", hsbc, "HKD", "117600", fees=[{"kind": "汇出行", "currency": "CNY", "amount": "50"}])
    mv(conn, "2026-10-03", hsbc, "HKD", "58800", hsbc, "USD", "7500")
    mv(conn, "2026-10-04", hsbc, "HKD", "400", cmb, "CNY", "340")
    mv(conn, "2026-10-05", None, "USD", "1000", hsbc, "USD", "1000")
    mv(conn, "2026-10-06", hsbc, "USD", "100", None, "USD", "100")
    mv(conn, "2026-10-07", hsbc, "USD", "500", schwab, "USD", "500")
    mv(conn, "2026-10-08", hsbc, "USD", "20", None, "CNY", "133")
    b = pools(conn)["bought"]
    assert (b["HKD"]["qty"], b["HKD"]["cost"]) == (117600, 100050)
    assert (b["USD"]["qty"], b["USD"]["cost"]) == (17500, 68000 + Decimal("50025"))
    assert set(b) == {"HKD", "USD"}
    usd = next(p for p in summary(conn)["fx_pools"] if p["currency"] == "USD")
    assert (usd["bought_qty"], usd["bought_cost"]) == (17500, Decimal("118025"))
