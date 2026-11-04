"""定投的应扣期数和确认（方案第 7 节）。"""

from datetime import date

from fastapi.testclient import TestClient

from tradeledger.calc import dca_dues
from tradeledger.server import create_app

from .conftest import summary

PLAN = {"id": 1, "start_on": "2026-01-01", "end_on": None, "paused_on": None, "amount": "1000"}


def test_monthly_clamps_to_month_end():
    plan = {**PLAN, "freq": "monthly", "day": 31}
    assert dca_dues(plan, date(2026, 1, 1), date(2026, 4, 30)) == [
        date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30)]


def test_weekly_and_biweekly_keep_phase():
    weekly = {**PLAN, "freq": "weekly", "day": 3}  # 每周三；2026-01-07 是周三
    assert dca_dues(weekly, date(2026, 1, 1), date(2026, 1, 21)) == [date(2026, 1, 7), date(2026, 1, 14), date(2026, 1, 21)]
    biweekly = {**PLAN, "freq": "biweekly", "day": 3}
    # 窗口从中间开始也按计划开始那天的节奏，不重新起算
    assert dca_dues(biweekly, date(2026, 1, 15), date(2026, 2, 28)) == [date(2026, 1, 21), date(2026, 2, 4), date(2026, 2, 18)]


def test_pause_and_end():
    plan = {**PLAN, "freq": "monthly", "day": 8, "paused_on": "2026-03-08", "end_on": "2026-12-31"}
    assert dca_dues(plan, date(2026, 1, 1), date(2026, 12, 31)) == [date(2026, 1, 8), date(2026, 2, 8)]


def test_confirm_records_move_and_adds_invested(tmp_path):
    db_file = tmp_path / "t.db"
    client = TestClient(create_app(db_file, static_dir=None), base_url="http://127.0.0.1:8100")
    j = lambda r: (r.raise_for_status(), r.json())[1]
    cmb = j(client.post("/api/accounts", json={"name": "招行", "region": "cn", "kind": "bank", "method": "balance"}))
    ant = j(client.post("/api/accounts", json={"name": "蚂蚁", "region": "cn", "kind": "fund", "method": "balance"}))
    plan = j(client.post("/api/dca_plans", json={"account_id": ant["id"], "name": "沪深300", "amount": "1000",
                                                  "currency": "CNY", "from_account": cmb["id"], "freq": "monthly",
                                                  "day": 8, "start_on": "2026-09-01"}))
    mv = j(client.post(f"/api/dca_plans/{plan['id']}/confirm", json={"due": "2026-09-08"}))
    assert (mv["from_account"], mv["to_account"], mv["to_amount"], mv["dca_due"]) == (cmb["id"], ant["id"], "1000", "2026-09-08")
    assert client.post(f"/api/dca_plans/{plan['id']}/confirm", json={"due": "2026-09-08"}).status_code == 409
    assert client.post(f"/api/dca_plans/{plan['id']}/confirm", json={"due": "2026-09-09"}).status_code == 422

    from tradeledger import db
    s = summary(db.connect(db_file))
    a = next(a for a in s["accounts"] if a["id"] == ant["id"])
    assert a["rows"][0]["invested"] == 1000
    # 10-08 那期过了还没确认：在这个月里列出来，能直接点「已扣」；提醒里不再写一遍
    row = next(r for r in s["this_month"]["dca"] if r["due"] == date(2026, 10, 8))
    assert not row["confirmed"] and row["overdue"]
    assert not any("沪深300" in a["text"] for a in s["alerts"])
    assert s["monthly_out"]["dca"] == 1000


# ---------- 每个交易日扣的（10-25 加的） ----------

import json
import sqlite3

import pytest

from tradeledger import calc, db, dca, holidays
from tradeledger.calc import TradingDays

from .conftest import add, price

