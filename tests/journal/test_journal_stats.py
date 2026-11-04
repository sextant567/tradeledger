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
    assert js.money(-1234.56) == "-$1,234.56" and js.money(0) == "$0.00"
    assert js.rate(60.8058) == "60.8%"
    assert js.option_label("ZZAO251219C00024500") == "ZZAO 2025-12-19 24.5 Call"
    assert js.option_label("NVDA261121P00220000") == "NVDA 2026-11-21 220 Put" and js.option_label("NVDA") == "NVDA"


def test_summary_counts_wins_streaks_and_drawdown():
    data = journal([trade("A-1", "2026-10-13", 100), trade("B-1", "2026-10-14", -40), trade("C-1", "2026-10-14", -60),
                    trade("D-1", "2026-10-15", 0), trade("E-1", "2026-10-16", 150)])
    s = js.trade_stats(data)["summary"]
    assert (s["count"], s["wins"], s["losses"], s["flat"]) == (5, 2, 2, 1)
    assert s["net"] == 150 and s["win_rate"] == 40
    assert s["payoff"] == 125 / 50 and s["profit_factor"] == 250 / 100
    assert (s["win_streak"], s["loss_streak"]) == (1, 2)  # 按平仓先后：赚、亏、亏、平、赚
    assert (s["green_days"], s["red_days"], s["day_count"]) == (2, 1, 4)
    assert s["max_drawdown"] == -100 and s["recovery"] == 1.5
    assert s["best_day"] == {"day": "2026-10-16", "pnl": 150, "count": 1}
    assert s["largest_loss"]["id"] == "C-1"
    assert s["week_win_rate"] == 100  # 都在同一周，净赚
    stats = js.trade_stats(data)
    assert stats["curve"] == [["2026-10-13", 100], ["2026-10-14", 0], ["2026-10-15", 0], ["2026-10-16", 150]]
    assert stats["drawdown"][1] == ["2026-10-14", -100]
    assert stats["days"][1]["ids"] == ["B-1", "C-1"] and stats["days"][1]["win_rate"] == 0


def test_no_losses_means_infinite_profit_factor():
    s = js.trade_stats(journal([trade("A-1", "2026-10-13", 100)]))["summary"]
    assert s["profit_factor"] == js.INF and s["recovery"] == js.INF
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
    # 交易记录：持仓中的当作截至今天还没平；每日复盘：放在开仓那天
    assert pick(range="7")["open_ids"] == ["O-1", "Q-1"]
    assert [(c["day"], c["open_ids"]) for c in pick(range="7")["day_cards"]] == [("2026-10-20", ["Q-1"])]
    assert [c["day"] for c in pick()["day_cards"]] == ["2026-10-20", "2026-10-10", "2026-10-02", "2026-01-05", "2025-12-30"]
    stats = pick()
    assert stats["first"] == "2025-12-30" and stats["underlyings"] == ["A", "B", "D", "O", "Q"]
    with pytest.raises(ValueError):
        js.Filters(range="14")


def weekly(n: int, nav: float, start: str = "2026-03-02", **extra) -> list[dict]:
    """n 笔交易，每周一笔（开仓周一、平仓周三），每笔盈亏占净值 nav（%）。"""
    out = []
    for i in range(n):
        monday = js.shift_day(start, 7 * i)
        out.append(trade(f"W{i}-{monday}", js.shift_day(monday, 2), nav * 100, entry=monday, days=2, nav_pct=nav,
                         account_equity=10_000.0, **extra))
    return out


def test_score_is_the_expectancy_in_nav_with_its_interval():
    trades = weekly(12, 0.5) + weekly(8, -0.4, start="2026-06-01")
    score = js.trade_stats(journal(trades))["score"]
    assert score["expectancy"] == pytest.approx((12 * 0.5 - 8 * 0.4) / 20) and score["count"] == 20
    assert score["low"] < score["expectancy"] < score["high"] and score["verdict"] in ("和 0 分不开", "显著为正")
    assert score["total"] == pytest.approx(12 * 0.5 - 8 * 0.4) and score["big_losses"] == 0 and score["sqn"] > 0
    few = js.trade_stats(journal(weekly(5, 0.5)))["score"]
    assert (few["low"], few["high"], few["verdict"]) == (None, None, None)  # 不到 10 笔不给区间


