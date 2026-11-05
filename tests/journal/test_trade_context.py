from datetime import timedelta

import pandas as pd

from tradeledger.journal import trade_context
from tradeledger.journal.journal import Execution, match_trades, trade_ids
from tradeledger.journal.market import expected_session
from tradeledger.journal.trade_context import build_context, chart_bars, prepare_bars, trade_fields

DAYS = pd.bdate_range("2025-01-01", periods=300)


def ex(day, symbol: str, side: str, quantity: float, price: float, multiplier: float = 1.0) -> Execution:
    return Execution(day.date() if hasattr(day, "date") else day, symbol, side, quantity, price, multiplier=multiplier)


def stock_bars() -> pd.DataFrame:
    """横盘在 100、每天高低各 1；第 250–252 天持有，之后收在 106。"""
    df = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1e6}, index=DAYS)
    df.iloc[251] = [100.0, 101.0, 92.0, 95.0, 1e6]    # 持仓中最低 92：最大浮亏 -8%
    df.iloc[252] = [100.0, 110.0, 99.0, 104.0, 1e6]   # 最高 110：最大浮盈 +10%，104 卖出
    df.iloc[253:, :4] = [106.0, 107.0, 105.0, 106.0]  # 平仓后收在 106
    return df


def test_trade_fields_measure_mae_mfe_and_nothing_else():
    [trade] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 10, 104.0)])
    f = trade_fields(trade, prepare_bars(stock_bars()), profile={"kind": "个股"})
    assert f == {"kind": "个股", "mae_pct": -8.0, "mfe_pct": 10.0, "mae_price": 92.0, "mfe_price": 110.0, "efficiency_pct": 40}  # 赚到 4%，最多浮盈 10%


def test_short_trades_measure_the_other_way():
    [trade] = match_trades([ex(DAYS[250], "ACME", "sell", 10, 100.0), ex(DAYS[252], "ACME", "buy", 10, 96.0)])
    f = trade_fields(trade, prepare_bars(stock_bars()))
    assert (f["mae_pct"], f["mfe_pct"]) == (-10.0, 8.0)


def test_options_only_get_the_kind():
    [option] = match_trades([ex(DAYS[250], "ACME260116C00100000", "buy", 1, 2.0, 100.0),
                             ex(DAYS[252], "ACME260116C00100000", "sell", 1, 3.0, 100.0)])
    assert trade_fields(option, prepare_bars(stock_bars()), profile={"kind": "个股"}) == {"kind": "个股"}


def test_open_trades_measure_up_to_the_latest_bar_and_have_no_efficiency():
    [held] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 5, 104.0)])
    f = trade_fields(held, prepare_bars(stock_bars()))
    assert (f["mae_pct"], f["mfe_pct"], f["mae_price"], f["mfe_price"]) == (-8.0, 10.0, 92.0, 110.0)
    assert "efficiency_pct" not in f


def test_mae_and_mfe_prices_are_as_traded_on_that_day():
    """拆股前的高低点写当时的价，不按后来的拆股调。"""
    df = stock_bars()
    df["Split"] = 1.0
    df.iloc[:200, :4] *= 10
    df.iloc[200, df.columns.get_loc("Split")] = 10.0
    [before] = match_trades([ex(DAYS[150], "ACME", "buy", 1, 1000.0), ex(DAYS[160], "ACME", "sell", 1, 1000.0)])
    f = trade_fields(before, prepare_bars(df))
    assert (f["mae_price"], f["mfe_price"]) == (990.0, 1010.0)
    [short] = match_trades([ex(DAYS[150], "ACME", "sell", 1, 1000.0), ex(DAYS[160], "ACME", "buy", 1, 1000.0)])
    f = trade_fields(short, prepare_bars(df))
    assert (f["mae_price"], f["mfe_price"]) == (1010.0, 990.0)


def closes(*values: float, start: int = 250) -> pd.Series:
    return pd.Series(values, index=DAYS[start:start + len(values)])


def test_running_pnl_is_marked_at_each_close_and_ends_on_the_trade_pnl():
    [t] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 10, 104.0)])
    points = trade_context.running_pnl(t, closes(101.0, 95.0, 104.5, 110.0))
    assert [p[1] for p in points] == [10.0, -50.0, 40.0]  # 平仓那天是实际的盈亏，不是收盘价；平仓后的不要
    assert points[0][0] == DAYS[250].date().isoformat() and points[-1][1] == t.realized_pnl


def test_running_pnl_counts_what_was_sold_and_what_is_still_held_with_fees():
    [t] = match_trades([Execution(DAYS[250].date(), "ACME", "buy", 10, 100.0, fees=1.0),
                        ex(DAYS[251], "ACME", "sell", 4, 110.0)])
    points = trade_context.running_pnl(t, closes(100.0, 120.0, 90.0))
    assert [p[1] for p in points] == [-1.0, 159.0, -21.0]  # 第二天卖 4 股赚 40，剩 6 股浮盈 120；第三天剩 6 股浮亏 60


def test_running_pnl_follows_a_short_and_a_split():
    [short] = match_trades([ex(DAYS[250], "ACME", "sell", 10, 100.0), ex(DAYS[252], "ACME", "buy", 10, 90.0)])
    assert [p[1] for p in trade_context.running_pnl(short, closes(105.0, 95.0, 90.0))] == [-50.0, 50.0, 100.0]
    # 第二天 2 拆 1：10 股变 20 股，成本价减半；收盘价是拆股后的
    executions = [ex(DAYS[250], "ACME", "buy", 10, 100.0), Execution(DAYS[251].date(), "ACME", "split", 2.0, 0.0),
                  ex(DAYS[252], "ACME", "sell", 20, 60.0)]
    [split] = match_trades(executions)
    assert [p[1] for p in trade_context.running_pnl(split, closes(110.0, 55.0, 60.0))] == [100.0, 100.0, 200.0]