# 2026 年国务院放假安排里 9、10 月那几天（公开的数）：中秋 09-25 到 27、国庆 10-01 到 07 放假，09-20（周日）、10-10（周六）调休上班
HOLIDAYS_2026 = ([{"date": f"2026-09-{d}", "off": True} for d in (25, 26, 27)]
                 + [{"date": f"2026-10-0{d}", "off": True} for d in range(1, 8)]
                 + [{"date": "2026-09-20", "off": False}, {"date": "2026-10-10", "off": False}])


def put_holidays(conn, year, days):
    conn.execute("INSERT OR REPLACE INTO cn_holidays (year, days, fetched_at) VALUES (?, ?, '2026-10-01T09:00:00+08:00')",
                 (year, json.dumps(days)))
    conn.commit()


def test_trading_days_follow_holidays_then_index():
    cal = TradingDays({2026: {date.fromisoformat(x["date"]) for x in HOLIDAYS_2026 if x["off"]}})
    assert not cal.cn_open(date(2026, 10, 1)) and not cal.cn_open(date(2026, 10, 7))
    assert not cal.cn_open(date(2026, 10, 10))  # 调休上班的周六交易所不开
    assert cal.cn_open(date(2026, 10, 8)) and cal.cn_open(date(2026, 9, 24))
    assert cal.cn_known(2026) and not cal.cn_known(2027)
    assert cal.cn_open(date(2027, 10, 1))  # 明年的还没发：只去掉周末
    # 日线覆盖的日子看日线：2024 年除夕（02-09，周五）不是法定假日，交易所休市；日线以外按规则
    cal = TradingDays({}, sse=[date(2024, 2, 8), date(2024, 2, 19)])
    assert not cal.cn_open(date(2024, 2, 9)) and cal.cn_open(date(2024, 2, 8))
    assert cal.cn_open(date(2024, 2, 20))


def test_us_holidays_by_rule_and_index():
    assert calc.easter(2026) == date(2026, 4, 5)
    h = calc.us_market_holidays(2027)
    assert {date(2027, 6, 18), date(2027, 7, 5), date(2027, 12, 24), date(2027, 11, 25)} <= h  # 周六提前、周日挪后
    assert date(2027, 12, 31) not in calc.us_market_holidays(2027)  # 2028 元旦是周六，不补
    cal = TradingDays(us=[date(2025, 1, 8), date(2025, 1, 10)])
    assert not cal.us_open(date(2025, 1, 9))  # 临时休市（卡特的国葬），日线里没有
    plan = {**PLAN, "freq": "daily", "day": None, "start_on": "2026-11-23", "skip_us_holidays": 1}
    week = (date(2026, 11, 23), date(2026, 11, 27))
    assert dca_dues(plan, *week) == [date(2026, 11, d) for d in (23, 24, 25, 27)]  # 感恩节不扣
    assert dca_dues({**plan, "skip_us_holidays": 0}, *week) == [date(2026, 11, d) for d in range(23, 28)]


@pytest.fixture
def app(tmp_path, monkeypatch):
    today = {"d": date(2026, 10, 12)}
    monkeypatch.setattr(calc, "today_bj", lambda now=None: today["d"])
    db_file = tmp_path / "t.db"
    client = TestClient(create_app(db_file, static_dir=None), base_url="http://127.0.0.1:8100")
    c = db.connect(db_file)
    put_holidays(c, 2026, HOLIDAYS_2026)
    cmb = db.insert(c, "accounts", {"name": "招行", "region": "cn", "kind": "bank", "method": "balance"})
    nf = db.insert(c, "accounts", {"name": "南方基金", "region": "cn", "kind": "fund", "method": "balance"})
    yield client, c, today, cmb, nf
    c.close()


JSON = {"content-type": "application/json"}


def j(r):
    assert r.status_code < 300, r.text
    return r.json()


def auto(c, plan_id):
    return {m["dca_due"]: m for m in db.rows(c, "SELECT * FROM moves WHERE dca_plan_id = ? ORDER BY dca_due", (plan_id,))}


