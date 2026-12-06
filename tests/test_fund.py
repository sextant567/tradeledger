"""定投买场外基金（方案第 7 节「场外基金」）：扣的钱按单位净值换成份额、确认日、暂停申购的日子不扣，净值和申购状态从天天基金取。
基金代码、名称、净值都是编的。"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest

from tradeledger import calc, db, dca, market, monthly

from .conftest import add, fake_rates, price
from .test_dca import HOLIDAYS_2026, JSON, app, auto, daily_plan, put_holidays  # noqa: F401（app 是夹具）

CODE = "100001"
SYM = "100001.OF"
NAME = "某某纳斯达克100指数(QDII)C"
TODAY = date(2026, 12, 5)  # 周六
# 11-23 起每个交易日扣 200；11-26（美股感恩节）基金暂停申购；12-04 的净值还没出
NAVS = {"2026-11-23": "1.8765", "2026-11-24": "1.8811", "2026-11-25": "1.8702", "2026-11-26": "1.8705", "2026-11-27": "1.9123",
        "2026-11-30": "1.9301", "2026-12-01": "1.9555", "2026-12-02": "1.9452", "2026-12-03": "1.9611"}


def shares(amount: str, nav: str) -> Decimal:
    return (Decimal(amount) / Decimal(nav)).quantize(Decimal("0.01"), ROUND_HALF_UP)


@pytest.fixture
def fund(conn):
    put_holidays(conn, 2026, HOLIDAYS_2026)
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-11-01", amount="50000", is_opening=True)
    nf = add(conn, "accounts", name="南方基金", region="cn", kind="fund", method="balance")["id"]
    plan = add(conn, "dca_plans", account_id=nf, name="纳指", symbol=CODE, amount="200", currency="CNY", from_account=cmb,
               freq="daily", start_on="2026-11-23")["id"]
    for d, nav in NAVS.items():
        price(conn, d, SYM, "CNY", nav)
    conn.execute("INSERT INTO fund_status (symbol, on_date, status) VALUES (%s, '2026-11-26', '暂停申购')", (SYM,))
    conn.execute("INSERT INTO symbol_profiles (symbol, type, name) VALUES (%s, 'fund', %s)", (SYM, NAME))
    dca.sync(conn, TODAY)
    return {"cmb": cmb, "nf": nf, "plan": plan}


def test_debits_become_shares_at_that_days_nav(conn, fund):
    """每天扣的 200 按那天的单位净值换成份额（四舍五入到 0.01 份）；还没出净值的（12-04）留在现金里。
    账户净值 = 份额 × 最新的单位净值 + 现金，净投入是扣的钱，浮动盈亏按成本（扣的钱）算。"""
    moves = {m["on_date"] for m in db.rows(conn, "SELECT on_date FROM moves WHERE dca_plan_id = %s", (fund["plan"],))}
    assert "2026-11-26" not in moves and len(moves) == 9  # 暂停申购那天不扣
    bought = [d for d in NAVS if d in moves]
    total = sum(shares("200", NAVS[d]) for d in bought)
    s = calc.build_summary(db.load_all(conn), TODAY)
    a = next(x for x in s["accounts"] if x["id"] == fund["nf"])
    (p,) = a["positions"]
    assert (p["symbol"], p["quantity"], p["price"], p["price_date"]) == (SYM, total, Decimal("1.9611"), date(2026, 12, 3))
    assert (p["fund"], p["code"], p["name"]) == (True, CODE, NAME)
    assert p["cost"] == 200 * len(bought) and p["gain"] == total * Decimal("1.9611") - 200 * len(bought)
    # 确认中：QDII 第二个交易日确认，12-03 的 12-07 才确认（12-04 的还没换成份额，不在持仓里）
    assert p["unconfirmed"] == shares("200", NAVS["2026-12-03"])
    (row,) = a["rows"]
    assert (row["cash"], row["invested"], row["value"]) == (200, 1800, total * Decimal("1.9611") + 200)
    assert a["has_holdings"] and a["cash_word"] == "现金"
    assert a["trades"] == []  # 定投换的份额不列在交易记录里
    # 确认中的钱不是能花的现金：总览的现金只有招行的
    cmb = next(x for x in s["accounts"] if x["id"] == fund["cmb"])["rows"][0]["value"]
    assert s["cash"]["amount"] == cmb


def test_plan_lists_every_day_with_nav_shares_and_confirm_date(conn, fund):
    """扣款明细从计划开始那天列起：扣了的写单位净值、确认份额、确认日；还没出净值的写预计确认日；暂停申购的那天也列上。"""
    s = calc.build_summary(db.load_all(conn), TODAY)
    p = next(x for x in s["dca_plans"] if x["id"] == fund["plan"])
    days = {d["date"].isoformat(): d for d in p["days"] if d["date"] <= TODAY}
    assert days["2026-11-26"]["status"] == "suspended"
    d = days["2026-12-02"]
    assert (d["status"], d["nav_date"], d["nav"], d["shares"], d["confirm_on"], d["confirmed"]) == \
        ("done", date(2026, 12, 2), Decimal("1.9452"), shares("200", "1.9452"), date(2026, 12, 4), True)
    assert (days["2026-12-03"]["confirm_on"], days["2026-12-03"]["confirmed"]) == (date(2026, 12, 7), False)
    d = days["2026-12-04"]
    assert (d["status"], d["nav"], d["shares"], d["confirm_on"], d["confirmed"]) == ("done", None, None, date(2026, 12, 8), False)
    f = p["fund"]
    confirmed = [k for k in NAVS if k <= "2026-12-02" and k != "2026-11-26"]
    assert (f["code"], f["name"], f["lag"], f["nav"], f["nav_date"]) == (CODE, NAME, 2, Decimal("1.9611"), date(2026, 12, 3))
    assert f["confirmed_count"] == len(confirmed) == 7
    assert f["confirmed_shares"] == sum(shares("200", NAVS[k]) for k in confirmed)
    assert (f["waiting_count"], f["waiting_amount"], f["cost"]) == (2, 400, 1600)
    assert f["avg_cost"] == f["cost"] / f["shares"]
    # 这个月的计数不算暂停申购的日子
    assert p["month_done_days"] == 4


def test_not_a_fund_plan(conn):
    """券商里定投的、没写代码的、代码不是 6 位数字的，照旧：扣的钱就是余额，不换成份额，也不去天天基金取。"""
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    broker = add(conn, "accounts", name="某券商", region="cn", kind="broker", method="balance")["id"]
    nf = add(conn, "accounts", name="基金", region="cn", kind="fund", method="balance")["id"]
    for acct, sym in ((broker, CODE), (nf, None), (nf, "510300.SS")):
        p = add(conn, "dca_plans", account_id=acct, name="x", symbol=sym, amount="100", currency="CNY", from_account=cmb,
                freq="monthly", day=8, start_on="2026-11-01")["id"]
        add(conn, "moves", on_date="2026-11-09", from_account=cmb, from_currency="CNY", from_amount="100", to_account=acct,
            to_currency="CNY", to_amount="100", dca_plan_id=p, dca_due="2026-11-08")
    price(conn, "2026-11-09", SYM, "CNY", "1.5")
    data = db.load_all(conn)
    assert calc.index(data)["fund_buys"] == []
    assert SYM not in calc.symbols_in_use(data, TODAY)
    assert calc.fund_code("100001.of") == SYM and calc.fund_code(" 100001 ") == SYM and calc.fund_code("10001") is None


def test_monthly_plan_buys_at_next_nav(conn):
    """按月扣的：扣款那天是周末的，按下一个有净值的日子换；单改过金额的照改的换。"""
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    nf = add(conn, "accounts", name="基金", region="cn", kind="fund", method="balance")["id"]
    p = add(conn, "dca_plans", account_id=nf, name="x", symbol=CODE, amount="500", currency="CNY", from_account=cmb,
            freq="monthly", day=8, start_on="2026-11-01")["id"]
    add(conn, "moves", on_date="2026-11-08", from_account=cmb, from_currency="CNY", from_amount="480", to_account=nf,
        to_currency="CNY", to_amount="480", dca_plan_id=p, dca_due="2026-11-08")  # 周日
    price(conn, "2026-11-06", SYM, "CNY", "1.40")
    price(conn, "2026-11-09", SYM, "CNY", "1.50")
    (b,) = calc.index(db.load_all(conn))["fund_buys"]
    assert (b["on_date"], b["quantity"], b["amount"], b["nav"]) == ("2026-11-09", "320.00", "480", Decimal("1.50"))


def test_monthly_detail_calls_it_a_subscription(conn, fund):
    """报表里点开账户的明细：定投换成份额写「申购」，从哪来是自动入账。"""
    r = monthly.account_detail(db.load_all(conn), TODAY, "2026-12", fund["nf"], "CNY")
    buys = [x for x in r["rows"] if x["what"].startswith("申购")]
    assert {x["what"] for x in buys} == {f"申购 {CODE} {shares('200', NAVS[d])} 份" for d in ("2026-12-01", "2026-12-02", "2026-12-03")}
    assert {x["source"] for x in buys} == {"自动入账"}


def fake_fund(navs: dict[str, str], status: dict[str, str], fund_name: str | None = NAME):
    calls = []

    def fetch(symbol, start, end, name=False):
        calls.append((symbol, start, end, name))
        if symbol != SYM:
            raise market.Empty("天天基金没有这只基金")
        bars = [(date.fromisoformat(d), Decimal(v)) for d, v in navs.items() if start <= date.fromisoformat(d) <= end]
        out = {"currency": "CNY", "bars": bars, "price": None, "price_date": None,
               "status": {date.fromisoformat(d): v for d, v in status.items() if start <= date.fromisoformat(d) <= end}}
        if name:
            out["name"] = fund_name
        return out

    fetch.calls = calls
    return fetch


def test_refresh_fetches_nav_and_suspensions(conn):
    """取的时候：场外基金去天天基金取（不问 Yahoo），从计划开始那天往前 7 天取；单位净值存进 prices，暂停申购的日子存起来，
    自动入账的那天删掉；名称只问一次。取不到的写 6 位代码。"""
    put_holidays(conn, 2026, HOLIDAYS_2026)
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    nf = add(conn, "accounts", name="南方基金", region="cn", kind="fund", method="balance")["id"]
    plan = add(conn, "dca_plans", account_id=nf, name="纳指", symbol=CODE, amount="200", currency="CNY", from_account=cmb,
               freq="daily", start_on="2026-11-23")["id"]
    dca.sync(conn, date(2026, 11, 27))
    assert "2026-11-26" in {m["dca_due"] for m in db.rows(conn, "SELECT dca_due FROM moves WHERE dca_plan_id = %s", (plan,))}
    navs = {d: v for d, v in NAVS.items() if d <= "2026-11-26"}
    yahoo = []
    fetch = fake_fund(navs, {d: ("暂停申购" if d == "2026-11-26" else "限制大额申购") for d in navs})
    r = market.refresh(conn, date(2026, 11, 27), fetch=lambda *a: yahoo.append(a) or {"currency": "CNY", "bars": [], "price": 1, "price_date": date(2026, 11, 27)},
                       pause=0, fetch_rates=fake_rates(), fetch_fund=fetch)
    assert SYM in r["ok"] and all(a[0] != SYM for a in yahoo)
    assert fetch.calls == [(SYM, date(2026, 11, 16), date(2026, 11, 27), True)]
    assert db.rows(conn, "SELECT on_date, close, currency FROM prices WHERE symbol = %s ORDER BY on_date", (SYM,))[0] == \
        {"on_date": "2026-11-23", "close": "1.8765", "currency": "CNY"}
    assert db.rows(conn, "SELECT on_date, status FROM fund_status") == [{"on_date": "2026-11-26", "status": "暂停申购"}]
    assert db.rows(conn, "SELECT name FROM symbol_profiles WHERE symbol = %s", (SYM,)) == [{"name": NAME}]
    assert "2026-11-26" not in {m["dca_due"] for m in db.rows(conn, "SELECT dca_due FROM moves WHERE dca_plan_id = %s", (plan,))}

    # 第二次：名称有了不再问；后来又说那天没暂停（天天基金改了）：暂停的日子删掉，那天又记上
    fetch = fake_fund(navs, {d: "限制大额申购" for d in navs})
    market.refresh(conn, date(2026, 11, 27), fetch=lambda *a: {"currency": "CNY", "bars": [], "price": 1, "price_date": date(2026, 11, 27)},
                   pause=0, fetch_rates=fake_rates(), fetch_fund=fetch)
    assert fetch.calls[0][3] is False
    assert db.rows(conn, "SELECT * FROM fund_status") == []
    assert "2026-11-26" in {m["dca_due"] for m in db.rows(conn, "SELECT dca_due FROM moves WHERE dca_plan_id = %s", (plan,))}

    conn.execute("UPDATE dca_plans SET symbol = '100002' WHERE id = %s", (plan,))
    r = market.refresh(conn, date(2026, 11, 27), fetch=lambda *a: {"currency": "CNY", "bars": [], "price": 1, "price_date": date(2026, 11, 27)},
                       pause=0, fetch_rates=fake_rates(), fetch_fund=fetch)
    assert "100002：天天基金没有这只基金" in r["errors"]


def test_parse_fund_pages():
    """天天基金历史净值的一页：单位净值、申购状态；没公布净值的那天跳过；代码不对（FundType 空的）当没给数据。"""
    page = {"Data": {"LSJZList": [
        {"FSRQ": "2026-11-27", "DWJZ": "1.9123", "LJJZ": "1.9123", "SGZT": "限制大额申购", "SHZT": "开放赎回"},
        {"FSRQ": "2026-11-26", "DWJZ": "1.8705", "LJJZ": "1.8705", "SGZT": "暂停申购", "SHZT": "暂停赎回"},
        {"FSRQ": "2026-11-25", "DWJZ": "", "SGZT": "开放申购"}], "FundType": "007"}, "ErrCode": 0, "TotalCount": 3}
    got = market.parse_fund_page(page)
    assert got == {"rows": [(date(2026, 11, 27), Decimal("1.9123"), "限制大额申购"), (date(2026, 11, 26), Decimal("1.8705"), "暂停申购")],
                   "total": 3}
    assert market.parse_fund_page({"Data": {"LSJZList": [], "FundType": "007"}, "ErrCode": 0, "TotalCount": 0}) == {"rows": [], "total": 0}
    with pytest.raises(market.Empty):
        market.parse_fund_page({"Data": {"LSJZList": [], "FundType": ""}, "ErrCode": 0, "TotalCount": 0})
    found = {"Datas": [{"CODE": CODE, "NAME": "某某债", "CATEGORYDESC": "债券"}, {"CODE": CODE, "NAME": NAME, "CATEGORYDESC": "基金"}]}
    assert market.parse_fund_name(found, CODE) == NAME and market.parse_fund_name({"Datas": []}, CODE) is None


def test_confirm_lag_and_trading_days():
    assert calc.fund_confirm_lag(NAME) == 2 and calc.fund_confirm_lag("某某沪深300联接A") == 1 and calc.fund_confirm_lag(None) == 1
    cal = calc.TradingDays({2026: {date(2026, 10, d) for d in range(1, 8)}})
    assert cal.cn_after(date(2026, 9, 30), 1) == date(2026, 10, 8)  # 国庆
    assert cal.cn_after(date(2026, 12, 3), 2) == date(2026, 12, 7)  # 跨周末


def test_refusals_name_the_dialog_to_use(app):
    """每个交易日扣的流水不能删、不用点「确认扣款」：拦下来的话叫你去点的按钮，买场外基金的是「扣款明细」，别的还是「未扣款日」。"""
    client, c, today, cmb, nf = app
    for symbol, button in ((CODE, "扣款明细"), (None, "未扣款日")):
        plan = daily_plan(client, cmb, nf, symbol=symbol)
        client.get("/api/summary")  # 打开页面时记到今天
        mid = auto(c, plan["id"])["2026-10-12"]["id"]
        r = client.delete(f"/api/moves/{mid}", headers=JSON)
        assert r.status_code == 422 and f"「{button}」" in r.json()["detail"]
        r = client.post(f"/api/dca_plans/{plan['id']}/confirm", json={"due": "2026-10-13"})
        assert r.status_code == 422 and f"「{button}」" in r.json()["detail"]
