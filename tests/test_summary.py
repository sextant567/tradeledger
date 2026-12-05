"""总览：提醒、走势、这个月、现金够付几个月（方案第 10 节）。"""

from datetime import date
from decimal import Decimal

from tradeledger import calc, db, monthly

from .conftest import add, page_summary, price, rate, summary

LOAN = {"currency": "CNY", "principal": "100000", "annual_rate_pct": "3.6", "months": 12}


def test_empty_book():
    data = {k: [] for k in db.COLUMNS} | {"rates": [], "prices": [], "journal_reads": [], "settings": {}}
    s = calc.build_summary(data, date(2026, 10, 24))
    assert s["top"]["net_worth"] == 0 and s["alerts"] == []
    assert calc.plain(s)  # 能转成 JSON


def test_alerts(conn):
    car = add(conn, "loans", name="车贷", first_due="2026-01-15", method="annuity", **LOAN)
    add(conn, "loans", name="经营贷", first_due="2025-12-01", method="interest_only", **LOAN)
    bank = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    add(conn, "balances", account_id=bank["id"], currency="CNY", on_date="2026-09-01", amount="20000")
    s = page_summary(conn)
    texts = [a["text"] for a in s["alerts"]]
    # 车贷 1–10 期都过了日期没确认：合成一行待确认。账本只知道没确认、不知道没还，不说逾期；等你点一下的，不上色（docs/ui.md 第 13 节）
    late = next(a for a in s["alerts"] if a.get("loan_id") == car["id"])
    assert (late["text"], late["level"]) == ("车贷 第 1–10 期待确认", "info")
    # 先息后本到期还本是预告（贷款页写着），不提醒
    assert not any("到期还本" in t for t in texts)
    assert not any("没更新" in t for t in texts)  # 很久没填余额不提醒（11-28 拿掉的）
    # 现金 ¥20,000 不够付 3 个月：车贷月供 8,496.73 + 经营贷只算利息 300；记全以后只有 9 月一个整月，花销不算
    assert s["monthly_out"]["loans"] == Decimal("8796.73")
    assert (s["monthly_out"]["spend"], s["monthly_out"]["spend_months"]) == (None, 1)
    # 花销没算出来：不拿月供当每月刚性支出，够付几个月是空的；只按月供算也不够 3 个月，是指标，不提醒
    assert s["monthly_out"]["total"] is None and s["cash"]["months"] is None
    assert s["cash"]["months_max"] == Decimal(20000) / Decimal("8796.73")
    assert not any("个月" in t for t in texts)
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
    s = page_summary(conn)
    assert s["cash"]["amount"] == 29000 + 1000  # 内地银行 ¥30,000 − 花掉的 ¥1,000，券商 ¥5,000 − 买股票的 ¥4,000
    texts = [a["text"] for a in s["alerts"]]
    assert not any("不足 3 个月" in t for t in texts)  # 月供 ¥8,496.73，¥30,000 够付 3 个月
    # 多快能用上（12-05）：随时能用的就是上面「内地的现金」；境外的现金几天能到；股票、基金要卖；期货权益锁住
    tiers = {r["key"]: r["value"] for r in s["assets"]["liquidity"]}
    assert tiers["now"] == s["cash"]["amount"]
    assert tiers["days"] == 10000 * Decimal("0.9") + 2000 * Decimal("7.1") + 1000 * Decimal("7.1")
    assert tiers["sell"] == 20000 + 1000 * 4  # 基金平台的余额、内地券商的股票
    assert tiers["locked"] == 40000
    assert sum(tiers.values()) == s["top"]["assets"]


def test_debt_cost(conn):
    """负债的平均年利率按剩余本金加权（12-05）；剩余利息是还款计划里没确认的期的利息合计，最晚结清是没还清的里最晚一期。"""
    add(conn, "loans", name="消费贷", first_due="2026-11-15", method="annuity", **LOAN)
    add(conn, "loans", name="装修贷", first_due="2026-11-20", method="annuity", **(LOAN | {"principal": "50000", "annual_rate_pct": "4.8"}))
    s = summary(conn)
    top = s["top"]
    assert top["debt"] == 150000
    assert top["debt_rate"] == (100000 * Decimal("0.036") + 50000 * Decimal("0.048")) / 150000 * 100 == 4
    left = sum((p["interest"] for loan in s["loans"] for p in loan["schedule"] if not p["confirmed"]), Decimal(0))
    assert top["debt_interest_left"] == left
    assert 0 < left < 100000 * Decimal("0.036") + 50000 * Decimal("0.048")  # 一年还完，本金越还越少，利息不到一整年的
    assert top["debt_payoff"] == date(2027, 10, 20)  # 装修贷 12 期，第一期 2026-11-20
    for x in db.load_all(conn)["loans"]:
        conn.execute("DELETE FROM loans WHERE id = %s", (x["id"],))
    top = summary(conn)["top"]
    assert top["debt_rate"] is None and top["debt_interest_left"] == 0 and top["debt_payoff"] is None  # 没欠钱的不写