def daily_plan(client, cmb, nf, **kw):
    return j(client.post("/api/dca_plans", json={"account_id": nf["id"], "name": "纳斯达克", "amount": "200",
                                                  "currency": "CNY", "from_account": cmb["id"], "freq": "daily",
                                                  "start_on": "2026-09-28", **kw}))


def test_daily_records_each_trading_day(app):
    client, c, today, cmb, nf = app
    plan = daily_plan(client, cmb, nf, day=8)
    assert plan["day"] is None  # 每个交易日的不用写哪天
    s = j(client.get("/api/summary"))
    days = ["2026-09-28", "2026-09-29", "2026-09-30", "2026-10-08", "2026-10-09", "2026-10-12"]
    moves = auto(c, plan["id"])
    assert list(moves) == days  # 国庆、调休的周六（10-10）不扣
    assert {(m["from_account"], m["to_account"], m["to_amount"], m["on_date"] == m["dca_due"]) for m in moves.values()} \
        == {(cmb["id"], nf["id"], "200", True)}
    assert dca.sync(c, today["d"]) == 0  # 不重复记
    assert not db.list_changes(c, 50) or all(x["tbl"] != "moves" for x in db.list_changes(c, 50))  # 自动记的不进修改记录

    fund = next(a for a in s["accounts"] if a["id"] == nf["id"])
    assert fund["rows"][0]["invested"] == 1200
    row = next(r for r in s["this_month"]["dca"] if r["plan_id"] == plan["id"])
    # 10 月的交易日：08、09，12–16、19–23、26–30
    assert (row["daily"], row["month_days"], row["month_amount"], row["done_days"], row["done_amount"]) == (True, 17, 3400, 3, 600)
    p = next(p for p in s["dca_plans"] if p["id"] == plan["id"])
    assert (p["done_count"], p["done_amount"], p["next_due"]) == (6, 1200, "2026-10-13")
    assert [d["date"] for d in p["days"] if d["status"] == "done"] == days
    assert s["future"][0]["dca"] == 3400
    assert not any("纳斯达克" in a["text"] for a in s["alerts"])  # 自动记，不提醒哪天要扣

    assert client.post(f"/api/dca_plans/{plan['id']}/confirm", json={"due": "2026-10-13"}).status_code == 422
    mid = moves["2026-10-12"]["id"]
    assert client.delete(f"/api/moves/{mid}", headers=JSON).status_code == 422  # 没扣要标，不能删
    r = client.put(f"/api/dca_plans/{plan['id']}", json={**{k: plan[k] for k in db.COLUMNS["dca_plans"]},
                                                        "freq": "monthly", "day": 8, "version": plan["version"]})
    assert r.status_code == 422


def test_skip_a_day_and_take_it_back(app):
    client, c, today, cmb, nf = app
    plan = daily_plan(client, cmb, nf)
    j(client.get("/api/summary"))
    j(client.post(f"/api/dca_plans/{plan['id']}/skip", json={"due": "2026-10-09"}))
    assert "2026-10-09" not in auto(c, plan["id"])
    assert dca.sync(c, today["d"]) == 0  # 标了没扣的不再记
    s = j(client.get("/api/summary"))
    row = next(r for r in s["this_month"]["dca"] if r["plan_id"] == plan["id"])
    assert (row["month_days"], row["done_days"], row["skipped_days"]) == (16, 2, 1)
    assert [x["tbl"] for x in db.list_changes(c, 5)][0] == "dca_skips"  # 标没扣进修改记录
    # 以后的日子也能先标（知道那天基金暂停申购）；不扣款的日子不让标
    j(client.post(f"/api/dca_plans/{plan['id']}/skip", json={"due": "2026-10-20"}))
    assert client.post(f"/api/dca_plans/{plan['id']}/skip", json={"due": "2026-10-10"}).status_code == 422
    j(client.post(f"/api/dca_plans/{plan['id']}/skip", json={"due": "2026-10-09", "skipped": False}))
    assert auto(c, plan["id"])["2026-10-09"]["to_amount"] == "200"


