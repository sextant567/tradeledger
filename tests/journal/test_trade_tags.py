from datetime import date

from tradeledger.journal import trade_tags
from tradeledger.journal.journal import Execution, build_journal, match_trades, risk_multiples, trade_ids
from types import SimpleNamespace

from tradeledger.journal.policy import DrawdownRule, Policy
from tradeledger.journal.trade_context import prepare_bars, trade_fields
from tradeledger.journal.trade_tags import (
    after_exit, attribution, day_context, entry_type, equity_lookup, exit_type, measure, position_value, stop_discipline, tag,
    violations,
)

UP = "MA50 和 MA200 上方"
POLICY = Policy()


def entry(**kw) -> dict:
    """开仓这一侧：上升趋势里当天平稳买进的做多股票，ATR 占股价 3%（「大幅」= 2%），开仓时净值 5 万。"""
    return {"id": "ACME-2026-09-01", "symbol": "ACME", "underlying": "ACME", "asset": "stock", "direction": "long",
            "strategy": "做多", "scaling": "一次建仓", "entry_date": "2026-09-01",
            "fills": [["2026-09-01", "buy", 10, 100.0], ["2026-09-03", "sell", 10, 101.0]], "cost": 1000.0, "multiplier": 1.0,
            "first_price": 100.0, "first_quantity": 10, "entry_move_pct": 0.5, "entry_gap_pct": 0.2, "entry_location": 0.5,
            "entry_vs_high_pct": -12.0, "atr_pct": 3.0, "stock_trend": UP, "spy_trend": UP, "rsi": 55.0, "vs_ma50_atr": 1.0,
            "from_high_pct": -12.0, "streak": 0, "previous_day_pnl": None, "reentry_days": None,
            "same_symbol_day": {"total": 1, "nth": 1}, "day_entries": 4, "account_equity": 50000.0, "kind": "个股",
            "relation": "当时没有 AI 结论", **kw}


def closed(**kw) -> dict:
    """已平仓：持有 2 天，小赚 0.3 个 2ATR 单位。"""
    return entry(**{"exit_date": "2026-09-03", "days": 2, "pnl": 10.0, "return_pct": 1.0, "unit_r": 0.3, "mae_unit": -0.2,
                    "mfe_unit": 0.5, "efficiency_pct": 50, "beta": 1.0,
                    "after_pct": {"1": 0.0, "5": 0.5, "20": 1.0}, "spy_after_pct": {"1": 0.0, "5": 0.2, "20": 0.5},
                    "spy_pct": 0.5, **kw})


def tagged(t: dict, series=None, system_start=None, policy=POLICY, setups=None) -> dict:
    measure([t], series, policy)
    return {**t, **tag(t, policy, setups=setups or {}, series=series, system_start=system_start)}


def test_entry_type_checks_a_real_breakout_first_then_the_day_then_the_trend():
    assert entry_type(entry(strategy="卖出看跌", direction="short")) == "卖期权收租"
    assert entry_type(entry(direction="short", strategy="做空")) == "做空"
    # 成交价高过前一天为止的 52 周最高价才是突破，放在追涨之前：大涨着突破的也算突破
    assert entry_type(entry(entry_vs_high_pct=0.5, entry_move_pct=5.0, entry_gap_pct=4.0)) == "突破新高"
    assert entry_type(entry(entry_move_pct=5.0, entry_gap_pct=4.0)) == "跳空追入"
    assert entry_type(entry(entry_move_pct=5.0, entry_gap_pct=0.5)) == "盘中追涨"
    # 低开 3%、拉到比前一天收盘高 1% 才买：相对开盘涨了 4%，也算往上买
    assert entry_type(entry(entry_move_pct=1.0, entry_gap_pct=-3.0)) == "盘中追涨"
    assert entry_type(entry(entry_move_pct=5.0, entry_gap_pct=4.0, stock_trend="MA200 下方")) == "下跌趋势追反弹"
    assert entry_type(entry(entry_move_pct=-3.0)) == "趋势回调"
    assert entry_type(entry(entry_move_pct=-12.0)) == "逆势抄底"  # 单日暴跌去接，不管趋势
    assert entry_type(entry(stock_trend="MA200 下方")) == "逆势抄底"
    assert entry_type(entry(vs_ma50_atr=6.0)) == "高位接力"
    # 离高点 2%、没有高过它：以前叫突破新高，其实只是在新高附近
    assert entry_type(entry(from_high_pct=-2.0, entry_vs_high_pct=-1.5)) == "新高附近"
    assert entry_type(entry(entry_move_pct=None)) == "看不出"
    # SCHD 这种 ATR 1% 的，涨 0.83% 不到 2%，不算追涨
    assert entry_type(entry(entry_move_pct=0.83, atr_pct=1.07)) == "趋势回调"


