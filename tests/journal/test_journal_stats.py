import json
import math

import pytest

from tradeledger.journal import journal_stats as js
from tradeledger.journal import store


def trade(id_: str, exit_date: str, pnl: float, *, entry: str | None = None, days: int = 0, cost: float = 1000.0,
          asset: str = "stock", direction: str = "long", underlying: str | None = None, **extra) -> dict:
    symbol = id_.split("-")[0]
    return {"id": id_, "symbol": symbol, "label": symbol, "underlying": underlying or symbol, "asset": asset,
            "direction": direction, "entry_date": entry or exit_date, "exit_date": exit_date, "days": days, "pnl": pnl,
            "cost": cost, "fees": 0.5, **extra}


def journal(trades: list[dict], opens: list[dict] | None = None, as_of: str = "2026-10-21", **extra) -> dict:
    # 和 journal.build_journal 一样，已平仓交易按平仓日新的在前
    ordered = sorted(trades, key=lambda t: (t["exit_date"], t["entry_date"]), reverse=True)
    return {"as_of": as_of, "trades": ordered, "open_trades": opens or [], **extra}


def test_number_format_matches_the_page():
    assert js.num(1234.5) == "1,234.50"
    assert js.num(0.125) == "0.13"       # 正好一半时远离 0，和页面上的 toFixed 一样
    assert js.num(-0.001) == "0.00"      # 不写成 -0.00
    assert js.num(2.5, 0) == "3" and js.num(None) == "—"
    assert js.option_label("ZZAO251219C00024500") == "ZZAO 2025-12-19 24.5 Call"
    assert js.option_label("NVDA261121P00220000") == "NVDA 2026-11-21 220 Put" and js.option_label("NVDA") == "NVDA"


def test_summary_counts_wins_and_the_curve():
    data = journal([trade("A-1", "2026-10-13", 100, nav_pct=1.0), trade("B-1", "2026-10-14", -40), trade("C-1", "2026-10-14", -60),
                    trade("D-1", "2026-10-15", 0), trade("E-1", "2026-10-16", 150, nav_pct=1.5)])
    stats = js.trade_stats(data)
    s = stats["summary"]
    assert (s["count"], s["wins"], s["losses"], s["flat"]) == (5, 2, 2, 1)
    assert s["net"] == 150 and s["win_rate"] == 40 and s["nav"] == 2.5
    assert s["payoff"] == 125 / 50 and s["profit_factor"] == 250 / 100
    assert s["largest_loss"]["id"] == "C-1"
    assert stats["curve"] == [["2026-10-13", 100], ["2026-10-14", 0], ["2026-10-15", 0], ["2026-10-16", 150]]
    assert stats["days"][1] == {"day": "2026-10-14", "pnl": -100, "nav": 0}


def test_no_losses_means_infinite_profit_factor():
    s = js.trade_stats(journal([trade("A-1", "2026-10-13", 100)]))["summary"]
    assert s["profit_factor"] == js.INF
    json.dumps(s, allow_nan=False)  # JSON 里没有无穷大
    assert js.trade_stats(journal([]))["summary"]["profit_factor"] is None


def test_filters_pick_closed_trades_by_exit_date_and_open_ones_by_tab():
    opens = [trade("O-1", "", 0, entry="2026-10-02", open=True), trade("Q-1", "", 0, entry="2026-10-20", asset="option", open=True)]
    for t in opens:
        del t["exit_date"], t["pnl"]
    data = journal([trade("A-1", "2026-10-20", 10), trade("B-1", "2026-10-10", -5, direction="short"),
                    trade("C-1", "2026-01-05", 7, asset="option", underlying="A"), trade("D-1", "2025-12-30", 3)], opens)
    pick = lambda **f: js.trade_stats(data, js.Filters(**f))  # noqa: E731
    assert pick()["trade_ids"] == ["A-1", "B-1", "C-1", "D-1"]
    assert pick(range="7")["trade_ids"] == ["A-1"]
    assert pick(range="ytd")["trade_ids"] == ["A-1", "B-1", "C-1"] and pick(range="ytd")["bounds"] == ["2026-01-01", "2026-10-21"]
    assert pick(range="custom", start="2026-01-01", end="2026-10-15")["trade_ids"] == ["B-1", "C-1"]
    assert pick(range="custom", start="2026-10-01")["trade_ids"] == ["A-1", "B-1"]  # 只给一头
    assert pick(asset="option")["trade_ids"] == ["C-1"] and pick(direction="short")["trade_ids"] == ["B-1"]
    assert pick(symbol="A")["trade_ids"] == ["A-1", "C-1"]  # 期权算在标的里
    # 持仓中的当作截至今天还没平
    assert pick(range="7")["open_ids"] == ["O-1", "Q-1"]
    assert pick(status="open")["trade_ids"] == [] and pick(status="closed")["open_ids"] == []
    assert pick(outcome="loss")["trade_ids"] == ["B-1"] and pick(outcome="win", range="7")["open_ids"] == []
    stats = pick()
    assert stats["first"] == "2025-12-30" and stats["underlyings"] == ["A", "B", "D", "O", "Q"]
    with pytest.raises(ValueError):
        js.Filters(range="14")


