"""月度、年度报表（方案第 27 节）：数都从每月对账来，只换摆法、按年加起来。数都是编的。"""

from datetime import date

from fastapi.testclient import TestClient

from tradeledger import db, report
from tradeledger.server import create_app

from .conftest import add, d, rate
from tests.pgtest import testdb

TODAY = date(2026, 4, 15)


def book(conn):
    """招行 2025-11-30 开始记；汇丰（港币）2026-03-10 才开始记；一笔 2026 年的贷款从招行扣；中银收起来了，富途关掉了。"""
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    hsbc = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")
    boc = add(conn, "accounts", name="中银香港", region="hk", kind="bank", method="balance", tucked=True)
    futu = add(conn, "accounts", name="富途", region="hk", kind="broker", method="balance", closed_on="2026-02-01")
    for day_, hkd in (("2025-11-30", "0.90"), ("2025-12-31", "0.91"), ("2026-03-10", "0.92"), ("2026-03-31", "0.93"), ("2026-04-15", "0.94")):
        rate(conn, day_, "HKD", hkd)
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2025-11-30", amount="50000", is_opening=True)
    add(conn, "balances", account_id=boc["id"], currency="HKD", on_date="2025-11-30", amount="1000", is_opening=True)
    add(conn, "balances", account_id=futu["id"], currency="HKD", on_date="2025-11-30", amount="2000", is_opening=True)
    add(conn, "balances", account_id=hsbc["id"], currency="HKD", on_date="2026-03-10", amount="50000", is_opening=True)
    for on, amt, name in (("2025-12-15", "20000", "工资"), ("2026-01-15", "20000", "工资"), ("2026-02-15", "20000", "工资"), ("2026-02-20", "5000", "奖金")):
        add(conn, "moves", on_date=on, from_account=None, from_currency="CNY", from_amount=amt,
            to_account=cmb["id"], to_currency="CNY", to_amount=amt, income_name=name)
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2025-12-31", amount="60000")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-02-28", amount="90000")
    # 3 月招行换 9200 人民币成 HK$10,000 汇到汇丰（跨境的，两天以后到）
    add(conn, "moves", on_date="2026-03-20", from_account=cmb["id"], from_currency="CNY", from_amount="9200",
        to_account=hsbc["id"], to_currency="HKD", to_amount="10000", arrived_on="2026-03-22")
    loan = add(conn, "loans", name="消费贷", currency="CNY", principal="12000", annual_rate_pct="3.6", months=12,
               first_due="2026-02-15", method="annuity", account_id=cmb["id"])
    add(conn, "loan_payments", loan_id=loan["id"], period=1, paid_on="2026-02-15", amount="1019.20", kind="scheduled")
    return cmb, hsbc, boc, futu


def build(conn):
    return report.build(db.load_all(conn), TODAY)


def test_month_end_of_each_account_adds_up_to_assets_and_loans_to_debt(conn):
    cmb, hsbc, boc, futu = book(conn)
    r = build(conn)
    assert [m["key"] for m in r["months"]] == ["2025-12", "2026-01", "2026-02", "2026-03", "2026-04"]
    assert [(y["key"], y["last"], y["partial"]) for y in r["years"]] == [("2025", "2025-12", False), ("2026", "2026-04", True)]
    # 账户页的先后：香港在内地前面，收起来的、关掉的放最后（关掉的在最后）
    assert [(a["name"], a["group"]) for a in r["accounts"]] == [("汇丰", "hk"), ("招行", "cn"), ("中银香港", "tucked"), ("富途", "tucked")]
    by = {a["name"]: a for a in r["accounts"]}
    assert by["富途"]["closed"] and not by["中银香港"]["closed"]
    # 汇丰 3 月才开始记：以前的月份没有这一格（页面上写「—」）
    hk = by["汇丰"]["currencies"][0]
    assert sorted(hk["end"]) == ["2026-03", "2026-04"] and by["汇丰"]["started"] == date(2026, 3, 10)
    assert hk["end"]["2026-03"] == {"amount": 60000, "base": d("55800.00")}  # HK$60,000 × 0.93
    assert by["招行"]["currencies"][0]["end"]["2025-12"]["amount"] == 60000
    for m in r["months"]:
        k = m["key"]
        accounts = sum(c["end"][k]["base"] for a in r["accounts"] for c in a["currencies"] if k in c["end"])
        assert accounts + r["transit"][k]["base"] == r["totals"][k]["assets"]
        assert sum(l["end"][k]["base"] for l in r["loans"]) == r["totals"][k]["debt"]
        assert r["totals"][k]["assets"] - r["totals"][k]["debt"] == r["totals"][k]["net"]
    assert [l["name"] for l in r["loans"]] == ["消费贷"]


