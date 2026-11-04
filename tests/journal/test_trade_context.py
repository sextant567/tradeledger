from datetime import date

import numpy as np
import pandas as pd

from tradeledger.journal import store, trade_context
from tradeledger.journal.journal import Execution, match_trades, trade_ids
from tradeledger.journal.trade_context import (
    build_context, chart_bars, earnings_label, leftover, lists_at, market_frame, prepare_bars, trade_fields,
)

DAYS = pd.bdate_range("2025-01-01", periods=300)


def ex(day, symbol: str, side: str, quantity: float, price: float, multiplier: float = 1.0) -> Execution:
    return Execution(day.date() if hasattr(day, "date") else day, symbol, side, quantity, price, multiplier=multiplier)


def stock_bars() -> pd.DataFrame:
    """横盘在 100、每天高低各 1（ATR = 2，1R = 4）；第 250–252 天持有，之后收在 106；第 270 天冲高。"""
    df = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1e6}, index=DAYS)
    df.iloc[251] = [100.0, 101.0, 92.0, 95.0, 1e6]    # 持仓中最低 92：最大浮亏 -8%
    df.iloc[252] = [100.0, 110.0, 99.0, 104.0, 1e6]   # 最高 110：最大浮盈 +10%，104 卖出
    df.iloc[253:, :4] = [106.0, 107.0, 105.0, 106.0]  # 平仓后收在 106
    df.iloc[270] = [107.0, 110.0, 106.0, 109.0, 1e6]  # 比前一天收盘 106 高 3% 以上、买在当天高位
    return df


def market() -> pd.DataFrame:
    spy = pd.Series(100 * 1.001 ** np.arange(len(DAYS)), index=DAYS)
    return market_frame(spy, pd.Series(18.0, index=DAYS))


def test_trade_fields_measure_volatility_units_mae_mfe_and_after_exit():
    [trade] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 10, 104.0)])
    f = trade_fields(trade, prepare_bars(stock_bars()), market(), profile={"sector": "Industrials", "kind": "个股"},
                     earnings=None, lists=["自选股"])
    # 每股赚 4，一个波动单位 = 2 × ATR(2) = 4：是 1 个 2ATR 单位，不是 R（没写止损）
    assert (f["atr_pct"], f["unit_r"]) == (2.0, 1.0) and "r" not in f
    assert (f["mae_pct"], f["mae_unit"], f["mfe_pct"], f["mfe_unit"]) == (-8.0, -2.0, 10.0, 2.5)
    assert f["efficiency_pct"] == 40  # 赚到 4%，最多浮盈 10%
    assert f["after_pct"] == {"1": 1.92, "5": 1.92, "20": 1.92}  # 104 卖出后收在 106
    assert (f["entry_location"], f["entry_move_pct"], f["entry_gap_pct"]) == (0.5, 0.0, 0.0)
    assert f["exit_location"] == 0.45  # 104 在 99–110 之间
    assert (f["spy_trend"], f["vix"], f["spy_pct"]) == ("MA50 和 MA200 上方", 18.0, 0.3)
    assert f["spy_after_pct"]["1"] == 0.1
    assert f["excess_pct"] == round(trade.return_pct - 0.3, 2)
    assert (f["sector"], f["kind"], f["lists"]) == ("Industrials", "个股", ["自选股"])
    assert "flags" not in f and "facets" not in f  # 标签在 trade_tags 里按这些字段打
    assert f["entry_vs_high_pct"] == -0.99 and f["beta"] is None  # 开仓前只有 250 个交易日，不到 52 周，不算 Beta
    assert f["rsi"] == 50.0 and f["stock_trend"] == "MA200 下方"  # 横盘：收盘不在 MA200 上方


