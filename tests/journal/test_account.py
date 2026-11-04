import json
from datetime import date

import pandas as pd
import pytest

from tradeledger.journal import store
from tradeledger.journal.account import (
    CashFlow, account_history, account_size, account_view, archived_marks, benchmark_panel, bill_yield, cash_flow_ids,
    coverage_gaps, daily_positions, flow_kind, held_windows,
)
from tradeledger.journal.journal import Execution
from tradeledger.journal.market import splits_after
from tradeledger.journal.schwab import parse_json

D = date.fromisoformat


def ex(day: str, symbol: str, side: str, quantity: float, price: float, fees: float = 0.0, multiplier: float = 1.0,
       amount: float | None = None, sequence: int = 0) -> Execution:
    return Execution(D(day), symbol, side, quantity, price, fees, amount=amount, sequence=sequence, multiplier=multiplier)


def flow(day: str, action: str, amount: float, symbol: str = "") -> CashFlow:
    return CashFlow(D(day), action, amount, symbol)


def series(values: dict[str, float]) -> pd.Series:
    return pd.Series(list(values.values()), index=pd.DatetimeIndex(list(values)))


DAYS = [D("2026-10-12"), D("2026-10-13"), D("2026-10-14"), D("2026-10-15")]


def test_flow_kinds():
    assert [flow_kind(action, amount) for action, amount in [
        ("MoneyLink Transfer", 1000), ("MoneyLink Transfer", -500), ("Wire Received", 5000), ("MoneyLink Adj", -155),
        ("Journal", 300), ("Qualified Dividend", 9), ("Non-Qualified Div", 1), ("Credit Interest", 0.1),
        ("Margin Interest", -3), ("NRA Tax Adj", -2), ("Cash In Lieu", 4),
    ]] == ["deposit", "withdrawal", "deposit", "withdrawal", "deposit", "dividend", "dividend", "interest",
           "margin_interest", "tax", "other"]


def test_parse_json_cash_flows_and_warnings():
    rows = [
        ("10/16/2026", "Stock Split", "ACME", "100", ""),
        ("10/15/2026", "Journal", "VOO", "-7", ""), ("10/15/2026", "Journal", "VOO", "7", ""),  # 成对的划转，抵消
        ("10/14/2026", "Journal", "AAPL", "5", ""),                                           # 只转进来，没有抵消
        ("10/14/2026 as of 10/13/2026", "MoneyLink Transfer", "", "", "$5,000.00"),
        ("10/13/2026", "NRA Tax Adj", "MSFT", "", "-$1.20"),
    ]
    text = json.dumps({"FromDate": "10/01/2026", "ToDate": "10/16/2026", "BrokerageTransactions": [
        {"Date": d, "Action": a, "Symbol": s, "Description": "", "Quantity": q, "Price": "", "Fees & Comm": "", "Amount": m}
        for d, a, s, q, m in rows]})
    result = parse_json(text)
    assert [(f.flow_date, f.action, f.amount, f.kind) for f in result.cash_flows] == [
        (D("2026-10-13"), "MoneyLink Transfer", 5000.0, "deposit"), (D("2026-10-13"), "NRA Tax Adj", -1.2, "tax")]
    assert result.skipped == {"Stock Split": 1, "Journal": 3}
    assert result.coverage == (D("2026-10-01"), D("2026-10-16"))
    assert len(result.warnings) == 2
    assert "ACME" in result.warnings[0] and "拆股" in result.warnings[0]
    assert "AAPL" in result.warnings[1] and "+5" in result.warnings[1]


def test_cash_flow_ids_are_stable_and_distinguish_identical_rows():
    flows = [flow("2026-10-15", "MoneyLink Transfer", 1000), flow("2026-10-15", "MoneyLink Transfer", 1000)]
    ids = cash_flow_ids(flows)
    assert len(set(ids)) == 2
    assert cash_flow_ids(flows[:1]) == ids[:1]  # 只导出一笔时，和两笔里的第一笔是同一个 id


def test_coverage_gaps():
    ranges = [(D("2026-10-09"), D("2026-10-20")), (D("2026-10-01"), D("2026-10-05")), (D("2026-10-03"), D("2026-10-06"))]
    assert coverage_gaps(ranges) == [(D("2026-10-07"), D("2026-10-08"))]
    assert coverage_gaps([(D("2026-10-01"), D("2026-10-05")), (D("2026-10-06"), D("2026-10-09"))]) == []  # 首尾相接
    assert coverage_gaps([]) == []


