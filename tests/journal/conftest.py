"""交易日志的测试：一个测试一个临时库，数都是编的。"""
import pytest

from tests.pgtest import testdb
from tradeledger import db as ledger_db


@pytest.fixture
def db(tmp_path):
    conn = ledger_db.connect(testdb(tmp_path / "test.db"))
    yield conn
    conn.close()


@pytest.fixture
def account(db):
    """建库就有的嘉信那条。"""
    return ledger_db.polaris_account(db)["id"]
