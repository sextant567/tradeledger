"""交易日志的接口：按页签分开取、一次一个账户；从上传到页面要的数走一遍（行情是编的，不联网）。"""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from tradeledger import calc, db as ledger_db, transfers
from tradeledger.journal import fake_market, journal_stats, pipeline, store
from tradeledger.journal.journal import Execution
from tradeledger.server import create_app
from tests.pgtest import testdb


def trade(id_: str, exit_date: str, pnl: float, asset: str = "stock") -> dict:
    symbol = id_.split("-")[0]
    return {"id": id_, "symbol": symbol, "label": symbol, "underlying": symbol, "asset": asset, "direction": "long",
            "entry_date": exit_date, "exit_date": exit_date, "days": 0, "pnl": pnl, "cost": 1000.0, "fees": 0.0,
            "fills": [[exit_date, "buy", 10, 100.0], [exit_date, "sell", 10, 100.0 + pnl / 10]], "avg_entry": 100.0}


# 交易日志的数据：没有算好的统计（现算）
JOURNAL = {"as_of": "2026-10-21",
           "trades": [trade("AMD-2026-10-21", "2026-10-21", -50.0), trade("NVDA-2026-10-20", "2026-10-20", 200.0),
                      trade("TSLA-2026-09-01", "2026-09-01", 30.0, asset="option")],
           "open_trades": [{**trade("AAPL-2026-10-21", "2026-10-21", 0), "open": True}],
           "account": {"as_of": "2026-10-21", "series": [["2026-10-20", 1000, 100, 1000, 1000, 0, 1.0, 100, 1000, 900, 0, 1, 4],
                                                        ["2026-10-21", 1010, 100, 1000, 0, 10, 1.01, 101, 1010, 910, 0, 1, 4]]}}


JSON = {"content-type": "application/json"}  # 改东西的请求都要是 JSON


def client_for(tmp_path, **kw) -> TestClient:
    return TestClient(create_app(testdb(tmp_path / "t.db"), static_dir=None, **kw), base_url="http://127.0.0.1:8100")


@pytest.fixture
def conn(tmp_path):
    c = ledger_db.connect(testdb(tmp_path / "t.db"))
    yield c
    c.close()


@pytest.fixture
def schwab(conn):
    return ledger_db.journal_account(conn)["id"]


@pytest.fixture
def client(tmp_path, conn):
    return client_for(tmp_path)


@pytest.fixture
def loaded(conn, schwab):
    """存好一份编的交易日志。"""
    store.save_journal(conn, schwab, JOURNAL)
    return schwab


def test_the_head_and_each_tab_are_fetched_apart(client, loaded):
    q = {"account": loaded}
    head = client.get("/api/journal", params=q).json()
    assert not {"trades", "open_trades", "account", "stats", "account_view", "positions", "reviews", "notes", "events"} & head.keys()
    assert head["as_of"] == "2026-10-21" and head["has_account"] and not head["stats_saved"]  # 没存统计：现算
    stats = client.get("/api/journal/stats", params={**q, "tab": "overview"}).json()
    assert stats["trade_ids"] == ["AMD-2026-10-21", "NVDA-2026-10-20", "TSLA-2026-09-01"] and stats["summary"]["net"] == 180
    assert not set(journal_stats.PARTS) & stats.keys()  # 概览只要各页签共用的部分
    assert client.get("/api/journal/account", params=q).json()["last"]["equity"] == 1010
    trades = client.get("/api/journal/trades", params=q).json()
    assert [t["id"] for t in trades["trades"]] == stats["trade_ids"]
    assert [t["id"] for t in trades["open_trades"]] == ["AAPL-2026-10-21"]
    # 12-05 删的接口
    assert client.get("/api/journal/reviews", params=q).status_code in (404, 405)
    assert client.get("/api/journal/diary").status_code in (404, 405)
    assert client.get("/api/journal/trend", params=q).status_code in (404, 405)


def test_old_saved_journals_do_not_leak_retired_parts(client, conn, schwab):
    """12-05 以前存的交易日志还带着笔记、复盘这些：页头不给，重算一次就没了。"""
    store.save_journal(conn, schwab, {**JOURNAL, "notes": {"setups": {}}, "reviews": [{}], "system_start": None,
                                      "checks_since": None, "tag_edges": {}})
    head = client.get("/api/journal", params={"account": schwab}).json()
    assert not {"notes", "reviews", "system_start", "checks_since", "tag_edges"} & head.keys()