def series_row(day: str, equity: float, index: float, bench: float, *, deposits: float = 1000, flow: float = 0,
               pnl: float = 0, rf: float = 4.0) -> list:
    return [day, equity, 100.0, deposits, flow, pnl, index, bench, equity, equity - 100, 0.0, 2, rf]


def account_view_input(n: int = 30) -> dict:
    days = [f"2026-09-{d:02d}" for d in range(1, 31)][:n]
    index = [1.0, 1.1, 0.88, 1.2, 1.08] + [1.2 + 0.01 * i for i in range(n - 5)]
    return {"as_of": days[-1], "benchmark": "SPY",
            "series": [series_row(day, 1000 * x, x, 100 + i, flow=1000 if i == 0 else 0, pnl=5)
                       for i, (day, x) in enumerate(zip(days, index))],
            "positions": [{"symbol": "VOO", "label": "VOO", "asset": "stock", "quantity": 2.0, "price": 500.0, "value": 1000.0,
                           "source": "close"}],
            "flows": [["2026-09-01", "deposit", "转入", "", 1000.0], ["2026-09-20", "dividend", "分红", "VOO", 3.5]],
            "fees": [["2026-09-25", -1.0]],
            "estimated": {}, "coverage": {"to": "2026-09-28", "gaps": [["2026-08-01", "2026-08-05"]]}, "warnings": []}


def test_account_view_ranges_drawdowns_and_risk():
    view = js.account_view(account_view_input())
    whole = view["ranges"]["all"]
    assert (whole["start"], whole["all"], whole["from"], whole["trading_days"]) == (0, True, "2026-09-01", 30)
    assert whole["ret"] == pytest.approx(44) and whole["account_curve"][0] == 0
    assert whole["drawdown"] == pytest.approx(-20) and (whole["drawdown_from"], whole["drawdown_to"]) == ("2026-09-02", "2026-09-03")
    worst = whole["worst"][0]
    assert (worst["peak"], worst["trough"], worst["down_days"], worst["recovered"], worst["recover_days"]) == \
        ("2026-09-02", "2026-09-03", 1, "2026-09-04", 1)
    assert [(e["peak"], e["recovered"]) for e in whole["worst"][1:]] == [("2026-09-04", "2026-09-06")]
    assert whole["risk"]["days"] == 29 and whole["risk"]["sharpe"] is not None
    recent = view["ranges"]["30"]  # 9-30 往前 30 天是 9-01：起点是它的前一个交易日，没有，就和全部一样
    assert recent["all"] and recent["trading_days"] == 30
    assert view["ranges"]["ytd"]["all"]
    assert [f["kind"] for f in whole["flows"]["totals"]] == ["deposit", "dividend", "fees"]
    assert whole["flows"]["items"][0]["day"] == "2026-09-20"  # 新的在前
    # 对比基准是 series 里 SPY 的收盘价；超额是几何的
    assert view["months"] == [{"name": "2026-09", "ret": pytest.approx(44),
                               "versus": {"SPY": {"ret": pytest.approx(29), "excess": pytest.approx((1.44 / 1.29 - 1) * 100)}},
                               "pnl": 150, "flow": 1000, "equity": pytest.approx(1440)}]
    assert [b["key"] for b in view["benchmarks"]] == ["SPY"]
    spy = whole["versus"][0]
    assert spy["ret"] == pytest.approx(29) and spy["excess"] == pytest.approx((1.44 / 1.29 - 1) * 100)
    # 同样的出入金：开户那天的 1000 全买 SPY，之后没有出入金
    assert (spy["shadow_end"], spy["shadow_pnl"], spy["gap"]) == (pytest.approx(1290), pytest.approx(290), pytest.approx(150))
    assert whole["mwr"] == pytest.approx(44) and spy["shadow_mwr"] == pytest.approx(29)
    assert not {"beta", "alpha_bp", "tracking_error", "info_ratio", "up_capture"} & set(spy)
    assert whole["risk"]["annual"] is None and not {"sortino", "calmar"} & set(whole["risk"])  # 不满一年不年化
    assert whole["risk"]["sharpe_low"] < whole["risk"]["sharpe"] < whole["risk"]["sharpe_high"]
    assert view["holdings"][-1]["name"] == "现金" and view["last"]["day"] == "2026-09-30"
    # 有缺口的是警示；导出不是最新是隔几天就有的，写成小字（docs/ui.md 第 13 节）
    assert len(view["notices"]["warnings"]) == 1 and any("导出的交易历史截至" in n for n in view["notices"]["notes"])
    assert view["series"]["day"][0] == "2026-09-01" and view["series"]["exposure"][0] == pytest.approx(90)
    assert js.account_view({}) is None
    short = js.account_view(account_view_input(10))["ranges"]["all"]
    assert short["risk"] is None  # 不到 20 个交易日不算风险指标