def test_position_value_is_the_peak_by_fill_order_and_sold_options_count_the_assignment():
    t = entry(fills=[["2026-09-01", "buy", 10, 100.0], ["2026-09-01", "sell", 5, 101.0], ["2026-09-02", "buy", 10, 102.0],
                     ["2026-09-03", "sell", 15, 103.0]])
    assert position_value(t) == 500 + 1020  # 先买 10 卖 5，再加 10：最多 15 股，成本 1520
    assert position_value(t, entry_day_only=True) == 1000
    put = entry(symbol="ACME261120P00090000", asset="option", direction="short", strategy="卖出看跌", multiplier=100.0,
                fills=[["2026-09-01", "sell", 2, 3.0]])
    assert position_value(put) == 90 * 100 * 2
    call = entry(symbol="ACME261120C00110000", asset="option", strategy="买入看涨", multiplier=100.0,
                 fills=[["2026-09-01", "buy", 2, 3.0]])
    assert position_value(call) == 600  # 买期权按权利金


def test_measures_size_risk_ratio_heat_and_margin():
    series = [["2026-08-31", 50000.0, -2000.0, 50000.0, 0.0, 0.0, 0.9], ["2026-09-01", 50000.0, -500.0, 50000.0, 0.0, 0.0, 0.88]]
    earlier = [entry(id=f"A-{i}", entry_date=f"2026-08-{i + 10:02d}", fills=[[f"2026-08-{i + 10:02d}", "buy", 10, 100.0]],
                     exit_date="2026-08-31") for i in range(5)]  # 之前 5 笔，每笔占净值 2%
    t = entry(fills=[["2026-09-01", "buy", 60, 100.0], ["2026-09-02", "buy", 40, 100.0]], stop={"price": 95.0, "source": "笔记"})
    measure([*earlier, t], series, POLICY)
    m = t["measures"]
    assert m["share_pct"] == 20.0 and m["day_share_pct"] == 12.0
    assert t["size_ratio"] == 6.0  # 开仓当天 12% ÷ 之前同类的中位数 2%（不算之后的加仓）
    assert m["risk_pct"] == 1.0 and m["risk_basis"] == "止损"  # 20% 的仓位 × 首日开仓价到止损 5%
    assert m["drawdown_pct"] == 0.0 and m["cash"] == -500.0 and m["switches"] == 0
    assert m["heat_pct"] == 1.0  # 之前的几笔 8-31 就平了，开仓那天没有别的持仓
    no_stop = entry(fills=[["2026-09-01", "buy", 100, 100.0]])
    measure([no_stop], series, POLICY)
    assert no_stop["measures"]["risk_pct"] == 1.2 and no_stop["measures"]["risk_basis"] == "2×ATR 波动单位"  # 20% × 6%


def test_facets_cover_every_trade_and_good_values_are_values():
    t = tagged(closed())
    f = t["facets"]
    assert set(f) == {key for key, _, _ in trade_tags.FACETS}
    assert (f["scaling"], f["size"], f["risk"], f["discipline"]) == ("一次建仓", "轻仓 ≤10%", "≤0.5%", "合规")
    assert (f["market"], f["instrument"], f["entry"], f["recent"]) == ("上升", "个股", "趋势回调", "正常")
    assert (f["setup"], f["prep"], f["source"]) == ("没写打法", "检查记录还没有", "当时还没有名单")
    assert f["outcome"] == "持平 ±0.1%" and t["violations"] == []
    pre = tagged(closed(), system_start="2026-10-20")
    assert (pre["facets"]["setup"], pre["facets"]["prep"], pre["facets"]["source"]) == ("上线前", "上线前", "上线前")
    held = tagged(entry(open=True, realized=0.0, unrealized=5.0))
    assert held["facets"]["exit"] == "持仓中" and held["facets"]["attribution"] == "持仓中"
    assert tag(closed(symbol="SGOV", cash_like=True), POLICY) == {"facets": {}, "violations": [], "leveraged": False}


