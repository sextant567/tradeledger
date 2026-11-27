"""把 SQLite 的库搬进 PostgreSQL（docs/postgres.md 第 8 节）：一次性的，切完、留够一段时间以后删。

    uv run python scripts/sqlite_to_pg.py data/tradeledger-before-pg-<日期>.db [--to 连接串]

- SQLite 只读打开，要是第 24 版（最后一版 SQLite 的升级）；PG 那边要是刚建好、升到第 1 版的空库（只有建库就有的嘉信那条）。
- 按外键的先后一张表一张表 COPY 过去，编号原样；cash_flows 按 rowid 的先后写，seq 跟着这个先后；最后把编号的计数器设到最大编号。
- 写完在同一个事务里对数：每张表行数一样，每一行按主键逐列比（两边都转成文字比，浮点数按 repr），cash_flows 的先后一样。
  只写哪张表、哪个主键、哪一列不一样，不打出值（里面是真实的数）。都对上才提交，有一处不对整个回滚，PG 里什么都不留。
"""
from __future__ import annotations

import argparse
import contextlib
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tradeledger import db  # noqa: E402

SQLITE_VERSION = 24

# 外键的先后（被引用的在前）；SQLite 里的表要和这张一模一样，多一张少一张都不搬
TABLES = [
    "accounts", "loans", "loan_payments", "balances", "positions", "dca_plans", "dca_skips", "moves", "trades",
    "rates", "prices", "polaris_reads", "cn_holidays", "settings", "changes", "chats", "chat_messages", "chat_drafts",
    "journal_files", "executions", "cash_flows", "account_snapshots", "trade_notes", "setups", "trade_reviews",
    "symbol_renames", "symbol_profiles", "journal_bars", "journal_cache", "asset_tags", "transfer_links",
    "monthly_archive", "journal_days",
]
EXTRA_PG_COLUMNS = {"cash_flows": ["seq"], "accounts": ["tucked"]}  # PG 多的列（自动填的、后来加的有默认值），不从 SQLite 搬


def sqlite_columns(src: sqlite3.Connection, table: str) -> tuple[list[str], list[str], list[str]]:
    """列名（照先后）、主键的列、REAL 的列。"""
    info = src.execute(f"PRAGMA table_info({table})").fetchall()
    cols = [r[1] for r in info]
    pk = [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])]
    real = [r[1] for r in info if (r[2] or "").upper() == "REAL"]
    return cols, pk, real


def pg_columns(conn, table: str) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position",
        (table,))]


def has_rowid(src: sqlite3.Connection, table: str) -> bool:
    sql = src.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0]
    return "WITHOUT ROWID" not in sql.upper()


def text(v, real: bool):
    if v is None:
        return None
    if real:
        return repr(float(v))
    return str(v)


def check_source(src: sqlite3.Connection) -> list[str]:
    problems = []
    versions = {r[0] for r in src.execute("SELECT version FROM schema_migrations")}
    if versions != set(range(1, SQLITE_VERSION + 1)):
        problems.append(f"SQLite 不是第 {SQLITE_VERSION} 版（升级记录到第 {max(versions, default=0)} 版）：先用 sqlite-final 的代码打开一次升到第 {SQLITE_VERSION} 版")
    have = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")} - {"schema_migrations"}
    if have != set(TABLES):
        problems.append(f"SQLite 的表和要搬的对不上：多了 {sorted(have - set(TABLES))}，少了 {sorted(set(TABLES) - have)}")
    return problems


def check_target(conn) -> list[str]:
    problems = []
    for table in TABLES:
        n = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        if table == "accounts" and n == 1 and conn.execute("SELECT method FROM accounts").fetchone()[0] == "polaris":
            continue  # 建库就有的嘉信那条
        if n:
            problems.append(f"PG 的 {table} 里已经有 {n} 行：要搬进一个刚建好的空库")
    return problems


