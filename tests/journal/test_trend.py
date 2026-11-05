"""指标走势（docs/tradezella-replace.md 第 4.4 节）。"""
import pytest

from tradeledger.journal import trend
from tradeledger.journal.journal_stats import Filters, SERIES_FIELDS


def t(id_: str, entry: str, exit_: str | None, pnl: float = 0.0, direction: str = "long", days: int = 1, r=None, plan=None, nav=None, quantity: float = 10, **more) -> dict:
    out = {"id": id_, "symbol": "A", "underlying": "A", "asset": "stock", "direction": direction, "entry_date": entry, "days": days,
           "fills": [[entry, "buy", quantity, 10.0], *([[exit_, "sell", quantity, 11.0]] if exit_ else [])], "r": r, "nav_pct": nav, "cost": 100.0, **more}
    if exit_:
        out |= {"exit_date": exit_, "pnl": pnl}
    if plan is not None:
        out["note"] = {"plan_rr": plan, "mistakes": []}
    return out


def account_row(day: str, equity: float, index: float, rf=None) -> list:
    return [{"day": day, "equity": equity, "index": index, "rf": rf}.get(f) for f in SERIES_FIELDS]


def journal(trades: list[dict], opens: list[dict] | None = None, series: list | None = None) -> dict:
    return {"as_of": "2026-03-31", "trades": trades, "open_trades": opens or [], "account": {"series": series or []}}


TRADES = [
    t("A-1", "2026-03-02", "2026-03-02", 100.0, days=0, r=1.0, plan=2.0, nav=1.0),
    t("A-2", "2026-03-02", "2026-03-03", -50.0, r=-0.5, plan=3.0, nav=-0.5),
    t("A-3", "2026-03-03", "2026-03-03", 25.0, days=0),
    t("A-4", "2026-03-04", "2026-03-10", -10.0, direction="short", days=6),
    t("A-5", "2026-03-05", "2026-03-11", 0.0, direction="short", days=6),
    t("A-6", "2026-03-30", "2026-03-31", 40.0),
]


def get(period: str = "day", keys=("net_pnl",), filters: Filters = Filters(), trades=None, opens=None, series=None, diary=()) -> dict:
    return trend.series(journal(TRADES if trades is None else trades, opens, series), filters, period, list(keys), list(diary))


def line(result: dict, key: str) -> dict:
    return dict(zip(result["labels"], result["series"][key]))


def test_the_catalog_has_every_group_and_each_key_once():
    keys = [row[0] for row in trend.CATALOG]
    assert len(keys) == len(set(keys)) and {row[2] for row in trend.CATALOG} == {"盈利", "风险", "活动", "连续", "时间"}
    assert trend.ACCOUNT <= set(keys) and trend.RUNNING <= set(keys) and trend.FILLS <= set(keys) and trend.DIARY <= set(keys)


def test_every_key_can_be_asked_for_on_every_period():
    series = [account_row("2026-03-02", 1000, 1.0), account_row("2026-03-03", 1100, 1.1)]
    for period in trend.PERIODS:
        result = get(period, sorted(trend.KEYS), opens=[t("O-1", "2026-03-20", None)], series=series, diary=["2026-03-02"])
        assert set(result["series"]) == trend.KEYS
        assert all(len(v) == len(result["labels"]) for v in result["series"].values())


def test_periods_group_by_the_day_it_closed():
    assert line(get("day"), "net_pnl") == {"2026-03-02": 100.0, "2026-03-03": -25.0, "2026-03-10": -10.0, "2026-03-11": 0.0, "2026-03-31": 40.0}
    assert line(get("week"), "net_pnl") == {"2026-03-02": 75.0, "2026-03-09": -10.0, "2026-03-30": 40.0}
    assert line(get("month"), "net_pnl") == {"2026-03": 105.0}


def test_money_and_ratios_in_one_bucket():
    r = get("week", ["avg_win", "avg_loss", "payoff", "largest_win", "largest_loss", "avg_trade", "avg_day", "profit_factor", "win_rate", "day_win_rate", "red_days", "green_days", "flat_days"])
    first = {k: v[0] for k, v in r["series"].items()}
    assert first["avg_win"] == 62.5 and first["avg_loss"] == -50.0 and first["payoff"] == 1.25
    assert (first["largest_win"], first["largest_loss"]) == (100.0, -50.0)
    assert first["avg_trade"] == 25.0 and first["avg_day"] == 37.5
    assert first["profit_factor"] == 2.5 and first["win_rate"] == pytest.approx(66.6667)
    assert first["day_win_rate"] == 50.0 and (first["green_days"], first["red_days"], first["flat_days"]) == (1, 1, 0)
    assert r["series"]["flat_days"][1] == 1  # 第二周两天：-10、0
    assert r["series"]["profit_factor"][2] is None and r["totals"]["profit_factor"] == pytest.approx(165 / 60)  # 第三周没有亏损，画不出来


def test_no_losses_at_all_is_inf_in_totals():
    r = get("day", ["profit_factor"], trades=[t("A-1", "2026-03-02", "2026-03-03", 10.0)])
    assert r["series"]["profit_factor"] == [None] and r["totals"]["profit_factor"] == "inf"


