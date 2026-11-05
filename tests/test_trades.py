"""股票（方案第 5 节「股票」，10-28 定的）：任何账户都能有持仓，银行里的股票也算；买卖时现金和股数一起变；
平均成本、落袋的赚亏；改持仓（和 App 对一下）的成本怎么算；买卖存之前的检查；第 11 版的库升级。数都是编的。"""

import sqlite3
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from tradeledger import db
from tradeledger.server import create_app

from .conftest import add, price, rate, summary


def account(s, aid):
    return next(a for a in s["accounts"] if a["id"] == aid)


def trade(conn, aid, on, symbol, side, qty, amount, currency):
    return add(conn, "trades", account_id=aid, on_date=on, symbol=symbol, side=side, quantity=qty, amount=amount,
               currency=currency)


def test_bank_with_stocks(conn):
    """香港的银行里买了股票：类型还是银行；现值 = 现金 + 持仓的市值，买的钱从现金里减，不算两遍；
    银行不写投入、收益，持仓那一块写赚了多少；现金够付几个月只算内地的账户，香港的银行不算。"""
    rate(conn, "2026-10-01", "USD", "7.1")
    hk = add(conn, "accounts", name="某港银", region="hk", kind="bank")["id"]
    add(conn, "balances", account_id=hk, currency="USD", on_date="2026-10-01", amount="10000", is_opening=True)
    trade(conn, hk, "2026-10-08", "AAPL", "buy", "20", "2005", "USD")
    price(conn, "2026-10-08", "AAPL", "USD", "100")
    price(conn, "2026-10-23", "AAPL", "USD", "120")
    s = summary(conn)
    a = account(s, hk)
    (row,) = a["rows"]
    assert (row["cash"], row["value"]) == (7995, 10395)
    h = row["holdings"]
    assert (h["value"], h["cost"], h["gain"], round(float(h["gain_pct"]), 2)) == (2400, 2005, 395, 19.70)
    (p,) = a["positions"]
    assert (p["symbol"], p["quantity"], p["cost"], p["avg_cost"], p["gain"]) == ("AAPL", 20, 2005, Decimal("100.25"), 395)
    assert a["has_holdings"] and a["cash_word"] == "余额" and a["trades"][0]["status"] == "counted"
    assert s["cash"]["amount"] == 0
    assert s["top"]["assets"] == Decimal("10395") * Decimal("7.1")


def test_average_cost_and_realized(conn):
    """平均成本法：买的成本加上付了多少；卖出按比例转出成本，到手的减转出的成本是落袋的赚亏。券商的投入照旧是转进来的钱。"""
    a = add(conn, "accounts", name="某券商", region="us", kind="broker")["id"]
    add(conn, "balances", account_id=a, currency="USD", on_date="2026-10-01", amount="10000", is_opening=True)
    trade(conn, a, "2026-10-05", "AAPL", "buy", "20", "2005", "USD")
    trade(conn, a, "2026-10-12", "AAPL", "sell", "10", "1195", "USD")
    price(conn, "2026-10-05", "AAPL", "USD", "100")
    price(conn, "2026-10-23", "AAPL", "USD", "120")
    acc = account(summary(conn), a)
    (p,) = acc["positions"]
    assert (p["quantity"], p["cost"], p["value"], p["gain"], p["realized"]) == (10, Decimal("1002.5"), 1200,
                                                                               Decimal("197.5"), Decimal("192.5"))
    sell, buy = acc["trades"]
    assert (sell["side"], sell["realized"], buy["realized"]) == ("sell", Decimal("192.5"), None)
    (row,) = acc["rows"]
    assert (row["cash"], row["value"], row["invested"], row["gain"]) == (9190, 10390, 10000, 390)
    assert acc["cash_word"] == "现金"