def test_money_left_splits_into_giveback_and_early_exit():
    [trade] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 10, 104.0)])
    bars = prepare_bars(stock_bars())
    f = trade_fields(trade, bars, None)
    # 持仓期间最多浮盈 10%（最高 110），104 卖出赚 4%：回吐每股 6 块 × 10 股，是最大浮盈的 60%
    assert (f["giveback_pct"], f["giveback_usd"], f["giveback_share"]) == (6.0, 60.0, 60)
    # 卖出后 5 个交易日最高 107：又朝持仓方向走了 3 块 × 10 股，按平仓那天的 ATR 折成几个 ATR
    assert (f["early_pct"], f["early_usd"]) == (2.88, 30.0)
    assert f["early_atr"] == round(3.0 / bars.iloc[252]["atr"], 2)
    assert f["early_base_atr"] == 0.5  # 平时收在 100、之后几天最高 101、ATR 2：随便哪天卖也会「又走 0.5 个 ATR」
    assert f["rel_volume"] == 1.0  # 开仓那天的量和之前 50 天一样


def test_money_left_needs_a_floating_profit_and_five_days_after():
    bars = prepare_bars(stock_bars())
    assert "giveback_pct" not in leftover(bars, DAYS[252], 1, 100.0, 104.0, 10, 0.0, 0.04)  # 从没浮盈过
    assert "early_pct" not in leftover(bars, DAYS[297], 1, 100.0, 104.0, 10, 0.1, 0.04)  # 卖出后只有 2 个交易日
    short = leftover(bars, DAYS[252], -1, 100.0, 104.0, 10, 0.05, -0.04)  # 做空：卖出后最低 105，没再往下走
    assert (short["giveback_pct"], short["early_pct"], short["early_usd"]) == (9.0, 0.0, 0.0)


def test_relative_volume_compares_the_entry_day_with_the_fifty_before():
    df = stock_bars()
    df.iloc[250, 4] = 3e6
    [trade] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0)])
    assert trade_fields(trade, prepare_bars(df), None)["rel_volume"] == 3.0
    [option] = match_trades([ex(DAYS[250], "ACME261120C00100000", "buy", 1, 2.0, multiplier=100.0)])
    assert trade_fields(option, prepare_bars(df), None)["rel_volume"] == 3.0  # 期权看标的
    early = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1e6}, index=DAYS[:40])
    [young] = match_trades([ex(DAYS[30], "ACME", "buy", 10, 100.0)])
    assert "rel_volume" not in trade_fields(young, prepare_bars(early), None)  # 之前不到 50 天


def test_chasing_entry_and_loss_beyond_one_unit_are_measured():
    [trade] = match_trades([ex(DAYS[270], "ACME", "buy", 10, 109.8), ex(DAYS[272], "ACME", "sell", 10, 100.0)])
    f = trade_fields(trade, prepare_bars(stock_bars()), None)
    assert f["entry_location"] == 0.95 and f["entry_move_pct"] == 3.58
    assert f["unit_r"] < -1
    assert "spy_trend" not in f  # 没有大盘数据就不填


def test_options_only_get_entry_context():
    [trade] = match_trades([ex(DAYS[250], "ACME260116C00100000", "buy", 1, 2.0, 100.0),
                            ex(DAYS[252], "ACME260116C00100000", "sell", 1, 3.0, 100.0)])
    f = trade_fields(trade, prepare_bars(stock_bars()), market())
    assert f["atr_pct"] == 2.0 and f["spy_trend"] == "MA50 和 MA200 上方"
    assert "unit_r" not in f and "mae_pct" not in f and "entry_location" not in f


def test_open_trades_only_get_entry_side():
    # 追高买入后先卖掉一半，还拿着一半：只算入场这一侧，不算 R、MAE、平仓后走势
    [trade] = match_trades([ex(DAYS[270], "ACME", "buy", 10, 109.8), ex(DAYS[272], "ACME", "sell", 5, 100.0)])
    f = trade_fields(trade, prepare_bars(stock_bars()), market(),
                     earnings=[{"date": DAYS[280].date().isoformat(), "timing": "盘后"}], today=DAYS[290].date())
    assert (f["entry_location"], f["entry_move_pct"], f["spy_trend"]) == (0.95, 3.58, "MA50 和 MA200 上方")
    assert f["earnings"] == "持有跨财报"  # 财报在开仓之后、今天之前
    assert not {"r", "mae_pct", "exit_location", "after_pct", "spy_pct", "excess_pct"} & set(f)