def test_daily_positions_and_held_windows():
    executions = [
        ex("2026-10-12", "NVDA", "buy", 10, 100.0), ex("2026-10-12", "AMD", "buy", 5, 50.0, sequence=1),
        ex("2026-10-12", "AMD", "sell", 5, 51.0, sequence=2),                     # 当天开当天平，不是隔夜持仓
        ex("2026-10-13", "NVDA261120P00090000", "sell", 1, 2.0, multiplier=100.0),
        ex("2026-10-14", "NVDA", "sell", 4, 105.0),
        ex("2026-10-15", "NVDA261120P00090000", "close", 3, 0.0, multiplier=100.0),  # 指派最多平到 0，不反向
    ]
    assert daily_positions(executions, DAYS) == [
        {"NVDA": 10}, {"NVDA": 10, "NVDA261120P00090000": -1}, {"NVDA": 6, "NVDA261120P00090000": -1}, {"NVDA": 6}]
    assert held_windows(executions, DAYS) == {"NVDA": (DAYS[0], DAYS[3]), "NVDA261120P00090000": (DAYS[1], DAYS[2])}


def test_account_history_equity_returns_and_benchmark():
    executions = [
        ex("2026-10-12", "NVDA", "buy", 10, 100.0, fees=1.0, amount=-1001.0),
        ex("2026-10-13", "NVDA261120P00090000", "sell", 1, 2.0, multiplier=100.0, amount=199.35),
    ]
    flows = [
        flow("2026-10-11", "MoneyLink Transfer", 2000.0),  # 周日到账，算到周一
        flow("2026-10-14", "Qualified Dividend", 5.0, "NVDA"),
        flow("2026-10-15", "MoneyLink Transfer", -500.0),
    ]
    closes = {"NVDA": series({"2026-10-12": 100.0, "2026-10-13": 110.0, "2026-10-14": 99.0, "2026-10-15": 104.0}),
              "NVDA261120P00090000": series({"2026-10-13": 1.5})}  # 期权只取到一天
    benchmark = series({"2026-10-12": 500.0, "2026-10-13": 505.0, "2026-10-14": 510.0, "2026-10-15": 500.0})
    archived = {("2026-10-14", "NVDA261120P00090000"): 3.0}
    rows = account_history(executions, flows, DAYS, closes, benchmark, archived=archived)

    assert [r["cash"] for r in rows] == [999.0, 1198.35, 1203.35, 703.35]
    # 现金 + 股票 − 卖出的看跌（价格：当天的收盘价；没有就用存档里的；再没有就用之前最近的一个）
    assert [r["equity"] for r in rows] == [1999.0, 2148.35, 1893.35, 1443.35]
    assert [r["net_deposits"] for r in rows] == [2000.0, 2000.0, 2000.0, 1500.0]
    assert [r["flow"] for r in rows] == [2000.0, 0.0, 0.0, -500.0]
    assert [r["pnl"] for r in rows] == [-1.0, 149.35, -255.0, 50.0]
    put = [[p["price"], p["value"], p["source"]] for row in rows for p in row["positions"] if p["symbol"] != "NVDA"]
    assert put == [[1.5, -150.0, "close"], [3.0, -300.0, "close"], [3.0, -300.0, "close"]]  # 10-15 用 10-14 存档的价格
    assert rows[3]["positions"][0] == {"symbol": "NVDA", "quantity": 10.0, "price": 104.0, "value": 1040.0, "source": "close"}

    # 时间加权，按 Modified Dietz：出金当作日中转走，分母是前一天净值减一半出金；开户那天前一天是 0，入金按开盘前到账
    expected = 1999 / 2000 * 2148.35 / 1999 * 1893.35 / 2148.35 * (1 + 50 / (1893.35 - 0.5 * 500))
    assert rows[-1]["index"] == pytest.approx(expected, abs=1e-6)
    # 同样的出入金买基准：周一买 4 股，周四卖掉 1 股
    assert [r["shadow"] for r in rows] == [2000.0, 2020.0, 2040.0, 1500.0]


def test_index_stays_positive_when_the_equity_goes_negative():
    """入金少算了（导出没从开户起）净值会算成负的：指数不能跟着乘成负数或者 0，后面算收益、回撤都拿它当分母。"""
    executions = [ex("2026-10-13", "NVDA", "buy", 10, 100.0, amount=-1000.0)]
    flows = [flow("2026-10-12", "MoneyLink Transfer", 100.0)]
    closes = {"NVDA": series({"2026-10-13": 100.0, "2026-10-14": 50.0, "2026-10-15": 60.0})}
    benchmark = series({"2026-10-12": 500.0})
    rows = account_history(executions, flows, DAYS, closes, benchmark)
    assert [r["equity"] for r in rows] == [100.0, 100.0, -400.0, -300.0]
    assert [r["index"] for r in rows] == [1.0, 1.0, 1.0, 1.0]  # 10-14 亏得比本钱还多，那天起算不出来


