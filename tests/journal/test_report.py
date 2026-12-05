"""报表模板要的数（report.py）和顶栏的筛选（journal_stats.Filters）。数都是编的。"""
import pytest
from fastapi.testclient import TestClient

from tradeledger import db as ledger_db
from tradeledger.journal import journal_stats as js, report, store
from tradeledger.server import create_app
from tests.pgtest import testdb


def t(id_, exit_date, pnl, entry=None, days=0, underlying="AAA", asset="stock", symbol=None, direction="long", quantity=10, cost=1000.0, avg_entry=100.0, avg_exit=101.0,
      r=None, nav=None, setup=None, mistakes=None, emotion=None, **kw):
    entry = entry or exit_date
    facets = {"setup": setup or "未写策略", "instrument": "个股", "scaling": "一次建仓", "size": "轻仓 ≤10%", "recent": "正常"}
    return {"id": id_, "symbol": symbol or underlying, "label": underlying, "underlying": underlying, "asset": asset, "direction": direction, "strategy": "做多",
            "entry_date": entry, "exit_date": exit_date, "days": days, "pnl": pnl, "cost": cost, "fees": 0.0, "fills": [], "quantity": quantity,
            "avg_entry": avg_entry, "avg_exit": avg_exit, "r": r, "nav_pct": nav if nav is not None else pnl / 100, "facets": facets, "violations": [],
            "note": {"setup": setup, "mistakes": mistakes or [], "emotion": emotion, "text": None, "problems": []} if setup or mistakes or emotion else None, "exit_style": "一次平仓", **kw}


TRADES = [
    t("A-1", "2026-10-05", 100.0, days=0, r=2.0, setup="突破", mistakes=["追高", "太急"], emotion="急"),  # 周一
    t("A-2", "2026-10-05", -40.0, days=1, r=-1.0),
    t("B-1", "2026-10-06", 300.0, days=3, underlying="BBB", quantity=120, cost=25_000.0, avg_entry=208.0, setup="突破"),  # 周二
    t("B-2", "2026-09-07", -50.0, days=30, underlying="BBB", setup="回踩", mistakes=["追高"]),
    t("O-1", "2026-10-07", 20.0, entry="2026-10-02", days=5, underlying="AAA", asset="option", symbol="AAA261009C00100000", quantity=1, cost=200.0, avg_entry=2.0),
]


def dims():
    return report.report_part(TRADES)["dims"]


def test_every_dimension_has_rows_cards_and_a_cross_matrix():
    weekday = dims()["weekday"]
    assert [r["name"] for r in weekday["rows"]] == ["周一", "周二", "周三"]
    monday = weekday["rows"][0]
    assert (monday["count"], monday["wins"], monday["losses"], monday["pnl"]) == (3, 1, 2, 10.0) and monday["win_rate"] == pytest.approx(100 / 3)
    assert (monday["avg_win"], monday["avg_loss"], monday["profit_factor"]) == (100.0, -45.0, pytest.approx(100 / 90))
    assert monday["r"] == 1.0 and monday["r_count"] == 2  # 只有写了止损的有 R
    cards = weekday["cards"]
    assert cards["pnl"] == {"best": "周二", "worst": "周一"} and cards["active"] == "周一" and cards["r"] == {"best": "周一", "worst": "周一"}
    assert cards["win"] == "周二"  # 一笔 100%，胜率最高就是它；一样的按先后
    cross = weekday["cross"]
    assert cross["symbols"] == ["AAA", "BBB"]  # 按笔数
    assert cross["cells"][0][0]["count"] == 2 and cross["cells"][0][1]["count"] == 1 and cross["cells"][0][1]["pnl"] == -50.0


def test_buckets():
    d = dims()
    assert [r["name"] for r in d["hold"]["rows"]] == ["日内平仓", "1 天", "2–5 天", "6–20 天", "20 天以上"]
    assert [r["count"] for r in d["hold"]["rows"]] == [1, 1, 2, 0, 1]
    assert len(d["month"]["rows"]) == 12 and d["month"]["rows"][9]["count"] == 4  # 没有交易的月份也列
    assert [r["name"] for r in d["price"]["rows"]] == ["$100–200", "$200–500"]  # 只有股票
    assert [r["name"] for r in d["quantity"]["rows"]] == ["10–19 股", "100–499 股"]
    assert [r["name"] for r in d["amount"]["rows"]] == ["2 万以下", "2–4 万"]
    assert [(r["name"], r["count"]) for r in d["r"]["rows"]] == [("-1R ~ 0", 1), ("2R ~ 3R", 1)]  # -1 落在上一档的「不含」外，只有写了止损的
    assert [r["name"] for r in d["dte"]["rows"]] == ["6–10 天"] and d["dte"]["rows"][0]["count"] == 1  # 10-02 开、10-09 到期