def test_stats_follow_the_filters(client, loaded):
    def stats(**params):
        return client.get("/api/journal/stats", params={"account": loaded, **params})

    assert stats(range="7").json()["trade_ids"] == ["AMD-2026-10-21", "NVDA-2026-10-20"]
    stock = stats(asset="stock", symbol=" nvda ").json()
    assert stock["trade_ids"] == ["NVDA-2026-10-20"] and stock["filters"]["symbol"] == "NVDA"
    custom = stats(range="custom", start="2026-09-01", end="2026-09-30").json()
    assert custom["trade_ids"] == ["TSLA-2026-09-01"] and custom["bounds"] == ["2026-09-01", "2026-09-30"]
    assert stats(range="14").status_code == 422
    assert stats(range="custom", start="9/1").status_code == 422
    assert stats(asset="bond").status_code == 422
    assert stats(status="open").json()["trade_ids"] == [] and stats(outcome="loss").json()["trade_ids"] == ["AMD-2026-10-21"]


def test_stored_stats_are_returned_as_saved(client, conn, loaded):
    q = {"account": loaded}
    saved = journal_stats.attach(JOURNAL)
    store.save_journal(conn, loaded, {**saved, "stats": {**saved["stats"], "underlyings": ["存好的"]},
                                      "account_view": {**saved["account_view"], "saved": 1}})
    assert client.get("/api/journal", params=q).json()["stats_saved"]
    assert client.get("/api/journal/stats", params=q).json()["underlyings"] == ["存好的"]  # 不筛选：给存好的
    assert client.get("/api/journal/stats", params={**q, "range": "7"}).json()["underlyings"] != ["存好的"]  # 筛选了：现算
    report_tab = client.get("/api/journal/stats", params={**q, "tab": "report"}).json()
    assert "report" in report_tab and "distribution" not in report_tab  # 存好的也只给正在看的页签
    assert client.get("/api/journal/account", params=q).json()["saved"] == 1
    # journal 那一行换了一次写的，拆出去的还是上一次的（不是同一次写的）：不用，现算
    conn.execute("UPDATE journal_cache SET built_at = '2099-01-01T00:00:00+00:00' WHERE part = 'journal'")
    conn.execute("UPDATE journal_cache SET body = jsonb_set(body::jsonb, '{built_at}', '\"2099-01-01T00:00:00+00:00\"')::text WHERE part = 'journal'")
    conn.commit()
    assert not client.get("/api/journal", params=q).json()["stats_saved"]
    assert client.get("/api/journal/stats", params=q).json()["underlyings"] != ["存好的"]
    assert client.get("/api/journal/account", params=q).json()["last"]["equity"] == 1010


def test_stored_stats_from_older_code_are_recomputed(client, conn, loaded):
    """上次重算以后统计的代码改过：存好的字段可能和页面对不上（白屏过），现算。"""
    q = {"account": loaded}
    saved = journal_stats.attach(JOURNAL)
    store.save_journal(conn, loaded, {**saved, "stats_code": "旧代码", "stats": {**saved["stats"], "underlyings": ["存好的"]},
                                      "account_view": {**saved["account_view"], "saved": 1}})
    head = client.get("/api/journal", params=q).json()
    assert not head["stats_saved"] and "stats_code" not in head
    assert client.get("/api/journal/stats", params=q).json()["underlyings"] != ["存好的"]
    assert "saved" not in client.get("/api/journal/account", params=q).json()


def test_no_journal_yet(client, schwab):
    assert client.get("/api/journal", params={"account": schwab}).status_code == 404
    assert client.get("/api/journal", params={"account": 9999}).status_code == 404
    assert client.get("/api/journal").status_code == 422  # 要说是哪个账户


def test_stats_for_one_tab(client, conn, loaded):
    q = {"account": loaded}
    unfiltered = client.get("/api/journal/stats", params={**q, "tab": "distribution"}).json()
    assert "distribution" in unfiltered and "report" not in unfiltered  # 没存的现算，也只算正在看的页签
    one = client.get("/api/journal/stats", params={**q, "range": "7", "tab": "report"}).json()
    assert "report" in one and "distribution" not in one  # 筛选了：只算正在看的页签
    assert "report" not in client.get("/api/journal/stats", params={**q, "range": "7", "tab": "trades"}).json()


# ---------- 从上传走一遍 ----------

def row(day, action, symbol, quantity, price, amount, fees=""):
    return {"Date": day, "Action": action, "Symbol": symbol, "Description": f"{symbol} 编的公司", "Quantity": quantity,
            "Price": price, "Fees & Comm": fees, "Amount": amount}