def test_positions_snapshot_cost(conn):
    """改持仓（期初、和 App 对一下）：填了平均成本的照填的；没填的，第一次记按那天的收盘价算成本（以前赚的不算），
    多出来的股数按那天的收盘价加成本，少了的按比例减；现金不跟着改持仓变。"""
    a = add(conn, "accounts", name="某券商", region="hk", kind="broker")["id"]
    price(conn, "2026-10-02", "0700.HK", "HKD", "380")
    price(conn, "2026-10-09", "0700.HK", "HKD", "400")
    price(conn, "2026-10-23", "0700.HK", "HKD", "410")

    def pos(today):
        (p,) = account(summary(conn, today), a)["positions"]
        return p["quantity"], p["cost"]

    add(conn, "positions", account_id=a, on_date="2026-10-02", symbol="00700.HK", quantity="200")
    assert pos(date(2026, 10, 5)) == (200, 76000)
    add(conn, "positions", account_id=a, on_date="2026-10-09", symbol="0700.HK", quantity="300")
    assert pos(date(2026, 10, 10)) == (300, 116000)
    add(conn, "positions", account_id=a, on_date="2026-10-12", symbol="0700.HK", quantity="150")
    assert pos(date(2026, 10, 13)) == (150, 58000)
    add(conn, "positions", account_id=a, on_date="2026-10-20", symbol="0700.HK", quantity="150", avg_cost="352.4")
    assert pos(date(2026, 10, 24)) == (150, Decimal("52860.0"))
    assert account(summary(conn), a)["rows"][0]["cash"] is None


def test_trades_follow_cash_between_fills(conn):
    """买卖跟流水一样：两次填余额之间，买的钱从余额里减；填余额那天的买卖算在填的数里；再填余额时和
    「上次填的 + 之间的流水和买卖」比，差的是花销这些。"""
    a = add(conn, "accounts", name="某港银", region="hk", kind="bank")["id"]
    add(conn, "balances", account_id=a, currency="HKD", on_date="2026-10-01", amount="50000", is_opening=True)
    trade(conn, a, "2026-10-01", "2800.HK", "buy", "1000", "25000", "HKD")
    trade(conn, a, "2026-10-10", "2800.HK", "buy", "400", "10100", "HKD")
    price(conn, "2026-10-01", "2800.HK", "HKD", "25")
    assert account(summary(conn), a)["rows"][0]["cash"] == 39900
    add(conn, "balances", account_id=a, currency="HKD", on_date="2026-10-20", amount="39700")
    acc = account(summary(conn), a)
    assert acc["rows"][0]["cash"] == 39700
    check = next(b for b in acc["balances"] if b["on_date"] == "2026-10-20")["check"]
    assert (check["expected"], check["diff"]) == (39900, -200)
    assert {t["on_date"]: t["status"] for t in acc["trades"]} == {"2026-10-01": "in_fill", "2026-10-10": "in_fill"}
    (p,) = acc["positions"]
    assert (p["quantity"], p["cost"]) == (1400, 35100)


def test_trades_before_first_snapshot_keep_all_flows(conn):
    """一开始就记买卖的账户，后来再改持仓对一下：没填过的货币，流水照样全算（不从改持仓那天截断）。"""
    cmb = add(conn, "accounts", name="某银行", region="us", kind="bank")["id"]
    br = add(conn, "accounts", name="某券商", region="us", kind="broker")["id"]
    add(conn, "moves", on_date="2026-10-01", from_account=cmb, from_currency="USD", from_amount="10000",
        to_account=br, to_currency="USD", to_amount="10000")
    trade(conn, br, "2026-10-02", "AAPL", "buy", "20", "2005", "USD")
    add(conn, "positions", account_id=br, on_date="2026-10-15", symbol="AAPL", quantity="20")
    price(conn, "2026-10-02", "AAPL", "USD", "100")
    (row,) = account(summary(conn), br)["rows"]
    assert (row["cash"], row["value"]) == (7995, 9995)


