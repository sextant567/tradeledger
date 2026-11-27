from datetime import timedelta

import pandas as pd

from tradeledger.journal import trade_context
from tradeledger.journal.journal import Execution, match_trades, trade_ids
from tradeledger.journal.market import expected_session

DAYS = pd.bdate_range("2025-01-01", periods=300)


def ex(day, symbol: str, side: str, quantity: float, price: float, multiplier: float = 1.0) -> Execution:
    return Execution(day.date() if hasattr(day, "date") else day, symbol, side, quantity, price, multiplier=multiplier)


def test_gather_gives_each_trade_its_kind_and_says_which_symbols_have_no_bars(db, monkeypatch):
    executions = [ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 10, 104.0),
                  ex(DAYS[250], "NOBARS", "buy", 1, 10.0), ex(DAYS[251], "NOBARS", "sell", 1, 11.0)]
    trades = match_trades(executions)
    bars = pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0, "Split": 1.0}, index=DAYS)
    monkeypatch.setattr(trade_context, "fetch_bars", lambda *a: {"ACME": bars})
    monkeypatch.setattr(trade_context, "symbol_profiles", lambda conn, symbols, today: {"ACME": {"kind": "个股", "name": None}})
    context = trade_context.gather(db, None, trades, trade_ids(trades), DAYS[-1].date())
    assert context["trades"] == {f"ACME-{DAYS[250].date()}": {"kind": "个股"}, f"NOBARS-{DAYS[250].date()}": {"kind": None}}
    assert context["note"].startswith("1 个标的拿不到日线") and context["note"].endswith("NOBARS")
    assert set(context) == {"trades", "note"}  # 单笔 K 线、按天的盈亏 11-27 删了


def test_bars_are_fetched_from_the_first_trade_and_a_stale_cache_is_refreshed_for_held_positions(db, monkeypatch):
    """第一次从第一笔成交那天起取（不再为单笔 K 线多取开仓前那几十根）；还拿着的，缓存要到最近一个交易日，刚拆的股比例就在
    最新那几根里；已平仓的到平仓那天就够了。"""
    today = expected_session()
    asked = []

    def fetch(self, symbols, **window):
        asked.append((tuple(symbols), window))
        return {s: pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0, "Split": 1.0},
                                index=pd.DatetimeIndex([pd.Timestamp(today)])) for s in symbols}

    monkeypatch.setattr(trade_context.store.BarCache, "fetch", fetch)
    monkeypatch.setattr(trade_context.store.BarCache, "PAUSE", 0)
    entry = today - timedelta(days=30)
    [held] = match_trades([ex(entry, "ACME", "buy", 10, 100.0)])
    trade_context.trade_bars(db, [held], today)
    assert asked == [(("ACME",), {"start": entry})]
    asked.clear()
    trade_context.trade_bars(db, [held], today)
    assert asked == []  # 已经到最近一个交易日，不再取
    [closed] = match_trades([ex(entry, "ACME", "buy", 10, 100.0), ex(today, "ACME", "sell", 10, 101.0)])
    trade_context.trade_bars(db, [closed], today + timedelta(days=10))
    assert asked == []  # 平仓那天有了，不用跟着取到最新
