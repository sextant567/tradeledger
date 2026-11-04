from datetime import date

import pandas as pd
import pytest

from tradeledger.journal import renames, store
from tradeledger.journal.journal import Execution, match_trades
from tradeledger.journal.market import parse_symbol_changes
from tradeledger.journal.renames import Rename
from tradeledger.journal.trade_context import trade_bars

DAYS = pd.bdate_range("2026-02-02", periods=60)
D = [d.date() for d in DAYS]
NAME = "ACME WIDGETS & CO"
QUOTES = [
    {"symbol": "OLDCX", "exchange": "NAS", "quoteType": "MUTUALFUND", "shortname": "JPMorgan Small Cap Blend Fund C"},
    {"symbol": "8FR.F", "exchange": "FRA", "quoteType": "EQUITY", "shortname": "Acme Widget's & Co."},
    {"symbol": "WRNG", "exchange": "NYQ", "quoteType": "EQUITY", "shortname": "Wrong Co."},
    {"symbol": "NEWC", "exchange": "NYQ", "quoteType": "EQUITY", "shortname": "Acme Widgets & Co."},
]
CHANGE = {"old": "OLDC", "new": "NEWC", "effective": D[30], "name": "Acme Widgets & Co. Common Stock"}


def bars(close: float) -> pd.DataFrame:
    return pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1e6}, index=DAYS)


def ex(day: date, symbol: str, side: str, quantity: float, price: float, multiplier: float = 1.0) -> Execution:
    return Execution(day, symbol, side, quantity, price, description=NAME, multiplier=multiplier)


def oldc_executions() -> list[Execution]:
    return [ex(D[5], "OLDC", "buy", 10, 60.5), ex(D[8], "OLDC", "sell", 10, 59.2)]


def fetch_all(symbols, start=None):
    return {s: b for s, b in {"WRNG": bars(30.0), "NEWC": bars(60.0)}.items() if s in symbols}


def no_fetch(symbols, start=None):
    raise AssertionError("不该取行情")


def test_fills_match_allows_extended_hours_but_not_other_stocks():
    assert renames.fills_match(bars(60.0), [(D[5], 60.5), (D[8], 62.0)])  # 62 比最高价 61 高 1.6%
    assert not renames.fills_match(bars(30.0), [(D[5], 60.5), (D[8], 59.2)])
    assert not renames.fills_match(bars(60.0), [(date(2025, 1, 2), 60.0)])  # 候选那天没有 K 线
    assert not renames.fills_match(bars(60.0), [])


def test_candidates_keep_us_stocks_and_etfs_only():
    assert [q["symbol"] for q in renames.candidates(QUOTES, "OLDC")] == ["WRNG", "NEWC"]
    assert renames.candidates([{"symbol": "BRK-B", "exchange": "NYQ", "quoteType": "EQUITY"}], "BRKB") == []


def test_queries_fall_back_to_first_two_words():
    assert renames.queries(NAME) == [NAME, "ACME WIDGETS"]
    assert renames.queries("NVIDIA CORP") == ["NVIDIA CORP"]
    assert renames.queries("") == []


def test_parse_symbol_changes():
    data = {"symbolChangeHistoryTable": {"rows": [
        {"companyName": "Acme Widgets & Co. Common Stock ", "oldSymbol": "OLDC", "newSymbol": "NEWC", "effective": "06/02/2026"},
        {"companyName": "坏日期", "oldSymbol": "AAA", "newSymbol": "BBB", "effective": "soon"},
        {"companyName": "缺代码", "oldSymbol": "", "newSymbol": "CCC", "effective": "06/02/2026"},
    ]}}
    assert parse_symbol_changes(data) == [
        {"old": "OLDC", "new": "NEWC", "effective": date(2026, 6, 2), "name": "Acme Widgets & Co. Common Stock"}]
    assert parse_symbol_changes(None) == []


