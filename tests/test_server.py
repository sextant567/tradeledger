"""接口：只认本机、版本冲突、修改记录放回去、不存完整卡号、确认还款、备份、导入。"""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from ledger import backup, db, importer
from ledger.server import create_app


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "t.db", static_dir=None), base_url="http://127.0.0.1:8100")


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


ACCOUNT = {"name": "招行", "region": "cn", "kind": "bank", "method": "balance", "last4": "1234"}
LOAN = {"name": "消费贷", "currency": "CNY", "principal": "100000", "annual_rate_pct": "3.6", "months": 12,
        "first_due": "2026-01-15", "method": "annuity"}


def test_only_local_host_and_json(tmp_path):
    app = create_app(tmp_path / "t.db", static_dir=None)
    evil = TestClient(app, base_url="http://evil.example:8100")
    assert evil.get("/api/summary").status_code == 403
    c = TestClient(app, base_url="http://localhost:8100")
    assert c.get("/api/summary").status_code == 200
    assert c.post("/api/accounts", content="name=x", headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 415
    assert c.post("/api/accounts", json=ACCOUNT, headers={"origin": "http://evil.example"}).status_code == 403
    assert c.post("/api/accounts", json=ACCOUNT, headers={"origin": "http://localhost:8100"}).status_code == 200


def test_version_conflict_and_revert(client):
    a = ok(client.post("/api/accounts", json=ACCOUNT))
    b = ok(client.put(f"/api/accounts/{a['id']}", json={**ACCOUNT, "name": "招商银行", "version": a["version"]}))
    assert b["version"] == 2
    # 另一个页面还拿着第 1 版：不覆盖
    r = client.put(f"/api/accounts/{a['id']}", json={**ACCOUNT, "name": "别的", "version": 1})
    assert r.status_code == 409
    changes = ok(client.get("/api/changes"))
    upd = next(c for c in changes if c["op"] == "update")
    assert upd["before"]["name"] == "招行" and upd["after"]["name"] == "招商银行"
    ok(client.post(f"/api/changes/{upd['id']}/revert", json={}))
    s = ok(client.get("/api/summary"))
    assert s["accounts"][0]["name"] == "招行"
    # 删掉再放回来，还是原来的编号
    ok(client.delete(f"/api/accounts/{a['id']}", headers={"content-type": "application/json"}))
    dele = ok(client.get("/api/changes"))[0]
    assert dele["op"] == "delete"
    ok(client.post(f"/api/changes/{dele['id']}/revert", json={}))
    assert ok(client.get("/api/summary"))["accounts"][0]["id"] == a["id"]


def test_refuses_full_card_numbers(client):
    r = client.post("/api/accounts", json={**ACCOUNT, "last4": "6222021234567890"})
    assert r.status_code == 422
    r = client.post("/api/accounts", json={**ACCOUNT, "last4": None, "note": "卡号 6222 0212 3456 7890"})
    assert r.status_code == 422 and "卡号" in r.json()["detail"]


def test_account_with_history_cannot_be_deleted(client):
    a = ok(client.post("/api/accounts", json=ACCOUNT))
    ok(client.post("/api/balances", json={"account_id": a["id"], "currency": "CNY", "on_date": "2026-10-01", "amount": "1"}))
    r = client.delete(f"/api/accounts/{a['id']}", headers={"content-type": "application/json"})
    assert r.status_code == 422 and "关掉的日期" in r.json()["detail"]


def test_confirm_and_confirm_through(client):
    loan = ok(client.post("/api/loans", json=LOAN))
    r = ok(client.post(f"/api/loans/{loan['id']}/confirm-through", json={"until": "2026-06-30"}))
    assert r["confirmed"] == 6
    p7 = ok(client.post(f"/api/loans/{loan['id']}/confirm", json={"period": 7, "amount": "8000", "paid_on": "2026-07-16"}))
    assert p7["amount"] == "8000"
    assert client.post(f"/api/loans/{loan['id']}/confirm", json={"period": 7}).status_code == 409
    ok(client.post("/api/loan_payments", json={"loan_id": loan["id"], "kind": "prepay", "paid_on": "2026-07-20",
                                              "amount": "30000", "recalc": "reduce"}))
    s = ok(client.get("/api/summary"))
    l = s["loans"][0]
    assert l["confirmed_count"] == 7
    assert l["schedule"][6]["short"] == pytest.approx(496.73)
    # 删贷款时还款记录一起删，都有修改记录
    ok(client.delete(f"/api/loans/{loan['id']}", headers={"content-type": "application/json"}))
    ops = [(c["tbl"], c["op"]) for c in ok(client.get("/api/changes"))[:9]]
    assert ("loans", "delete") in ops and ops.count(("loan_payments", "delete")) == 8


def test_manual_rate_endpoint(client):
    ok(client.put("/api/rates/USD/2026-12-31", json={"cny": "7.0288"}))
    assert ok(client.get("/api/changes"))[0]["tbl"] == "rates"
    ok(client.delete("/api/rates/USD/2026-12-31", headers={"content-type": "application/json"}))
    assert client.delete("/api/rates/USD/2026-12-31", headers={"content-type": "application/json"}).status_code == 404


def test_backup(tmp_path, conn):
    disk = tmp_path / "disk"
    disk.mkdir()
    with pytest.raises(backup.BackupError, match="先填"):
        backup.backup(conn)
    with pytest.raises(backup.BackupError, match="没插"):
        backup.backup(conn, "/Volumes/不存在的硬盘-ledger-test/ledger-backup")
    with pytest.raises(backup.BackupError, match="ledger 文件夹里"):
        backup.backup(conn, str(db.ROOT / "backups"))
    r = backup.backup(conn, str(disk / "ledger-backup"))
    import sqlite3
    copy = sqlite3.connect(r["path"])
    assert copy.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] >= 1
    copy.close()
    assert db.setting(conn, "backup_dir") == str(disk / "ledger-backup")
    assert db.setting(conn, "last_backup_at")
    backup.backup(conn)  # 第二次用记下来的文件夹


