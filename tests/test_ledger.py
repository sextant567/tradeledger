"""算好的账（方案第 29 节）：入库时算好存着的（每月的账、今天的账户），读出来和现算的一样（页面、对话、飞书）；改了哪张表、换了一天都跟着补算。数都是编的。"""

import json
from datetime import date, datetime, time
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from tests.pgtest import testdb
from tradeledger import calc, chat, db, feishu, invest, ledger, monthly, weekly
from tradeledger.journal import pipeline
from tradeledger.server import create_app

from .conftest import add, journal_read, price, rate

TODAY = date(2026, 11, 10)
BASES = ("CNY", "USD", "HKD")


def diffs(a, b, path="", out=None) -> list:
    """两份不一样的地方；金额差 1e-9 以内算一样（折算的路数不同，小数点后二十几位会差一点）。"""
    out = [] if out is None else out
    if isinstance(a, (Decimal, float)) or isinstance(b, (Decimal, float)):
        if not (isinstance(a, (Decimal, float, int)) and isinstance(b, (Decimal, float, int))
                and abs(Decimal(str(a)) - Decimal(str(b))) <= Decimal("1e-9")):
            out.append((path, a, b))
    elif isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            out.append((path, "keys", sorted(map(str, set(a) ^ set(b)))))
        for k in set(a) & set(b):
            diffs(a[k], b[k], f"{path}.{k}", out)
    elif isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b):
            out.append((path, "len", len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            diffs(x, y, f"{path}[{i}]", out)
    elif a != b:
        out.append((path, a, b))
    return out


def pages(data, today, b, report, past=None, states=None, spend=None, hist=None) -> dict:
    """读算好的那几页：「每月」、总览的走势、总览的卡片和资产构成、今年投资收益率。"""
    at = datetime.combine(today, time(9), calc.BJ)
    s = calc.build_summary(data, today, at, base=b, trend=False, states=states, hist=hist)
    return {"monthly": report, "trend": calc.summary_trend(data, today, b, past, states),
            "summary": monthly.add_to_summary(s, data, today, None if spend else report, states, spend),
            "invest": invest.build(data, today, b, report)}


def live(conn, today=TODAY) -> dict:
    """现算的，三种本位币。"""
    data = db.load_all(conn)
    return {b: pages(data, today, b, monthly.build_monthly(data, today, b)) for b in BASES}


def same(conn, today=TODAY) -> dict:
    """补算以后读表的和现算的一样，改了没算的清空了；存着的今天的账户和 calc.account_state 一模一样（金额的位数、元组都一样），
    存着的平时的花销和拿读出来的整份每月算的一模一样。读表的那份汇率只读最近的（db.load_all 的 recent）：
    按更早的日子查了的报 calc.PastRate（补算时该存的没存）。"""
    got = {b: (ledger.load_monthly(conn, today, b), ledger.trend_past(conn, today, b), ledger.load_spend(conn, today, b),
               ledger.load_past(conn, today, b, "fx")) for b in BASES}
    states = ledger.load_states(conn, today)
    assert dirty(conn) == []
    data = db.load_all(conn)
    ix, market = calc.index(data), calc.Market(data["rates"], data["prices"])
    assert {aid: repr(st) for aid, st in states.items()} == {a["id"]: repr(calc.account_state(a, ix, market, today)) for a in data["accounts"]}
    recent = db.load_all(conn, today)
    assert not data["rates"] or len(recent["rates"]) < len(data["rates"])  # 真的少读了
    now = live(conn, today)
    for b in BASES:
        assert got[b][2] == monthly.usual_spend(got[b][0])
        assert diffs(pages(recent, today, b, got[b][0], got[b][1], states, got[b][2], got[b][3]), now[b], b) == []
    return now


def dirty(conn) -> list:
    return [r[0] for r in conn.execute("SELECT from_day::text FROM ledger_dirty ORDER BY from_day").fetchall()]


def world(conn) -> dict:
    """6 月底开始记的几个账户：内地银行（发工资、还车贷）、香港券商（手记的余额、持仓、买卖）、嘉信（交易日志的净值），
    港币汇率从 6 月底有，美元的、AAPL 的价格从 7 月底才有（更早的日子往后找）。"""
    for d, usd, hkd in (("2026-06-30", None, "0.91"), ("2026-07-31", "7.15", "0.912"), ("2026-08-31", "7.2", "0.92"),
                        ("2026-09-30", "7.1", "0.91"), ("2026-10-31", "7.05", "0.905")):
        if usd:
            rate(conn, d, "USD", usd)
        rate(conn, d, "HKD", hkd)
    for d, close in (("2026-07-31", "104"), ("2026-08-31", "98"), ("2026-09-30", "110"), ("2026-10-31", "120")):
        price(conn, d, "AAPL", "USD", close)
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")["id"]
    add(conn, "balances", account_id=cmb, currency="CNY", on_date="2026-06-30", amount="80000", is_opening=True)
    for d, amt in (("2026-07-31", "76000"), ("2026-08-31", "72000"), ("2026-09-30", "62000"), ("2026-10-31", "58000")):
        add(conn, "balances", account_id=cmb, currency="CNY", on_date=d, amount=amt)
    for d in ("2026-07-15", "2026-08-15", "2026-09-15", "2026-10-15"):
        add(conn, "moves", on_date=d, from_account=None, from_currency="CNY", from_amount="15000", to_account=cmb,
            to_currency="CNY", to_amount="15000", income_name="工资")
    futu = add(conn, "accounts", name="富途", region="hk", kind="broker", method="balance")["id"]
    add(conn, "balances", account_id=futu, currency="USD", on_date="2026-06-30", amount="2000", is_opening=True)
    add(conn, "positions", account_id=futu, on_date="2026-06-30", symbol="AAPL", quantity="10", avg_cost="100")
    add(conn, "trades", account_id=futu, on_date="2026-08-10", symbol="AAPL", side="buy", quantity="5", amount="520", currency="USD")
    # 9 月底汇出、10 月初到：月底在途
    move = add(conn, "moves", on_date="2026-09-29", from_account=cmb, from_currency="CNY", from_amount="7100", to_account=futu,
               to_currency="USD", to_amount="1000", arrived_on="2026-10-02")["id"]
    for d, amt in (("2026-08-31", "1480"), ("2026-10-31", "2480")):
        add(conn, "balances", account_id=futu, currency="USD", on_date=d, amount=amt)
    # 汇丰 8 月底才第一次记持仓；港币一直没填过，7 月转进来的港币那以前算不清，不算
    hsbc = add(conn, "accounts", name="汇丰", region="hk", kind="broker", method="balance")["id"]
    add(conn, "balances", account_id=hsbc, currency="USD", on_date="2026-06-30", amount="1000", is_opening=True)
    add(conn, "moves", on_date="2026-07-15", from_account=None, from_currency="HKD", from_amount="5000", to_account=hsbc,
        to_currency="HKD", to_amount="5000")
    add(conn, "positions", account_id=hsbc, on_date="2026-08-31", symbol="AAPL", quantity="1", avg_cost="98")
    schwab = db.journal_account(conn)["id"]
    for d, equity in (("2026-06-30", "10000"), ("2026-07-31", "10400"), ("2026-08-31", "10200"), ("2026-09-30", "11000")):
        journal_read(conn, d, equity, "10000")
    journal_read(conn, "2026-10-31", "11800", "10500")
    conn.execute("INSERT INTO journal_cache (account_id, part, built_at, body) VALUES (%s, 'ledger', 'x', %s)", (schwab, json.dumps({"days": [
        {"date": "2026-08-20", "moves": [["NVDA", 150.0]], "income": [["dividend", "NVDA", 10.0]], "fees": 0.0, "realized": 0.0},
        {"date": "2026-10-20", "moves": [["NVDA", 290.0]], "income": [], "fees": 0.0, "realized": 0.0}]})))
    # 10-30 从富途转到嘉信，券商的记录还没导进来：10 月底算在嘉信等着记的
    to_schwab = add(conn, "moves", on_date="2026-10-30", from_account=futu, from_currency="USD", from_amount="500", to_account=schwab,
                    to_currency="USD", to_amount="500", arrived_on="2026-10-30")["id"]
    db.set_setting(conn, pipeline.CHECK_FROM, "2026-09-01")
    loan = add(conn, "loans", name="车贷", currency="CNY", principal="100000", annual_rate_pct="3.6", months=12,
               first_due="2026-02-15", method="annuity", account_id=cmb)["id"]
    for period, d in ((6, "2026-07-15"), (7, "2026-08-15"), (8, "2026-09-15"), (9, "2026-10-15")):
        add(conn, "loan_payments", loan_id=loan, period=period, paid_on=d, amount="8496.73", kind="scheduled")
    # 基金账户每月从招行定投一只场外基金（编的代码）：扣的钱按那天的单位净值换成份额，10-15 的净值还没取到
    nf = add(conn, "accounts", name="南方基金", region="cn", kind="fund", method="balance")["id"]
    plan = add(conn, "dca_plans", account_id=nf, name="纳指", symbol="100001", amount="1000", currency="CNY", from_account=cmb,
               freq="monthly", day=15, start_on="2026-07-01")["id"]
    for d, nav in (("2026-07-15", "1.25"), ("2026-08-15", "1.2"), ("2026-09-15", "1.31"), ("2026-10-15", None)):
        add(conn, "moves", on_date=d, from_account=cmb, from_currency="CNY", from_amount="1000", to_account=nf, to_currency="CNY",
            to_amount="1000", dca_plan_id=plan, dca_due=d)
        if nav:
            price(conn, d, "100001.OF", "CNY", nav)
    price(conn, "2026-10-30", "100001.OF", "CNY", "1.36")
    return {"cmb": cmb, "futu": futu, "hsbc": hsbc, "schwab": schwab, "loan": loan, "move": move, "to_schwab": to_schwab,
            "nf": nf, "plan": plan}


def flow(conn, schwab, day, amount):
    conn.execute("INSERT INTO cash_flows (id, account_id, flow_date, action, symbol, description, amount, source, imported_at) "
                 "VALUES (%s, %s, %s, 'MoneyLink Transfer', '', '', %s, 'test', '2026-11-03')", (f"f{day}", schwab, day, amount))


# 改的都是以前的月份；每一样改了以后现算的都不一样了，补算完读表的要跟上
EDITS = {
    "加一笔流水": lambda c, w: add(c, "moves", on_date="2026-08-20", from_account=w["cmb"], from_currency="CNY", from_amount="7200",
                                to_account=w["futu"], to_currency="USD", to_amount="1000"),
    "流水挪早两个月": lambda c, w: c.execute("UPDATE moves SET on_date = '2026-07-29', arrived_on = '2026-07-30' WHERE id = %s", (w["move"],)),
    "删一笔流水": lambda c, w: c.execute("DELETE FROM moves WHERE id = %s", (w["move"],)),
    "改月底余额": lambda c, w: c.execute("UPDATE balances SET amount = '70000' WHERE account_id = %s AND on_date = '2026-08-31'", (w["cmb"],)),
    "开始记的日子挪早": lambda c, w: c.execute("UPDATE balances SET on_date = '2026-05-31' WHERE account_id = %s AND is_opening = 1", (w["cmb"],)),
    "改持仓": lambda c, w: c.execute("UPDATE positions SET quantity = '20' WHERE account_id = %s", (w["futu"],)),
    "补一笔买卖": lambda c, w: add(c, "trades", account_id=w["futu"], on_date="2026-07-20", symbol="AAPL", side="sell", quantity="2",
                                amount="208", currency="USD"),
    # 下面两样改的是 10 月、8 月的，变的是更早的月份：触发器记的那天不够早，要比 ledger_state 存的（ledger.moved_from）
    "银行第一次记持仓": lambda c, w: add(c, "positions", account_id=w["cmb"], on_date="2026-10-31", symbol="AAPL", quantity="1",
                                     avg_cost="120"),  # 有持仓的分现金和持仓两块，每个月都变
    "买卖比第一次记持仓早": lambda c, w: add(c, "trades", account_id=w["hsbc"], on_date="2026-08-05", symbol="AAPL", side="buy",
                                       quantity="1", amount="100", currency="USD"),  # 没填过的港币从头算，7 月的也算
    "提前还款": lambda c, w: add(c, "loan_payments", loan_id=w["loan"], paid_on="2026-08-20", amount="5000", kind="prepay", recalc="shorten"),
    "改贷款利率": lambda c, w: c.execute("UPDATE loans SET annual_rate_pct = '4.2' WHERE id = %s", (w["loan"],)),
    "改中间的汇率": lambda c, w: rate(c, "2026-09-30", "USD", "7.3"),
    "美元有了更早的汇率": lambda c, w: rate(c, "2026-07-10", "USD", "7.0"),  # 6 月底的美元按它折，不是 7 月底的
    "AAPL 有了更早的价格": lambda c, w: price(c, "2026-07-15", "AAPL", "USD", "90"),
    "嘉信补了更早的净值": lambda c, w: journal_read(c, "2026-05-29", "9500", "9500"),  # 从 5 月底开始记
    "嘉信改以前的净值": lambda c, w: c.execute("UPDATE account_snapshots SET equity = 9800 WHERE account_id = %s AND day = '2026-07-31'", (w["schwab"],)),
    "交易日志的明细变了": lambda c, w: c.execute(
        "UPDATE journal_cache SET body = %s WHERE part = 'ledger'",
        (json.dumps({"days": [{"date": "2026-08-20", "moves": [["NVDA", 120.0]], "income": [["dividend", "NVDA", 10.0]], "fees": 0.0, "realized": 0.0},
                              {"date": "2026-10-20", "moves": [["NVDA", 290.0]], "income": [], "fees": 0.0, "realized": 0.0}]}),)),
    "券商记录有了那笔转账": lambda c, w: flow(c, w["schwab"], "2026-10-29", "500"),  # 对上 10-30 的转账，10 月底不再等
    "账户换类型": lambda c, w: c.execute("UPDATE accounts SET kind = 'fund' WHERE id = %s", (w["cmb"],)),
    "账户销户": lambda c, w: c.execute("UPDATE accounts SET closed_on = '2026-09-30' WHERE id = %s", (w["futu"],)),
    "开始对汇款的日子": lambda c, w: db.set_setting(c, pipeline.CHECK_FROM, "2026-11-01"),
    # 定投买的场外基金：出了那天的净值，扣的钱才换成份额；计划去掉代码，以前扣的都不再换（定投计划改了从计划开始那天算）
    "基金出了那天的净值": lambda c, w: price(c, "2026-10-15", "100001.OF", "CNY", "1.33"),
    "定投计划去掉基金代码": lambda c, w: c.execute("UPDATE dca_plans SET symbol = NULL WHERE id = %s", (w["plan"],)),
    "改账户名": lambda c, w: c.execute("UPDATE accounts SET name = '招商银行' WHERE id = %s", (w["cmb"],)),  # 读的时候取，不用重算
    # 下面两样只变今天的账户：开户日期是期初投入算哪天投的（各账户赚亏的年化），今天的价格是持仓的市值
    "改开户日期": lambda c, w: c.execute("UPDATE accounts SET opened_on = '2025-01-01' WHERE id = %s", (w["futu"],)),
    "今天的价格": lambda c, w: price(c, "2026-11-10", "AAPL", "USD", "130"),
}


@pytest.mark.parametrize("edit", list(EDITS))
def test_after_a_change_the_stored_months_follow(conn, edit):
    w = world(conn)
    before = same(conn)
    EDITS[edit](conn, w)
    assert diffs(live(conn), before) != []  # 改的真的改了数
    after = same(conn)
    assert diffs(after, live(conn)) == []


def test_a_name_change_needs_no_recompute(conn):
    w = world(conn)
    same(conn)
    conn.execute("UPDATE accounts SET name = '招商银行', note = '工资卡' WHERE id = %s", (w["cmb"],))
    conn.execute("UPDATE moves SET note = note")  # 没改的不算
    db.set_setting(conn, "market_refreshed_at", "2026-11-10T09:00:00+08:00")
    assert dirty(conn) == []
    m = ledger.load_monthly(conn, TODAY)
    assert any(a["name"] == "招商银行" for a in m["months"][-1]["accounts"])


def test_trigger_days(conn):
    """记下的最早一天：汇率改中间的从那天，改一串里最早的从头；券商的流水往前 7 天（和转账对上的差几天）；账户、设置从头。"""
    w = world(conn)
    same(conn)
    cases = [
        (lambda: rate(conn, "2026-09-30", "USD", "7.3"), ["2026-09-30"]),
        (lambda: rate(conn, "2026-07-10", "USD", "7.0"), ["-infinity"]),
        (lambda: price(conn, "2026-09-30", "AAPL", "USD", "111"), ["2026-09-30"]),
        (lambda: flow(conn, w["schwab"], "2026-11-02", "500"), ["2026-10-26"]),
        (lambda: conn.execute("UPDATE moves SET on_date = '2026-08-29' WHERE id = %s", (w["move"],)), ["2026-08-29"]),
        (lambda: conn.execute("UPDATE moves SET on_date = '2026-09-29' WHERE id = %s", (w["move"],)), ["2026-08-29"]),  # 改以前的那天也算
        (lambda: conn.execute("UPDATE accounts SET tags = '[\"archived\"]' WHERE id = %s", (w["futu"],)), ["-infinity"]),
        (lambda: conn.execute("UPDATE accounts SET opened_on = '2025-01-01' WHERE id = %s", (w["futu"],)), ["-infinity"]),
        (lambda: db.set_setting(conn, "chat_model", "x"), []),
        (lambda: db.set_setting(conn, pipeline.CHECK_FROM, "2026-10-01"), ["-infinity"]),
    ]
    for change, want in cases:
        change()
        assert dirty(conn) == want
        same(conn)


def test_one_transaction_keeps_its_earliest_day(conn):
    w = world(conn)
    same(conn)
    with conn.transaction():
        add(conn, "moves", on_date="2026-10-05", from_account=w["cmb"], from_currency="CNY", from_amount="100", to_account=None,
            to_currency="CNY", to_amount="100")
        add(conn, "moves", on_date="2026-08-05", from_account=w["cmb"], from_currency="CNY", from_amount="100", to_account=None,
            to_currency="CNY", to_amount="100")
    assert dirty(conn) == ["2026-08-05"]
    same(conn)


def test_new_day_new_month_and_back(conn):
    world(conn)
    same(conn, TODAY)
    same(conn, date(2026, 11, 11))
    same(conn, date(2026, 12, 2))  # 11 月从「算到今天」变成整月，12 月是新的一个月
    same(conn, TODAY)  # 往回调了日子：12 月不要了，11 月又只算到今天
    assert conn.execute("SELECT max(month) FROM ledger_months").fetchone()[0] == date(2026, 11, 1)


def test_starts_from_nothing_and_from_a_wiped_table(conn):
    w = world(conn)
    same(conn)
    assert all(ledger.load_spend(conn, TODAY, b)[0] for b in BASES)  # 有 4 个整月：平时的花销算得出来
    conn.execute("UPDATE ledger_state SET spend = NULL")  # 刚升到第 10 版：平时的花销没算过，下次补算算上
    assert ledger.refresh(conn, TODAY)
    same(conn)
    # 刚升到第 12 版：存着的月份没有第一个月的月初，升级删了 ledger_state，下次补算从头算
    conn.execute("UPDATE ledger_months SET items_start = NULL")
    conn.execute("DELETE FROM ledger_state")
    start = same(conn)["CNY"]["monthly"]["start"]
    assert start["day"] == date(2026, 6, 30) and start["by_class"]["stock"] > 0 and start["by_class"]["cash"] > 0
    assert ledger.load_monthly(conn, TODAY)["start"] == start
    conn.execute("DELETE FROM ledger_state")  # 表是算出来的：删了从头算
    conn.execute("DELETE FROM account_months")
    same(conn)
    conn.execute("DELETE FROM balances WHERE account_id = %s", (w["cmb"],))
    conn.execute("DELETE FROM moves WHERE to_account = %s OR from_account = %s", (w["cmb"], w["cmb"]))
    conn.execute("DELETE FROM loan_payments")
    conn.execute("DELETE FROM loans")
    same(conn)


def test_in_a_transaction_reads_what_it_just_wrote(conn):
    """在事务里的（对话里几张草稿一起存）现算：刚写的还没进表。"""
    w = world(conn)
    same(conn)
    with conn.transaction():
        add(conn, "moves", on_date="2026-08-20", from_account=w["cmb"], from_currency="CNY", from_amount="7200",
            to_account=w["futu"], to_currency="USD", to_amount="1000")
        assert diffs(ledger.load_monthly(conn, TODAY), monthly.build_monthly(db.load_all(conn), TODAY, "CNY")) == []
        assert ledger.trend_past(conn, TODAY) is None and ledger.load_states(conn, TODAY) is None
        assert not ledger.refresh(conn, TODAY)
    same(conn)


def test_every_table_is_watched_or_has_a_reason(conn):
    """新加的表要想好：「每月」用得上的加触发器，用不上的写在这里为什么。"""
    reason = {
        # 算出来的
        "ledger_dirty": "改了没算的", "ledger_state": "算好的", "ledger_past": "算好的", "ledger_months": "算好的", "account_months": "算好的",
        "account_month_gains": "算好的", "account_month_items": "算好的", "account_states": "算好的", "loan_splits": "算好的",
        "monthly_archive": "存档",
        # 读的时候取的
        "symbol_profiles": "类别读的时候按它定（monthly.Ctx.tags）",
        # 「每月」不用的
        "asset_tags": "资产在哪，只有总览的资产构成用", "cn_holidays": "定投的交易日，扣了的写进 moves",
        "dca_skips": "只是不再提醒", "transfer_links": "汇款配对",
        "fund_status": "暂停申购的日子不扣定投，扣了的写进 moves（dca.sync 跟着删）",
        "executions": "交易日志的原料，算出来的在 account_snapshots、journal_cache", "journal_bars": "交易日志的行情",
        "journal_files": "导入的文件", "symbol_renames": "交易日志的改名，算出来的在 account_snapshots",
        "journal_days": "交易日记", "trade_notes": "交易笔记", "trade_reviews": "交易复盘", "setups": "交易的打法",
        "changes": "修改记录", "chats": "对话", "chat_messages": "对话", "chat_drafts": "对话", "schema_migrations": "迁移",
    }
    tables = conn.execute("""SELECT c.relname, EXISTS (SELECT 1 FROM pg_trigger t WHERE t.tgrelid = c.oid AND t.tgname = 'ledger')
                             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                             WHERE n.nspname = 'public' AND c.relkind = 'r'""").fetchall()
    watched = {t for t, has in tables if has}
    assert {t for t, has in tables if not has} == set(reason)
    assert watched.isdisjoint(reason)


def test_saving_on_the_page_recomputes_after_the_answer(tmp_path, monkeypatch):
    """改东西的请求回了以后接着补算（BackgroundTask），下一个读的不用等。"""
    monkeypatch.setattr(calc, "today_bj", lambda: TODAY)
    dsn = testdb(tmp_path / "t.db")
    client = TestClient(create_app(dsn, static_dir=None), base_url="http://127.0.0.1:8100")
    j = lambda r: (r.raise_for_status(), r.json())[1]  # noqa: E731
    cmb = j(client.post("/api/accounts", json={"name": "招行", "region": "cn", "kind": "bank", "method": "balance"}))
    j(client.post("/api/balances", json={"account_id": cmb["id"], "currency": "CNY", "on_date": "2026-08-31", "amount": "50000",
                                         "is_opening": True}))
    conn = db.connect(dsn)
    assert dirty(conn) == []
    j(client.post("/api/moves", json={"on_date": "2026-09-15", "from_account": None, "from_currency": "CNY", "from_amount": "15000",
                                      "to_account": cmb["id"], "to_currency": "CNY", "to_amount": "15000", "income_name": "工资"}))
    assert dirty(conn) == []
    sep = next(m for m in j(client.get("/api/monthly"))["months"] if m["month"] == "2026-09")
    assert sep["components"]["income"] == 15000
    # 被拒的不补算（也没改什么）
    assert client.post("/api/moves", json={"on_date": "bad"}).status_code >= 400
    same(conn)


# ---------- 对话、飞书（第 3 步） ----------

def asks(w) -> list:
    """对话里看数的工具都调一遍：看数的 get_、问数卡片的 ask_ledger；有的点名一个账户、一个月、一段、换一种货币展示。"""
    out = [(name, {}) for name in chat.LOOKS] + [("ask_ledger", {"topic": t}) for t in chat.TOPICS]
    return out + [("get_holdings", {"account": w["futu"]}), ("get_accounts", {"account": w["hsbc"]}), ("get_month", {"month": "2026-09"}),
                  ("get_month", {"from_month": "2026-07", "to_month": "2026-10"}), ("get_invest", {"period": "12m"}),
                  ("ask_ledger", {"topic": "accounts", "show_in": "USD"}), ("ask_ledger", {"topic": "month", "month": "2026-08"})]


def chat_says(conn, w, data=None) -> dict:
    """每个工具填出来的（三种本位币，页面上折、飞书上不折的都要）：kind、payload、problems。"""
    data = data or db.load_all(conn)
    return {(b, convert, name, json.dumps(args)): (d["kind"], d["payload"], d["problems"])
            for b in BASES for convert in (True, False) for name, args in asks(w)
            for d in [chat.build(data, TODAY, {"id": "c", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}},
                                 lambda *_: {}, base=b, convert=convert, conn=conn)]}


def as_live(m) -> None:
    """读算好的换成现算的（对话、飞书和页面用的是同一个 ledger 模块）。"""
    m.setattr(ledger, "load_monthly", lambda conn, today=None, base="CNY": monthly.build_monthly(db.load_all(conn), today, base))
    m.setattr(ledger, "trend_past", lambda *_a, **_k: None)
    m.setattr(ledger, "load_states", lambda *_a, **_k: None)
    m.setattr(ledger, "load_past", lambda *_a, **_k: None)
    m.setattr(db, "load_all", lambda conn, recent=None, load=db.load_all: load(conn))


def test_chat_and_feishu_read_the_same(conn, monkeypatch):
    """对话里看数、问数，飞书早上推的提醒、休息日的「这周的账户」：读算好的和现算的一样；读的时候一份「每月」都不现算。"""
    w = world(conn)
    EDITS["加一笔流水"](conn, w)
    # 「这周的账户」列常用的：招行、富途（招行 11-15 要还车贷）
    conn.execute("UPDATE accounts SET tags = '[\"frequent\"]' WHERE id = ANY(%s)", ([w["cmb"], w["futu"]],))
    assert dirty(conn)
    spec = {"cn": {"since": "2026-10-01", "end": "2026-11-20"}, "us": None}
    run = lambda: {"chat": chat_says(conn, w), "push": feishu.collect(conn, TODAY, "CNY"),  # noqa: E731
                   "week": weekly.collect(conn, db.load_all(conn), TODAY, spec)}
    ledger.refresh(conn, TODAY)  # 改了没算的先补上（读的时候也会补；这里先补完，下面才好查一份都不现算）
    with monkeypatch.context() as m:
        m.setattr(monthly, "build_monthly", lambda *_a: pytest.fail("读表的时候现算了「每月」"))
        got = run()
    assert dirty(conn) == []
    with monkeypatch.context() as m:
        as_live(m)
        want = run()
    assert diffs(got, want) == []
    # 真填出了数，不是都对不上、都是空的
    assert any(v[1].get("data") for v in got["chat"].values()) and got["push"][1] and got["week"]["rows"]


def test_chat_replacing_a_saved_draft_computes_live(conn):
    """改刚才那张：按存以前的账本查（去掉那张记的），不读连那张一起算好的。"""
    w = world(conn)
    pay = add(conn, "moves", on_date="2026-11-05", from_account=w["cmb"], from_currency="CNY", from_amount="30000", to_account=None,
              to_currency="CNY", to_amount="30000")
    saved = {"id": 7, "kind": "move", "status": "saved", "saved": [{"table": "moves", "id": pay["id"], "op": "insert"}]}
    data = db.load_all(conn)
    x = chat._Fill(data, TODAY, lambda *_: {}, drafts={7: saved}, conn=conn)
    x.replacing(7)
    assert x.target is saved and not x._as_stored
    before = chat._without(data, saved)
    at = datetime.combine(TODAY, time(9), calc.BJ)
    want = monthly.add_to_summary(calc.build_summary(before, TODAY, at), before, TODAY)
    cmb = lambda s: next(a for a in s["accounts"] if a["id"] == w["cmb"])  # noqa: E731
    assert diffs(cmb(x.summary()), cmb(want)) == []
    assert diffs(cmb(x.summary()), cmb(chat._Fill(data, TODAY, lambda *_: {}, conn=conn).summary()))  # 读表的是连那笔一起的


def test_chat_in_a_transaction_reads_what_it_just_wrote(conn):
    """在事务里问数的（几张草稿一起存的时候）现算：这个事务刚写的还没进表。"""
    w = world(conn)
    same(conn)
    with conn.transaction():
        EDITS["加一笔流水"](conn, w)
        data = db.load_all(conn)
        got = chat_says(conn, w, data)
        assert ledger.load_states(conn, TODAY) is None
    with pytest.MonkeyPatch.context() as m:
        as_live(m)
        assert diffs(got, chat_says(conn, w, data)) == []


# ---------- 读页面的汇率只读最近的（第 29 节，按过去的日子折的读补算时算好的） ----------

def test_reading_takes_only_recent_rates(conn):
    """账本里的币种（和能挑的本位币）读上个月 1 号以后的，加每一对在那以前的最后一条；别的币种（外汇交易中心报的瑞士法郎这些）
    只读今天或以前最新的一条。
    读到的那几天查出来和读全部的一样，更早的日子报错，不拿手上最早的一条凑；每天的整串（汇率页签的图）也不给。"""
    for d, usd in (("2026-08-31", "7.2"), ("2026-09-30", "7.1"), ("2026-10-15", "7.08"), ("2026-11-09", "7.05")):
        rate(conn, d, "USD", usd)
    for d, chf in (("2026-09-30", "8.1"), ("2026-11-05", "8.2"), ("2026-11-20", "8.3")):
        rate(conn, d, "CHF", chf, source="cfets")
    data = db.load_all(conn, TODAY)
    assert sorted((r["currency"], r["on_date"]) for r in data["rates"]) == [
        ("CHF", "2026-11-05"), ("CHF", "2026-11-20"), ("USD", "2026-09-30"), ("USD", "2026-10-15"), ("USD", "2026-11-09")]
    assert data["rate_floors"] == {("USD", "CNY"): date(2026, 10, 1), ("CHF", "CNY"): date(2026, 11, 5)}
    recent, full = calc.market_of(data), calc.market_of(db.load_all(conn))
    for cur, d, quote in (("USD", date(2026, 10, 1), "CNY"), ("USD", date(2026, 10, 20), "CNY"), ("USD", TODAY, "CNY"),
                          ("CHF", TODAY, "CNY"), ("CNY", TODAY, "USD"), ("CHF", TODAY, "USD")):
        assert recent.rate_info(cur, d, quote) == full.rate_info(cur, d, quote)
    for cur, d, quote in (("USD", date(2026, 9, 30), "CNY"), ("CNY", date(2026, 9, 30), "USD"), ("CHF", date(2026, 11, 4), "CNY"),
                          ("CHF", date(2026, 11, 4), "USD")):
        with pytest.raises(calc.PastRate):
            recent.rate_info(cur, d, quote)
    with pytest.raises(calc.PastRate):
        recent.history("USD")
    assert [r["date"] for r in calc.rate_history({"rates": db.rate_rows(conn, calc.RATE_PAIRS), "prices": []})[0]["points"]] == [
        date(2026, 8, 31), date(2026, 9, 30), date(2026, 10, 15), date(2026, 11, 9)]


def test_a_missed_past_rate_falls_back_to_all_rates(monkeypatch):
    """补算时该存的没存（读的时候按更早的日子查了）：记一笔，用全部的汇率再算一遍；测试里直接报错，好知道漏了哪里。"""
    calls = []

    def compute(recent):
        calls.append(recent)
        if recent:
            raise calc.PastRate("USD/CNY 只读了 2026-10-01 以后的，查的是 2026-09-30")
        return "全部的汇率算的"
    monkeypatch.delenv("TRADELEDGER_STRICT_RATES")
    assert ledger.recent_first(compute) == "全部的汇率算的" and calls == [True, False]
    monkeypatch.setenv("TRADELEDGER_STRICT_RATES", "1")
    with pytest.raises(calc.PastRate):
        ledger.recent_first(compute)


def test_pages_read_recent_rates_and_match_live(tmp_path, monkeypatch):
    """总览的卡片、走势、今年投资收益率、汇率页签的图：网页上读的（只读最近的汇率，按过去的日子折的读算好的）和读全部现算的一样。"""
    monkeypatch.setattr(calc, "today_bj", lambda: TODAY)
    dsn = testdb(tmp_path / "t.db")
    conn = db.connect(dsn)
    w = world(conn)
    EDITS["加一笔流水"](conn, w)
    conn.execute("UPDATE accounts SET closed_on = '2026-09-30' WHERE id = %s", (w["hsbc"],))  # 销户的按销户那天的汇率折
    client = TestClient(create_app(dsn, static_dir=None), base_url="http://127.0.0.1:8100")
    j = lambda r: (r.raise_for_status(), r.json())[1]  # noqa: E731
    as_json = lambda x: json.loads(json.dumps(calc.plain(x)))  # noqa: E731
    data = db.load_all(conn)
    at = datetime.combine(TODAY, time(9), calc.BJ)
    for b in BASES:
        got = j(client.get("/api/summary", params={"base": b}))
        want = as_json(monthly.add_to_summary(calc.build_summary(data, TODAY, at, base=b, trend=False), data, TODAY))
        assert got["moves"] and any(a["closed"] for a in got["accounts"])
        assert diffs({**got, "now": None}, {**want, "now": None}, b) == []
        assert diffs(j(client.get("/api/trend", params={"base": b})), as_json(calc.summary_trend(data, TODAY, b)), b) == []
        assert diffs(j(client.get("/api/invest", params={"base": b})), as_json(invest.build(data, TODAY, b)), b) == []
    assert j(client.get("/api/rates")) == as_json(calc.rate_history(data))


def test_picked_base_is_stored_others_live(tmp_path, monkeypatch):
    """按过去的日子折的，补算时算好人民币、美元、港币和设置页上挑的那种（12-05 本位币加了欧元这些，每种都算一份不划算）：
    挑了欧元的，网页上读算好的（汇率只读最近的），和读全部现算的一样；没挑的英镑（接口带了 base）读全部的汇率现算，也一样。
    换回人民币以后，下次补算不再算欧元。"""
    monkeypatch.setattr(calc, "today_bj", lambda: TODAY)
    dsn = testdb(tmp_path / "t.db")
    conn = db.connect(dsn)
    w = world(conn)
    # 欧元、英镑和真库一样只有外汇交易中心的（更早的日子用最早的一个）；8 月底那条在上个月 1 号以前
    for d, eur, gbp in (("2026-08-31", "7.9", "9.1"), ("2026-10-28", "7.8", "9.0"), ("2026-11-06", "7.75", "8.95")):
        rate(conn, d, "EUR", eur, source="cfets")
        rate(conn, d, "GBP", gbp, source="cfets")
    client = TestClient(create_app(dsn, static_dir=None), base_url="http://127.0.0.1:8100")
    j = lambda r: (r.raise_for_status(), r.json())[1]  # noqa: E731
    as_json = lambda x: json.loads(json.dumps(calc.plain(x)))  # noqa: E731
    stored = lambda: sorted(r[0] for r in conn.execute("SELECT DISTINCT base FROM ledger_past"))  # noqa: E731
    j(client.get("/api/summary"))
    assert stored() == ["CNY", "HKD", "USD"]
    assert j(client.put("/api/settings/base", json={"base": "EUR"}))["base"] == "EUR"
    data = db.load_all(conn)
    at = datetime.combine(TODAY, time(9), calc.BJ)
    for b, params in (("EUR", {}), ("GBP", {"base": "GBP"})):
        got = j(client.get("/api/summary", params=params))
        want = as_json(monthly.add_to_summary(calc.build_summary(data, TODAY, at, base=b, trend=False), data, TODAY))
        assert got["base"] == b and got["top"]["net_worth"] and not got["missing_rates"]
        assert diffs({**got, "now": None}, {**want, "now": None}, b) == []
        assert diffs(j(client.get("/api/trend", params=params)), as_json(calc.summary_trend(data, TODAY, b)), b) == []
        report = monthly.build_monthly(data, TODAY, b)
        assert diffs(j(client.get("/api/invest", params=params)), as_json(invest.build(data, TODAY, b, report)), b) == []
        assert diffs(j(client.get("/api/monthly", params=params)), as_json(monthly.strip_for_page(report)), b) == []  # 拿掉了一些，放在后面
    assert stored() == ["CNY", "EUR", "HKD", "USD"] and ledger.load_past(conn, TODAY, "GBP") is None
    assert ledger.load_spend(conn, TODAY, "EUR") is not None and ledger.load_spend(conn, TODAY, "GBP") is None
    client.put("/api/settings/base", json={"base": "CNY"})
    EDITS["加一笔流水"](conn, w)
    j(client.get("/api/summary"))
    assert stored() == ["CNY", "HKD", "USD"]