def test_account_range_starts_from_the_close_before():
    data = account_view_input()
    data["series"] = [series_row(f"2026-{m:02d}-15", 1000, 1 + m / 10, 100) for m in range(1, 11)]
    recent = js.account_view(data)["ranges"]["90"]  # 10-15 往前 90 天是 7-18：从 8-15 起，起点是 7-15 收盘
    assert (recent["start"], recent["from"], recent["trading_days"], recent["all"]) == (6, "2026-08-15", 3, False)
    assert recent["ret"] == pytest.approx((2.0 / 1.7 - 1) * 100) and recent["account_curve"][0] == 0


def test_saved_journal_keeps_the_stats_apart(db, account):
    data = js.attach(journal([trade("A-1", "2026-10-20", 10)], account=account_view_input()))
    assert data["stats"]["summary"]["count"] == 1 and data["account_view"]["ranges"]["all"]
    built = store.save_journal(db, account, data)  # 存进库里
    core = store.load_journal(db, account)
    assert not {"stats", "account_view"} & core.keys() and core["built_at"] == built
    assert store.load_part(db, account, "stats", built) == data["stats"]
    assert store.load_part(db, account, "account_view", built) == data["account_view"]
    assert store.load_part(db, account, "stats", "别的一次") is None  # 不是同一次写的不用
    assert math.isclose(store.load_part(db, account, "stats", built)["summary"]["net"], 10)


# ---------- 报表、行为、进出场、环境、对比、策略与复盘 ----------

def many(n: int, start_pnl: float = 10.0) -> list[dict]:
    """n 笔交易，盈亏交替（赚 start_pnl、亏一半），平仓日从 2026-06-01 起每天一笔；账户 $1,000，所以占净值是盈亏的十分之一。
    每 6 笔有一笔摊低成本。"""
    out = []
    for i in range(n):
        day = js.shift_day("2026-06-01", i)
        pnl = start_pnl if i % 2 == 0 else -start_pnl / 2
        down = i % 6 == 0
        facets = {"instrument": "个股", "size": "轻仓 ≤10%"}
        out.append(trade(f"S{i % 7}-{day}", day, pnl, days=i % 5, cost=500.0 * (1 + i % 4), avg_entry=20.0 + i,
                         scaling="摊低成本" if down else "一次建仓", facets=facets, exit_style="一次平仓", nav_pct=pnl / 10,
                         account_equity=1000.0, measures={"share_pct": 5.0}, return_pct=pnl / 5))
    return out


def test_distribution_part():
    data = journal(many(40))
    dist = js.trade_stats(data, parts=("distribution",))["distribution"]
    assert [w["drop"] for w in dist["without"]] == [0, 1, 5, 10, -1, -5, -10]
    assert dist["without"][0]["nav"] == pytest.approx(js.trade_stats(data)["summary"]["nav"])  # 按占净值
    assert dist["histogram"]["total"] == 40 and sum(b["n"] for b in dist["histogram"]["bins"]) == 40
    assert dist["top3_symbols"] is not None and dist["median"] is not None
    json.dumps(dist, allow_nan=False)
    # 复盘那一套（12-05 删的）不再给
    assert not {"score", "composite", "insights", "calendar", "day_cards", "options"} & set(js.trade_stats(data))


