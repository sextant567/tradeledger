"""股票（方案第 5 节「股票」，10-28 定的）：任何账户都能有持仓，银行里的股票也算；买卖时现金和股数一起变；
平均成本、落袋的赚亏；改持仓（和 App 对一下）的成本怎么算；买卖存之前的检查。数都是编的。"""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from tradeledger import db
from tradeledger.server import create_app

from .conftest import add, price, rate, summary
from tests.pgtest import testdb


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


def test_no_reminder_for_balances_not_filled_for_long(conn):
    """很久没填余额不提醒（11-28 拿掉的：余额很少填，多是记流水）；上次更新是填的和之后的流水里最晚的那天。"""
    hk = add(conn, "accounts", name="某港银", region="hk", kind="bank")["id"]
    add(conn, "balances", account_id=hk, currency="HKD", on_date="2026-08-01", amount="1000", is_opening=True)
    add(conn, "moves", on_date="2026-09-15", from_account=None, from_currency="HKD", from_amount="500",
        to_account=hk, to_currency="HKD", to_amount="500")
    s = summary(conn, date(2026, 10, 24))
    a = account(s, hk)
    assert "stale" not in a and (a["filled_on"], a["updated_on"]) == (date(2026, 8, 1), date(2026, 9, 15))
    assert not any("没更新" in x["text"] or "没填" in x["text"] for x in s["alerts"])


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def test_trade_checks(tmp_path):
    """买卖存之前：代码存成 Yahoo 的写法；卖的不能比那天有的多（改的那一条不算它自己）；取到价格以后币种要一样；
    净值从交易日志算的那条、期货户不记持仓、买卖。"""
    path = testdb(tmp_path / "t.db")
    c = TestClient(create_app(path, static_dir=None), base_url="http://127.0.0.1:8100")
    hk = ok(c.post("/api/accounts", json={"name": "某港银", "region": "hk", "kind": "bank"}))["id"]
    buy = {"account_id": hk, "on_date": "2026-10-08", "symbol": "02800.HK", "side": "buy", "quantity": "100",
           "amount": "2500", "currency": "HKD"}
    t = ok(c.post("/api/trades", json=buy))
    assert t["symbol"] == "2800.HK"
    sell = {**buy, "side": "sell", "quantity": "150", "on_date": "2026-10-09"}
    r = c.post("/api/trades", json=sell)
    assert r.status_code == 422 and r.json()["detail"] == "卖出数量超过 2026-10-09 的持仓：当日2800.HK持有 100 股"
    ok(c.put(f"/api/trades/{t['id']}", json={**buy, "quantity": "150", "amount": "3750", "version": t["version"]}))
    s = ok(c.post("/api/trades", json=sell))
    ok(c.put(f"/api/trades/{s['id']}", json={**sell, "amount": "3800", "version": s["version"]}))
    conn = db.connect(path)
    price(conn, "2026-10-08", "2800.HK", "HKD", "25")
    conn.close()
    r = c.post("/api/trades", json={**buy, "currency": "USD"})
    assert r.status_code == 422 and r.json()["detail"] == "2800.HK以港币计价，金额请填港币"
    sync = next(a for a in ok(c.get("/api/summary"))["accounts"] if a["method"] == "journal")["id"]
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