def test_violations_use_only_what_was_known_at_the_fill_and_the_policy_lines():
    assert tagged(entry(entry_move_pct=5.0, entry_location=0.3))["violations"] == ["追高"]  # 不再看买在当天区间哪里
    assert tagged(entry(vs_ma50_atr=6.0, entry_location=0.95))["violations"] == []  # 高位接力不算追高
    assert tagged(entry(scaling="摊低又加仓"))["violations"] == ["摊低成本"]
    assert tagged(entry(same_symbol_day={"total": 3, "nth": 3}))["violations"] == ["过度交易"]
    assert tagged(entry(same_symbol_day={"total": 3, "nth": 2}))["violations"] == []  # 当天第 3 笔起
    # 做 T 只数同一天里的买卖切换：跨天的加减仓不算
    same_day = [["2026-09-01", "buy", 10, 1.0], ["2026-09-01", "sell", 5, 1.0], ["2026-09-01", "buy", 5, 1.0]]
    across = [["2026-09-01", "buy", 10, 1.0], ["2026-09-02", "sell", 5, 1.0], ["2026-09-03", "buy", 5, 1.0]]
    assert tagged(entry(fills=same_day))["violations"] == ["日内反复做 T"]
    assert tagged(entry(fills=across))["violations"] == []
    big = tagged(entry(fills=[["2026-09-01", "buy", 200, 100.0]]))  # 4 万，净值的 40%
    assert big["violations"] == ["单笔风险超标", "超过单只上限"]  # 40% × 6% = 2.4% > 2%
    assert tagged(entry(fills=[["2026-09-01", "buy", 200, 100.0]], symbol="VOO", underlying="VOO"),
                  policy=Policy(core=("VOO",)))["violations"] == ["单笔风险超标"]  # 核心仓不算单只
    series = [["2026-08-31", 50000.0, 1000.0, 50000.0, 0.0, 0.0, 1.0], ["2026-09-01", 50000.0, -10.0, 50000.0, 0.0, 0.0, 1.0]]
    assert tagged(entry(), series=series)["violations"] == ["用了保证金"]  # 开仓当天收盘现金是负的
    soxl = tagged(entry(symbol="SOXL", underlying="SOXL", fills=[["2026-09-01", "buy", 20, 100.0]]))
    assert soxl["violations"] == ["杠杆 ETF 超限"] and soxl["facets"]["instrument"] == "杠杆 ETF"  # 4% × 3 倍 = 12% > 10%


def test_size_ratio_flags_compare_the_entry_day_against_the_same_kind():
    earlier = [entry(id=f"A-{i}", entry_date=f"2026-08-{i + 10:02d}", fills=[[f"2026-08-{i + 10:02d}", "buy", 10, 100.0]],
                     exit_date="2026-08-20") for i in range(5)]
    t = entry(fills=[["2026-09-01", "buy", 20, 100.0]], previous_day_pnl=-300.0)
    measure([*earlier, t], None, POLICY)
    t.update(tag(t, POLICY))
    assert t["size_ratio"] == 2.0 and t["violations"] == ["亏损后加大仓位"]