def test_index_is_never_stored_as_zero():
    """亏得只剩一点点：存 6 位小数也不存成 0。"""
    executions = [ex("2026-10-12", "NVDA", "buy", 10, 100.0, amount=-1000.0)]
    flows = [flow("2026-10-12", "MoneyLink Transfer", 1000.0)]
    closes = {"NVDA": series({"2026-10-12": 100.0, "2026-10-13": 0.000001})}
    rows = account_history(executions, flows, DAYS, closes, series({"2026-10-12": 500.0}))
    assert rows[1]["equity"] == pytest.approx(0.0, abs=0.01) and rows[1]["index"] > 0


def test_daily_moves_split_each_day_by_symbol_and_add_up_to_the_pnl():
    executions = [
        ex("2026-10-12", "NVDA", "buy", 10, 100.0, fees=1.0, amount=-1001.0),
        ex("2026-10-13", "NVDA261120P00090000", "sell", 1, 2.0, multiplier=100.0, amount=199.35),
    ]
    flows = [flow("2026-10-11", "MoneyLink Transfer", 2000.0), flow("2026-10-14", "Qualified Dividend", 5.0, "NVDA"),
             flow("2026-10-15", "MoneyLink Transfer", -500.0)]
    closes = {"NVDA": series({"2026-10-12": 100.0, "2026-10-13": 110.0, "2026-10-14": 99.0, "2026-10-15": 104.0}),
              "NVDA261120P00090000": series({"2026-10-13": 1.5, "2026-10-14": 3.0})}
    rows = account_history(executions, flows, DAYS, closes, series({d.isoformat(): 500.0 for d in DAYS}))
    # [代码, 盈亏, 收盘时的数量, 估算]，按盈亏的绝对值排；买入那天扣了手续费；入金、出金不算收入
    assert [(r["moves"], r["income"]) for r in rows] == [
        ([["NVDA", -1.0, 10.0, False]], []),
        ([["NVDA", 100.0, 10.0, False], ["NVDA261120P00090000", 49.35, -1.0, False]], []),  # 卖出看跌收 199.35，收盘值 -150
        ([["NVDA261120P00090000", -150.0, -1.0, False], ["NVDA", -110.0, 10.0, False]], [["dividend", "NVDA", 5.0]]),
        ([["NVDA", 50.0, 10.0, False]], []),  # 看跌的价格没变，不列
    ]
    for row in rows:  # 各代码加上收入，就是当天净值的变化扣掉出入金
        assert sum(m[1] for m in row["moves"]) + sum(i[2] for i in row["income"]) == pytest.approx(row["pnl"], abs=0.01)


def test_daily_moves_mark_closed_positions_and_estimated_prices():
    executions = [ex("2026-10-12", "NVDA", "buy", 10, 100.0, amount=-1000.0),
                  ex("2026-10-13", "NVDA", "sell", 10, 105.0, amount=1050.0),
                  ex("2026-10-12", "OLD261016C00010000", "buy", 2, 1.25, multiplier=100.0, amount=-250.0)]
    rows = account_history(executions, [flow("2026-10-12", "Wire Received", 2000.0)], DAYS[:2],
                           {"NVDA": series({"2026-10-12": 100.0, "2026-10-13": 104.0}),
                            "OLD261016C00010000": series({"2026-10-13": 1.5})},
                           series({"2026-10-12": 500.0, "2026-10-13": 501.0}))
    assert rows[0]["moves"] == []  # 买在收盘价上、期权按成交价估：都是 0
    # 卖掉的收盘时是 0 股；期权前一天是按成交价估的，这天的盈亏也算估算
    assert rows[1]["moves"] == [["NVDA", 50.0, 0.0, False], ["OLD261016C00010000", 50.0, 2.0, True]]


def test_missing_price_falls_back_to_last_fill():
    executions = [ex("2026-10-12", "OLD261016C00010000", "buy", 2, 1.25, multiplier=100.0, amount=-250.0)]
    rows = account_history(executions, [flow("2026-10-12", "Wire Received", 1000.0)], DAYS[:2], {},
                           series({"2026-10-12": 500.0, "2026-10-13": 501.0}))
    assert rows[1]["positions"] == [{"symbol": "OLD261016C00010000", "quantity": 2.0, "price": 1.25, "value": 250.0, "source": "fill"}]
    assert rows[1]["equity"] == 1000.0