# 编的：入金、买 AMD、分两次卖、拿着 MU、一笔利息
EXPORT = json.dumps({"FromDate": "03/03/2025", "ToDate": "03/28/2025", "BrokerageTransactions": [
    row("03/25/2025", "Buy", "MU", "10", "$100.00", "-$1,000.00"),
    row("03/20/2025", "Sell", "AMD", "5", "$130.00", "$649.95", "$0.05"),
    row("03/12/2025", "Credit Interest", "", "", "", "$2.50"),
    row("03/10/2025", "Sell", "AMD", "5", "$125.00", "$624.95", "$0.05"),
    row("03/05/2025", "Buy", "AMD", "10", "$120.00", "-$1,200.00"),
    row("03/03/2025", "MoneyLink Transfer", "", "", "", "$10,000.00"),
]})


@pytest.fixture
def uploaded(client, conn, schwab, monkeypatch):
    """走接口传一份编的导出（后台任务当场跑完），行情是编的。"""
    fake_market.install(monkeypatch.setattr)
    r = client.post("/api/journal/files", json={"account": schwab, "name": "history.json", "text": EXPORT})
    assert r.status_code == 200, r.text
    return r.json()


def test_uploading_an_export_builds_the_journal(client, conn, schwab, uploaded):
    assert (uploaded["added"], uploaded["flows_added"], uploaded["new"]) == (4, 2, True)
    q = {"account": schwab}
    job = client.get("/api/journal/job", params=q).json()
    assert job["running"] is None and job["last"]["ok"] and job["last"]["kind"] == "rebuild"
    head = client.get("/api/journal", params=q).json()
    assert head["stats_saved"] and head["has_account"]
    trades = client.get("/api/journal/trades", params=q).json()
    assert [t["id"] for t in trades["trades"]] == ["AMD-2025-03-05"]
    assert trades["trades"][0]["pnl"] == pytest.approx(74.9)  # 649.95 + 624.95 − 1200
    assert [t["id"] for t in trades["open_trades"]] == ["MU-2025-03-25"]
    stats = client.get("/api/journal/stats", params=q).json()
    assert stats["summary"]["count"] == 1 and stats["summary"]["net"] == pytest.approx(74.9)
    view = client.get("/api/journal/account", params=q).json()
    assert view["last"]["deposits"] == 10000 and view["series"]["day"][0] == "2025-03-03"
    for tab in journal_stats.PARTS:
        assert tab in client.get("/api/journal/stats", params={**q, "tab": tab}).json()
    assert client.get("/api/journal/files", params=q).json()[0]["executions"] == 4
    assert [a["built_at"] is not None for a in client.get("/api/journal/accounts").json()] == [True]


def test_schwab_equity_comes_from_the_journal_snapshots(client, conn, schwab, monkeypatch):
    """嘉信的净值和累计入金就是交易日志存的逐日快照（account_snapshots），账本直接读，不再抄一份（12-05）。"""
    fake_market.install(monkeypatch.setattr)
    r = client.post("/api/journal/files", json={"account": schwab, "name": "history.json", "text": EXPORT})
    assert r.status_code == 200
    view = client.get("/api/journal/account", params={"account": schwab}).json()
    reads = ledger_db.load_all(conn)["journal_reads"]
    assert [x["day"] for x in reads] == view["series"]["day"]
    assert reads[-1]["equity"] == pytest.approx(view["last"]["equity"]) and reads[-1]["deposits"] == 10000
    s = calc.build_summary(ledger_db.load_all(conn), calc.today_bj(), ledger_db.now_bj(), base="USD")
    assert s["journal_last"]["equity"] == pytest.approx(view["last"]["equity"])


def later_part_of_an_export(share: float) -> str:
    """只有最近这一段的导出（新的在前）：开头的入金不在里面，现金少算，净值会算成负的。"""
    export = json.loads(fake_market.schwab_export())
    rows = export["BrokerageTransactions"]
    keep = rows[:int(len(rows) * share)]
    return json.dumps({**export, "FromDate": keep[-1]["Date"], "BrokerageTransactions": keep})