def test_drawdown_rules_are_checked_after_the_system_start_only():
    # 回撤 16%：停止新开仓那一档
    series = [["2026-10-01", 50000.0, 1000.0, 50000.0, 0.0, 0.0, 1.0], ["2026-10-20", 42000.0, 1000.0, 50000.0, 0.0, 0.0, 0.84]]
    t = entry(entry_date="2026-10-21", fills=[["2026-10-21", "buy", 10, 100.0]], stop={"price": 95.0, "source": "笔记"})
    found = tagged(t, series=series, system_start="2026-10-20")
    assert found["facets"]["drawdown"] == "停止新开仓（≥15%）" and found["violations"] == ["回撤期没收手"]
    assert tagged(t, series=series, system_start="2026-10-22")["violations"] == []  # 上线前的不查
    # 只有一条「回撤 10% 新开仓减半」：仓位上限减半成 12.5%、单笔风险线减半成 1%
    halve = Policy(drawdown=(DrawdownRule(10.0, "减半", kind="halve_new"),))
    small = entry(entry_date="2026-10-21", fills=[["2026-10-21", "buy", 50, 100.0]], stop={"price": 99.0, "source": "笔记"})
    assert tagged(small, series=series, system_start="2026-10-20", policy=halve)["violations"] == []  # 10%，风险 0.1%
    large = entry(entry_date="2026-10-21", fills=[["2026-10-21", "buy", 100, 100.0]], stop={"price": 99.0, "source": "笔记"})
    assert tagged(large, series=series, system_start="2026-10-20", policy=halve)["violations"] == ["回撤期没收手"]  # 20%
    no_stop = entry(entry_date="2026-10-21", fills=[["2026-10-21", "buy", 10, 100.0]])
    assert tagged(no_stop, series=series, system_start="2026-10-20", policy=halve)["violations"] == ["没写失效价"]
    timed = entry(entry_date="2026-10-21", fills=[["2026-10-21", "buy", 10, 100.0]], note={"setup": "财报后漂移"})
    assert tagged(timed, series=series, system_start="2026-10-20", policy=halve,
                  setups={"财报后漂移": {"stop": "none"}})["violations"] == []  # 打法写明不设止损的不查


def test_exit_uses_real_r_when_a_stop_was_written_and_volatility_units_otherwise():
    assert exit_type(closed(asset="option")) == "看不出"
    assert exit_type(closed(days=0, unit_r=-0.1, pnl=-30.0)) == "日内平手"
    assert exit_type(closed(days=0, unit_r=-0.2, pnl=-800.0)) == "小亏快走"  # 亏掉账户 0.4% 以上的不算平手
    assert exit_type(closed(unit_r=-1.3, pnl=-130.0)) == "扛单后割肉"
    assert exit_type(closed(unit_r=-0.4, pnl=-40.0, mae_unit=-1.1)) == "扛单后割肉"
    assert exit_type(closed(days=1, unit_r=-0.4, pnl=-40.0, mae_unit=-1.1)) == "小亏快走"  # 持有一天的 MAE 不看
    assert exit_type(closed(unit_r=0.1, mfe_unit=1.5, efficiency_pct=7)) == "盈利回吐"
    assert exit_type(closed(unit_r=0.05, after_pct={"5": 6.0})) == "保本离场"  # 卖飞不在出场里了
    assert exit_type(closed(unit_r=1.0)) == "拿住了"
    # 写了止损的按真正的 R：2ATR 单位 −0.4，但离止损近，R 是 −1.2
    assert exit_type(closed(unit_r=-0.4, r=-1.2, pnl=-40.0)) == "扛单后割肉"


def test_stop_discipline_says_when_there_was_no_written_stop():
    assert stop_discipline(closed(unit_r=-1.2), {}) == "无止损·亏损超过 2ATR 才走"
    assert stop_discipline(closed(unit_r=0.2, mae_unit=-1.3), {}) == "无止损·越过 2ATR 没走，后来收窄"
    assert stop_discipline(closed(), {}) == "无止损·2ATR 内"
    assert stop_discipline(closed(r=-1.1), {}) == "亏损超过止损才走"
    assert stop_discipline(closed(r=0.4, mae_r=-1.0), {}) == "越过止损没走，后来收窄"
    assert stop_discipline(closed(asset="option"), {}) == "不适用（期权）"
    timed = closed(note={"setup": "财报后漂移"}, exit_date="2026-10-15")
    assert stop_discipline(timed, {"财报后漂移": {"stop": "none", "hold_days": 20}}) == "超过计划持有期"