def test_stale_balance_for_banks_even_with_stocks(conn):
    """一个月填一次余额：银行有股票的照样提醒（现金那块要填）；券商的值跟着价格和买卖变，不提醒。"""
    hk = add(conn, "accounts", name="某港银", region="hk", kind="bank")["id"]
    br = add(conn, "accounts", name="某券商", region="hk", kind="broker")["id"]
    for a in (hk, br):
        add(conn, "balances", account_id=a, currency="HKD", on_date="2026-08-01", amount="1000", is_opening=True)
        add(conn, "positions", account_id=a, on_date="2026-08-01", symbol="2800.HK", quantity="100")
    s = summary(conn, date(2026, 10, 24))
    assert account(s, hk)["stale"] and not account(s, br)["stale"]
    assert "某港银的余额 84 天没更新了" in [x["text"] for x in s["alerts"]]


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def test_trade_checks(tmp_path):
    """买卖存之前：代码存成 Yahoo 的写法；卖的不能比那天有的多（改的那一条不算它自己）；取到价格以后币种要一样；
    净值从交易日志算的那条、期货户不记持仓、买卖。"""
    path = tmp_path / "t.db"
    c = TestClient(create_app(path, static_dir=None), base_url="http://127.0.0.1:8100")
    hk = ok(c.post("/api/accounts", json={"name": "某港银", "region": "hk", "kind": "bank"}))["id"]
    buy = {"account_id": hk, "on_date": "2026-10-08", "symbol": "02800.HK", "side": "buy", "quantity": "100",
           "amount": "2500", "currency": "HKD"}
    t = ok(c.post("/api/trades", json=buy))
    assert t["symbol"] == "2800.HK"
    sell = {**buy, "side": "sell", "quantity": "150", "on_date": "2026-10-09"}
    r = c.post("/api/trades", json=sell)
    assert r.status_code == 422 and r.json()["detail"] == "卖的比 2026-10-09 那天有的多：那天2800.HK有 100 股"
    ok(c.put(f"/api/trades/{t['id']}", json={**buy, "quantity": "150", "amount": "3750", "version": t["version"]}))
    s = ok(c.post("/api/trades", json=sell))
    ok(c.put(f"/api/trades/{s['id']}", json={**sell, "amount": "3800", "version": s["version"]}))
    conn = db.connect(path)
    price(conn, "2026-10-08", "2800.HK", "HKD", "25")
    conn.close()
    r = c.post("/api/trades", json={**buy, "currency": "USD"})
    assert r.status_code == 422 and r.json()["detail"] == "2800.HK是用港币买卖的，金额写港币"
    sync = next(a for a in ok(c.get("/api/summary"))["accounts"] if a["method"] == "polaris")["id"]
    for table, body in (("positions", {"account_id": sync, "on_date": "2026-10-08", "symbol": "AAPL", "quantity": "1"}),
                        ("trades", {**buy, "account_id": sync})):
        r = c.post(f"/api/{table}", json=body)
        assert r.status_code == 422 and "交易日志" in r.json()["detail"]
    # 期货户：期货合约不按股票记，赚亏都在权益里，填余额
    fut = ok(c.post("/api/accounts", json={"institution": "amp"}))["id"]
    for table, body in (("positions", {"account_id": fut, "on_date": "2026-10-08", "symbol": "AAPL", "quantity": "1"}),
                        ("trades", {**buy, "account_id": fut, "symbol": "AAPL", "currency": "USD"})):
        r = c.post(f"/api/{table}", json=body)
        assert r.status_code == 422 and r.json()["detail"].startswith("AMP是期货户，不记股票的持仓、买卖")


def test_upgrade_merges_methods_and_fixes_codes(tmp_path):
    """第 11 版的库升级以后：按持仓、按余额都存成 balance；五位的港股代码改成 Yahoo 的四位，.SH 改成 .SS；
    以前的持仓没有平均成本；能记买卖。"""
    path = tmp_path / "v11.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for v, sql in db.MIGRATIONS[:11]:
        old.executescript(sql)
        old.execute("INSERT INTO schema_migrations VALUES (?, 'x')", (v,))
    old.execute("INSERT INTO accounts (id, name, region, kind, method) VALUES (7, '某港银', 'hk', 'bank', 'balance')")
    old.execute("INSERT INTO accounts (id, name, region, kind, method) VALUES (8, '某券商', 'cn', 'broker', 'holdings')")
    for aid, sym in ((7, "02800.HK"), (7, "AAPL"), (8, "510300.SH"), (8, "00005.HK"), (8, "80737.HK")):
        old.execute("INSERT INTO positions (account_id, on_date, symbol, quantity) VALUES (?, '2026-10-25', ?, '100')",
                    (aid, sym))
    old.commit()
    old.close()

    conn = db.connect(path)
    try:
        assert [r["method"] for r in db.rows(conn, "SELECT method FROM accounts ORDER BY id")] == [
            "polaris", "balance", "balance"]
        assert [(r["symbol"], r["avg_cost"]) for r in db.rows(conn, "SELECT * FROM positions ORDER BY id")] == [
            ("2800.HK", None), ("AAPL", None), ("510300.SS", None), ("0005.HK", None), ("80737.HK", None)]
        add(conn, "trades", account_id=7, on_date="2026-10-26", symbol="2800.HK", side="sell", quantity="50",
            amount="1300", currency="HKD")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()
