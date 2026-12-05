"""接口：只认本机、版本冲突、修改记录放回去、不存完整卡号、确认还款、导入。"""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from tradeledger import calc, db, importer
from tradeledger.server import create_app
from tests.pgtest import testdb


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(testdb(tmp_path / "t.db"), static_dir=None), base_url="http://127.0.0.1:8100")


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


ACCOUNT = {"name": "招行", "region": "cn", "kind": "bank", "method": "balance", "last4": "1234"}
LOAN = {"name": "消费贷", "currency": "CNY", "principal": "100000", "annual_rate_pct": "3.6", "months": 12,
        "first_due": "2026-01-15", "method": "annuity"}


def test_only_local_host_and_json(tmp_path):
    app = create_app(testdb(tmp_path / "t.db"), static_dir=None)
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
    assert next(x for x in s["accounts"] if x["id"] == a["id"])["name"] == "招行"
    # 删掉再放回来，还是原来的编号
    ok(client.delete(f"/api/accounts/{a['id']}", headers={"content-type": "application/json"}))
    dele = ok(client.get("/api/changes"))[0]
    assert dele["op"] == "delete"
    ok(client.post(f"/api/changes/{dele['id']}/revert", json={}))
    assert a["id"] in [x["id"] for x in ok(client.get("/api/summary"))["accounts"]]


def test_refuses_full_card_numbers(client):
    r = client.post("/api/accounts", json={**ACCOUNT, "last4": "6222021234567890"})
    assert r.status_code == 422
    r = client.post("/api/accounts", json={**ACCOUNT, "last4": None, "note": "卡号 6222 0212 3456 7890"})
    assert r.status_code == 422 and "卡号" in r.json()["detail"]


def test_account_with_history_cannot_be_deleted(client):
    a = ok(client.post("/api/accounts", json=ACCOUNT))
    ok(client.post("/api/balances", json={"account_id": a["id"], "currency": "CNY", "on_date": "2026-10-01", "amount": "1"}))
    r = client.delete(f"/api/accounts/{a['id']}", headers={"content-type": "application/json"})
    assert r.status_code == 422 and "销户日期" in r.json()["detail"]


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
}


def test_importer_writes_checklist(tmp_path):
    path = tmp_path / "checklist.json"
    path.write_text(json.dumps(CHECKLIST, ensure_ascii=False), encoding="utf-8")
    conn = db.connect(testdb(tmp_path / "i.db"))
    counts = importer.run(conn, importer.load(path), dry_run=True)
    assert counts["accounts"] == 2
    assert db.rows(conn, "SELECT * FROM accounts WHERE method != 'journal'") == []  # 只检查，不写
    counts = importer.run(conn, importer.load(path))
    assert counts == {"accounts": 2, "loans": 1, "loan_payments": 1, "balances": 1, "positions": 1, "trades": 0,
                      "dca_plans": 1, "moves": 1}
    loan = db.rows(conn, "SELECT * FROM loans")[0]
    cmb = db.rows(conn, "SELECT id FROM accounts WHERE name = %s", (CHECKLIST["accounts"][0]["name"],))[0]["id"]
    assert loan["note"] == "来源：合同.pdf 第 2 页" and loan["account_id"] == cmb  # 编号不一定是 2：dry-run 回滚了也占号
    assert len(db.rows(conn, "SELECT * FROM loan_payments WHERE kind = 'scheduled'")) == 6


def test_importer_all_or_nothing_and_refuses_ids(tmp_path):
    conn = db.connect(testdb(tmp_path / "i.db"))
    bad = {"accounts": [CHECKLIST["accounts"][0], {**CHECKLIST["accounts"][1], "note": "身份证 11010519491231002X"}]}
    with pytest.raises(importer.ImportError_, match="accounts 第 2 条"):
        importer.run(conn, bad)
    assert db.rows(conn, "SELECT * FROM accounts WHERE method != 'journal'") == []
    with pytest.raises(importer.ImportError_, match="在清单里没有"):
        importer.run(conn, {"balances": [{"account": "nope", "currency": "CNY", "on_date": "2026-10-24", "amount": "1"}]})