def copy_table(src: sqlite3.Connection, conn, table: str) -> int:
    cols, _, _ = sqlite_columns(src, table)
    order = " ORDER BY rowid" if has_rowid(src, table) else ""
    names = ", ".join(cols)
    n = 0
    with conn.cursor().copy(f"COPY {table} ({names}) FROM STDIN") as cp:
        for row in src.execute(f"SELECT {names} FROM {table}{order}"):
            cp.write_row(tuple(row))
            n += 1
    return n


def reset_ids(conn, table: str) -> None:
    if "id" not in pg_columns(conn, table):
        return
    seq = conn.execute("SELECT pg_get_serial_sequence(%s, 'id')", (table,)).fetchone()[0]
    if seq:  # 有的表的 id 是文字（成交、流水的指纹），没有计数器
        conn.execute(f"SELECT setval(%s, COALESCE((SELECT max(id) FROM {table}), 1), (SELECT max(id) IS NOT NULL FROM {table}))", (seq,))


def compare(src: sqlite3.Connection, conn, table: str) -> list[str]:
    cols, pk, real = sqlite_columns(src, table)
    key_cols = pk or ["rowid"]
    names = ", ".join(cols)

    def keyed(rows):
        return {tuple(str(r[cols.index(k)]) for k in key_cols): r for r in rows}

    mine = keyed(src.execute(f"SELECT {names} FROM {table}").fetchall())
    theirs = keyed(conn.execute(f"SELECT {names} FROM {table}").fetchall())
    out = []
    if len(mine) != len(theirs):
        out.append(f"{table}：行数不一样（SQLite {len(mine)}，PG {len(theirs)}）")
    for key in sorted(set(mine) | set(theirs)):
        where = f"{table} {'/'.join(key_cols)}={'/'.join(key)}"
        if key not in theirs or key not in mine:
            out.append(f"{where}：{'PG 里没有' if key not in theirs else 'SQLite 里没有'}")
            continue
        for i, col in enumerate(cols):
            if text(mine[key][i], col in real) != text(theirs[key][i], col in real):
                out.append(f"{where}：{col} 不一样")
    if table == "cash_flows":
        a = [tuple(r) for r in src.execute("SELECT account_id, id FROM cash_flows ORDER BY rowid")]
        b = [tuple(r) for r in conn.execute("SELECT account_id, id FROM cash_flows ORDER BY seq")]
        if a != b:
            out.append("cash_flows：先后（rowid 和 seq）不一样")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sqlite", type=Path, help="SQLite 的库（快照）")
    ap.add_argument("--to", help="PG 的连接串，没写是 TRADELEDGER_DB / 本机的 tradeledger")
    a = ap.parse_args()
    if not a.sqlite.is_file():
        ap.error(f"没有 {a.sqlite}")
    with contextlib.closing(sqlite3.connect(f"file:{a.sqlite}?mode=ro", uri=True)) as src:
        problems = check_source(src)
        if problems:
            print("\n".join(problems))
            return 1
        conn = db.connect(a.to)
        try:
            problems = check_target(conn)
            for table in TABLES:
                cols, _, _ = sqlite_columns(src, table)
                if pg_columns(conn, table) != cols + EXTRA_PG_COLUMNS.get(table, []):
                    problems.append(f"{table}：PG 的列（或者列的先后）和 SQLite 的对不上")
            if problems:
                print("\n".join(problems))
                return 1
            found: list[str] = []
            try:
                with conn.transaction():
                    conn.execute("DELETE FROM accounts")  # 建库时加的嘉信那条，SQLite 里有原来的（编号照旧）
                    counts = {table: copy_table(src, conn, table) for table in TABLES}
                    for table in TABLES:
                        reset_ids(conn, table)
                    for table in TABLES:
                        found += compare(src, conn, table)
                    if found:
                        raise db.Rollback()
            finally:
                for line in found:
                    print(line)
            if found:
                print(f"{len(found)} 处对不上，整个回滚了，PG 里什么都没留")
                return 1
            print("搬完了，每张表、每一行、每一列都对上了：")
            print("，".join(f"{t} {n}" for t, n in counts.items()))
            return 0
        finally:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