def test_edited_day_keeps_its_plan_and_stays(app):
    client, c, today, cmb, nf = app
    plan = daily_plan(client, cmb, nf)
    j(client.get("/api/summary"))
    m = auto(c, plan["id"])["2026-10-12"]
    # 页面上的「改流水」不带定投那两项：照原来的，不另记一条
    body = {k: m[k] for k in ("on_date", "from_account", "from_currency", "to_account", "to_currency", "note")}
    j(client.put(f"/api/moves/{m['id']}", json={**body, "from_amount": "150", "to_amount": "150", "fees": [],
                                               "version": m["version"]}))
    assert dca.sync(c, today["d"]) == 0
    assert auto(c, plan["id"])["2026-10-12"]["to_amount"] == "150"
    # 往回填暂停：没改过的删掉，单改过的留着
    p = db.get(c, "dca_plans", plan["id"])
    j(client.put(f"/api/dca_plans/{plan['id']}", json={**{k: p[k] for k in db.COLUMNS["dca_plans"]},
                                                      "paused_on": "2026-10-09", "version": p["version"]}))
    assert list(auto(c, plan["id"])) == ["2026-09-28", "2026-09-29", "2026-09-30", "2026-10-08", "2026-10-12"]
    # 有改过的流水，计划删不了；没改过的跟着删
    assert client.delete(f"/api/dca_plans/{plan['id']}", headers=JSON).status_code == 422
    assert len(auto(c, plan["id"])) == 5


def test_amount_change_applies_from_next_day(app):
    client, c, today, cmb, nf = app
    plan = daily_plan(client, cmb, nf)
    p = db.get(c, "dca_plans", plan["id"])  # 还没打开过页面：改以前先按原来的记到今天
    j(client.put(f"/api/dca_plans/{plan['id']}", json={**{k: p[k] for k in db.COLUMNS["dca_plans"]},
                                                      "amount": "300", "version": p["version"]}))
    today["d"] = date(2026, 10, 14)
    j(client.get("/api/summary"))
    amounts = {d: m["to_amount"] for d, m in auto(c, plan["id"]).items()}
    assert amounts["2026-10-12"] == "200" and amounts["2026-10-13"] == amounts["2026-10-14"] == "300"
    j(client.delete(f"/api/dca_plans/{plan['id']}", headers=JSON))  # 都没改过：自动记的跟着删
    assert auto(c, plan["id"]) == {}


def test_index_corrects_days_already_recorded(app):
    client, c, today, cmb, nf = app
    plan = daily_plan(client, cmb, nf)
    j(client.get("/api/summary"))
    # 后来取到上证指数的日线：10-09 没有收盘价（编的，当那天临时休市）
    for d in ("2026-09-28", "2026-09-29", "2026-09-30", "2026-10-08", "2026-10-12"):
        price(c, d, calc.SSE_INDEX, "CNY", 3000)
    s = j(client.get("/api/summary"))
    assert "2026-10-09" not in auto(c, plan["id"])
    p = next(p for p in s["dca_plans"] if p["id"] == plan["id"])
    assert p["done_count"] == 5
    assert calc.symbols_in_use(db.load_all(c)) == {calc.SSE_INDEX: date(2026, 9, 28)}


def test_holiday_alerts(app):
    client, c, today, cmb, nf = app
    daily_plan(client, cmb, nf)
    c.execute("DELETE FROM cn_holidays")
    c.commit()
    s = j(client.get("/api/summary"))
    assert any("2026 年的放假安排还没取到" in a["text"] for a in s["alerts"])
    put_holidays(c, 2026, HOLIDAYS_2026)
    put_holidays(c, 2027, [])
    today["d"] = date(2026, 12, 2)
    s = j(client.get("/api/summary"))
    assert any("2027 年的放假安排国务院还没发" in a["text"] for a in s["alerts"])
    today["d"] = date(2026, 11, 2)
    assert not any("放假安排" in a["text"] for a in j(client.get("/api/summary"))["alerts"])