def test_loan_dates_checked(client):
    """放款日要早于第一期，到期日要晚于倒数第二期；按天计息的最后一期是到期日。"""
    r = client.post("/api/loans", json={**LOAN, "disbursed_on": "2026-01-15"})
    assert r.status_code == 422 and "放款日须早于首期还款日" in r.text
    r = client.post("/api/loans", json={**LOAN, "matures_on": "2026-11-15"})
    assert r.status_code == 422 and "到期日须晚于倒数第二期还款日 2026-11-15" in r.text
    l = ok(client.post("/api/loans", json={**LOAN, "disbursed_on": "2025-12-20", "matures_on": "2026-12-20",
                                           "interest_basis": "daily"}))
    assert (l["interest_basis"], l["disbursed_on"], l["matures_on"]) == ("daily", "2025-12-20", "2026-12-20")
    view = ok(client.get("/api/summary"))["loans"][0]
    assert view["schedule"][0]["interest"] == 260.0  # 12-20 到 01-15 共 26 天，每天 10 元
    assert view["schedule"][-1]["due"] == "2026-12-20"
    assert ok(client.post("/api/loans", json=LOAN))["interest_basis"] == "monthly"


def test_paid_early_is_not_taken_twice(client, monkeypatch):
    """还没到应还日就还了：不写日期的按今天记，接着填余额，到了应还日不再减一次。"""
    today = {"d": date(2026, 3, 3)}
    monkeypatch.setattr(calc, "today_bj", lambda now=None: today["d"])
    a = ok(client.post("/api/accounts", json=ACCOUNT))
    ok(client.post("/api/balances", json={"account_id": a["id"], "currency": "CNY", "on_date": "2026-01-01",
                                          "amount": "60000", "is_opening": True}))
    loan = ok(client.post("/api/loans", json={**LOAN, "account_id": a["id"]}))
    assert ok(client.post(f"/api/loans/{loan['id']}/confirm", json={"period": 1}))["paid_on"] == "2026-01-15"
    assert ok(client.post(f"/api/loans/{loan['id']}/confirm", json={"period": 2}))["paid_on"] == "2026-02-15"
    p3 = ok(client.post(f"/api/loans/{loan['id']}/confirm", json={"period": 3}))
    assert p3["paid_on"] == "2026-03-03"  # 应还 03-15

    def view():
        acct = next(x for x in ok(client.get("/api/summary"))["accounts"] if x["id"] == a["id"])
        return acct["rows"][0]["value"], next(e["status"] for e in acct["flow_events"] if e["period"] == 3)

    assert view()[1] == "counted"  # 马上算进现值，不是「还没到那天」
    ok(client.post("/api/balances", json={"account_id": a["id"], "currency": "CNY", "on_date": "2026-03-03", "amount": "30000"}))
    assert view() == (30000.0, "in_fill")
    today["d"] = date(2026, 3, 16)
    assert view() == (30000.0, "in_fill")


def test_paid_on_cannot_be_later_than_today(client, monkeypatch):
    """还款是已经发生的事：确认、提前还款、改日子都不能写以后的；到上个月都按计划还了也只记到今天。"""
    monkeypatch.setattr(calc, "today_bj", lambda now=None: date(2026, 3, 3))
    loan = ok(client.post("/api/loans", json=LOAN))
    r = client.post(f"/api/loans/{loan['id']}/confirm", json={"period": 3, "paid_on": "2026-03-15"})
    assert r.status_code == 422 and "不能晚于今天" in r.text
    prepay = {"loan_id": loan["id"], "kind": "prepay", "amount": "1000"}
    r = client.post("/api/loan_payments", json={**prepay, "paid_on": "2026-03-04"})
    assert r.status_code == 422 and "不能晚于今天" in r.text
    p = ok(client.post("/api/loan_payments", json={**prepay, "paid_on": "2026-03-03"}))
    r = client.put(f"/api/loan_payments/{p['id']}", json={**prepay, "paid_on": "2026-03-04", "version": p["version"]})
    assert r.status_code == 422 and "不能晚于今天" in r.text
    assert ok(client.post(f"/api/loans/{loan['id']}/confirm-through", json={"until": "2026-12-31"}))["confirmed"] == 2


