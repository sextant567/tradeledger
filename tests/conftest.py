"""测试里的数都是编的。每个测试一个临时库，不碰 data/tradeledger.db。"""

from datetime import date, datetime
from decimal import Decimal

import pytest

from tradeledger import calc, db
from tradeledger.server import to_row


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    yield c
    c.close()


def add(conn, table, **fields):
    """和页面一样先过字段检查再写库。"""
    return db.insert(conn, table, to_row(table, fields))


def rate(conn, on_date, currency, value, source="yahoo", quote="CNY"):
    """1 currency 合多少 quote，默认是对人民币的。"""
    conn.execute("INSERT OR REPLACE INTO rates (on_date, currency, quote, rate, source) VALUES (?, ?, ?, ?, ?)",
                 (on_date, currency, quote, str(value), source))
    conn.commit()


def fake_rates(usd="6.66", hkd="0.849", at=datetime(2026, 10, 24, 15, 0), more=None):
    """编的外汇交易中心报价（parse_rates 给出来的样子），more 是别的货币的；calls 是取了几次。"""

    def fetch():
        fetch.calls += 1
        return {"at": at, "rates": {("USD", "CNY"): Decimal(usd), ("HKD", "CNY"): Decimal(hkd),
                                    **{k: Decimal(v) for k, v in (more or {}).items()}}}

    fetch.calls = 0
    return fetch


def price(conn, on_date, symbol, currency, close):
    conn.execute("INSERT OR REPLACE INTO prices (on_date, symbol, currency, close) VALUES (?, ?, ?, ?)",
                 (on_date, symbol, currency, str(close)))
    conn.commit()


def summary(conn, today=date(2026, 10, 24)):
    return calc.build_summary(db.load_all(conn), today)


def d(x) -> Decimal:
    return Decimal(str(x))