def test_after_exit_removes_beta_times_spy():
    # 卖出后 5 天又涨 6%，SPY 涨 2%、Beta 1.5：扣掉 3% 以后还多 3%，不到 2 × ATR 3% = 6%，算平稳
    assert after_exit(closed(after_pct={"5": 6.0}, spy_after_pct={"5": 2.0}, beta=1.5)) == "平稳"
    assert after_exit(closed(after_pct={"5": 7.0}, spy_after_pct={"5": 0.0})) == "卖早了"
    assert after_exit(closed(after_pct={"5": 7.0}, spy_after_pct={"5": 0.0}, unit_r=-0.5, pnl=-50.0)) == "割在低点"
    assert after_exit(closed(after_pct={"5": -7.0}, spy_after_pct={"5": 0.0})) == "卖对了"
    assert after_exit(closed(after_pct={})) == "看不出"


def test_attribution():
    heavy = tagged(closed(unit_r=-0.3, pnl=-300.0, fills=[["2026-09-01", "buy", 300, 100.0]]))  # 仓位 60%，超过单只上限
    assert attribution(heavy, "小亏快走", "平稳", POLICY) == "判断错，执行也差"
    t = tagged(closed(unit_r=-0.3, pnl=-30.0, scaling="摊低成本"))
    assert t["facets"]["attribution"] == "判断错，执行也差"
    assert tagged(closed(days=0, unit_r=0.1))["facets"]["attribution"] == "日内，不归因"
    assert tagged(closed(unit_r=0.05, after_pct={"5": 7.0}, spy_after_pct={"5": 0.0}))["facets"]["attribution"] == "判断对，执行差"
    assert tagged(closed(unit_r=-0.3, pnl=-30.0, after_pct={"5": -7.0}, spy_after_pct={"5": 0.0}))["facets"]["attribution"] == \
        "判断错，止损及时"
    # 扣掉 Beta × SPY 几乎没有超额、方向和大盘一样：大盘带的
    assert tagged(closed(unit_r=1.0, return_pct=1.5, spy_pct=1.2, beta=1.0))["facets"]["attribution"] == "大盘带的"
    assert tagged(closed(unit_r=1.0, return_pct=5.0, spy_pct=0.5))["facets"]["attribution"] == "判断对，执行也对"


def test_risk_multiples_use_the_first_day_position_and_the_written_stop():
    view = {"asset": "stock", "direction": "long", "first_price": 100.0, "first_quantity": 10, "multiplier": 1.0,
            "pnl": 200.0, "mae_pct": -3.0, "mfe_pct": 8.0, "stop": {"price": 95.0, "source": "笔记"}}
    assert risk_multiples(view) == {"r": 4.0, "mae_r": -0.6, "mfe_r": 1.6}  # 首日 10 股 × 5 = 风险 50，后来加的仓不摊薄
    assert "stop_problem" in risk_multiples({**view, "stop": {"price": 101.0, "source": "笔记"}})
    assert risk_multiples({**view, "stop": None}) == {}
    option = {"asset": "option", "direction": "long", "first_price": 2.0, "first_quantity": 3, "multiplier": 100.0, "pnl": -300.0}
    assert risk_multiples(option) == {"r": -0.5}  # 买期权的风险是首日付的权利金


def test_account_equity_is_the_previous_close_plus_todays_deposit_rounded_to_thousands():
    series = [["2024-03-11", 7.0, 0, 0, 7.0], ["2024-03-18", 6240.0, 0, 0, 6233.0],
              ["2024-09-02", 38210.4, 0, 0, 0.0], ["2024-09-03", 38400.0, 0, 0, 2000.0]]
    at = equity_lookup(series)
    assert at("2024-03-01") is None          # 账户数据之前
    assert at("2024-03-12") is None          # 开户头几天只有几美元
    assert at("2024-03-19") == 6000.0
    assert at("2024-09-03") == 40000.0       # 前一天收盘 38,210 加上当天入金 2,000，取整到千位
    assert equity_lookup(None)("2024-09-03") is None


def ex(day: str, symbol: str, side: str, quantity: float, price: float, sequence: int = 0, multiplier: float = 1.0):
    return Execution(date.fromisoformat(day), symbol, side, quantity, price, multiplier=multiplier, sequence=sequence)