def test_drawdown_share_uses_the_account_when_each_trade_was_opened():
    # account_equity 是交易日志给每笔算好的开仓时账户净值（trade_tags.equity_lookup）：1 月 $10K，2 月取钱以后 $4.5K，6 月 $50K
    trades = [trade("D-1", "2026-01-05", 100, entry="2026-01-02", account_equity=None),  # 开户头几天：按之后最近一笔的 $10K
              trade("A-1", "2026-01-06", 500, entry="2026-01-05", account_equity=10_000.0),   # +5%
              trade("B-1", "2026-02-03", -450, entry="2026-02-02", account_equity=4_500.0),   # -10%：取钱以后账户小了
              trade("C-1", "2026-06-02", -1_000, entry="2026-06-01", account_equity=50_000.0),  # -2%
              trade("E-1", "2026-06-04", 500, entry="2026-06-03", account_equity=50_000.0)]   # +1%
    size, basis = js.account_sizes(journal(trades, account_size=50_000))
    assert basis == "equity" and size(trades[0]) == 10_000 and size(trades[2]) == 4_500
    s = js.trade_stats(journal(trades, account_size=50_000))["summary"]
    assert s["max_drawdown"] == -1_450                       # 美元回撤：1-06 的 +$600 到 6-02 的 -$850
    assert s["drawdown_pct"] == pytest.approx(12)            # 占账户：+6% 到 -6%，不是 $1,450 ÷ $50,000 = 2.9%
    assert (s["drawdown_pct_from"], s["drawdown_pct_to"], s["account_basis"]) == ("2026-01-06", "2026-06-02", "equity")
    # 没有账户数据时按 config.toml 的 [account] size，和以前一样
    bare = [{k: v for k, v in t.items() if k != "account_equity"} for t in trades]
    s = js.trade_stats(journal(bare, account_size=50_000))["summary"]
    assert s["drawdown_pct"] == pytest.approx(2.9) and s["account_basis"] == "config"
    s = js.trade_stats(journal(bare))["summary"]
    assert (s["drawdown_pct"], s["drawdown_pct_from"], s["account_basis"]) == (None, None, None)
    # 从第一笔就往下：开始那天是 None
    s = js.trade_stats(journal(trades[2:4]))["summary"]
    assert s["drawdown_pct"] == pytest.approx(12) and (s["drawdown_pct_from"], s["drawdown_pct_to"]) == (None, "2026-06-02")


def test_insights_only_claim_differences_that_hold_up():
    trades = [trade(f"W-{i}", "2026-10-13", 50, days=1, nav_pct=0.5) for i in range(6)] + \
             [trade("BIG-1", "2026-10-14", -400, days=3, nav_pct=-4.0), trade("L-1", "2026-10-15", -50, days=3, nav_pct=-0.5)]
    lines = js.trade_stats(journal(trades))["insights"]
    assert lines[0] == "每笔平均 -0.188% 净值（8 笔，笔数太少不给区间）；亏损超过净值 1% 的 1 笔。"
    assert lines[1] == "盈亏比 0.22，胜率要高于 81.8% 才赚钱；你的胜率 75.0%，差 6.8 个百分点。"
    assert "最大一笔亏损 -$400.00（BIG，2026-10-14 平仓，-4.00% 净值），相当于 8 笔平均盈利。" in lines
    # 亏损单拿得更久：都在同一周，聚类的 t 值算不了，不写
    assert not any("亏损单平均拿" in line for line in lines)
    # 分在 20 周、亏损单一直多拿几天：站得住，写
    spread = [trade(f"W{i}-x", js.shift_day("2026-03-04", 7 * i), 50, entry=js.shift_day("2026-03-02", 7 * i), days=1, nav_pct=0.5)
              for i in range(20)]
    spread += [trade(f"L{i}-x", js.shift_day("2026-03-06", 7 * i), -50, entry=js.shift_day("2026-03-02", 7 * i), days=4 + i % 2,
                     nav_pct=-0.5) for i in range(20)]
    assert any(line.startswith("亏损单平均拿 4.5 天，盈利单 1.0 天，差别在统计上站得住") for line in js.trade_stats(journal(spread))["insights"])
    assert js.trade_stats(journal([]))["insights"] == []