def test_snapshots_roundtrip_keeps_only_real_closes(db, account):
    executions = [ex("2026-10-12", "NVDA", "buy", 10, 100.0, amount=-1000.0),
                  ex("2026-10-12", "AMD", "buy", 1, 50.0, amount=-50.0)]
    rows = account_history(executions, [flow("2026-10-12", "Wire Received", 2000.0)], DAYS[:2],
                           {"NVDA": series({"2026-10-12": 101.0, "2026-10-13": 102.0})},
                           series({"2026-10-12": 500.0, "2026-10-13": 501.0}))
    assert store.save_snapshots(db, account, rows) == 2
    saved = store.snapshots(db, account)
    assert [(r["date"], r["equity"], r["cash"], r["net_deposits"]) for r in saved][0] == ("2026-10-12", 2010.0, 950.0, 2000.0)
    assert archived_marks(saved) == {("2026-10-12", "NVDA"): 101.0, ("2026-10-13", "NVDA"): 102.0}  # AMD 按成交价估的不算
    assert archived_marks([]) == {}
    assert store.save_snapshots(db, account, rows) == 0  # 没变的不改写
    assert store.save_snapshots(db, account, rows[:1]) == 1  # 第二天没了：删掉
    assert [r["date"] for r in store.snapshots(db, account)] == ["2026-10-12"]


def test_account_view():
    executions = [ex("2026-10-12", "NVDA261120P00090000", "sell", 1, 2.0, fees=0.65, multiplier=100.0, amount=199.35),
                  ex("2026-10-13", "NVDA", "buy", 10, 100.0, amount=-1000.0)]
    flows = [flow("2026-10-12", "Wire Received", 2000.0)]
    rows = account_history(executions, flows, DAYS[:2], {"NVDA": series({"2026-10-13": 102.0})},
                           series({"2026-10-12": 500.0, "2026-10-13": 501.0}))
    view = account_view(rows, flows, executions, benchmark="SPY",
                        coverage=[(D("2026-10-01"), D("2026-10-05")), (D("2026-10-08"), D("2026-10-13"))],
                        warnings=["拆股"], riskfree={"2026-10-13": 4.1})
    assert view["as_of"] == "2026-10-13" and view["benchmark"] == "SPY"
    assert view["series"][-1][:6] == ["2026-10-13", 2019.35, 1199.35, 2000.0, 0.0, 20.0]  # 看跌按卖出价估算 -200
    # 敞口：多头 NVDA 1020，空头是卖出的看跌按卖出价 -200，两个持仓；无风险利率按日期对上
    assert view["series"][-1][9:] == [1020.0, -200.0, 2, 4.1]
    assert view["series"][0][9:] == [0.0, -200.0, 1, None]
    assert [p["label"] for p in view["positions"]] == ["NVDA", "NVDA 2026-11-20 90 Put"]  # 按市值绝对值排
    assert view["flows"] == [["2026-10-12", "deposit", "Wire Received", "", 2000.0]]
    assert view["fees"] == [["2026-10-12", -0.65]]
    assert view["estimated"] == {"days": 2, "symbols": ["NVDA261120P00090000"]}
    assert view["coverage"]["gaps"] == [["2026-10-06", "2026-10-07"]]
    assert (view["coverage"]["from"], view["coverage"]["to"]) == ("2026-10-01", "2026-10-13")
    assert view["records_through"] == "2026-10-13" and view["warnings"] == ["拆股"]
    assert view["benchmarks"] == [] and view["bench_index"] == [] and view["primary"] is None
    # 每天的盈亏按代码拆开：卖出看跌那天按成交价估（-0.65 是手续费）
    assert view["daily"] == [["2026-10-12", [["NVDA261120P00090000", -0.65, -1.0, True]], []],
                             ["2026-10-13", [["NVDA", 20.0, 10.0, False]], []]]
    assert view["core"] == []
    assert account_view(rows, flows, executions, benchmark="SPY", core=("VOO", "SGOV"))["core"] == ["SGOV", "VOO"]
    assert account_view([], [], [], benchmark="SPY") == {}