def test_a_trade_can_fall_into_several_mistakes_and_the_symbol_dimension_has_no_matrix():
    d = dims()
    assert {r["name"]: r["count"] for r in d["mistake"]["rows"]} == {"追高": 2, "太急": 1}
    assert {r["name"]: r["count"] for r in d["setup"]["rows"]} == {"未写策略": 2, "突破": 2, "回踩": 1}
    assert d["emotion"]["rows"][0]["name"] == "急"
    assert d["symbol"]["cross"]["symbols"] == [] and d["symbol"]["rows"][0]["name"] == "AAA"  # 按笔数


def test_nothing_to_report():
    part = report.report_part([])
    assert part["dims"]["weekday"]["rows"] == [] and part["dims"]["weekday"]["cards"]["active"] is None
    assert [tab["key"] for tab in part["tabs"]] == ["time", "symbol", "risk", "setup", "option", "behavior"]


def journal(trades=TRADES, opens=()):
    return {"as_of": "2026-10-21", "trades": list(trades), "open_trades": list(opens), "bars": {}, "account": {}}


def ids(**filters):
    return js.trade_stats(journal(), js.Filters(**filters), parts=())["trade_ids"]


def test_filters_pick_trades():
    assert ids() == [t["id"] for t in TRADES]
    assert ids(horizon="intraday") == ["A-1"]
    assert set(ids(horizon="overnight")) == {"A-2", "B-1", "B-2", "O-1"}
    assert set(ids(outcome="loss")) == {"A-2", "B-2"}
    assert set(ids(weekdays="1")) == {"B-1"} and set(ids(weekdays="0,2")) == {"A-1", "A-2", "B-2", "O-1"}
    assert ids(months="9") == ["B-2"]
    assert set(ids(hold_min="3", hold_max="5")) == {"B-1", "O-1"}
    assert ids(entry_min="200") == ["B-1"] and ids(amount_min="20000") == ["B-1"] and ids(qty_max="1") == ["O-1"]
    assert ids(r_min="0") == ["A-1"]  # 没写止损的没有 R，设了 R 就不看它们
    assert set(ids(setups="突破|回踩")) == {"A-1", "B-1", "B-2"} and set(ids(setups="未写策略")) == {"A-2", "O-1"}
    assert set(ids(mistakes="太急|没有这个")) == {"A-1"} and ids(emotions="急") == ["A-1"]
    assert ids(status="open") == []


def test_status_filter_and_options():
    held = t("H-1", "", 0.0, entry="2026-10-01", open=True, realized=5.0, unrealized=-20.0)
    held.pop("exit_date")
    held.pop("pnl")
    stats = js.trade_stats(journal(opens=[held]), js.Filters(status="open"), parts=())
    assert stats["trade_ids"] == [] and stats["open_ids"] == ["H-1"]
    assert js.trade_stats(journal(opens=[held]), js.Filters(status="closed"), parts=())["open_ids"] == []
    assert js.trade_stats(journal(opens=[held]), js.Filters(outcome="loss"), parts=())["open_ids"] == ["H-1"]  # 持仓中按已实现加浮动
    options = js.trade_stats(journal(), parts=())["options"]
    assert options == {"setups": ["回踩", "未写策略", "突破"], "mistakes": ["太急", "追高"], "emotions": ["急"], "marks": []}


def test_stats_endpoint_takes_several_parts_and_checks_the_filters(tmp_path):
    conn = ledger_db.connect(testdb(tmp_path / "t.db"))
    account = ledger_db.journal_account(conn)["id"]
    store.save_journal(conn, account, js.attach(journal()))
    client = TestClient(create_app(testdb(tmp_path / "t.db"), static_dir=None), base_url="http://127.0.0.1:8100")
    got = client.get("/api/journal/stats", params={"account": account, "tab": "report,behavior"}).json()
    assert "report" in got and "behavior" in got and "compare" not in got
    filtered = client.get("/api/journal/stats", params={"account": account, "tab": "report", "horizon": "intraday", "setups": "突破"}).json()
    assert filtered["trade_ids"] == ["A-1"] and filtered["report"]["dims"]["weekday"]["rows"][0]["count"] == 1
    for bad in ({"weekdays": "9"}, {"months": "13"}, {"hold_min": "abc"}, {"horizon": "x"}):
        assert client.get("/api/journal/stats", params={"account": account, **bad}).status_code == 422
    conn.close()
