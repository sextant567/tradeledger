"""换库（docs/postgres.md）：PG 的第 1 版和 SQLite 第 24 版的表、列、列的先后一一对上；搬家脚本搬得过去、对得上数、不搬进有数的库。
SQLite 那份建表存在 tests/fixtures/sqlite_v24.sql。搬家脚本删的时候这个测试和那份建表一起删（第 8 节 6）。数都是编的。"""
import sqlite3
import subprocess
import sys
from pathlib import Path

from tests.pgtest import testdb
from tradeledger import db

ROOT = Path(__file__).resolve().parent.parent
V24 = (Path(__file__).parent / "fixtures" / "sqlite_v24.sql").read_text(encoding="utf-8")
sys.path.insert(0, str(ROOT / "scripts"))

import sqlite_to_pg  # noqa: E402


def sqlite_v24(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(path)
    c.executescript(V24)
    c.executemany("INSERT INTO schema_migrations VALUES (?, 'x')", [(v,) for v in range(1, 25)])
    return c


def test_pg_tables_match_sqlite_v24(tmp_path, conn):
    src = sqlite_v24(tmp_path / "v24.db")
    names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table'")} - {"schema_migrations"}
    assert names == set(sqlite_to_pg.TABLES)
    for table in sqlite_to_pg.TABLES:
        cols, _, _ = sqlite_to_pg.sqlite_columns(src, table)
        assert sqlite_to_pg.pg_columns(conn, table) == cols + sqlite_to_pg.EXTRA_PG_COLUMNS.get(table, []), table


def test_sqlite_to_pg_copies_checks_and_refuses_a_second_time(tmp_path):
    path = tmp_path / "v24.db"
    src = sqlite_v24(path)
    src.execute("INSERT INTO accounts (id, name, institution, region, kind, method) VALUES "
                "(1, '嘉信', 'schwab', 'us', 'broker', 'polaris'), (5, '招行', 'cmb', 'cn', 'bank', 'balance')")
    src.execute("INSERT INTO moves (id, on_date, from_account, from_currency, from_amount, to_currency, to_amount) "
                "VALUES (9, '2026-10-01', 5, 'CNY', '100.50', 'CNY', '100.50')")
    # 同一天的两条券商流水：rowid 的先后和 id 的先后反着，搬过去要照 rowid
    src.execute("INSERT INTO cash_flows (account_id, id, flow_date, action, amount, source, imported_at) VALUES "
                "(1, 'z', '2026-10-02', 'deposit', '10', 'x', 'x'), (1, 'a', '2026-10-02', 'deposit', '20', 'x', 'x')")
    src.execute("INSERT INTO account_snapshots VALUES (1, '2026-10-02', 0.1, 0.2, 0.30000000000000004, '[]', 'x')")
    src.execute("INSERT INTO changes (id, tbl, pk, op, before, after, at) VALUES (3, 'moves', '9', 'insert', NULL, '{}', 'x')")
    src.commit()
    src.close()
    target = testdb(tmp_path / "pg.db")

    def run():
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "sqlite_to_pg.py"), str(path), "--to", target],
                              capture_output=True, text=True)

    got = run()
    assert got.returncode == 0, got.stdout + got.stderr
    conn = db.connect(target)
    assert [r["id"] for r in db.rows(conn, "SELECT id FROM accounts ORDER BY id")] == [1, 5]
    assert [r["id"] for r in db.rows(conn, "SELECT id FROM cash_flows ORDER BY flow_date, seq")] == ["z", "a"]
    assert conn.execute("SELECT net_deposits FROM account_snapshots").fetchone()[0] == 0.30000000000000004
    assert db.rows(conn, "SELECT from_amount FROM moves") == [{"from_amount": "100.50"}]  # 金额还是原来的字符串
    # 计数器设到了最大编号：新加的接着往后编，不撞原来的
    assert db.insert(conn, "accounts", {"name": "新", "region": "cn", "kind": "bank", "method": "balance"})["id"] == 6
    assert conn.execute("SELECT max(id) FROM changes").fetchone()[0] == 4
    conn.close()

    again = run()  # 库里有数了：不搬，什么都不动
    assert again.returncode == 1 and "空库" in again.stdout