def test_running_pnl_of_same_day_round_trips_and_missing_closes():
    [quick] = match_trades([ex(DAYS[251], "ACME", "buy", 10, 100.0), ex(DAYS[251], "ACME", "sell", 10, 101.0)])
    assert trade_context.running_pnl(quick, closes(100.0, 100.0)) == []
    [t] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 10, 104.0)])
    assert trade_context.running_pnl(t, None) == []
    # 过期的期权：平仓那天没有收盘价，最后一个点还是这笔的盈亏
    option = "ACME260116C00100000"
    [expired] = match_trades([ex(DAYS[250], option, "buy", 1, 2.0, 100.0), Execution(DAYS[252].date(), option, "close", 1, 0.0, multiplier=100.0)])
    assert trade_context.running_pnl(expired, closes(1.0)) == [[DAYS[250].date().isoformat(), -100.0], [DAYS[252].date().isoformat(), -200.0]]


def test_open_trades_run_up_to_the_latest_close():
    [held] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0)])
    assert [p[1] for p in trade_context.running_pnl(held, closes(101.0, 103.0))] == [10.0, 30.0]


def test_same_day_round_trips_have_no_mae_and_later_adds_do_not_dilute_it():
    day = DAYS[251]
    [quick] = match_trades([ex(day, "ACME", "buy", 10, 100.0), ex(day, "ACME", "sell", 10, 101.0)])
    assert "mae_pct" not in trade_fields(quick, prepare_bars(stock_bars()))
    [scaled] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[251], "ACME", "buy", 10, 95.0),
                             ex(DAYS[260], "ACME", "sell", 20, 106.0)])
    assert trade_fields(scaled, prepare_bars(stock_bars()))["mae_pct"] == -8.0  # 按首日的价格，不被第二天摊低的那 10 股稀释


def test_mae_compares_fills_on_split_adjusted_bars():
    """第 200 天 10 拆 1：拆股前的成交价要 ÷ 10 才和复权的高低点比得上。"""
    df = stock_bars()
    df["Split"] = 1.0
    df.iloc[:200, :4] *= 10
    df.iloc[:200, 4] /= 10
    df.iloc[200, df.columns.get_loc("Split")] = 10.0
    bars = prepare_bars(df)
    assert bars["Close"].iloc[199] == 100.0 and bars["factor"].iloc[199] == 10.0
    [before] = match_trades([ex(DAYS[150], "ACME", "buy", 1, 1000.0), ex(DAYS[160], "ACME", "sell", 1, 1000.0)])
    f = trade_fields(before, bars)
    assert (f["mae_pct"], f["mfe_pct"]) == (-1.0, 1.0)


def test_build_context_and_chart_bars():
    executions = [ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 10, 104.0),
                  ex(DAYS[270], "ACME", "buy", 10, 106.0), ex(DAYS[272], "ACME", "sell", 10, 100.0),
                  ex(DAYS[250], "NOBARS", "buy", 1, 10.0), ex(DAYS[251], "NOBARS", "sell", 1, 11.0)]
    trades = match_trades(executions)
    bars = {"ACME": stock_bars()}
    context = build_context(trades, trade_ids(trades), bars, {})
    assert set(context["trades"]) == {f"ACME-{DAYS[250].date()}", f"ACME-{DAYS[270].date()}", f"NOBARS-{DAYS[250].date()}"}
    assert context["trades"][f"NOBARS-{DAYS[250].date()}"] == {"kind": None}
    # 第一笔开仓前 30 根到第二笔平仓后 15 根，两段连在一起
    rows = chart_bars(trades, bars)["ACME"]
    assert (rows[0][0], rows[-1][0], len(rows)) == (DAYS[220].date().isoformat(), DAYS[287].date().isoformat(), 68)
    assert rows[1] == [DAYS[221].date().isoformat(), 100.0, 101.0, 99.0, 100.0]
    # 还拿着的，K 线留到最新一根
    trades = match_trades(executions + [ex(DAYS[290], "ACME", "buy", 10, 106.0)])
    assert chart_bars(trades, bars)["ACME"][-1][0] == DAYS[-1].date().isoformat()


def test_only_what_the_chart_needs_is_fetched_and_a_stale_cache_is_refreshed_for_held_positions(db, monkeypatch):
    """第一次取日线够开仓前 30 根就行（不再为 MA200 多取一年）；还拿着的，缓存要到最近一个交易日，刚拆的股比例就在最新那几根里。"""
    today = expected_session()
    asked = []

    def fetch(self, symbols, **window):
        asked.append((tuple(symbols), window))
        return {s: pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0, "Split": 1.0},
                                index=pd.DatetimeIndex([pd.Timestamp(today)])) for s in symbols}

    monkeypatch.setattr(trade_context.store.BarCache, "fetch", fetch)
    monkeypatch.setattr(trade_context.store.BarCache, "PAUSE", 0)
    [held] = match_trades([ex(today - timedelta(days=30), "ACME", "buy", 10, 100.0)])
    trade_context.trade_bars(db, [held], today)
    assert asked[-1][1] == {"period": "1y"}
    asked.clear()
    trade_context.trade_bars(db, [held], today)
    assert asked == []  # 已经到最近一个交易日，不再取