def test_running_lines_carry_on_and_streaks_count_trades_and_days():
    r = get("day", ["cum_pnl", "win_streak", "loss_streak", "green_streak", "red_streak"])
    assert line(r, "cum_pnl")["2026-03-31"] == 105.0
    assert line(r, "win_streak")["2026-03-02"] == 1 and line(r, "loss_streak")["2026-03-10"] == 1
    assert line(r, "red_streak")["2026-03-11"] == 2  # 3 号 -25、10 号 -10，11 号持平打断但最长还是 2
    assert line(r, "green_streak")["2026-03-31"] == 1
    # 只看净值的日子时，累计接着前一段
    series = [account_row(d, 1000, 1.0) for d in ("2026-03-02", "2026-03-03", "2026-03-04")]
    both = get("day", ["cum_pnl", "equity"], series=series)
    assert line(both, "cum_pnl")["2026-03-04"] == 75.0


def test_r_and_expectancy_only_use_the_trades_that_have_them():
    r = get("month", ["plan_r", "actual_r", "expectancy"])
    assert r["series"]["plan_r"] == [2.5] and r["series"]["actual_r"] == [0.25] and r["series"]["expectancy"] == [0.25]


def test_long_and_short_split():
    r = get("month", ["long_count", "long_wins", "long_losses", "short_count", "short_wins", "short_losses", "long_win_rate", "short_win_rate"])
    first = {k: v[0] for k, v in r["series"].items()}
    assert (first["long_count"], first["long_wins"], first["long_losses"]) == (4, 3, 1)
    assert (first["short_count"], first["short_wins"], first["short_losses"]) == (2, 0, 1)
    assert first["long_win_rate"] == 75.0 and first["short_win_rate"] == 0.0


def test_holding_days():
    r = get("week", ["avg_days", "max_days"])
    assert r["series"]["max_days"] == [1, 6, 1] and r["series"]["avg_days"][1] == 6


def test_volume_counts_fills_on_their_own_day_and_open_count_at_the_end_of_the_bucket():
    held = [t("O-1", "2026-03-20", None, quantity=5)]
    r = get("day", ["volume", "avg_volume", "open_count"], opens=held)
    assert line(r, "volume")["2026-03-02"] == 30.0  # A-1 买卖各 10，A-2 买 10，A-2 的卖算在第二天
    assert line(r, "volume")["2026-03-20"] == 5.0
    assert line(r, "open_count")["2026-03-02"] == 1  # A-1 当天开平，A-2 还拿着
    assert line(r, "open_count")["2026-03-20"] == 1  # 只有 O-1
    week = get("week", ["volume", "avg_volume"], opens=held)
    assert line(week, "avg_volume")["2026-03-02"] == 20.0  # 这周四天有成交，一共 80
    assert get("month", ["open_count"], opens=held)["series"]["open_count"] == [1]


def test_filters_apply_to_trades_but_not_to_the_account():
    series = [account_row("2026-03-02", 1000, 1.0), account_row("2026-03-03", 1200, 1.2), account_row("2026-03-04", 900, 0.9)]
    f = Filters(direction="short")
    r = get("month", ["count", "equity"], f, series=series)
    assert r["series"]["count"] == [2] and r["series"]["equity"] == [900]
    assert get("month", ["volume"], f)["series"]["volume"] == [40.0]
    dated = Filters(range="custom", start="2026-03-03", end="2026-03-10")
    assert line(get("day", ["net_pnl"], dated), "net_pnl") == {"2026-03-03": -25.0, "2026-03-10": -10.0}


def test_drawdown_starts_from_the_first_day_in_range():
    series = [account_row("2026-03-02", 2000, 2.0), account_row("2026-03-03", 1000, 1.0), account_row("2026-03-04", 1500, 1.5), account_row("2026-03-05", 900, 0.9)]
    r = get("day", ["drawdown", "max_drawdown", "avg_drawdown", "equity"], series=series)
    assert line(r, "drawdown") == {"2026-03-02": 0.0, "2026-03-03": -50.0, "2026-03-04": -25.0, "2026-03-05": -55.0}
    assert line(r, "max_drawdown")["2026-03-04"] == -50.0 and line(r, "avg_drawdown")["2026-03-03"] == -25.0
    dated = Filters(range="custom", start="2026-03-03", end="")
    assert line(get("day", ["drawdown"], dated, series=series), "drawdown")["2026-03-03"] == 0.0
    # 周是这周最后一天的
    assert get("week", ["drawdown"], series=series)["series"]["drawdown"] == [-55.0]


def test_sharpe_and_sortino_need_enough_days():
    days = [f"2026-01-{d:02d}" for d in range(1, 29)] + [f"2026-02-{d:02d}" for d in range(1, 29)] + [f"2026-03-{d:02d}" for d in range(1, 29)]
    index, series = 1.0, []
    for i, d in enumerate(days):
        index *= 1.01 if i % 3 else 0.99
        series.append(account_row(d, 1000 * index, index, 0.0))
    r = get("day", ["sharpe", "sortino"], series=series)
    assert r["series"]["sharpe"][0] is None and r["series"]["sharpe"][-1] > 0 and r["series"]["sortino"][-1] > 0
    assert r["totals"]["sharpe"] == r["series"]["sharpe"][-1]


def test_diary_days_and_empty_cases():
    r = get("month", ["diary_days"], diary=["2026-03-01", "2026-03-02", "2026-02-27"])
    assert line(r, "diary_days") == {"2026-02": 1, "2026-03": 2}
    assert get("day", ["没有这个"])["series"] == {}
    empty = get("day", ["net_pnl", "equity"], trades=[])
    assert empty["labels"] == [] and empty["totals"]["net_pnl"] is None