def test_build_context_and_chart_bars():
    executions = [ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 10, 104.0),
                  ex(DAYS[270], "ACME", "buy", 10, 109.8), ex(DAYS[272], "ACME", "sell", 10, 100.0),
                  ex(DAYS[250], "NOBARS", "buy", 1, 10.0), ex(DAYS[251], "NOBARS", "sell", 1, 11.0)]
    trades = match_trades(executions)
    bars = {"ACME": stock_bars()}
    context = build_context(trades, trade_ids(trades), bars, market(), {}, {}, {})
    assert set(context["trades"]) == {f"ACME-{DAYS[250].date()}", f"ACME-{DAYS[270].date()}", f"NOBARS-{DAYS[250].date()}"}
    assert "r" not in context["trades"][f"NOBARS-{DAYS[250].date()}"]
    # 第一笔开仓前 30 根到第二笔平仓后 15 根，两段连在一起
    rows = chart_bars(trades, bars)["ACME"]
    assert (rows[0][0], rows[-1][0], len(rows)) == (DAYS[220].date().isoformat(), DAYS[287].date().isoformat(), 68)
    assert rows[1] == [DAYS[221].date().isoformat(), 100.0, 101.0, 99.0, 100.0]

    # 还拿着的交易也算入场这一侧，K 线留到最新一根
    trades = match_trades(executions + [ex(DAYS[290], "ACME", "buy", 10, 106.0)])
    context = build_context(trades, trade_ids(trades), bars, market(), {}, {}, {})
    assert context["trades"][f"ACME-{DAYS[290].date()}"]["entry_move_pct"] == 0.0
    assert chart_bars(trades, bars)["ACME"][-1][0] == DAYS[-1].date().isoformat()


def test_earnings_label():
    after_close = [{"date": "2026-07-30", "timing": "盘后"}, {"date": "2026-10-29", "timing": None}]
    assert earnings_label(after_close, date(2026, 7, 30), date(2026, 7, 31)) == "持有跨财报"  # 拿过了公布当天的收盘
    assert earnings_label(after_close, date(2026, 7, 30), date(2026, 7, 30)) == "离财报较远"  # 收盘前就卖了
    assert earnings_label(after_close, date(2026, 8, 5), date(2026, 8, 7)) == "财报后两周内入场"
    assert earnings_label(after_close, date(2025, 1, 2), date(2025, 1, 3)) is None  # 早于已知的财报记录
    assert earnings_label(None, date(2026, 8, 5), date(2026, 8, 7)) is None
    before_open = [{"date": "2026-07-30", "timing": "盘前"}]
    assert earnings_label(before_open, date(2026, 7, 29), date(2026, 7, 30)) == "持有跨财报"
    assert earnings_label(before_open, date(2026, 7, 30), date(2026, 7, 31)) == "财报后两周内入场"


def test_lists_from_scans():
    """开仓前几天扫描的筛选结果里有没有这只。第一版没有名单（lists 是空的），配法留着。"""
    lists = {"screens": {"2026-10-20": {"A 强势领涨": {"NVDA", "CAT"}, "F 弱势": set()}}}
    assert lists_at(lists, "NVDA", date(2026, 10, 21)) == ["A 强势领涨"]
    assert lists_at(lists, "TSLA", date(2026, 10, 21)) == []
    assert lists_at(lists, "NVDA", date(2026, 10, 20)) is None  # 当天收盘后的扫描，开仓时还看不到
    assert lists_at(lists, "NVDA", date(2026, 11, 2)) is None   # 超过 5 天的不算
    assert lists_at({}, "NVDA", date(2026, 10, 21)) is None