def test_day_context_counts_entries_per_day_and_per_underlying():
    trades = match_trades([
        ex("2026-09-01", "MU", "buy", 10, 100.0, 0), ex("2026-09-01", "MU", "sell", 10, 101.0, 1),
        ex("2026-09-01", "MU", "buy", 10, 100.0, 2), ex("2026-09-01", "MU", "sell", 10, 99.0, 3),
        ex("2026-09-01", "MU261218C00100000", "buy", 1, 5.0, 4, 100.0),
        ex("2026-09-01", "AMD", "buy", 10, 100.0, 5),
    ])
    context = dict(zip(trade_ids(trades), day_context(trades, trade_ids(trades), None)))
    assert context["MU-2026-09-01"] == {"day_entries": 4, "same_symbol_day": {"total": 3, "nth": 1}, "account_equity": None}
    assert context["MU-2026-09-01-2"]["same_symbol_day"] == {"total": 3, "nth": 2}  # 股票和它的期权算一起
    assert context["AMD-2026-09-01"]["same_symbol_day"] == {"total": 1, "nth": 1}


def test_build_journal_attaches_plans_and_stops_before_tagging():
    # 账户净值 2 万：开仓 $12,000 占 60%，交易计划的失效价 115 → 风险 100 × 5 = 500，占 2.5%
    executions = [ex("2026-09-01", "NVDA", "buy", 100, 120.0), ex("2026-09-03", "NVDA", "sell", 100, 117.0)]
    account = {"series": [["2026-08-31", 20200.0, 20200.0, 20000.0, 0.0, 0.0, 1.0]]}
    context = {"trades": {"NVDA-2026-09-01": {"unit_r": -0.5, "entry_move_pct": 0.0, "atr_pct": 3.0, "stock_trend": UP,
                                              "spy_trend": UP}}}
    plan = SimpleNamespace(id="NVDA", symbol="NVDA", since=date(2026, 8, 25), stop=115.0, setup="趋势回调", side="long", until=None,
                           target=None, risk_pct=None)  # 第一版没有交易计划，配法留着
    data = build_journal(executions, [], {}, date(2026, 10, 20), account=account, context=context, plans=[plan])
    [trade] = data["trades"]
    assert trade["account_equity"] == 20000.0 and trade["plan"]["id"] == "NVDA" and trade["stop"]["source"] == "交易计划"
    assert trade["r"] == -0.6  # 亏 300 ÷ 首日风险 500
    assert trade["measures"]["risk_pct"] == 2.5 and trade["facets"]["setup"] == "趋势回调"
    assert trade["violations"] == ["单笔风险超标", "超过单只上限"] and trade["facets"]["prep"] == "按交易计划"
    assert trade["nav_pct"] == -1.5 and trade["facets"]["outcome"] == "大亏 −3%~−1%"
    assert data["tag_edges"]["size"][-1] == [None, "超过净值 >100%"]


def test_trade_context_fields_feed_the_entry_type_and_the_exit_facets():
    from tests.journal.test_trade_context import DAYS, stock_bars

    [trade] = match_trades([ex(DAYS[270].date().isoformat(), "ACME", "buy", 10, 109.8),
                            ex(DAYS[272].date().isoformat(), "ACME", "sell", 10, 100.0)])
    f = trade_fields(trade, prepare_bars(stock_bars()), None)
    view = {"direction": "long", "strategy": "做多", "scaling": trade.scaling, "fills": [], "days": 2,
            "pnl": trade.realized_pnl, **f}
    assert entry_type(view) == "盘中追涨"
    # 100 卖出以后收回 106：扣掉大盘（没有 SPY 的按原样）多于 2 倍 ATR，是割在低点
    assert after_exit(view) == "割在低点" and stop_discipline(view, {}).startswith("无止损")
    assert violations({**view, "id": "x", "symbol": "ACME", "entry_date": DAYS[270].date().isoformat(),
                       "facets": {"entry": entry_type(view)}}, POLICY, {}, None, None) == ["追高"]