def test_calendar_lays_out_weekdays_with_week_totals():
    months = js.trade_stats(journal([trade("A-1", "2026-11-02", 10), trade("B-1", "2026-11-06", -4),
                                     trade("C-1", "2026-11-30", 5)]))["calendar"]
    nov = months[0]
    assert (nov["month"], nov["pnl"], nov["days"], nov["green_days"], nov["max_abs"]) == ("2026-11", 11, 3, 2, 10)
    # 11 月 1 号是周日：从 2 号那周开始，月底那周 12 月的日子是空的
    assert nov["weeks"][0] == {"days": ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"], "pnl": 6, "count": 2}
    assert nov["weeks"][-1]["days"] == ["2026-11-30", None, None, None, None] and nov["weeks"][1]["pnl"] is None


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
    # 没有 bench_index（以前导入的）：拿 series 里 SPY 的收盘价当唯一的一组；超额是几何的
    assert view["months"] == [{"name": "2026-09", "ret": pytest.approx(44),
                               "versus": {"SPY": {"ret": pytest.approx(29), "excess": pytest.approx((1.44 / 1.29 - 1) * 100)}},
                               "pnl": 150, "flow": 1000, "equity": pytest.approx(1440)}]
    assert [b["key"] for b in view["benchmarks"]] == ["SPY"] and view["primary"] is None
    spy = whole["versus"][0]
    assert spy["ret"] == pytest.approx(29) and spy["excess"] == pytest.approx((1.44 / 1.29 - 1) * 100)
    # 同样的出入金：开户那天的 1000 全买 SPY，之后没有出入金
    assert (spy["shadow_end"], spy["shadow_pnl"], spy["gap"]) == (pytest.approx(1290), pytest.approx(290), pytest.approx(150))
    assert whole["mwr"] == pytest.approx(44) and spy["shadow_mwr"] == pytest.approx(29)
    assert spy["beta"] is not None and spy["paired_days"] == 29 and spy["alpha_annual"] is None
    assert whole["risk"]["annual"] is None and whole["risk"]["calmar"] is None  # 不满一年不年化
    assert whole["risk"]["sharpe_low"] < whole["risk"]["sharpe"] < whole["risk"]["sharpe_high"]
    assert view["holdings"][-1]["name"] == "现金" and view["last"]["day"] == "2026-09-30"
    assert len(view["notices"]["warnings"]) == 2  # 有缺口、导出不是最新
    assert view["series"]["day"][0] == "2026-09-01" and view["series"]["exposure"][0] == pytest.approx(90)
    assert js.account_view({}) is None
    short = js.account_view(account_view_input(10))["ranges"]["all"]
    assert short["risk"] is None  # 不到 20 个交易日不算风险指标


def test_account_view_compares_every_benchmark_from_the_range_start():
    data = account_view_input()
    days = [row[0] for row in data["series"]]
    data["benchmarks"] = [{"key": "SPY", "name": "SPY", "weights": {"SPY": 1.0}, "missing": []},
                          {"key": "QQQ", "name": "QQQ", "weights": {"QQQ": 1.0}, "missing": ["2026-09-03"]}]
    data["bench_index"] = [[day, (100 + i) / 100, 1.01 ** i] for i, day in enumerate(days)]
    data["primary"] = "QQQ"
    data["series"][10][4] = 500.0  # 9-11 又入金 500
    view = js.account_view(data)
    assert [b["key"] for b in view["benchmarks"]] == ["SPY", "QQQ"] and view["primary"] == "QQQ"
    assert view["benchmarks"][1]["index"][2] == pytest.approx(1.0201) and view["series"]["flow"][10] == 500
    recent = view["ranges"]["30"]
    qqq = recent["versus"][1]
    assert qqq["ret"] == pytest.approx((1.01 ** 29 - 1) * 100) and qqq["drawdown"] == 0
    # 同样的出入金：开户那天 1000 买 QQQ，9-11 收盘再买 500
    expected = 1000 * 1.01 ** 29 + 500 * 1.01 ** 19
    assert qqq["shadow_end"] == pytest.approx(expected) and qqq["shadow_pnl"] == pytest.approx(expected - 1500)
    assert view["months"][0]["versus"]["QQQ"]["ret"] == pytest.approx((1.01 ** 29 - 1) * 100)
    week = js.account_view(data)["ranges"]["ytd"]
    assert week["versus"][0]["key"] == "SPY"


def test_account_range_starts_from_the_close_before():
    data = account_view_input()
    data["series"] = [series_row(f"2026-{m:02d}-15", 1000, 1 + m / 10, 100) for m in range(1, 11)]
    recent = js.account_view(data)["ranges"]["90"]  # 10-15 往前 90 天是 7-18：从 8-15 起，起点是 7-15 收盘
    assert (recent["start"], recent["from"], recent["trading_days"], recent["all"]) == (6, "2026-08-15", 3, False)
    assert recent["ret"] == pytest.approx((2.0 / 1.7 - 1) * 100) and recent["account_curve"][0] == 0


def test_trade_chart_slices_bars_and_draws_price_lines():
    bars = [[f"2026-{m:02d}-{d:02d}", 10, 11, 9, 10] for m in (8, 9, 10) for d in range(1, 29)]
    t = trade("NVDA-2026-09-10", "2026-09-12", 10, entry="2026-09-10", avg_entry=100.0, avg_exit=105.0, atr_pct=2.5,
              fills=[["2026-09-10", "buy", 10, 100.0], ["2026-09-12", "sell", 10, 105.0]], first_price=100.0,
              stop={"price": 96.0, "source": "笔记"})
    data = journal([t], bars={"NVDA": bars})
    chart = js.trade_chart(data, "NVDA-2026-09-10")
    assert chart["bars"][0][0] == "2026-08-08" and chart["bars"][-1][0] == "2026-09-27"  # 前 30 根、后 15 根
    assert chart["shade"] == {"from": "2026-09-10", "to": "2026-09-12"} and chart["fills_at_price"]
    assert [(line["title"], line["price"]) for line in chart["lines"]] == [("入场", 100.0), ("出场", 105.0), ("2ATR（波动单位）", 95.0),
                                                                           ("止损（笔记）", 96.0)]
    option = trade("NVDA261121C00220000-2026-09-10", "2026-09-12", 10, entry="2026-09-10", asset="option", underlying="NVDA",
                   fills=[["2026-09-10", "buy", 1, 2.0]])
    chart = js.trade_chart(journal([option], bars={"NVDA": bars}), option["id"])
    assert chart["lines"] == [] and not chart["fills_at_price"] and chart["bars"]
    assert js.trade_chart(journal([t]), t["id"])["bars"] == []  # 没有标的的日线
    assert js.trade_chart(data, "AMD-2026-09-10") is None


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
    每 6 笔有一笔摊低成本（违规清单里有一项）。"""
    out = []
    for i in range(n):
        day = js.shift_day("2026-06-01", i)
        pnl = start_pnl if i % 2 == 0 else -start_pnl / 2
        down = i % 6 == 0
        facets = {"setup": "没写打法", "prep": "临时起意", "source": "在名单里", "ai": "顺着 AI" if i % 3 else "逆着 AI",
                  "earnings": "离财报较远", "market": "上升", "instrument": "个股", "entry": "趋势回调",
                  "scaling": "摊低成本" if down else "一次建仓", "size": "轻仓 ≤10%", "risk": "≤0.5%", "drawdown": "正常（<10%）",
                  "recent": "正常", "discipline": "1 项" if down else "合规", "horizon": "1–5 个交易日",
                  "exit": "小赚离场" if pnl > 0 else "小亏快走", "stop": "无止损·2ATR 内", "after": "平稳",
                  "outcome": "持平 ±0.1%", "attribution": "看不出"}
        out.append(trade(f"S{i % 7}-{day}", day, pnl, days=i % 5, cost=500.0 * (1 + i % 4), avg_entry=20.0 + i,
                         relation=facets["ai"], scaling=facets["scaling"], facets=facets, violations=["摊低成本"] if down else [],
                         exit_style="一次平仓", unit_r=pnl / 10, mae_unit=-0.5, mfe_unit=1.2, nav_pct=pnl / 10,
                         account_equity=1000.0, measures={"share_pct": 5.0, "risk_pct": 0.3},
                         previous_day_pnl=-1.0 if i % 4 == 0 else 2.0, spy_trend="MA50 和 MA200 上方", vix=18.0, rsi=55.0,
                         sector="Energy", earnings="离财报较远",
                         lists=["核心自选股"] if i % 2 else ["D 盈利预期上修领先"], after_pct={"1": 1.0, "5": -2.0, "20": None},
                         spy_after_pct={"1": 0.5, "5": 1.0, "20": None}, return_pct=pnl / 5, spy_pct=0.1, beta=1.0,
                         efficiency_pct=40.0, entry_location=0.8,
                         entry_after_pct={"5": 1.0, "20": 2.0}, baseline_pct={"5": 0.5, "20": 1.0},
                         adds=[{"date": day, "kind": "摊低", "after_pct": {"5": -1.0, "20": 0.0}}] if down else []))
    return out


def test_monte_carlo_resamples_blocks_of_daily_nav():
    days = [{"nav": x} for x in [1.0, -0.6] * 20]
    assert js.monte_carlo(days[:29], []) is None  # 不到 30 天不算
    mc = js.monte_carlo(days, [])
    assert (mc["runs"], mc["block"], mc["days"]) == (1000, 5, 40)
    assert mc["p05"] <= mc["median"] <= 0 and mc["actual"] == pytest.approx(-0.6)
    assert mc == js.monte_carlo(days, [])  # 固定种子，每次一样
    assert 1 <= mc["streak_median"] <= mc["streak_p95"] and 0 <= mc["worse"] <= 100


def test_reports_part():
    data = journal(many(40), account_size=10_000)
    reports = js.trade_stats(data, parts=("reports",))["reports"]
    assert set(reports["groups"]) == {"weekday", "hold", "day_count", "strategy", "price", "size", "ai", "check", "month"}
    assert reports["groups"]["check"] == [] and reports["checks_since"] is None  # 没配过检查的交易不分进这一栏
    assert [r["name"] for r in reports["groups"]["hold"]] == ["当天平仓", "1–3 天", "4–14 天"]  # 按分档的顺序
    assert [r["name"] for r in reports["groups"]["month"]] == ["2026-07", "2026-06"]  # 新的在前
    assert [r["name"] for r in reports["groups"]["size"]] == ["轻仓 ≤10%"]  # 仓位按占净值（交易标签 B5）
    row = reports["groups"]["ai"][0]
    assert row["nav_low"] <= row["nav_avg"] <= row["nav_high"] and "q" in row and "diff" in row  # 每组带区间和校正后的 q
    assert reports["symbols"] == sorted(reports["symbols"], key=lambda r: r["pnl"], reverse=True)
    dist = reports["distribution"]
    assert [w["drop"] for w in dist["without"]] == [0, 1, 5, 10, -1, -5, -10]
    assert dist["without"][0]["nav"] == pytest.approx(js.trade_stats(data)["summary"]["nav"])  # 按占净值
    assert dist["histogram"]["total"] == 40 and sum(b["n"] for b in dist["histogram"]["bins"]) == 40
    mc = reports["monte_carlo"]
    assert mc["days"] == 40 and mc["runs"] == 1000 and mc["p05"] <= mc["median"]
    assert reports["rolling"]["n"] == 30 and len(reports["rolling"]["win_rate"]) == 11 and reports["rolling"]["win_rate"][0][1] == 50
    assert js.trade_stats(journal(many(20)), parts=("reports",))["reports"]["rolling"] is None  # 不到 35 笔不算滚动
    json.dumps(reports, allow_nan=False)


def test_behavior_part():
    behavior = js.trade_stats(journal(many(24), disposition={"pgr": 40.0, "plr": 20.0}), parts=("behavior",))["behavior"]
    tiles = behavior["tiles"]
    assert tiles["averaged_down"]["count"] == 4 and tiles["averaged_down"]["rest"]["count"] == 20
    assert tiles["after_loss"]["count"] == 6 and tiles["violated"]["count"] == 4 and tiles["violated"]["clean"]["count"] == 20
    assert tiles["averaged_down"]["test"] is None  # 只跨 4 周：聚类的 t 值算不了
    wide = js.trade_stats(journal(many(42)), parts=("behavior",))["behavior"]["tiles"]["averaged_down"]
    assert wide["test"]["diff"] == pytest.approx(1.0 - (14 * 1.0 - 21 * 0.5) / 35)  # 摊低的 7 笔都在赚的那一侧
    assert {r["name"]: r["alone"] for r in behavior["violations"]} == {"合规": None, "摊低成本": 4}
    assert behavior["mistakes"] == []  # 笔记里没写错
    assert [r["name"] for r in behavior["groups"]["scaling"]] == ["一次建仓", "摊低成本"]
    assert [r["name"] for r in behavior["groups"]["previous"]] == ["前一个交易日盈利", "前一个交易日亏损"]
    trades = behavior["trade_contrast"]
    assert [c["name"] for c in trades["columns"]] == ["盈利单", "亏损单"] and trades["columns"][0]["count"] == 12
    assert trades["rows"][4] == {"label": "摊低成本的比例", "kind": "rate", "values": [pytest.approx(100 / 3), 0.0]}
    days = behavior["day_contrast"]
    # 盈利日的前一天都是亏损日，只有第一天没有前一天
    assert days["rows"][-1]["label"] == "前一天也亏损的比例" and days["rows"][-1]["values"] == [pytest.approx(100 * 11 / 12), 0.0]
    assert behavior["disposition"] == {"pgr": 40.0, "plr": 20.0}
    timing = behavior["timing"]
    assert timing["entry"]["5"]["avg"] == pytest.approx(0.5) and timing["entry"]["5"]["count"] == 24
    assert timing["adds"]["摊低"]["5"] == {"count": 4, "avg": -1.5, "low": None, "high": None}  # 不到 10 笔不给区间


def test_execution_and_context_parts():
    stats = js.trade_stats(journal(many(20)), parts=("execution", "context"))
    e = stats["execution"]
    assert e["measured"] == 20 and e["with_stop"] == 0 and e["tiles"]["avg_unit"] == pytest.approx(0.25)
    assert e["tiles"]["beyond"]["count"] == 0 and e["tiles"]["avg_r"] is None  # 没写止损：没有 R
    assert e["after"][0]["name"] == "盈利单" and e["after"][0]["days"]["1"] == {"avg": 1.0, "continued": 100.0}
    assert e["after"][0]["days"]["20"] is None and e["spy_after"]["5"] == 1.0
    assert "拿过夜的亏损单持仓期间平均曾经浮盈 +1.20 个 2ATR，其中 100.0% 曾经浮盈一个 2ATR 以上。" in e["insights"]
    assert [r["name"] for r in e["groups"]["after"]] == ["平稳"] and e["tiles"]["residual_count"] == 20
    options = journal([trade("A-1", "2026-10-20", 5, asset="option")])
    assert js.trade_stats(options, parts=("execution",))["execution"] == {"measured": 0, "with_stop": 0}  # 期权没有波动单位
    c = stats["context"]
    assert c["covered"] == 20 and [r["name"] for r in c["groups"]["sector"]] == ["能源"]
    assert [r["name"] for r in c["groups"]["spy"]] == ["上升"]  # 交易标签 B1
    assert [r["name"] for r in c["groups"]["lists"]] == ["核心自选股", "扫描入选"]
    assert [r["name"] for r in c["groups"]["scans"]] == ["D 盈利预期上修领先"]


def test_compare_picks_groups_and_pivots_two_dimensions():
    data = journal(many(30), system_start="2026-06-20")
    compare = js.trade_stats(data, parts=("compare",))["compare"]
    assert (compare["key"], compare["a"], compare["b"]) == ("period", "上线前", "上线后")  # 默认先看系统上线前后
    assert [o["value"] for o in compare["options"]] == ["上线前", "上线后"]
    rows = {r["label"]: r for r in compare["body"]["rows"]}
    assert rows["笔数"]["a"] == 19 and rows["笔数"]["diff"] == 11 - 19 and "每笔平均占净值" in rows
    assert len(compare["body"]["series"][0]) == 19 and compare["body"]["test"]["p"] is not None
    # 没有系统上线日期：看守没守规矩（合规对违规 1 项）
    other = js.trade_stats(journal(many(30)), parts=("compare",))["compare"]
    assert (other["key"], other["a"], other["b"]) == ("discipline", "合规", "1 项")
    chosen = js.trade_stats(data, parts=("compare",), choice=js.Choice(key="scaling", a="摊低成本", b="不存在", rows="ai", cols="hold"))["compare"]
    assert (chosen["a"], chosen["b"]) == ("摊低成本", "摊低成本")  # B 不在取值里：换成按顺序的第二个
    pivot = chosen["pivot"]
    assert pivot["rows"] == ["顺着 AI", "逆着 AI"] and pivot["cols"] == ["当天平仓", "1–3 天", "4–14 天"]
    assert sum(t["count"] for t in pivot["row_totals"]) == 30 and pivot["max_abs"] > 0
    assert "flagged" not in [k for k, _ in compare["dimensions"]] and "entry" in [k for k, _ in compare["dimensions"]]
    with pytest.raises(ValueError):
        js.Choice(key="nope")


def test_playbook_part():
    trades = many(4)
    trades[0]["note"] = {"setup": "突破", "mistakes": ["追高"], "emotion": "急", "plan_rr": 2.0}
    trades[0]["facets"] = {**trades[0]["facets"], "setup": "突破"}
    trades[0]["r"] = -1.5  # 写了止损才有 R
    trades[1]["note"] = {"setup": "突破", "mistakes": [], "emotion": ""}
    trades[1]["facets"] = {**trades[1]["facets"], "setup": "突破"}
    book = js.trade_stats(journal(trades, notes={"setups": {"突破": "放量过前高", "回踩": "回踩 MA20"}}), parts=("playbook",))["playbook"]
    assert (book["noted"], book["with_setup"], book["planned"]) == (2, 2, 1)
    # 两组净盈亏一样，按出现的先后（交易是平仓日新的在前）；setups 里写了规则、还没用过的排最后
    assert [(r["name"], r["count"]) for r in book["setups"]] == [("没写打法", 2), ("突破", 2), ("回踩", 0)]
    assert book["setups"][1]["avg_r"] == -1.5 and book["setups"][1]["avg_unit"] == pytest.approx(0.25)
    assert [r["name"] for r in book["mistakes"]] == ["追高"] and [r["name"] for r in book["emotions"]] == ["急", ""]
    assert book["plan"] == {"avg_r": -1.5, "beyond": 1, "beyond_pnl": 10.0, "avg_rr": 2.0}


def daily_journal(**extra) -> dict:
    """10-12 入金 5000；10-13 AAA 赚 120、VOO 亏 20；10-14 卖掉 AAA（这天亏 40、已实现 80）、VOO 亏 15、BBB 看涨期权按成交价估
    赚 5、VOO 分红 5；10-15 VOO 赚 20。VOO 是核心仓。"""
    aaa = trade("AAA-2026-10-13", "2026-10-14", 80, entry="2026-10-13", realized_by_day=[["2026-10-14", 80.0]])
    voo = trade("VOO-2026-10-01", "", 0, entry="2026-10-01", open=True)
    bbb = trade("BBB261120C00050000-2026-10-14", "", 0, entry="2026-10-14", asset="option", underlying="BBB", open=True,
                realized_by_day=[["2026-10-14", -0.65]])
    for t in (voo, bbb):
        del t["exit_date"], t["pnl"]
    series = [["2026-10-12", 5000.0, 5000.0, 5000.0, 5000.0, 0.0], ["2026-10-13", 5100.0, 4000.0, 5000.0, 0.0, 100.0],
              ["2026-10-14", 5055.0, 5000.0, 5000.0, 0.0, -45.0], ["2026-10-15", 5075.0, 5000.0, 5000.0, 0.0, 20.0]]
    daily = [["2026-10-12", [], []],
             ["2026-10-13", [["AAA", 120.0, 10.0, False], ["VOO", -20.0, 5.0, False]], []],
             ["2026-10-14", [["AAA", -40.0, 0.0, False], ["VOO", -15.0, 5.0, False], ["BBB261120C00050000", 5.0, 1.0, True]],
              [["dividend", "VOO", 5.0]]],
             ["2026-10-15", [["VOO", 20.0, 5.0, False]], []]]
    return journal([aaa], [voo, bbb], as_of="2026-10-15",
                   account={"series": series, "daily": daily, "core": ["VOO"]}, **extra)


def test_daily_part_counts_every_position_marked_to_market():
    d = js.daily_part(daily_journal())
    assert [(x["day"], x["pnl"], x["up"], x["down"], x["income"], x["realized"]) for x in d["days"]] == [
        ("2026-10-13", 100.0, 120.0, -20.0, 0.0, 0.0),
        ("2026-10-14", -45.0, 10.0, -55.0, 5.0, 79.35),  # 只有入金的 10-12 不算；当天平仓按卖出那天记，期权手续费记在开仓那天
        ("2026-10-15", 20.0, 20.0, 0.0, 0.0, 0.0)]
    # 百分比除以当天的本钱：前一天收盘净值 + 当天出入金的一半
    assert [x["pct"] for x in d["days"]] == [pytest.approx(2.0), pytest.approx(-45 / 5100 * 100), pytest.approx(20 / 5055 * 100)]
    assert (d["days"][1]["wins"], d["days"][1]["losses"], d["days"][1]["estimated"]) == (1, 2, True)
    s = d["summary"]
    assert (s["days"], s["green"], s["red"], s["flat"], s["net"]) == (3, 2, 1, 0, 75.0)
    assert (s["green_sum"], s["red_sum"], s["profit_factor"], s["avg_green"], s["avg_red"]) == (120.0, -45.0, 120 / 45, 60.0, -45.0)
    assert s["payoff"] == 60 / 45 and (s["up"], s["down"], s["income"]) == (150.0, -75.0, 5.0)
    assert s["best"]["day"] == "2026-10-13" and s["worst"] == {"day": "2026-10-14", "pnl": -45.0, "pct": d["days"][1]["pct"]}
    assert (s["green_streak"], s["red_streak"], s["current"]) == (1, 1, 1)
    assert s["compound"] == pytest.approx((1.02 * (1 - 45 / 5100) * (1 + 20 / 5055) - 1) * 100)
    detail = d["details"]["2026-10-14"]
    assert detail["moves"][0][:3] == ["AAA", "AAA", -40.0] and detail["moves"][0][4:] == [0.0, "AAA-2026-10-13", False]
    assert detail["moves"][2][1] == "BBB261120C00050000" and detail["moves"][2][5] == "BBB261120C00050000-2026-10-14"
    assert detail["income"] == [["dividend", "VOO", 5.0]]
    assert detail["realized"] == [["AAA-2026-10-13", "AAA", 80.0], ["BBB261120C00050000-2026-10-14", "BBB261120C00050000", -0.65]]
    # 期权并进标的；占赚（亏）的钱的比例
    assert [(n["name"], n["pnl"], n["up_days"], n["down_days"]) for n in d["symbols"]["gains"]] == [("AAA", 80.0, 1, 1), ("BBB", 5.0, 1, 0)]
    assert d["symbols"]["gains"][0]["share"] == pytest.approx(80 / 85 * 100) and d["symbols"]["gains"][0]["best"]["day"] == "2026-10-13"
    assert [(n["name"], n["pnl"], n["share"]) for n in d["symbols"]["losses"]] == [("VOO", -15.0, 100.0)]
    assert d["estimated"] == ["BBB261120C00050000"] and d["income_shown"] and d["skipped"] == []
    assert [m["month"] for m in d["calendar"]] == ["2026-10"]
    week = next(w for w in d["calendar"][0]["weeks"] if "2026-10-13" in w["days"])
    assert (week["pnl"], week["count"]) == (75.0, 6)  # 格子里的数是当天有盈亏的仓位个数


def test_daily_part_scope_and_filters_pick_positions():
    data = daily_journal()
    active = js.daily_part(data, scope="active")  # 去掉核心仓 VOO 和现金类：分红也不算
    assert [(x["day"], x["pnl"]) for x in active["days"]] == [("2026-10-13", 120.0), ("2026-10-14", -35.0)]
    assert "VOO" in active["skipped"] and "SGOV" in active["skipped"] and active["summary"]["compound"] is None
    options = js.daily_part(data, js.Filters(asset="option"))
    assert [(x["day"], x["pnl"], x["realized"]) for x in options["days"]] == [("2026-10-14", 5.0, -0.65)]
    assert not options["income_shown"] and options["narrowed"]
    aaa = js.daily_part(data, js.Filters(symbol="AAA"))
    assert [(x["day"], x["pnl"], x["realized"]) for x in aaa["days"]] == [("2026-10-13", 120.0, 0.0), ("2026-10-14", -40.0, 80.0)]
    later = js.daily_part(data, js.Filters(range="custom", start="2026-10-14"))
    assert [x["day"] for x in later["days"]] == ["2026-10-14", "2026-10-15"]
    nothing = js.daily_part(data, js.Filters(direction="short"))
    assert nothing["days"] == [] and nothing["summary"]["days"] == 0 and nothing["summary"]["best"] is None
    json.dumps(nothing, allow_nan=False)
    # 存好的统计里有每日盈亏这一项；换了仓位范围现算
    assert js.trade_stats(data, parts=("daily",), scope="active")["daily"]["scope"] == "active"
    assert js.trade_stats(data)["daily"]["scope"] == "all"


def test_daily_part_without_account_data():
    assert js.daily_part(journal([])) is None
    old = daily_journal()
    del old["account"]["daily"]
    assert js.daily_part(old) == {"missing": True}  # 加这个页签以前算的账户数据：重算一次交易日志才有


def test_leftover_part_averages_giveback_and_early_exit_against_the_baseline():
    rows = many(4)
    # 盈利单 0、2，亏损单 1、3：(回吐 %, 回吐占最大浮盈, 回吐金额, 走早 %, 走早几个 ATR, 平时几个 ATR, 走早金额)
    values = [(6.0, 60, 60.0, 3.0, 1.5, 1.0, 30.0), (2.0, 40, 20.0, 0.0, 0.0, 1.0, 0.0), (None, None, None, 1.0, 0.5, 1.0, 10.0),
              (5.0, 80, 50.0, None, None, None, None)]
    for t, (gave, part, gave_usd, early, far, base, early_usd) in zip(rows, values):
        t.update(mfe_pct=5.0, giveback_pct=gave, giveback_share=part, giveback_usd=gave_usd, early_pct=early,
                 early_atr=far, early_base_atr=base, early_usd=early_usd)
    found = js.leftover_part(rows)
    total = found["rows"][2]
    assert (total["name"], total["count"], total["nav_avg"], total["mfe_avg"]) == ("全部", 4, 0.25, 5.0)
    assert (total["giveback_count"], total["giveback"]) == (3, 130.0) and total["giveback_avg"] == pytest.approx(13 / 3)
    assert (total["giveback_share"], total["giveback_half"]) == (60, 100.0)  # 回吐占最大浮盈只看盈利单
    assert (found["rows"][1]["giveback_share"], found["rows"][1]["giveback_half"]) == (None, None)
    # 卖出后 5 天平均又走 0.67 个 ATR，同一只平时任意一天卖也有 1 个 ATR：少了 0.33，没有卖早
    assert (total["early_count"], total["early_avg"], total["early_atr"]) == (3, pytest.approx(4 / 3), pytest.approx(2 / 3))
    assert total["early_base"] == 1.0 and total["early_excess"] == pytest.approx(-1 / 3)
    assert total["early_far"] == pytest.approx(100 / 3) and total["early"] == 40.0
    assert [r["count"] for r in found["rows"][:2]] == [2, 2]  # 盈利单、亏损单
    assert found["verdict"] is None and found["excess_low"] is None  # 不到 10 笔不给区间
    assert js.leftover_part([trade("A-1", "2026-10-20", 5)]) is None  # 没有 MFE（当天开平、期权）的不算


def test_events_cover_the_data_and_the_rest_of_the_month():
    data = {"as_of": "2026-01-20", "executions": {"first": "2025-12-01"}}
    assert [(e["day"], e["kind"]) for e in js.events_for(data)] == [
        ("2025-12-10", "FOMC"), ("2025-12-18", "CPI"), ("2026-01-13", "CPI"), ("2026-01-28", "FOMC")]
    assert js.events_for(data)[1]["text"] == "CPI 公布（11 月的数据），美东 8:30"
    assert js.events_for({"as_of": "2026-01-20"}) == []
    assert js.month_end("2026-12-05") == "2026-12-31" and js.month_end("2026-02-10") == "2026-02-28"