def test_holidays_refresh(conn):
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    nf = add(conn, "accounts", name="南方基金", region="cn", kind="fund", method="balance")
    asked = []

    def fetch(year):
        asked.append(year)
        return HOLIDAYS_2026 if year == 2026 else []

    assert holidays.refresh(conn, date(2026, 10, 25), fetch=fetch) == {"ok": [], "errors": []}  # 没有每个交易日的计划，不取
    add(conn, "dca_plans", account_id=nf["id"], name="纳斯达克", amount="200", currency="CNY", from_account=cmb["id"],
        freq="daily", start_on="2026-10-26")
    assert holidays.refresh(conn, date(2026, 10, 25), fetch=fetch)["ok"] == [2026, 2027]
    assert holidays.refresh(conn, date(2026, 10, 25), fetch=fetch)["ok"] == []  # 一天取一次
    assert asked == [2026, 2027]
    cal = calc.trading_days(db.load_all(conn))
    assert cal.cn_known(2026) and not cal.cn_known(2027) and not cal.cn_open(date(2026, 10, 5))
    # 第二天取回来是空的、取不到：取到过的不盖掉
    holidays.refresh(conn, date(2026, 10, 26), fetch=lambda y: [])
    assert calc.trading_days(db.load_all(conn)).cn_known(2026)

    def boom(year):
        raise RuntimeError("连不上")
    assert holidays.refresh(conn, date(2026, 10, 27), fetch=boom)["errors"][0].startswith("2026 年")
    assert holidays.parse({"year": 2026, "days": [{"name": "国庆节", "date": "2026-10-01", "isOffDay": True}]}, 2026) \
        == [{"date": "2026-10-01", "off": True}]
    with pytest.raises(ValueError):
        holidays.parse({"year": 2025, "days": []}, 2026)


def test_upgrade_keeps_plans_and_allows_daily(tmp_path):
    """第 9 版的库升级以后：以前的定投计划和确认过的那一期都在，能加每个交易日的计划。"""
    path = tmp_path / "v9.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for v, sql in db.MIGRATIONS[:9]:
        old.executescript(sql)
        old.execute("INSERT INTO schema_migrations VALUES (?, 'x')", (v,))
    old.execute("INSERT INTO accounts (id, name, region, kind, method) VALUES (7, '招行', 'cn', 'bank', 'balance')")
    old.execute("INSERT INTO dca_plans (id, account_id, name, amount, currency, freq, day, start_on, version) "
                "VALUES (3, 7, '沪深300', '1000', 'CNY', 'monthly', 8, '2026-09-01', 2)")
    old.execute("INSERT INTO moves (on_date, from_currency, from_amount, to_account, to_currency, to_amount, "
                "dca_plan_id, dca_due) VALUES ('2026-09-08', 'CNY', '1000', 7, 'CNY', '1000', 3, '2026-09-08')")
    old.commit()
    old.close()

    conn = db.connect(path)
    try:
        p = db.get(conn, "dca_plans", 3)
        assert (p["freq"], p["day"], p["version"], p["skip_us_holidays"]) == ("monthly", 8, 2, None)
        assert db.rows(conn, "SELECT dca_plan_id FROM moves") == [{"dca_plan_id": 3}]
        db.insert(conn, "dca_plans", {"account_id": 7, "name": "纳斯达克", "amount": "200", "currency": "CNY",
                                      "freq": "daily", "day": None, "start_on": "2026-10-26"})
        with pytest.raises(sqlite3.IntegrityError):
            db.insert(conn, "dca_plans", {"account_id": 7, "name": "x", "amount": "1", "currency": "CNY",
                                          "freq": "monthly", "day": None, "start_on": "2026-10-26"})
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()