def test_check_records_traded_symbols_from_nasdaq(tmp_path):
    changes = [CHANGE, {"old": "ZZZ", "new": "YYY", "effective": D[30], "name": "没交易过"}]
    found = renames.check({}, tmp_path, oldc_executions(), D[40], changes=changes, fetch=fetch_all)
    assert found == [Rename("OLDC", "NEWC", D[30], CHANGE["name"], renames.SOURCE_NASDAQ)]
    # 记过的不再核对
    assert renames.check({"OLDC": found[0]}, tmp_path, oldc_executions(), D[41], changes=changes, fetch=no_fetch) == []


def test_check_rejects_a_reused_ticker_and_waits_a_day(tmp_path):
    other = [ex(D[5], "OLDC", "buy", 10, 30.5), ex(D[8], "OLDC", "sell", 10, 29.2)]  # 价格对不上 NEWC 的历史
    assert renames.check({}, tmp_path, other, D[40], changes=[CHANGE], fetch=fetch_all) == []
    assert renames.check({}, tmp_path, other, D[40], changes=[CHANGE], fetch=no_fetch) == []  # 当天不再核对


def test_check_skips_changes_not_yet_effective(tmp_path):
    later = {**CHANGE, "effective": D[50]}
    assert renames.check({}, tmp_path, oldc_executions(), D[40], changes=[later], fetch=no_fetch) == []


def test_check_options_only_needs_a_recent_trade(tmp_path):
    put = [ex(D[5], "OLDC260515P00040000", "sell", 1, 2.25, 100)]
    found = renames.check({}, tmp_path / "a", put, D[40], changes=[CHANGE], fetch=no_fetch)
    assert [r.new for r in found] == ["NEWC"]
    old_put = [ex(date(2024, 3, 1), "OLDC240315P00040000", "sell", 1, 2.25, 100)]
    assert renames.check({}, tmp_path / "b", old_put, D[40], changes=[CHANGE], fetch=no_fetch) == []


def test_check_matches_class_shares_across_spellings(tmp_path):
    executions = [Execution(D[5], "BRKB", "buy", 1, 60.5, description="BERKSHIRE HATHAWAY CLASS B")]
    change = {"old": "BRK.B", "new": "NEWC", "effective": D[30], "name": "假的"}
    found = renames.check({}, tmp_path, executions, D[40], changes=[change], fetch=fetch_all)
    assert [(r.old, r.new) for r in found] == [("BRKB", "NEWC")]