def test_cash_months_count_spending_not_dca(conn):
    """现金够付几个月（12-05 改的）：每月要付的是月供加花销，花销取记全以后最近 6 个整月的中位数（买了大件的那个月不拉高），
    不到 3 个整月的不算；定投能停、钱还是自己的，不算进去。"""
    bank = add(conn, "accounts", name="招行", region="cn", kind="bank")["id"]
    broker = add(conn, "accounts", name="某内地券商", region="cn", kind="broker")["id"]
    add(conn, "balances", account_id=bank, currency="CNY", on_date="2026-06-01", amount="100000")
    for on, amount in (("2026-07-10", "5000"), ("2026-08-10", "50000"), ("2026-09-10", "6000")):
        add(conn, "moves", on_date=on, from_account=bank, from_currency="CNY", from_amount=amount,
            to_account=None, to_currency="CNY", to_amount=amount)
    add(conn, "dca_plans", name="沪深300", account_id=broker, from_account=bank, currency="CNY", amount="2000",
        freq="monthly", day=5, start_on="2026-11-05")
    s = page_summary(conn)
    out = s["monthly_out"]
    assert out["dca"] == 2000
    # 6、7、8、9 月花了 0、5,000、50,000、6,000：中位数 5,500
    assert (out["spend"], out["spend_months"]) == (5500, 4)
    assert out["loans"] == 0 and out["total"] == 5500
    assert s["cash"]["amount"] == 100000 - 61000
    assert s["cash"]["months"] == Decimal(39000) / 5500  # 以前按定投算是 19.5 个月
    # 借的钱进了没记的地方，10 月新记了一大块负债：记全从 10 月起，还没有整月，花销不算
    add(conn, "loans", name="消费贷", first_due="2026-11-15", method="annuity", **LOAN)
    s = page_summary(conn)
    assert (s["monthly_out"]["spend"], s["monthly_out"]["spend_months"]) == (None, 0)
    assert monthly.usual_spend({"full_from": "2026-06", "months": [
        {"month": m, "partial": False, "components": {"spend": -x}} for m, x in (("2026-07", 5000), ("2026-08", 50000))]}) == (None, 2)
    assert s["monthly_out"]["total"] is None and s["cash"]["months"] is None  # 不再只拿月供除
    assert s["cash"]["months_max"] == s["cash"]["amount"] / Decimal("8496.73")


def test_alerts_only_when_funds_fall_short(conn):
    """「这个月」表里有的（这个月的、以前过了日期没确认的）不再写进提醒；3 天内要扣的，扣款账户按流水算够的不提醒，
    不够的写「扣款不足」：3 天内的黄，今天要扣的红（docs/ui.md 第 13 节）。"""
    late = add(conn, "loans", name="消费贷", first_due="2026-09-10", method="annuity", **LOAN)
    bank = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    car = add(conn, "loans", name="车贷", first_due="2026-08-01", method="annuity", account_id=bank["id"], **LOAN)
    for k in (1, 2, 3):
        conn.execute("INSERT INTO loan_payments (loan_id, period, paid_on, amount, kind) VALUES (%s, %s, %s, '8496.73', 'scheduled')",
                     (car["id"], k, f"2026-{7 + k:02d}-01"))
    conn.commit()
    add(conn, "balances", account_id=bank["id"], currency="CNY", on_date="2026-10-02", amount="5000")
    s = summary(conn, date(2026, 10, 30))
    texts = [a["text"] for a in s["alerts"]]
    # 消费贷第 1、2 期过了没确认：在表里，不进提醒
    assert [r["period"] for r in s["this_month"]["loans"] if r["loan_id"] == late["id"]] == [1, 2]
    assert not any("消费贷" in t for t in texts)
    # 车贷第 4 期 11-01 要还，招行只有 ¥5,000：3 天内的黄，总览「本月」表按 short_funds 标那一期
    assert [(a["level"], a["text"]) for a in s["alerts"]] == [("warn", "扣款不足 · 招行人民币 差 ¥3,496.73")]
    assert s["short_funds"][0]["due"] == {f"l{car['id']}-4": date(2026, 11, 1)}
    # 当天还没确认：红
    assert [a["level"] for a in summary(conn, date(2026, 11, 1))["alerts"]] == ["red"]
    # 够扣的不提醒：到期、今天到期本身都不是提醒
    add(conn, "balances", account_id=bank["id"], currency="CNY", on_date="2026-10-29", amount="10000")
    s = summary(conn, date(2026, 10, 30))
    assert s["alerts"] == [] and s["short_funds"] == []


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