def test_payment_principal(client):
    """还款可以填其中本金，不能比金额多；确认时填的照存，这一期按填的分。"""
    loan = ok(client.post("/api/loans", json=LOAN))
    r = client.post("/api/loan_payments", json={"loan_id": loan["id"], "kind": "prepay", "paid_on": "2026-01-20",
                                                "amount": "100", "principal": "101"})
    assert r.status_code == 422 and "其中本金不能超过金额" in r.text
    p = ok(client.post(f"/api/loans/{loan['id']}/confirm", json={"period": 1, "amount": "8400", "principal": "8200",
                                                                 "paid_on": "2026-01-10"}))
    assert p["principal"] == "8200"
    row = ok(client.get("/api/summary"))["loans"][0]["schedule"][0]
    assert (row["payment"], row["interest"], row["principal"]) == (8400.0, 200.0, 8200.0)


def test_target_allocation(client):
    """目标配置（12-05）：每类占资产合计的百分之几，加起来要是 100、空着算 0；差 5 个百分点以上的标出来；都空着是不定了。"""
    bank = ok(client.post("/api/accounts", json=ACCOUNT))["id"]
    fund = ok(client.post("/api/accounts", json={"name": "某基金平台", "region": "cn", "kind": "fund", "method": "balance"}))["id"]
    ok(client.post("/api/balances", json={"account_id": bank, "currency": "CNY", "on_date": "2026-10-01", "amount": "60000"}))
    ok(client.post("/api/balances", json={"account_id": fund, "currency": "CNY", "on_date": "2026-10-01", "amount": "40000"}))
    assert ok(client.get("/api/summary"))["allocation"] is None  # 没定目标
    r = client.put("/api/settings/targets", json={"cash": 30, "fund": 60})
    assert r.status_code == 422 and "加起来要是 100，现在是 90" in r.json()["detail"]
    assert client.put("/api/settings/targets", json={"cash": 130, "fund": -30}).status_code == 422
    assert client.put("/api/settings/targets", json={"cash": 30, "fund": 70, "band": 0}).status_code == 422
    assert ok(client.put("/api/settings/targets", json={"cash": 30, "fund": 50, "stock": 20}))["targets"] == {
        "classes": {"cash": 30, "stock": 20, "fund": 50, "wealth": 0, "option": 0, "futures": 0}, "band": 5}
    a = ok(client.get("/api/summary"))["allocation"]
    rows = {r["key"]: r for r in a["rows"]}
    assert set(rows) == {"cash", "stock", "fund"}  # 没有、也没定目标的不列
    assert (rows["cash"]["pct"], rows["cash"]["target"], rows["cash"]["drift"], rows["cash"]["far"]) == (60, 30, 30, True)
    assert (rows["fund"]["drift"], rows["fund"]["far"]) == (-10, True)
    assert (rows["stock"]["pct"], rows["stock"]["drift"], rows["stock"]["far"]) == (0, -20, True)
    ok(client.put("/api/settings/targets", json={"cash": 58, "fund": 42, "band": 3}))
    rows = {r["key"]: r for r in ok(client.get("/api/summary"))["allocation"]["rows"]}
    assert not rows["cash"]["far"] and not rows["fund"]["far"]  # 差 2 个百分点，没到 3
    assert ok(client.put("/api/settings/targets", json={}))["targets"] is None  # 都空着：清掉
    assert ok(client.get("/api/summary"))["allocation"] is None