def test_indicators_use_split_adjusted_bars_and_fill_prices():
    """第 200 天 10 拆 1：实际成交价在那天从 1000 掉到 100。指标在拆股复权的日线上算，不断层；拆股前的成交价
    ÷ 10 和复权价比（research/2026-10-24-definition-audit 里 ZZAC 拆股后被算成离高点 −90% 的那个错）。"""
    df = stock_bars()
    df["Split"] = 1.0
    df.iloc[:200, :4] *= 10
    df.iloc[:200, 4] /= 10
    df.iloc[200, df.columns.get_loc("Split")] = 10.0
    bars = prepare_bars(df)
    assert bars["Close"].iloc[199] == 100.0 and bars["factor"].iloc[199] == 10.0
    assert bars["atr"].iloc[220] == 2.0 and bars["high52w"].iloc[220] == 101.0  # 没有拆股前 1010 的高点
    [trade] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[252], "ACME", "sell", 10, 104.0)])
    f = trade_fields(trade, bars, market(), profile=None, earnings=None, lists=None)
    assert (f["atr_pct"], f["unit_r"], f["from_high_pct"]) == (2.0, 1.0, -0.99)
    # 拆股前开的仓：成交价 1000 换成复权口径 100
    [before] = match_trades([ex(DAYS[150], "ACME", "buy", 1, 1000.0), ex(DAYS[160], "ACME", "sell", 1, 1000.0)])
    g = trade_fields(before, bars, market(), profile=None, earnings=None, lists=None)
    assert (g["entry_move_pct"], g["unit_r"]) == (0.0, 0.0)


def test_same_day_round_trips_have_no_mae_and_adds_are_timed_against_the_baseline():
    """当天开当天平的看不出日内路径，不算 MAE、MFE；每一笔加仓之后 5、20 天的走势单独记下（和同一只的基线比是择时）。"""
    day = DAYS[251]
    [quick] = match_trades([ex(day, "ACME", "buy", 10, 100.0), ex(day, "ACME", "sell", 10, 101.0)])
    f = trade_fields(quick, prepare_bars(stock_bars()), market())
    assert "mae_pct" not in f and "mfe_unit" not in f and f["unit_r"] == 0.25
    [scaled] = match_trades([ex(DAYS[250], "ACME", "buy", 10, 100.0), ex(DAYS[251], "ACME", "buy", 10, 95.0),
                             ex(DAYS[260], "ACME", "sell", 20, 106.0)])
    g = trade_fields(scaled, prepare_bars(stock_bars()), market())
    assert g["adds"] == [{"date": DAYS[251].date().isoformat(), "kind": "摊低", "after_pct": {"5": 11.58, "20": 11.58}}]
    assert g["entry_after_pct"]["5"] == 6.0 and g["baseline_pct"]["5"] == 0.0  # 之前一直横盘：基线 0
    # MAE、波动单位按首日的仓位和价格，不被第二天摊低的那 10 股稀释
    assert g["mae_pct"] == -8.0 and g["unit_r"] == round(scaled.realized_pnl / (10 * 4), 2)


def test_earnings_dates_are_merged_and_only_refetched_when_more_may_have_come(db):
    """只用 Yahoo，新取到的和存着的合起来；ETF 不问；平仓以后过了余量取过一次就不再取，还拿着的一周取一次。"""
    today = date(2026, 10, 24)
    store.save_profile(db, "SPY", type="ETF")
    store.save_earnings(db, "OLD", [{"date": "2026-04-20", "timing": "盘后"}], "2026-08-01")   # 7-01 平仓，8-01 取过
    store.save_earnings(db, "HELD", [{"date": "2026-07-20", "timing": "盘前"}], "2026-10-01")  # 还拿着，上次是三周前
    store.save_earnings(db, "WEEK", [], "2026-10-22")                                           # 还拿着，两天前取过
    calls = []

    def fetch(ticker):
        calls.append(ticker)
        if ticker == "BAD":
            raise RuntimeError("被限流")
        return [{"date": "2026-10-20", "timing": "盘后"}]

    symbols = ["NEW", "OLD", "HELD", "WEEK", "SPY", "BAD"]
    held = {"OLD": date(2026, 7, 1), "HELD": today, "WEEK": today, "NEW": today, "BAD": today}
    found = trade_context.earnings_dates(db, symbols, held=held, today=today, fetch=fetch)
    assert sorted(calls) == ["BAD", "HELD", "NEW"]
    assert found["NEW"] == [{"date": "2026-10-20", "timing": "盘后"}]
    assert found["HELD"] == [{"date": "2026-07-20", "timing": "盘前"}, {"date": "2026-10-20", "timing": "盘后"}]
    assert found["OLD"] == [{"date": "2026-04-20", "timing": "盘后"}]
    assert "SPY" not in found and "BAD" not in found
    calls.clear()
    trade_context.earnings_dates(db, symbols, held=held, today=today, fetch=fetch)
    assert calls == []  # 同一天第二次重算：都用存着的