def test_flows_by_year_add_up_and_income_is_split_by_name(conn):
    book(conn)
    r = build(conn)
    y25, y26 = r["year_flows"]["2025"], r["year_flows"]["2026"]
    for f in (*r["flows"].values(), y25, y26):
        assert f["income"] + f["other_in"] + f["spend"] + f["cost"] + f["invest"] + f["fx"] == f["change"]
        assert f["net_prev"] + f["opening"] + f["change"] == f["net_end"]
    # 2026 年的是 1–4 月加起来；收入按名目合起来
    assert y26["income"] == sum(r["flows"][k]["income"] for k in ("2026-01", "2026-02", "2026-03", "2026-04")) == 45000
    assert y26["income_items"] == [{"name": "工资", "base": 40000}, {"name": "奖金", "base": 5000}]
    assert y26["net_prev"] == y25["net_end"]
    # 汇丰 3 月开始记的 HK$50,000 是新记的，不算涨
    assert y26["opening"] == d("46000.00")  # × 0.92


def test_year_account_statement_puts_new_accounts_in_new_and_adds_up(conn):
    cmb, hsbc, *_ = book(conn)
    r = build(conn)
    rows = {(x["name"], x["currency"]): x for x in r["year_accounts"]["2026"]}
    c, h = rows[("招行", "CNY")], rows[("汇丰", "HKD")]
    assert c["orig"]["start"] == 60000 and c["orig"]["new"] == 0 and c["started"] is None
    assert (c["orig"]["income"], c["orig"]["transfer"]) == (45000, -9200)
    assert c["orig"]["loans"] == d("10980.80")  # 放款 12000 进来，还了 1019.20
    # 汇丰年中才开始记：年初是 0，开始那天的 HK$50,000 是新记的
    assert h["orig"]["start"] == 0 and h["orig"]["new"] == 50000 and h["started"] == date(2026, 3, 10)
    assert (h["orig"]["transfer"], h["orig"]["end"]) == (10000, 60000)
    for x in rows.values():
        o, b = x["orig"], x["base"]
        assert o["start"] + o["new"] + sum(o[k] for k in report.FLOWS) == o["end"]
        assert b["start"] + b["new"] + sum(b[k] for k in report.FLOWS) + b["fx"] == b["end"]
    # 合计的年初就是上年底的资产（不含在途）
    assert sum(x["base"]["start"] for x in rows.values()) == r["totals"]["2025-12"]["assets"] - r["transit"]["2025-12"]["base"]
    # 汇率那一列：汇丰 3 月底 HK$60,000 到今天 0.93 → 0.94，再加 3 月开始那天 HK$50,000 到月底 0.92 → 0.93
    assert h["base"]["fx"] == d("1100.00")


def test_report_api(tmp_path):
    client = TestClient(create_app(testdb(tmp_path / "t.db"), static_dir=None), base_url="http://127.0.0.1:8100")
    r = client.get("/api/report?base=USD")
    assert r.status_code == 200 and r.json()["base"] == "USD" and r.json()["months"] == []
    assert client.get("/api/report?base=EUR").status_code == 422
