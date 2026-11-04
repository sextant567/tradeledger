"""常用机构清单（写在代码里，不在库里）；挑了机构的账户按机构填名称、地区、类型、记法；新加坡算境外；旧库升级不丢数据。"""

import json
import re
import sqlite3
from typing import get_args

import pytest
from fastapi.testclient import TestClient

from tradeledger import db, importer, institutions
from tradeledger.server import AccountIn, create_app, to_row

from .conftest import add, rate, summary


def _options(field: str) -> set[str]:
    return set(get_args(AccountIn.model_fields[field].annotation))


def test_catalog_is_well_formed():
    ids = [i["id"] for i in institutions.INSTITUTIONS]
    assert len(ids) == len(set(ids)), "代号重复"
    regions, kinds, methods = _options("region"), _options("kind"), _options("method")
    for i in institutions.INSTITUTIONS:
        assert re.fullmatch(r"[a-z][a-z0-9_]*", i["id"]), i["id"]
        assert i["short"] and i["name"] and i["en"], i["id"]
        assert i["region"] in regions and i["kind"] in kinds and i["method"] in methods, i["id"]
        assert i["currencies"] and all(re.fullmatch(r"[A-Z]{3}", c) for c in i["currencies"]), i["id"]
        assert (i["place"] is not None) == (i["region"] == "other"), i["id"]
    # 挑的时候一行写中文全称：全称不重复，不会看错
    names = [i["name"] for i in institutions.INSTITUTIONS]
    assert len(names) == len(set(names)), "全称重复"
    # 同一个地区里叫法不重复，挑完不会认错
    seen = {}
    for i in institutions.INSTITUTIONS:
        key = (i["region"], i["short"])
        assert key not in seen, f"{i['id']} 和 {seen.get(key)} 叫法一样"
        seen[key] = i["id"]
    # 内地、香港、美国、新加坡的银行和券商都有；没有默认读 Polaris 的（自动同步的那条建库就有），嘉信再加按持仓
    for region in ("cn", "hk", "us", "sg"):
        for kind in ("bank", "broker"):
            assert any(i["region"] == region and i["kind"] == kind for i in institutions.INSTITUTIONS), (region, kind)
    # 期货公司、期货商（10-29 加的）：内地、香港、美国、新加坡都有，类型是期货、不是券商
    for region in ("cn", "hk", "us", "sg"):
        assert any(i["region"] == region and i["kind"] == "futures" for i in institutions.INSTITUTIONS), region
    assert not [i["id"] for i in institutions.INSTITUTIONS if i["method"] == "polaris"]
    assert institutions.get("schwab")["method"] == "holdings"
    assert institutions.get("futu")["method"] == "holdings" and institutions.get("cmb")["method"] == "balance"
    # 基金公司自己的 App 也在（南方基金这些）
    assert {"southern", "efund", "chinaamc"} <= set(institutions.BY_ID)


def test_pinyin_for_search():
    """拼音随清单发给页面搜：一个字一段，多音字几种读法都给；没有汉字的不给。"""
    for i in institutions.INSTITUTIONS:
        assert all(re.fullmatch(r"[a-z]+(/[a-z]+)*( [a-z]+(/[a-z]+)*)*", p) for p in i["pinyin"]), i["id"]
    assert "nan fang ji jin" in institutions.get("southern")["pinyin"]
    assert "chang" in institutions.get("longbridge_hk")["pinyin"][0].split(" ")[0].split("/")
    assert institutions.get("robinhood")["pinyin"] == []


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "t.db", static_dir=None), base_url="http://127.0.0.1:8100")


def test_account_from_institution(client):
    listed = client.get("/api/institutions").json()
    assert {i["id"] for i in listed} == set(institutions.BY_ID)
    # 只写机构：名称、地区、类型按机构填（记法 10-28 起不分，都是 balance）
    a = client.post("/api/accounts", json={"institution": "dbs"}).json()
    assert (a["name"], a["institution"], a["region"], a["kind"], a["method"]) == ("星展", "dbs", "sg", "bank", "balance")
    f = client.post("/api/accounts", json={"institution": "amp"}).json()
    assert (f["name"], f["region"], f["kind"]) == ("AMP", "us", "futures")
    # 写了的不改
    b = client.post("/api/accounts", json={"institution": "hsbc_hk", "name": "汇丰港币", "method": "holdings"}).json()
    assert (b["name"], b["region"], b["method"]) == ("汇丰港币", "hk", "balance")
    # 清单里没有的机构不收；不挑机构的照旧
    r = client.post("/api/accounts", json={"institution": "nope"})
    assert r.status_code == 422 and "机构清单里没有" in r.text
    c = client.post("/api/accounts", json={"name": "某某理财", "region": "cn", "kind": "wealth", "method": "balance"}).json()
    assert c["institution"] is None