@pytest.mark.parametrize("share", [0.1, 0.5, 0.95])
def test_an_export_missing_the_opening_deposit_still_rebuilds_and_says_so(client, conn, schwab, monkeypatch, share):
    """只传后半段的：以前重算会崩（净值算成负的，指数乘成负数，math domain error），提醒也出不来。现在算得完、每个页签都读得出来，
    提醒要从开户起导出。"""
    fake_market.install(monkeypatch.setattr)
    assert client.post("/api/journal/files", json={"account": schwab, "name": "later.json", "text": later_part_of_an_export(share)}).status_code == 200
    last = client.get("/api/journal/job", params={"account": schwab}).json()["last"]
    assert last["ok"], last.get("error")
    sync = last["result"]["sync"]
    assert sync["synced"] is False and sync["negative"] >= sync["first"]

    view = client.get("/api/journal/account", params={"account": schwab}).json()
    assert min(view["series"]["equity"]) < 0  # 净值确实算成了负的
    assert min(row[6] for row in store.load_journal(conn, schwab)["account"]["series"]) > 0  # 净值指数还是正数
    for tab in (None, *journal_stats.PARTS):
        params = {"account": schwab, **({"tab": tab} if tab else {})}
        assert client.get("/api/journal/stats", params=params).status_code == 200, tab
    assert client.get("/api/journal/stats", params={"account": schwab, "range": "ytd"}).status_code == 200  # 换了筛选是现算的
    assert client.get("/api/journal/trades", params={"account": schwab}).status_code == 200


def test_an_export_missing_the_opening_deposit_does_not_start_the_deposit_check(client, conn, schwab, monkeypatch):
    """净值算成过负数的多半没从开户导起：不定从哪天起对入金；后面传了全的再定。"""
    fake_market.install(monkeypatch.setattr)
    later = client.post("/api/journal/files", json={"account": schwab, "name": "later.json", "text": later_part_of_an_export(0.5)}).json()
    assert later["new"]
    last = client.get("/api/journal/job", params={"account": schwab}).json()["last"]
    assert last["ok"], last.get("error")
    assert last["result"]["sync"]["synced"] is False
    assert ledger_db.setting(conn, pipeline.CHECK_FROM) is None

    client.post("/api/journal/files", json={"account": schwab, "name": "all.json", "text": fake_market.schwab_export()})
    assert client.get("/api/journal/job", params={"account": schwab}).json()["last"]["result"]["sync"]["synced"] is True
    assert ledger_db.setting(conn, pipeline.CHECK_FROM)


def test_the_deposit_check_starts_from_now_on_a_fresh_ledger(client, conn, schwab, monkeypatch):
    """新库：导入以前的入金都不拿来对流水，从这次的最后一天起对。"""
    fake_market.install(monkeypatch.setattr)
    client.post("/api/journal/files", json={"account": schwab, "name": "history.json", "text": EXPORT})
    last = ledger_db.load_all(conn)["journal_reads"][-1]
    assert ledger_db.setting(conn, pipeline.CHECK_FROM) == last["day"]
    # 导入以前的出入金都不拿来对：开始的那天以后才有
    assert transfers.reconcile(ledger_db.load_all(conn))["open_flows"] == []


def test_other_accounts_do_not_touch_the_ledger_reads(client, conn, monkeypatch):
    fake_market.install(monkeypatch.setattr)
    other = ledger_db.insert(conn, "accounts", {"name": "嘉信二号", "institution": "schwab", "region": "us", "kind": "broker",
                                                "method": "balance"})["id"]
    client.post("/api/journal/files", json={"account": other, "name": "history.json", "text": EXPORT})
    assert ledger_db.load_all(conn)["journal_reads"] == []
    assert ledger_db.setting(conn, pipeline.CHECK_FROM) is None
    assert client.get("/api/journal", params={"account": other}).status_code == 200


def test_upload_is_refused_for_other_formats_and_amp(client, conn, schwab):
    r = client.post("/api/journal/files", json={"account": schwab, "name": "x.csv", "text": "a,b\n1,2\n"})
    assert r.status_code == 422 and "不是嘉信" in r.json()["detail"]
    amp = ledger_db.insert(conn, "accounts", {"name": "AMP", "institution": "amp", "region": "us", "kind": "futures",
                                              "method": "balance"})["id"]
    r = client.post("/api/journal/files", json={"account": amp, "name": "a.csv", "text": "a,b\n"})
    assert r.status_code == 422 and "暂不支持导入" in r.json()["detail"]


