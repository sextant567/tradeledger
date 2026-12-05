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
JOURNAL = {"as_of": "2026-10-21", "account_size": 10000,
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
    assert not {"trades", "open_trades", "account", "stats", "account_view", "positions", "reviews"} & head.keys()
    assert head["as_of"] == "2026-10-21" and head["has_account"] and not head["stats_saved"]  # 没存统计：现算
    stats = client.get("/api/journal/stats", params={**q, "tab": "overview"}).json()
    assert stats["trade_ids"] == ["AMD-2026-10-21", "NVDA-2026-10-20", "TSLA-2026-09-01"] and stats["summary"]["net"] == 180
    assert not set(journal_stats.PARTS) & stats.keys()  # 概览只要各页签共用的部分
    assert client.get("/api/journal/account", params=q).json()["last"]["equity"] == 1010
    trades = client.get("/api/journal/trades", params=q).json()
    assert [t["id"] for t in trades["trades"]] == stats["trade_ids"]
    assert [t["id"] for t in trades["open_trades"]] == ["AAPL-2026-10-21"]
    assert client.get("/api/journal/reviews", params=q).json() == []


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


def test_daily_tab_scope_and_the_events_in_the_head(client, conn, loaded):
    q = {"account": loaded}
    # 月历上的 CPI、FOMC：从账户第一天到数据日期那个月的月底
    assert [(e["day"], e["kind"]) for e in client.get("/api/journal", params=q).json()["events"]] == [("2026-10-28", "FOMC")]
    assert client.get("/api/journal/stats", params={**q, "tab": "daily"}).json()["daily"] == {"missing": True}
    daily = [["2026-10-20", [], []], ["2026-10-21", [["NVDA", 10.0, 10.0, False]], []]]
    store.save_journal(conn, loaded, {**JOURNAL, "account": {**JOURNAL["account"], "daily": daily, "core": ["VOO"]}})
    found = client.get("/api/journal/stats", params={**q, "tab": "daily"}).json()["daily"]
    assert [(d["day"], d["pnl"]) for d in found["days"]] == [("2026-10-21", 10.0)] and found["scope"] == "all"
    assert client.get("/api/journal/stats", params={**q, "tab": "daily", "scope": "active"}).json()["daily"]["scope"] == "active"
    assert client.get("/api/journal/stats", params={**q, "tab": "daily", "scope": "core"}).status_code == 422


def test_stored_stats_are_returned_as_saved(client, conn, loaded):
    q = {"account": loaded}
    saved = journal_stats.attach(JOURNAL)
    store.save_journal(conn, loaded, {**saved, "stats": {**saved["stats"], "insights": ["存好的"]},
                                      "account_view": {**saved["account_view"], "saved": 1}})
    assert client.get("/api/journal", params=q).json()["stats_saved"]
    assert client.get("/api/journal/stats", params=q).json()["insights"] == ["存好的"]  # 不筛选：给存好的
    assert client.get("/api/journal/stats", params={**q, "range": "7"}).json()["insights"] != ["存好的"]  # 筛选了：现算
    reports_tab = client.get("/api/journal/stats", params={**q, "tab": "reports"}).json()
    assert "reports" in reports_tab and "behavior" not in reports_tab  # 存好的也只给正在看的页签
    assert client.get("/api/journal/account", params=q).json()["saved"] == 1
    # journal 那一行换了一次写的，拆出去的还是上一次的（不是同一次写的）：不用，现算
    conn.execute("UPDATE journal_cache SET built_at = '2099-01-01T00:00:00+00:00' WHERE part = 'journal'")
    conn.execute("UPDATE journal_cache SET body = jsonb_set(body::jsonb, '{built_at}', '\"2099-01-01T00:00:00+00:00\"')::text WHERE part = 'journal'")
    conn.commit()
    assert not client.get("/api/journal", params=q).json()["stats_saved"]
    assert client.get("/api/journal/stats", params=q).json()["insights"] != ["存好的"]
    assert client.get("/api/journal/account", params=q).json()["last"]["equity"] == 1010


def test_stored_stats_from_older_code_are_recomputed(client, conn, loaded):
    """上次重算以后统计的代码改过：存好的字段可能和页面对不上（白屏过），现算。"""
    q = {"account": loaded}
    saved = journal_stats.attach(JOURNAL)
    store.save_journal(conn, loaded, {**saved, "stats_code": "旧代码", "stats": {**saved["stats"], "insights": ["存好的"]},
                                      "account_view": {**saved["account_view"], "saved": 1}})
    head = client.get("/api/journal", params=q).json()
    assert not head["stats_saved"] and "stats_code" not in head
    assert client.get("/api/journal/stats", params=q).json()["insights"] != ["存好的"]
    assert "saved" not in client.get("/api/journal/account", params=q).json()


def test_no_journal_yet(client, schwab):
    assert client.get("/api/journal", params={"account": schwab}).status_code == 404
    assert client.get("/api/journal", params={"account": 9999}).status_code == 404
    assert client.get("/api/journal").status_code == 422  # 要说是哪个账户


def test_stats_for_one_tab_and_the_chosen_comparison(client, conn, loaded):
    q = {"account": loaded}
    unfiltered = client.get("/api/journal/stats", params={**q, "tab": "behavior"}).json()
    assert "behavior" in unfiltered and "reports" not in unfiltered  # 没存的现算，也只算正在看的页签
    one = client.get("/api/journal/stats", params={**q, "range": "7", "tab": "reports"}).json()
    assert "reports" in one and "behavior" not in one  # 筛选了：只算正在看的页签
    assert "reports" not in client.get("/api/journal/stats", params={**q, "range": "7", "tab": "trades"}).json()
    saved = journal_stats.attach(JOURNAL)
    store.save_journal(conn, loaded, {**saved, "stats": {**saved["stats"], "insights": ["存好的"]}})
    assert client.get("/api/journal/stats", params={**q, "tab": "compare"}).json()["insights"] == ["存好的"]  # 默认的维度：给存好的
    chosen = client.get("/api/journal/stats", params={**q, "tab": "compare", "key": "asset", "a": "股票", "b": "期权", "rows": "ai"}).json()
    assert chosen["insights"] != ["存好的"]  # 换了维度：现算
    assert (chosen["compare"]["key"], chosen["compare"]["a"], chosen["compare"]["b"]) == ("asset", "股票", "期权")
    assert chosen["compare"]["pivot"]["rows_key"] == "ai"
    assert client.get("/api/journal/stats", params={**q, "tab": "compare", "key": "nope"}).status_code == 422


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


def test_dimensions_without_data_are_not_listed(client, schwab, uploaded):
    """第一版没有下单前检查、名单、AI 观点，这份导出也没写止损（不知道开仓风险）：对比里不列这几个维度，别的都在。"""
    compare = client.get("/api/journal/stats", params={"account": schwab, "tab": "compare"}).json()["compare"]
    keys = [k for k, _ in compare["dimensions"]]
    assert not {"check", "prep", "source", "ai", "risk"} & set(keys)
    assert {"scaling", "instrument", "hold"} <= set(keys)
    assert not {"entry", "market", "sector", "vix", "location", "volume", "lists", "exit", "stop", "after", "attribution"} & set(keys)


def test_a_daily_pnl_splits_into_positions_and_adds_up(client, schwab, uploaded):
    """每日统计按账户逐日的口径：一天的盈亏 = 各仓位当天的盈亏 + 分红利息，等于净值的变化减入金。"""
    daily = client.get("/api/journal/stats", params={"account": schwab, "tab": "daily"}).json()["daily"]
    view = client.get("/api/journal/account", params={"account": schwab}).json()
    series = view["series"]
    pnl = {d: p for d, p in zip(series["day"], series["pnl"])}
    days = daily["days"]
    assert days and all(d["pnl"] == pytest.approx(pnl[d["day"]], abs=0.02) for d in days)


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


def test_writing_a_note_feeds_r_and_the_tags(client, conn, schwab, uploaded):
    """写了止损才有 R，按首笔仓位的初始风险算；存完自动重算。笔记有修改记录、能放回去。"""
    q = {"account": schwab}
    before = client.get("/api/journal/trades", params=q).json()["trades"][0]
    assert "r" not in before  # 没写止损没有 R
    assert client.put("/api/journal/setups/趋势回调", json={"rules": "回调到均线买"}).status_code == 200
    r = client.put("/api/journal/notes/AMD-2025-03-05", json={**q, "setup": "趋势回调", "stop": "110", "note": "按计划", "mistakes": ["卖早了"]})
    assert r.status_code == 200, r.text
    after = client.get("/api/journal/trades", params=q).json()["trades"][0]
    assert after["r"] == pytest.approx(74.9 / (10 * 10), abs=0.01)  # 风险 = 10 股 × (120 − 110)
    assert after["note"]["setup"] == "趋势回调" and after["note"]["text"] == "按计划"
    form = client.get("/api/journal/notes", params=q).json()
    assert form["notes"]["AMD-2025-03-05"]["stop"] == 110 and form["notes"]["AMD-2025-03-05"]["mistakes"] == ["卖早了"]
    assert [s["name"] for s in form["setups"]] == ["趋势回调"]
    # 全删了就没有这一行
    client.put("/api/journal/notes/AMD-2025-03-05", json=q)
    assert client.get("/api/journal/notes", params=q).json()["notes"] == {}
    # 放回去
    change = next(c for c in client.get("/api/changes").json() if c["tbl"] == "trade_notes" and c["op"] == "delete")
    assert client.post(f"/api/changes/{change['id']}/revert", json={}).status_code == 200
    assert "AMD-2025-03-05" in client.get("/api/journal/notes", params=q).json()["notes"]
    assert client.put("/api/journal/notes/X", json={**q, "stop": "不是数"}).status_code == 422


def test_renaming_a_setup_follows_into_the_notes(client, conn, schwab, uploaded):
    q = {"account": schwab}
    client.put("/api/journal/setups/旧名字", json={"rules": "一条"})
    client.put("/api/journal/notes/AMD-2025-03-05", json={**q, "setup": "旧名字"})
    assert client.put("/api/journal/setups/新名字", json={"rules": "两条", "previous": "旧名字", "hold_days": 5}).status_code == 200
    form = client.get("/api/journal/notes", params=q).json()
    assert form["notes"]["AMD-2025-03-05"]["setup"] == "新名字"
    assert [(s["name"], s["rules"], s["hold_days"]) for s in form["setups"]] == [("新名字", "两条", 5)]
    client.put("/api/journal/setups/别的", json={})
    assert client.put("/api/journal/setups/别的", json={"previous": "新名字"}).status_code == 422  # 重名
    assert client.delete("/api/journal/setups/别的", headers=JSON).status_code == 200
    assert client.delete("/api/journal/setups/别的", headers=JSON).status_code == 404


REVIEW = {"headline": "只有一笔", "summary": "", "went_well": [], "rules": [], "watch": [],
          "problems": [{"title": "样本太少", "evidence": ["1 笔"], "impact": -999.0, "trades": ["AMD"]}]}


def test_ai_review_only_goes_out_when_asked_and_is_stored(tmp_path, conn, schwab, monkeypatch):
    fake_market.install(monkeypatch.setattr)
    asked = []

    def ask(payload):
        asked.append(payload)
        return json.loads(json.dumps(REVIEW))

    client = client_for(tmp_path, ask_review=ask)
    q = {"account": schwab}
    client.post("/api/journal/files", json={**q, "name": "history.json", "text": EXPORT})
    assert asked == []  # 导入、重算都不发
    r = client.post("/api/journal/reviews", json={**q, "start": "2025-03-01", "end": "2025-03-28"})
    assert r.status_code == 200 and client.get("/api/journal/job", params=q).json()["last"]["ok"]
    assert asked[0]["stats"]["count"] == 1 and asked[0]["period"] == {"from": "2025-03-01", "to": "2025-03-28"}
    [saved] = client.get("/api/journal/reviews", params=q).json()
    assert saved["review"]["headline"] == "只有一笔" and "input" not in saved
    assert saved["review"]["problems"][0]["impact"] is None  # 不是输入里的数，不显示
    # 这段时间没有平仓的：说一声，不发
    client.post("/api/journal/reviews", json={**q, "start": "2020-01-01", "end": "2020-01-31"})
    last = client.get("/api/journal/job", params=q).json()["last"]
    assert not last["ok"] and "无已平仓交易" in last["error"] and len(asked) == 1


def test_ai_review_needs_the_model_set_up(client, schwab):
    r = client.post("/api/journal/reviews", json={"account": schwab})
    assert r.status_code == 422 and "设置" in r.json()["detail"]


def test_due_accounts_after_the_close(conn, schwab):
    assert pipeline.due_accounts(conn) == []  # 没导入过
    pipeline.add_file(conn, schwab, "h.json", EXPORT)
    assert pipeline.due_accounts(conn) == [schwab]  # 还没算过
    store.save_journal(conn, schwab, {"as_of": "2999-01-01"})
    assert pipeline.due_accounts(conn) == []
    store.save_journal(conn, schwab, {"as_of": "2020-01-01"})
    assert pipeline.due_accounts(conn) == [schwab]


def test_rating_and_reviewed_save_without_a_rebuild_and_survive_one(client, conn, schwab, uploaded):
    """评分、已复盘：带了哪项改哪项，存好的那份当场改，不排重算；写笔记不动它们；全空了这行删掉。"""
    q = {"account": schwab}
    tid = client.get("/api/journal/trades", params=q).json()["trades"][0]["id"]
    built = store.load_journal(conn, schwab)["built_at"]
    got = client.patch(f"/api/journal/notes/{tid}", json={**q, "rating": 3.5}, headers=JSON)
    assert got.status_code == 200 and got.json() == {"rating": 3.5, "reviewed": False}
    assert client.patch(f"/api/journal/notes/{tid}", json={**q, "reviewed": True}, headers=JSON).json() == {"rating": 3.5, "reviewed": True}
    row = next(t for t in client.get("/api/journal/trades", params=q).json()["trades"] if t["id"] == tid)
    assert (row["rating"], row["reviewed"]) == (3.5, True) and "note" not in row  # 只打了分不算写过笔记
    assert store.load_journal(conn, schwab)["built_at"] == built
    assert store.load_part(conn, schwab, "stats", built) is not None  # 存好的统计还算同一次的

    assert client.put(f"/api/journal/notes/{tid}", json={**q, "note": "按计划"}).status_code == 200  # 写笔记（会重算）
    row = next(t for t in client.get("/api/journal/trades", params=q).json()["trades"] if t["id"] == tid)
    assert (row["rating"], row["reviewed"], row["note"]["text"]) == (3.5, True, "按计划")  # 重算以后从库里读回来
    assert client.put(f"/api/journal/notes/{tid}", json=q).status_code == 200  # 清空笔记，评分还在
    assert client.get("/api/journal/notes", params=q).json()["notes"][tid]["note"] is None

    client.patch(f"/api/journal/notes/{tid}", json={**q, "rating": None, "reviewed": False}, headers=JSON)
    assert client.get("/api/journal/notes", params=q).json()["notes"] == {}
    assert any(c["tbl"] == "trade_notes" and c["op"] == "delete" for c in client.get("/api/changes").json())  # 有修改记录

    assert client.patch(f"/api/journal/notes/{tid}", json={**q, "rating": 5.5}, headers=JSON).status_code == 422
    assert client.patch(f"/api/journal/notes/{tid}", json={**q, "rating": 0.3}, headers=JSON).status_code == 422
    assert client.patch(f"/api/journal/notes/{tid}", json={**q, "rating": 1.2}, headers=JSON).status_code == 422
    assert client.patch("/api/journal/notes/没有这笔", json={**q, "rating": 1}, headers=JSON).status_code == 404


def test_filters_for_reviewed_rating_and_marks(client, conn, schwab):
    trades = [{**t, "marks": ["大仓位"] if i == 2 else []} for i, t in enumerate(JOURNAL["trades"])]
    store.save_journal(conn, schwab, {**JOURNAL, "trades": trades})
    q = {"account": schwab}
    [a, b, c] = [t["id"] for t in trades]
    client.patch(f"/api/journal/notes/{a}", json={**q, "reviewed": True, "rating": 4}, headers=JSON)
    client.patch(f"/api/journal/notes/{b}", json={**q, "rating": 1.5}, headers=JSON)
    ids = lambda **f: client.get("/api/journal/stats", params={**q, **f}).json()["trade_ids"]  # noqa: E731
    assert ids(reviewed="yes") == [a]
    assert ids(reviewed="no") == [b, c]
    assert ids(rating_min="1") == [a, b] and ids(rating_max="2") == [b]  # 没打过分的不算
    assert client.get("/api/journal/stats", params=q).json()["options"]["marks"] == ["大仓位"]
    assert ids(marks="大仓位|分批建仓") == [c]
    assert ids(marks="分批建仓") == []
    assert client.get("/api/journal/stats", params={**q, "reviewed": "也许"}).status_code == 422


def test_gross_pnl_adds_the_fees_back(client, conn, schwab, uploaded):
    q = {"account": schwab}
    closed = next(t for t in client.get("/api/journal/trades", params=q).json()["trades"] if t["days"] > 0 and t["asset"] == "stock")
    assert closed["gross_pnl"] == round(closed["pnl"] + closed["fees"], 2)


def test_diary_saves_by_day_keeps_a_history_and_empty_removes_it(client, conn):
    doc = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "今天没追高"}]}]}
    assert client.get("/api/journal/diary").json() == []
    assert client.get("/api/journal/diary/2026-11-03").json()["body"] is None
    got = client.put("/api/journal/diary/2026-11-03", json={"body": doc}).json()
    assert got["body"] == doc and got["updated_at"]
    assert [d["day"] for d in client.get("/api/journal/diary").json()] == ["2026-11-03"]
    version = conn.execute("SELECT version FROM journal_days").fetchone()[0]
    client.put("/api/journal/diary/2026-11-03", json={"body": doc})  # 没改的不记
    assert conn.execute("SELECT version FROM journal_days").fetchone()[0] == version
    changed = {**doc, "content": [{"type": "paragraph", "content": [{"type": "text", "text": "改了"}]}]}
    assert client.put("/api/journal/diary/2026-11-03", json={"body": changed}).json()["body"] == changed
    assert conn.execute("SELECT version FROM journal_days").fetchone()[0] == version + 1

    assert client.put("/api/journal/diary/2026-11-03", json={"body": None}).json()["body"] is None
    assert client.get("/api/journal/diary").json() == []
    change = next(c for c in client.get("/api/changes").json() if c["tbl"] == "journal_days" and c["op"] == "delete")
    assert client.post(f"/api/changes/{change['id']}/revert", headers=JSON).status_code == 200  # 能放回去
    assert client.get("/api/journal/diary/2026-11-03").json()["body"] == changed

    assert client.get("/api/journal/diary/2026-02-30").status_code == 422
    assert client.put("/api/journal/diary/昨天", json={"body": None}).status_code == 422
    too_long = {"type": "doc", "text": "字" * 1_000_001}
    assert client.put("/api/journal/diary/2026-11-04", json={"body": too_long}).status_code in (400, 409, 422)


def test_trend_route_follows_filters_and_counts_diary_days(client, conn, schwab, loaded):
    q = {"account": schwab}
    client.put("/api/journal/diary/2026-10-21", json={"body": {"type": "doc", "content": [{"type": "paragraph"}]}})
    r = client.get("/api/journal/trend", params={**q, "keys": "net_pnl,diary_days", "period": "month"}).json()
    assert r["labels"] == ["2026-09", "2026-10"] and r["series"]["net_pnl"] == [30.0, 150.0] and r["series"]["diary_days"] == [None, 1]
    assert r["totals"]["net_pnl"] == 180.0 and any(c["key"] == "equity" and c["account"] for c in r["catalog"])
    only = client.get("/api/journal/trend", params={**q, "keys": "net_pnl", "asset": "option"}).json()
    assert only["labels"] == ["2026-09-01"]
    assert client.get("/api/journal/trend", params={**q, "period": "year"}).status_code == 422
