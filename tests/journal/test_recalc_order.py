"""重算的先后：账不靠分析那几步。第一次重算拆股就对，拆股只调一次，SPY 取不到净值照算。数都是编的。"""
import json

import pandas as pd
import pytest

from tradeledger import db as ledger_db
from tradeledger.journal import fake_market, journal_stats, pipeline, schwab, store
from tests.pgtest import testdb


def row(day, action, symbol, quantity, price, amount):
    return {"Date": day, "Action": action, "Symbol": symbol, "Description": f"{symbol} 编的公司", "Quantity": quantity,
            "Price": price, "Fees & Comm": "", "Amount": amount}


# 入金，买 10 股 ACME，2 拆 1 以后（2025-03-17）卖 6 股，还拿着 14 股
ROWS = [
    row("03/20/2025", "Sell", "ACME", "6", "$60.00", "$360.00"),
    row("03/05/2025", "Buy", "ACME", "10", "$100.00", "-$1,000.00"),
    row("03/03/2025", "MoneyLink Transfer", "", "", "", "$10,000.00"),
]
SPLIT_DAY = pd.Timestamp("2025-03-17")


def export(rows=ROWS) -> str:
    return json.dumps({"FromDate": "03/03/2025", "ToDate": "03/28/2025", "BrokerageTransactions": rows})


@pytest.fixture
def conn(tmp_path, monkeypatch):
    original = fake_market.bars

    def bars(symbol, end=None):
        df = original(symbol, end).copy()
        if symbol == "ACME":
            df.loc[df.index < SPLIT_DAY, ["Open", "High", "Low", "Close"]] = 100.0
            df.loc[df.index >= SPLIT_DAY, ["Open", "High", "Low", "Close"]] = 50.0
            df.loc[SPLIT_DAY, "Split"] = 2.0
        return df

    monkeypatch.setattr(fake_market, "bars", bars)
    fake_market.install(monkeypatch.setattr)
    c = ledger_db.connect(testdb(tmp_path / "t.db"))
    yield c
    c.close()


@pytest.fixture
def account(conn):
    return ledger_db.journal_account(conn)["id"]


def test_symbol_profiles_no_longer_keep_sector_and_earnings(conn):
    columns = {r["name"] for r in conn.execute("SELECT column_name AS name FROM information_schema.columns WHERE table_name = 'symbol_profiles'")}
    assert {"symbol", "type", "name", "missing_on", "country"} == columns


def held(conn, account_id, symbol="ACME"):
    last = store.snapshots(conn, account_id)[-1]
    return [p["quantity"] for p in last["positions"] if p["symbol"] == symbol]


def test_the_first_rebuild_already_has_the_split(conn, account):
    pipeline.add_file(conn, account, "h.json", export())
    pipeline.update_journal(conn, account)
    assert held(conn, account) == [14.0]
    first = store.snapshots(conn, account)[-1]["equity"]
    pipeline.update_journal(conn, account)  # 第二次不应该变
    assert held(conn, account) == [14.0]
    assert store.snapshots(conn, account)[-1]["equity"] == first


def test_a_split_row_in_the_export_does_not_adjust_twice(conn, account):
    rows = [row("03/17/2025", "Stock Split", "ACME", "10", "", ""), *ROWS]
    pipeline.add_file(conn, account, "h.json", export(sorted(rows, key=lambda r: r["Date"], reverse=True)))
    pipeline.update_journal(conn, account)
    assert held(conn, account) == [14.0]
    parsed = schwab.parse_json(export(rows))
    assert any("没用这一行" in w and "ACME" in w for w in parsed.warnings)


def test_the_splits_used_are_listed_on_the_account_tab(conn, account):
    pipeline.add_file(conn, account, "h.json", export())
    pipeline.update_journal(conn, account)
    view = journal_stats.account_view(store.load_journal(conn, account)["account"])
    assert view["splits"] == [["2025-03-17", "ACME", 2.0]]


def test_equity_does_not_need_spy(conn, account, monkeypatch):
    good = pipeline.fetch_prices
    monkeypatch.setattr(pipeline, "fetch_prices", lambda symbols, **kw: {k: v for k, v in good(symbols, **kw).items() if k != "SPY"})
    pipeline.add_file(conn, account, "h.json", export())
    result = pipeline.update_journal(conn, account)
    assert result["sync"]["synced"] is True
    assert held(conn, account) == [14.0]
    saved = store.load_journal(conn, account)
    assert saved["account"]["series"][-1][7] is None  # 基准这一列空着
    view = journal_stats.account_view(saved["account"])
    assert view["ranges"]["all"]["versus"] == [] and view["benchmarks"] == []
    assert view["last"]["equity"] is not None