def test_a_futures_account_gets_its_own_tabs(client, conn, schwab):
    """AMP 的月结单（编的）一次存进去（scripts/import_amp.py 那样）：页头说是期货（kind），数据从 /api/journal/futures 取，
    统计按品种、方向、时间段现算；股票那套统计不给期货账户，期货的也不给嘉信。网页上照旧不能传，删一份照剩下的重算。"""
    from tradeledger.journal import amp as amp_pdf, fake_amp
    amp = ledger_db.insert(conn, "accounts", {"name": "AMP", "institution": "amp", "region": "us", "kind": "futures",
                                              "method": "balance"})["id"]
    for name, raw in fake_amp.statements(end=date(2026, 8, 31), quiet=()):
        store.add_file(conn, amp, name, name, amp_pdf.read_pdf(raw))
    pipeline.import_inbox(conn, amp)
    pipeline.update_journal(conn, amp)
    q = {"account": amp}
    head = client.get("/api/journal", params=q).json()
    assert head["kind"] == "futures" and not head["has_account"] and head["as_of"] == "2026-08-31"
    assert head["warnings"] == [] and head["executions"]["first"] == "2026-06-01"
    data = client.get("/api/journal/futures", params=q).json()
    assert [m["month"] for m in data["months"]] == ["2026-06", "2026-07", "2026-08"]
    assert all(m["check"] == {"realized": 0, "fees": 0, "flows": 0, "open_equity": 0} for m in data["months"])
    assert head["executions"]["count"] == len(data["fills"])
    stats = client.get("/api/journal/futures/stats", params={**q, "root": "mes", "direction": "long"}).json()
    assert stats["filters"]["root"] == "MES" and {p["root"] for p in stats["products"]} == {"MES"}
    assert stats["summary"]["count"] == sum(1 for t in data["trades"] if t["root"] == "MES" and t["direction"] == "long")
    assert client.get("/api/journal/stats", params=q).status_code == 422
    assert client.get("/api/journal/futures/stats", params={**q, "start": "6月"}).status_code == 422
    # 成交、出入金和嘉信的一样进库：出入金拿去和华美的汇款配对
    loaded = ledger_db.load_all(conn)
    assert str(loaded["journal_record_days"][amp]) >= "2026-08-01"  # 最后一笔记录那天
    assert [(f["action"], float(f["amount"])) for f in loaded["cash_flows"] if f["account_id"] == amp and f["action"] != "Market Data Fee"] == [
        ("Deposit", 6000.0), ("Withdrawal", -2500.0), ("Deposit", 1500.0)]
    r = client.post("/api/journal/files", json={"account": amp, "name": "a.csv", "text": "a,b\n"})
    assert r.status_code == 422 and "暂不支持导入" in r.json()["detail"]
    [row] = [a for a in client.get("/api/journal/accounts").json() if a["id"] == amp]
    assert not row["can_import"] and row["files"] == 3
    july = next(f for f in store.files(conn, amp) if f["name"].startswith("2026-07"))
    assert client.delete(f"/api/journal/files/{july['id']}", params=q, headers=JSON).json()["files"] == 2
    data = client.get("/api/journal/futures", params=q).json()
    assert [m["month"] for m in data["months"]] == ["2026-06", "2026-07", "2026-08"]
    assert data["months"][1]["check"] == {"missing": True}  # 删了 7 月那份：前后接不上，是真缺了
    assert client.get("/api/journal", params=q).json()["warnings"] == ["缺 2026-07 的月结单：前后两个月的现金接不上，当月的成交和出入金不全"]


def test_deleting_the_last_file_clears_the_journal(client, conn, schwab, uploaded):
    q = {"account": schwab}
    [f] = client.get("/api/journal/files", params=q).json()
    assert client.delete(f"/api/journal/files/{f['id']}", params=q, headers=JSON).status_code == 200
    assert client.get("/api/journal", params=q).status_code == 404
    assert client.delete(f"/api/journal/files/{f['id']}", params=q, headers=JSON).status_code == 404


def test_due_accounts_after_the_close(conn, schwab):
    assert pipeline.due_accounts(conn) == []  # 没导入过
    pipeline.add_file(conn, schwab, "h.json", EXPORT)
    assert pipeline.due_accounts(conn) == [schwab]  # 还没算过
    store.save_journal(conn, schwab, {"as_of": "2999-01-01"})
    assert pipeline.due_accounts(conn) == []
    store.save_journal(conn, schwab, {"as_of": "2020-01-01"})
    assert pipeline.due_accounts(conn) == [schwab]


def test_gross_pnl_adds_the_fees_back(client, conn, schwab, uploaded):
    q = {"account": schwab}
    closed = next(t for t in client.get("/api/journal/trades", params=q).json()["trades"] if t["days"] > 0 and t["asset"] == "stock")
    assert closed["gross_pnl"] == round(closed["pnl"] + closed["fees"], 2)