def test_nasdaq_changes_are_fetched_once_a_day(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(renames, "fetch_symbol_changes", lambda: calls.append(1) or [CHANGE])
    assert renames.nasdaq_changes(tmp_path, D[40]) == [CHANGE]
    assert renames.nasdaq_changes(tmp_path, D[40]) == [CHANGE]
    assert len(calls) == 1
    renames.nasdaq_changes(tmp_path, D[41])
    assert len(calls) == 2


def test_tickers_use_the_new_code():
    renamed = {"FB": Rename("FB", "META"), "OLDC": Rename("OLDC", "NEWC")}
    assert renames.tickers(renamed, ["FB", "OLDC", "BRKB", "NVDA"]) == {"FB": "META", "OLDC": "NEWC", "BRKB": "BRK-B", "NVDA": "NVDA"}


def test_apply_joins_a_position_held_across_the_change():
    executions = [
        ex(D[1], "OLDC", "buy", 5, 50.0), ex(D[2], "OLDC", "sell", 5, 52.0),   # 生效日前平掉：仍是 OLDC
        ex(D[10], "OLDC", "buy", 10, 55.0), ex(D[12], "OLDC", "buy", 5, 54.0),  # 生效日还拿着 15 股
        ex(D[35], "NEWC", "sell", 15, 70.0),
    ]
    applied = renames.apply(executions, {"OLDC": Rename("OLDC", "NEWC", D[30])})
    assert [e.symbol for e in applied] == ["OLDC", "OLDC", "NEWC", "NEWC", "NEWC"]
    trades = match_trades(applied)
    assert [(t.symbol, t.closed) for t in trades] == [("OLDC", True), ("NEWC", True)]
    assert trades[1].realized_pnl == pytest.approx(10 * 15 + 5 * 16)
    assert executions[2].symbol == "OLDC"  # 原来的列表不动


def test_apply_renames_option_contracts_and_guesses_the_date():
    executions = [
        ex(D[10], "OLDC260515P00040000", "sell", 1, 2.0, 100),
        ex(D[20], "OLDC260515P00040000", "buy", 1, 1.0, 100),   # 平掉了：不改
        ex(D[22], "OLDC261218P00040000", "sell", 1, 3.0, 100),
        ex(D[33], "NEWC", "buy", 1, 70.0),                     # 新代码第一次成交：没写生效日时从这天算
        ex(D[40], "NEWC261218P00040000", "buy", 1, 1.0, 100),
    ]
    applied = renames.apply(executions, {"OLDC": Rename("OLDC", "NEWC")})
    assert [e.symbol for e in applied] == ["OLDC260515P00040000", "OLDC260515P00040000", "NEWC261218P00040000",
                                           "NEWC", "NEWC261218P00040000"]
    december = [t for t in match_trades(applied) if t.symbol == "NEWC261218P00040000"]
    assert len(december) == 1 and december[0].closed


def test_apply_moves_a_position_still_held_without_new_trades():
    executions = [ex(D[10], "OLDC", "buy", 10, 55.0)]
    assert [e.symbol for e in renames.apply(executions, {"OLDC": Rename("OLDC", "NEWC")})] == ["NEWC"]
    assert renames.apply(executions, {}) == executions


def test_resolve_finds_the_ticker_whose_prices_match_the_fills(tmp_path):
    searched = []

    def search(query):
        searched.append(query)
        return QUOTES

    trades = match_trades(oldc_executions())
    found = renames.resolve({}, tmp_path, ["OLDC"], trades, {"OLDC": NAME}, D[40], search=search, fetch=fetch_all)
    assert found == [Rename("OLDC", "NEWC", None, "Acme Widgets & Co.", renames.SOURCE_YAHOO)]
    assert searched == [NAME]

    def no_search(query):
        raise AssertionError("记过的不再搜")

    known = {"OLDC": found[0]}
    assert renames.resolve(known, tmp_path, ["OLDC"], trades, {"OLDC": NAME}, D[41], search=no_search) == []


def test_resolve_records_misses_and_retries_the_next_day(tmp_path):
    calls = []

    def search(query):
        calls.append(query)
        return [q for q in QUOTES if q["symbol"] != "NEWC"]  # 只剩成交价对不上的

    trades, names = match_trades(oldc_executions()), {"OLDC": NAME}
    assert renames.resolve({}, tmp_path, ["OLDC"], trades, names, D[40], search=search, fetch=fetch_all) == []
    renames.resolve({}, tmp_path, ["OLDC"], trades, names, D[40], search=search, fetch=fetch_all)
    assert len(calls) == 1  # 当天不再重试
    renames.resolve({}, tmp_path, ["OLDC"], trades, names, D[41], search=search, fetch=fetch_all)
    assert len(calls) == 2


def test_resolve_skips_symbols_without_stock_fills_or_names(tmp_path):
    def search(query):
        raise AssertionError("没有成交价核对的不去搜")

    options_only = match_trades([ex(D[5], "OLDC260515P00040000", "sell", 1, 2.25, 100)])
    assert renames.resolve({}, tmp_path, ["OLDC"], options_only, {}, D[40], search=search) == []
    assert renames.resolve({}, tmp_path, ["NOC"], match_trades(oldc_executions()), {}, D[40], search=search) == []


def test_trade_bars_read_the_new_ticker_from_cache(tmp_path, db):
    found = renames.check({}, tmp_path, oldc_executions(), D[40], changes=[CHANGE], fetch=fetch_all)
    assert store.add_renames(db, found, D[40]) == found  # 找到的存进库里
    store.BarCache(db).save("NEWC", bars(60.0).assign(Split=1.0))
    got = trade_bars(db, match_trades(oldc_executions()), D[-1])
    assert list(got) == ["OLDC"]
    assert got["OLDC"]["Close"].iloc[0] == pytest.approx(60.0)
    assert store.add_renames(db, found, D[41]) == []  # 已经有的不动
    assert store.load_renames(db)["OLDC"].new == found[0].new
