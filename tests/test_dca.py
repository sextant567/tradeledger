"""定投的应扣期数和确认（方案第 7 节）。"""

from datetime import date

from fastapi.testclient import TestClient

from ledger.calc import dca_dues
from ledger.server import create_app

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

    from ledger import db
    s = summary(db.connect(db_file))
    a = next(a for a in s["accounts"] if a["id"] == ant["id"])
    assert a["rows"][0]["invested"] == 1000
    # 10-08 那期过了还没确认：在这个月里列出来，能直接点「已扣」；提醒里不再写一遍
    row = next(r for r in s["this_month"]["dca"] if r["due"] == date(2026, 10, 8))
    assert not row["confirmed"] and row["overdue"]
    assert not any("沪深300" in a["text"] for a in s["alerts"])
    assert s["monthly_out"]["dca"] == 1000