def test_singapore_is_foreign(conn):
    """新加坡算境外：内地汇过去是跨境汇款，按地区汇总单独一行。"""
    rate(conn, "2025-12-31", "SGD", "5.4")
    dbs = add(conn, "accounts", institution="dbs")["id"]
    cmb = add(conn, "accounts", institution="cmb")["id"]
    add(conn, "balances", account_id=dbs, currency="SGD", on_date="2025-06-01", amount="1000", is_opening=True)
    add(conn, "moves", on_date="2025-07-01", from_account=cmb, from_currency="CNY", from_amount="5400",
        to_account=dbs, to_currency="SGD", to_amount="1000", arrived_on="2025-07-03")
    s = summary(conn)
    assert s["moves"][0]["kind"] == "remit"
    assert "新加坡" in [r["name"] for r in s["by_region"]]


def test_importer_fills_from_institution(conn):
    counts = importer.run(conn, {"accounts": [{"ref": "f", "institution": "futu", "source": "富途结单.pdf 第 1 页"}],
                                 "balances": [{"account": "f", "currency": "HKD", "on_date": "2026-10-01", "amount": "100"}]})
    assert counts["accounts"] == 1
    a = db.rows(conn, "SELECT * FROM accounts WHERE method != 'polaris'")[0]
    assert (a["name"], a["region"], a["kind"], a["method"], a["institution"]) == ("富途", "hk", "broker", "balance", "futu")


def test_upgrade_from_first_version_keeps_data(tmp_path):
    """第 1 版的库（没有机构那一列、地区不能写新加坡）升级以后数据、外键都在，修改记录还能放回去。"""
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("PRAGMA foreign_keys = ON")
    old.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    old.executescript(db.MIGRATIONS[0][1])
    old.execute("INSERT INTO schema_migrations VALUES (1, '2026-10-24T10:00:00+08:00')")
    old.execute("INSERT INTO accounts (id, name, region, kind, method, version) VALUES (7, '招行', 'cn', 'bank', 'balance', 2)")
    old.execute("INSERT INTO balances (account_id, currency, on_date, amount) VALUES (7, 'CNY', '2026-10-01', '100')")
    before = {"id": 7, "name": "招行老名字", "region": "cn", "kind": "bank", "method": "balance", "last4": None,
              "note": None, "closed_on": None, "version": 1}
    after = {**before, "name": "招行", "version": 2}
    old.execute("INSERT INTO changes (tbl, pk, op, before, after, at) VALUES ('accounts', '7', 'update', ?, ?, 'x')",
                (json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False)))
    old.commit()
    old.close()

    conn = db.connect(path)
    try:
        assert [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")] == [
            v for v, _ in db.MIGRATIONS]
        a = db.get(conn, "accounts", 7)
        assert (a["name"], a["version"], a["institution"]) == ("招行", 2, None)
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):  # 外键还管用
            with conn:
                conn.execute("INSERT INTO balances (account_id, currency, on_date, amount) VALUES (99, 'CNY', '2026-10-01', '1')")
        add(conn, "accounts", name="星展", region="sg", kind="bank", method="balance")
        # 加列以前记的修改，放回去时新列按空的
        change = next(c for c in db.list_changes(conn) if c["tbl"] == "accounts" and c["op"] == "update")
        db.revert(conn, change["id"])
        assert db.get(conn, "accounts", 7)["name"] == "招行老名字"
        assert summary(conn)["accounts"][0]["name"] == "招行老名字"
        # 境外收益不做了：表删了
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'foreign_income'").fetchone() is None
    finally:
        conn.close()


def test_upgrade_adds_futures_kind(tmp_path, monkeypatch):
    """第 17 版的库升级（类型加期货，重建账户这张表）：账户一条不少，编号、机构、版本、下面的余额都在，外键对得上；
    升级以后能加期货户；升级以前记的修改还能放回去。"""
    path = tmp_path / "v16.db"
    monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:16])
    monkeypatch.setitem(db.COLUMNS, "accounts", [c for c in db.COLUMNS["accounts"] if c != "purpose"])  # 第 20 版才有用途
    old = db.connect(path)
    a = db.insert(old, "accounts", {k: v for k, v in to_row("accounts", {"institution": "hsbc_hk"}).items() if k != "purpose"})
    add(old, "balances", account_id=a["id"], currency="HKD", on_date="2026-10-01", amount="100")
    db.update(old, "accounts", a["id"], {c: a[c] for c in db.COLUMNS["accounts"]} | {"name": "某港银"}, a["version"])
    with pytest.raises(sqlite3.IntegrityError):  # 升级以前记不了期货
        with old:
            old.execute("INSERT INTO accounts (name, region, kind, method) VALUES ('某期货公司', 'cn', 'futures', 'balance')")
    before = db.rows(old, "SELECT * FROM accounts ORDER BY id")
    old.close()
    monkeypatch.undo()

    conn = db.connect(path)
    try:
        assert [{k: v for k, v in r.items() if k != "purpose"} for r in db.rows(conn, "SELECT * FROM accounts ORDER BY id")] == before
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.rows(conn, "SELECT account_id FROM balances") == [{"account_id": a["id"]}]
        f = add(conn, "accounts", institution="citic_fut")
        assert (f["name"], f["region"], f["kind"]) == ("中信期货", "cn", "futures")
        change = next(c for c in db.list_changes(conn) if c["tbl"] == "accounts" and c["op"] == "update")
        db.revert(conn, change["id"])
        assert db.get(conn, "accounts", a["id"])["name"] == a["name"]
    finally:
        conn.close()