def test_benchmark_panel_rebalances_daily_and_reports_missing_days():
    closes = {"SPY": series({"2026-10-09": 99.0, "2026-10-12": 100.0, "2026-10-13": 110.0, "2026-10-14": 99.0, "2026-10-15": 99.0}),
              "SMH": series({"2026-10-12": 50.0, "2026-10-14": 60.0, "2026-10-15": 66.0})}  # 10-13 缺
    panel, notes = benchmark_panel(DAYS, closes, [{"SPY": 1.0}, {"SPY": 0.5, "SMH": 0.5}, {"SPY": 1.0}, {"QQQ": 1.0}])
    assert [b["key"] for b in panel] == ["SPY", "SPY 50% + SMH 50%"]  # 同一组只算一次，QQQ 没有日线
    assert panel[0]["index"] == pytest.approx([1.0, 1.1, 0.99, 0.99]) and panel[0]["missing"] == []
    mix = panel[1]
    # 每天按权重再平衡：10-13 SMH 没价按前一天算（0%），10-14 把两天的涨幅一起算上
    assert mix["index"] == pytest.approx([1.0, 1.05, 1.05 * (1 + 0.5 * -0.1 + 0.5 * 0.2), 1.05 * 1.05 * 1.05])
    assert mix["missing"] == ["2026-10-13"]
    assert len(notes) == 2 and "2026-10-13" in notes[0] and "QQQ" in notes[1]
    rows = account_history([], [flow("2026-10-12", "Wire Received", 1000.0)], DAYS, {}, closes["SPY"])
    view = account_view(rows, [flow("2026-10-12", "Wire Received", 1000.0)], [], benchmark="SPY", benchmarks=panel,
                        primary="SPY 50% + SMH 50%")
    assert [b["key"] for b in view["benchmarks"]] == ["SPY", "SPY 50% + SMH 50%"] and "index" not in view["benchmarks"][0]
    assert view["bench_index"][1] == ["2026-10-13", 1.1, 1.05] and view["primary"] == "SPY 50% + SMH 50%"


def test_bill_yield_converts_the_discount_rate():
    assert bill_yield(4.0) == pytest.approx(365 * 0.04 / (360 - 0.04 * 91) * 100)
    assert 4.09 < bill_yield(4.0) < 4.11


def test_account_size_is_the_latest_equity_and_falls_back_to_the_setting():
    journal = {"account": {"series": [["2026-10-20", 55_100.0, 900.0, 50_000.0, 0.0], ["2026-10-21", 56_714.3, 800.0, 50_000.0, 0.0]]}}
    assert account_size(journal, D("2026-10-22"), 50_000) == {
        "size": 57_000, "as_of": "2026-10-21", "source": "equity", "text": "账户净值 $57K，截至 10-21 导入"}
    assert account_size(journal, D("2026-11-20"), 50_000)["source"] == "equity"  # 30 天以内还用
    stale = account_size(journal, D("2026-11-21"), 50_000)  # 太久没导入：退回设置页的数
    assert stale == {"size": 50_000, "as_of": None, "source": "config",
                     "text": "账户规模 $50K（设置页填的；交易日志的净值停在 2026-10-21，太久没导入）"}
    assert account_size(None, D("2026-10-22"), 52_500)["text"] == \
        "账户规模 $52.5K（设置页填的；交易日志里还没有账户净值）"
    tiny = {"account": {"series": [["2026-10-21", 300.0, 300.0, 300.0, 0.0]]}}  # 取整成 0 的不当账户规模
    assert account_size(tiny, D("2026-10-22"), 50_000)["source"] == "config"
    assert account_size({"account": {}}, D("2026-10-22"), None) == {"size": None, "as_of": None, "source": None,
                                                                      "text": "没设账户规模"}


def test_splits_after_restores_pre_split_prices():
    splits = pd.Series([0.0, 0.0, 10.0, 0.0, 0.5], index=pd.bdate_range("2024-06-06", periods=5))
    # 10 拆 1 之前的日子乘 10；之后还有一次 2 合 1（比例 0.5），之前的日子都要再乘 0.5
    assert splits_after(splits).tolist() == [5.0, 5.0, 0.5, 0.5, 1.0]


def test_daily_positions_and_marks_follow_splits():
    from tradeledger.journal.journal import SPLIT
    executions = [ex("2026-06-01", "ZZAC", "buy", 10, 1500.0, amount=-15000.0),
                  Execution(D("2026-06-12"), "ZZAC", SPLIT, 10.0, 0.0, amount=0.0, sequence=-(10**9))]
    days = [D("2026-06-01"), D("2026-06-11"), D("2026-06-12")]
    assert daily_positions(executions, days) == [{"ZZAC": 10}, {"ZZAC": 10}, {"ZZAC": 100}]
    # 没有收盘价时按最近成交价估值：拆股以后成交价也要 ÷ 10，市值不变
    rows = account_history(executions, [flow("2026-06-01", "MoneyLink Transfer", 15000.0)], days, {},
                           pd.Series([100.0, 100.0, 100.0], index=pd.DatetimeIndex(days)))
    assert [r["equity"] for r in rows] == [15000.0, 15000.0, 15000.0]