CHECKLIST = {
    "accounts": [
        {"ref": "cmb", "name": "招行", "region": "cn", "kind": "bank", "method": "balance", "last4": "1234",
         "source": "招行对账单.pdf 第 1 页"},
        {"ref": "futu", "name": "富途", "region": "hk", "kind": "broker", "method": "holdings"},
    ],
    "loans": [{"ref": "car", "name": "车贷", "currency": "CNY", "principal": "100000", "annual_rate_pct": "3.6",
               "months": 12, "first_due": "2026-01-15", "method": "annuity", "account": "cmb",
               "confirmed_through": "2026-06-30", "source": "合同.pdf 第 2 页"}],
    "loan_payments": [{"loan": "car", "kind": "prepay", "paid_on": "2026-06-20", "amount": "30000"}],
    "balances": [{"account": "cmb", "currency": "CNY", "on_date": "2026-10-24", "amount": "50000", "is_opening": True}],
    "positions": [{"account": "futu", "on_date": "2026-10-24", "symbol": "0700.HK", "quantity": "200"}],
    "dca_plans": [{"ref": "hs300", "account": "cmb", "name": "沪深300", "amount": "1000", "currency": "CNY",
                   "freq": "monthly", "day": 8, "start_on": "2026-11-01"}],
    "moves": [{"on_date": "2026-10-10", "from_account": "cmb", "from_currency": "CNY", "from_amount": "66800",
               "to_account": "cmb", "to_currency": "USD", "to_amount": "10000"}],
    "foreign_income": [{"account": "futu", "year": 2025, "currency": "HKD", "dividends": "1200",
                        "source": "富途年结单.pdf 第 3 页"}],
    "rates": [{"on_date": "2025-12-31", "currency": "HKD", "cny": "0.9"}],
}


def test_importer_writes_checklist(tmp_path):
    path = tmp_path / "checklist.json"
    path.write_text(json.dumps(CHECKLIST, ensure_ascii=False), encoding="utf-8")
    conn = db.connect(tmp_path / "i.db")
    counts = importer.run(conn, importer.load(path), dry_run=True)
    assert counts["accounts"] == 2
    assert db.rows(conn, "SELECT * FROM accounts") == []  # 只检查，不写
    counts = importer.run(conn, importer.load(path))
    assert counts == {"accounts": 2, "loans": 1, "loan_payments": 1, "balances": 1, "positions": 1, "dca_plans": 1,
                      "moves": 1, "foreign_income": 1, "rates": 1}
    loan = db.rows(conn, "SELECT * FROM loans")[0]
    assert loan["note"] == "来源：合同.pdf 第 2 页" and loan["account_id"] == 1
    assert len(db.rows(conn, "SELECT * FROM loan_payments WHERE kind = 'scheduled'")) == 6
    assert db.rows(conn, "SELECT source FROM foreign_income")[0]["source"] == "富途年结单.pdf 第 3 页"
    assert db.rows(conn, "SELECT source FROM rates")[0]["source"] == "manual"


def test_importer_all_or_nothing_and_refuses_ids(tmp_path):
    conn = db.connect(tmp_path / "i.db")
    bad = {"accounts": [CHECKLIST["accounts"][0], {**CHECKLIST["accounts"][1], "note": "身份证 11010519491231002X"}]}
    with pytest.raises(importer.ImportError_, match="accounts 第 2 条"):
        importer.run(conn, bad)
    assert db.rows(conn, "SELECT * FROM accounts") == []
    with pytest.raises(importer.ImportError_, match="在清单里没有"):
        importer.run(conn, {"balances": [{"account": "nope", "currency": "CNY", "on_date": "2026-10-24", "amount": "1"}]})
