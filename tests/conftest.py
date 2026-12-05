"""测试里的数都是编的。每个测试一个临时库（tests/pgtest.py 起的临时 PG 上），不碰真库。"""

import json
import os
from datetime import date, datetime
from decimal import Decimal

import pytest

from tests import pgtest
from tests.pgtest import testdb
from tradeledger import calc, db, monthly
from tradeledger.server import to_row


@pytest.fixture(scope="session", autouse=True)
def pg_cluster():
    pgtest.CLUSTER = pgtest.Cluster()
    # 没给库的代码连到这个不存在的库上，当场报错，不会连到真库
    os.environ["TRADELEDGER_DB"] = pgtest.CLUSTER.dsn("no_database_given")
    # 读页面只读了最近的汇率，却按更早的日子查了（补算时该存的没存）：测试里直接报错，不悄悄用全部的汇率重算（ledger.recent_first）
    os.environ["TRADELEDGER_STRICT_RATES"] = "1"
    yield pgtest.CLUSTER
    pgtest.CLUSTER.stop()
    pgtest.CLUSTER = None


@pytest.fixture(autouse=True)
def _fresh_databases(tmp_path, monkeypatch):
    """每个测试：交易日志的缓存放这个测试的临时目录（以前在库的旁边）；测完删掉这个测试建的库。"""
    monkeypatch.setenv("TRADELEDGER_CACHE", str(tmp_path / "journal_cache"))
    yield
    pgtest.CLUSTER.drop_made()


@pytest.fixture
def conn(tmp_path):
    c = db.connect(testdb(tmp_path / "test.db"))
    yield c
    c.close()


def journal_read(conn, day, equity, deposits, cash=None, positions=()):
    """嘉信那条某个交易日的净值和累计入金：账本直接读交易日志存的快照（account_snapshots）。没给持仓的全是现金。"""
    aid = db.journal_account(conn)["id"]
    conn.execute("INSERT INTO account_snapshots (account_id, day, equity, cash, net_deposits, positions, updated_at) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                 (aid, day, float(equity), float(equity if cash is None else cash), float(deposits), json.dumps(list(positions)),
                  day + "T09:00:00+08:00"))
    conn.commit()


def add(conn, table, **fields):
    """和页面一样先过字段检查再写库。"""
    return db.insert(conn, table, to_row(table, fields))


def rate(conn, on_date, currency, value, source="yahoo", quote="CNY"):
    """1 currency 合多少 quote，默认是对人民币的。"""
    conn.execute("INSERT INTO rates (on_date, currency, quote, rate, source) VALUES (%s, %s, %s, %s, %s) "
                 "ON CONFLICT (on_date, currency, quote) DO UPDATE SET rate = excluded.rate, source = excluded.source",
                 (on_date, currency, quote, str(value), source))


# 常用的几种（calc.MAJORS）里美元、港币以外的：外汇交易中心都报，编的报价也都给，不然取完写「没报」
MAJOR_RATES = {("EUR", "CNY"): "7.419", ("GBP", "CNY"): "8.86", ("JPY", "CNY"): "0.0430125", ("SGD", "CNY"): "5.13",
               ("AUD", "CNY"): "4.37", ("CAD", "CNY"): "4.75"}


def fake_rates(usd="6.66", hkd="0.849", at=datetime(2026, 10, 24, 15, 0), more=None):
    """编的外汇交易中心报价（parse_rates 给出来的样子），常用的几种都有，more 是别的货币的（同一对的盖掉）；calls 是取了几次。"""

    def fetch():
        fetch.calls += 1
        return {"at": at, "rates": {("USD", "CNY"): Decimal(usd), ("HKD", "CNY"): Decimal(hkd),
                                    **{k: Decimal(v) for k, v in {**MAJOR_RATES, **(more or {})}.items()}}}

    fetch.calls = 0
    return fetch


def price(conn, on_date, symbol, currency, close):
    conn.execute("INSERT INTO prices (on_date, symbol, currency, close) VALUES (%s, %s, %s, %s) "
                 "ON CONFLICT (on_date, symbol) DO UPDATE SET currency = excluded.currency, close = excluded.close",
                 (on_date, symbol, currency, str(close)))


def summary(conn, today=date(2026, 10, 24)):
    return calc.build_summary(db.load_all(conn), today)


def page_summary(conn, today=date(2026, 10, 24), base="CNY"):
    """和 /api/summary 一样：calc.build_summary 加上 monthly.add_to_summary（资产构成、花销、现金够付几个月）。"""
    data = db.load_all(conn)
    return monthly.add_to_summary(calc.build_summary(data, today, base=base), data, today)


def d(x) -> Decimal:
    return Decimal(str(x))
