import csv
import io
import json
from datetime import date

import pytest

from tradeledger.journal.journal import (
    Execution, ai_relation, behavior, daily_pnl, equity_curve, execution_ids, held_symbols, match_trades, parse_option,
    signal_before, summarize, trade_ids,
)
from tradeledger.journal.schwab import parse_csv, parse_date, parse_file, parse_json, parse_money, parse_option_symbol

# 嘉信网站导出的交易历史格式（新的在前），夹杂着分红、利息、期权和末尾的汇总行
SCHWAB_CSV = '''"Transactions  for account XXXX-1234 as of 10/20/2026 05:00:00 AM ET"
"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"
"10/17/2026","Sell","NVDA","NVIDIA CORP","50","$220.00","$0.05","$10,999.95"
"10/17/2026","Sell","NVDA","NVIDIA CORP","50","$218.00","$0.05","$10,899.95"
"10/10/2026","Buy to Open","NVDA 11/21/2026 220.00 C","CALL NVIDIA CORP","1","$5.20","$0.65","-$520.65"
"10/02/2026","Qualified Dividend","MSFT","MICROSOFT CORP","","","","$9.10"
"09/30/2026 as of 09/29/2026","Bank Interest","","SCHWAB1 INT","","","","$0.12"
"09/15/2026","Buy","NVDA","NVIDIA CORP","100","$200.00","","-$20,000.00"
"Transactions Total","","","","","","","$1,389.47"
'''


# 期权的一生：开仓、平仓、到期作废、被指派（指派得到的股票是单独一行）
SCHWAB_OPTIONS_CSV = '''"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"
"11/21/2026","Assigned","AMD 11/21/2026 150.00 P","PUT ADVANCED MICRO DEVICES","1","","",""
"11/21/2026","Assigned","AMD","ADVANCED MICRO DEVICES","100","$150.00","","-$15,000.00"
"11/21/2026","Expired","NVDA 11/21/2026 220.00 C","CALL NVIDIA CORP","1","","",""
"10/20/2026","Sell to Close","NVDA 11/21/2026 220.00 C","CALL NVIDIA CORP","1","$7.00","$0.66","$699.34"
"10/15/2026","Sell to Open","AMD 11/21/2026 150.00 P","PUT ADVANCED MICRO DEVICES","1","$3.00","$0.66","$299.34"
"10/10/2026","Buy to Open","NVDA 11/21/2026 220.00 C","CALL NVIDIA CORP","2","$5.20","$1.30","-$1,041.30"
'''


def ex(day: str, symbol: str, side: str, quantity: float, price: float, fees: float = 0.0, sequence: int = 0,
       multiplier: float = 1.0) -> Execution:
    return Execution(date.fromisoformat(day), symbol, side, quantity, price, fees, sequence=sequence, multiplier=multiplier)


def opt(day: str, symbol: str, side: str, quantity: float, price: float, fees: float = 0.0) -> Execution:
    return ex(day, symbol, side, quantity, price, fees, multiplier=100.0)


def test_parse_schwab_csv_keeps_stock_and_option_trades():
    result = parse_csv(SCHWAB_CSV)
    assert [(e.trade_date.isoformat(), e.symbol, e.side, e.quantity, e.price, e.fees, e.multiplier)
            for e in result.executions] == [
        ("2026-10-17", "NVDA", "sell", 50, 220.0, 0.05, 1.0),
        ("2026-10-17", "NVDA", "sell", 50, 218.0, 0.05, 1.0),
        ("2026-10-10", "NVDA261121C00220000", "buy", 1, 5.2, 0.65, 100.0),
        ("2026-09-15", "NVDA", "buy", 100, 200.0, 0.0, 1.0),
    ]
    # 分红、利息不是成交，是资金流水（账户汇总用）；as of 的记录按实际日期
    assert [(f.flow_date.isoformat(), f.action, f.symbol, f.amount, f.kind) for f in result.cash_flows] == [
        ("2026-10-02", "Qualified Dividend", "MSFT", 9.1, "dividend"),
        ("2026-09-29", "Bank Interest", "", 0.12, "interest"),
    ]
    assert result.skipped == {} and result.coverage is None
    # 文件是新的在前：同一天里排在后面的那笔发生得更早
    first, second = result.executions[0], result.executions[1]
    assert second.sequence < first.sequence


def test_parse_helpers():
    assert parse_date("10/18/2026 as of 10/17/2026") == date(2026, 10, 17)
    assert parse_date("Transactions Total") is None
    assert parse_money("-$20,000.00") == -20000.0
    assert parse_money("($1,234.50)") == -1234.5
    assert parse_money("") is None


def test_parse_rejects_other_files():
    with pytest.raises(ValueError, match="表头"):
        parse_csv("a,b,c\n1,2,3\n")
    with pytest.raises(ValueError, match="BrokerageTransactions"):
        parse_json('{"a": 1}')
    with pytest.raises(ValueError, match="BrokerageTransactions"):
        parse_json("not json")


def test_parse_schwab_json_matches_csv():
    # 交易历史页面导出的 JSON：每条记录的键就是 CSV 的列名，同一批成交两种格式解析结果一样，导入时互相去重
    columns = ["Date", "Action", "Symbol", "Description", "Quantity", "Price", "Fees & Comm", "Amount"]
    rows = list(csv.reader(io.StringIO(SCHWAB_CSV)))[2:-1]
    text = json.dumps({"FromDate": "09/01/2026", "ToDate": "10/20/2026",
                       "BrokerageTransactions": [dict(zip(columns, row)) | {"AcctgRuleCd": "1"} for row in rows]})
    from_json, from_csv = parse_file("History.JSON", text), parse_csv(SCHWAB_CSV)
    assert from_json.executions == from_csv.executions
    assert from_json.cash_flows == from_csv.cash_flows
    assert from_json.coverage == (date(2026, 9, 1), date(2026, 10, 20))  # 导出时选的时间范围，CSV 没有
    assert execution_ids(from_json.executions) == execution_ids(from_csv.executions)
    assert parse_json('{"BrokerageTransactions": []}').executions == []


def test_parse_option_lifecycle():
    result = parse_csv(SCHWAB_OPTIONS_CSV)
    assert [(e.trade_date.isoformat(), e.symbol, e.side, e.quantity, e.price, e.multiplier) for e in result.executions] == [
        ("2026-11-21", "AMD261121P00150000", "close", 1, 0.0, 100.0),
        ("2026-11-21", "AMD", "buy", 100, 150.0, 1.0),  # 被指派：付钱接股票
        ("2026-11-21", "NVDA261121C00220000", "close", 1, 0.0, 100.0),
        ("2026-10-20", "NVDA261121C00220000", "sell", 1, 7.0, 100.0),
        ("2026-10-15", "AMD261121P00150000", "sell", 1, 3.0, 100.0),
        ("2026-10-10", "NVDA261121C00220000", "buy", 2, 5.2, 100.0),
    ]
    assert result.skipped == {}

    call, put, shares = sorted(match_trades(result.executions), key=lambda t: t.symbol, reverse=True)
    # 2 张看涨：1 张以 7.00 卖出（+180 - 手续费），1 张到期作废（-520）
    assert (call.strategy, call.closed, call.exit_date) == ("买入看涨", True, date(2026, 11, 21))
    assert call.realized_pnl == pytest.approx(180 - 0.65 - 0.66 + (-520 - 0.65))
    assert call.avg_entry == pytest.approx(5.2) and call.avg_exit == pytest.approx(3.5)
    assert call.return_pct == pytest.approx(round((180 - 520 - 1.96) / 1040 * 100, 2))
    # 卖出看跌被指派：权利金全部落袋，股票按行权价另算一笔
    assert (put.strategy, put.closed, put.realized_pnl) == ("卖出看跌", True, pytest.approx(300 - 0.66))
    assert (shares.symbol, shares.closed, shares.open_cost) == ("AMD", False, 150.0)


def test_option_symbols():
    contract = parse_option_symbol("NVDA 11/21/2026 220.00 C")
    assert (contract.symbol, contract.label) == ("NVDA261121C00220000", "NVDA 2026-11-21 220 Call")
    assert parse_option("BRK.B270115P00412500") == parse_option_symbol("BRK.B 01/15/2027 412.50 P")
    assert parse_option("NVDA") is None and parse_option_symbol("NVDA") is None


def test_option_direction_against_ai():
    signal = {"as_of": "2026-10-19", "swing_stance": "偏空"}
    long_put = match_trades([opt("2026-10-20", "NVDA261121P00200000", "buy", 1, 4.0)])[0]
    short_put = match_trades([opt("2026-10-20", "NVDA261121P00200000", "sell", 1, 4.0)])[0]
    long_call = match_trades([opt("2026-10-20", "NVDA261121C00220000", "buy", 1, 4.0)])[0]
    assert [t.bullish for t in (long_put, short_put, long_call)] == [False, True, True]
    assert [ai_relation(t, signal) for t in (long_put, short_put, long_call)] == ["顺着 AI", "逆着 AI", "逆着 AI"]
    assert long_call.underlying == "NVDA"
    assert long_call.unrealized_pnl(5.5) == pytest.approx(150.0)


def test_close_without_position_is_ignored_and_never_flips():
    trades = match_trades([
        opt("2026-10-01", "NVDA261121C00220000", "close", 1, 0.0),  # 开仓记录不在导出范围里
        opt("2026-10-10", "NVDA261121C00220000", "sell", 1, 3.0),
        opt("2026-11-21", "NVDA261121C00220000", "close", 5, 0.0),  # 数量比持仓多，也只平到 0
    ])
    assert len(trades) == 1
    assert (trades[0].direction, trades[0].closed, trades[0].realized_pnl) == ("short", True, pytest.approx(300.0))


def test_held_symbols_skip_expired_options():
    trades = match_trades([
        ex("2026-10-01", "AMD", "buy", 5, 200.0),
        opt("2026-10-01", "NVDA261121C00220000", "buy", 1, 5.0),
        opt("2026-09-01", "NVDA261016C00200000", "buy", 1, 5.0),  # 已过期但没有到期记录
    ])
    assert held_symbols(trades, date(2026, 10, 20)) == ["AMD", "NVDA261121C00220000"]


def test_execution_ids_are_stable_and_distinguish_identical_fills():
    fills = [ex("2026-10-17", "NVDA", "sell", 50, 220.0), ex("2026-10-17", "NVDA", "sell", 50, 220.0)]
    ids = execution_ids(fills)
    assert len(set(ids)) == 2
    assert execution_ids(fills) == ids  # 同一个文件导入两次，id 不变


def test_long_trade_with_scaling_in_and_out():
    trades = match_trades([
        ex("2026-09-01", "NVDA", "buy", 100, 200.0, fees=1.0),
        ex("2026-09-10", "NVDA", "buy", 100, 210.0, fees=1.0),
        ex("2026-09-20", "NVDA", "sell", 150, 220.0, fees=1.5),
        ex("2026-10-01", "NVDA", "sell", 50, 190.0, fees=0.5),
    ])
    assert len(trades) == 1
    t = trades[0]
    assert (t.direction, t.closed, t.entry_date, t.exit_date) == ("long", True, date(2026, 9, 1), date(2026, 10, 1))
    # 先进先出：150 股先平第一批 100 股（+2000）再平第二批 50 股（+500），最后 50 股亏 1000
    assert t.realized_pnl == pytest.approx(2000 + 500 - 1000 - 4.0)
    assert t.avg_entry == pytest.approx(205.0)
    assert t.avg_exit == pytest.approx((150 * 220 + 50 * 190) / 200)
    assert t.realized_by_date[date(2026, 9, 20)] == pytest.approx(2500 - 1.5)
    assert t.holding_days(date(2026, 10, 20)) == 30


def test_short_trade_and_open_position():
    trades = match_trades([
        ex("2026-09-01", "TSLA", "sell", 10, 300.0),
        ex("2026-09-05", "TSLA", "buy", 10, 280.0),
        ex("2026-10-01", "TSLA", "buy", 5, 250.0),
    ])
    short, open_long = trades
    assert (short.direction, short.closed, short.realized_pnl) == ("short", True, pytest.approx(200.0))
    assert (open_long.direction, open_long.closed, open_long.open_quantity, open_long.open_cost) == ("long", False, 5, 250.0)
    assert open_long.unrealized_pnl(260.0) == pytest.approx(50.0)


def test_fill_that_flips_long_to_short_is_split():
    trades = match_trades([
        ex("2026-09-01", "AMD", "buy", 100, 100.0, fees=1.0),
        ex("2026-09-02", "AMD", "sell", 150, 110.0, fees=1.5),
    ])
    long, short = trades
    assert long.closed and long.realized_pnl == pytest.approx(1000 - 1.0 - 1.0)  # 平仓那部分分摊 100/150 的手续费
    assert (short.direction, short.open_quantity, short.fees) == ("short", 50, pytest.approx(0.5))


def test_same_day_order_follows_sequence():
    # 同一天先卖后买（例如先止盈再接回），顺序不同结果就不同
    trades = match_trades([
        ex("2026-09-01", "AAPL", "buy", 10, 100.0, sequence=0),
        ex("2026-09-02", "AAPL", "buy", 10, 105.0, sequence=1),
        ex("2026-09-02", "AAPL", "sell", 10, 106.0, sequence=0),
    ])
    assert len(trades) == 2
    assert trades[0].closed and trades[0].realized_pnl == pytest.approx(60.0)
    assert not trades[1].closed and trades[1].open_cost == 105.0


def test_summary_and_curve():
    trades = match_trades([
        ex("2026-08-01", "NVDA", "buy", 10, 100.0), ex("2026-08-05", "NVDA", "sell", 10, 110.0),   # +100，4 天
        ex("2026-08-01", "AMD", "buy", 10, 50.0), ex("2026-09-30", "AMD", "sell", 10, 45.0),      # -50，60 天
        ex("2026-08-10", "MSFT", "buy", 10, 400.0), ex("2026-08-12", "MSFT", "sell", 10, 430.0),  # +300，2 天
    ])
    summary = summarize(trades)
    assert (summary["closed_trades"], summary["wins"], summary["losses"]) == (3, 2, 1)
    assert summary["win_rate_pct"] == pytest.approx(66.67)
    assert (summary["total_pnl"], summary["avg_win"], summary["avg_loss"]) == (350.0, 200.0, -50.0)
    assert (summary["payoff_ratio"], summary["profit_factor"]) == (4.0, 8.0)
    assert summary["avg_hold_days_loss"] == 60.0
    assert daily_pnl(trades) == [("2026-08-05", 100.0), ("2026-08-12", 300.0), ("2026-09-30", -50.0)]
    assert equity_curve(trades)[-1] == ("2026-09-30", 350.0)
    assert summary["max_drawdown"] == -50.0


def test_ai_relation_uses_signal_from_before_entry():
    trade = match_trades([ex("2026-10-20", "NVDA", "buy", 10, 200.0)])[0]
    signals = [
        {"as_of": "2026-10-16", "swing_stance": "偏空"},
        {"as_of": "2026-10-19", "swing_stance": "偏多"},
        {"as_of": "2026-10-20", "swing_stance": "偏空"},  # 当天收盘后才生成，下单时看不到
    ]
    signal = signal_before(signals, trade.entry_date)
    assert signal["as_of"] == "2026-10-19"
    assert ai_relation(trade, signal) == "顺着 AI"
    assert ai_relation(trade, None) == "当时没有 AI 结论"


def test_build_journal():
    from tradeledger.journal.journal import build_journal

    executions = [
        ex("2026-09-01", "NVDA", "buy", 10, 100.0), ex("2026-09-10", "NVDA", "sell", 10, 120.0),
        ex("2026-10-01", "AMD", "buy", 5, 200.0),
    ]
    signals = [
        {"symbol": "NVDA", "as_of": "2026-08-29", "swing_stance": "偏多", "swing_confidence": 4,
         "position_stance": "中性", "position_confidence": 3},
        {"symbol": "AMD", "as_of": "2026-10-19", "swing_stance": "偏空", "swing_confidence": 3,
         "position_stance": "偏多", "position_confidence": 3},
    ]
    data = build_journal(executions, signals, {"AMD": 210.0}, date(2026, 10, 20), account_size=50000)

    assert (data["summary"]["total_pnl"], data["summary"]["unrealized_pnl"]) == (200.0, 50.0)
    assert data["account_size"] == 50000
    position = data["positions"][0]
    assert (position["symbol"], position["avg_cost"], position["unrealized"], position["unrealized_pct"], position["days"]) == (
        "AMD", 200.0, 50.0, 5.0, 19)
    assert position["ai_now"]["swing_stance"] == "偏空"
    trade = data["trades"][0]
    assert (trade["symbol"], trade["pnl"], trade["return_pct"], trade["relation"]) == ("NVDA", 200.0, 20.0, "顺着 AI")
    assert (trade["cost"], trade["days"], trade["exit_date"]) == (1000.0, 9, "2026-09-10")
    assert trade["fills"] == [["2026-09-01", "buy", 10.0, 100.0], ["2026-09-10", "sell", 10.0, 120.0]]
    # 持仓中的交易单独列出，不进统计
    [holding] = data["open_trades"]
    assert (holding["id"], holding["open"], holding["unrealized"], holding["realized"], holding["days"]) == (
        "AMD-2026-10-01", True, 50.0, 0.0, 19)
    assert (holding["quantity"], holding["open_quantity"], holding["cost"], holding["relation"]) == (5.0, 5.0, 1000.0, "当时没有 AI 结论")
    assert "pnl" not in holding and "exit_date" not in holding
    assert data["executions"] == {"count": 3, "first": "2026-09-01", "last": "2026-10-01"}
    assert data["account"] == {}  # 没传账户汇总时页签显示空状态
    assert build_journal(executions, signals, {}, date(2026, 10, 20), account={"as_of": "2026-10-20"})["account"] == {
        "as_of": "2026-10-20"}


def test_drawdown_share_follows_the_account_not_the_config():
    from tradeledger.journal import journal_stats
    from tradeledger.journal.journal import build_journal

    executions = [ex("2026-09-01", "NVDA", "buy", 10, 100.0), ex("2026-09-10", "NVDA", "sell", 10, 120.0),   # +200
                  ex("2026-09-14", "AMD", "buy", 5, 200.0), ex("2026-09-15", "AMD", "sell", 5, 180.0)]       # -100
    # 逐日净值（account.account_view 的 series）：开仓那几天账户只有 $2,000
    account = {"series": [["2026-08-31", 2000.0, 2000.0, 2000.0, 2000.0, 0.0, 1.0, 100.0, 2000.0, 0.0, 0.0, 0, None]]}
    data = build_journal(executions, [], {}, date(2026, 10, 20), account_size=50000, account=account)
    s = journal_stats.trade_stats(data)["summary"]
    assert s["max_drawdown"] == -100 and s["account_basis"] == "equity"
    assert s["drawdown_pct"] == pytest.approx(5)  # $100 ÷ 开仓时的 $2,000，不是 ÷ config 的 $50,000（0.2%）
    s = journal_stats.trade_stats(build_journal(executions, [], {}, date(2026, 10, 20), account_size=50000))["summary"]
    assert s["drawdown_pct"] == pytest.approx(0.2) and s["account_basis"] == "config"


def test_build_journal_with_options():
    from tradeledger.journal.journal import build_journal

    executions = [
        ex("2026-09-01", "NVDA", "buy", 10, 100.0), ex("2026-09-10", "NVDA", "sell", 10, 120.0),        # +200
        opt("2026-09-02", "NVDA261016C00110000", "buy", 1, 2.0), opt("2026-09-12", "NVDA261016C00110000", "sell", 1, 6.0),  # +400
        opt("2026-10-01", "NVDA261121P00100000", "sell", 2, 3.0),                                      # 持仓中
        opt("2026-09-01", "AMD261016C00200000", "buy", 1, 1.0),                                        # 过期没有记录
    ]
    signals = [{"symbol": "NVDA", "as_of": "2026-08-29", "swing_stance": "偏多", "swing_confidence": 4,
                "position_stance": "中性", "position_confidence": 3}]
    data = build_journal(executions, signals, {"NVDA261121P00100000": 2.5}, date(2026, 10, 20))

    assert data["summary"]["total_pnl"] == 600.0
    # 页面按标的、按品种分组：期权带着标的代码，开仓金额乘了合约乘数
    assert {(t["underlying"], t["strategy"], t["pnl"], t["cost"]) for t in data["trades"]} == {
        ("NVDA", "做多", 200.0, 1000.0), ("NVDA", "买入看涨", 400.0, 200.0)}
    short_put = next(p for p in data["positions"] if p["symbol"] == "NVDA261121P00100000")
    assert (short_put["label"], short_put["strategy"], short_put["asset"], short_put["quantity"]) == (
        "NVDA 2026-11-21 100 Put", "卖出看跌", "option", 2.0)
    # 卖出 2 张、每股 3.00，现价 2.50：浮盈 100，占收到权利金 600 的 16.67%
    assert (short_put["unrealized"], short_put["unrealized_pct"]) == (100.0, 16.67)
    assert short_put["ai_now"]["swing_stance"] == "偏多"  # 期权看的是标的的 AI 观点
    call = next(t for t in data["trades"] if t["asset"] == "option")
    assert (call["avg_entry"], call["avg_exit"], call["pnl"], call["return_pct"], call["relation"]) == (
        2.0, 6.0, 400.0, 200.0, "顺着 AI")
    assert len(data["warnings"]) == 1 and "AMD 2026-10-16 200 Call" in data["warnings"][0]


def test_scaling_and_exit_style():
    def only(executions):
        [trade] = match_trades(executions)
        return trade.scaling, trade.exit_style

    # 同一个价位附近的几笔是一张单子分批成交，不算加仓；一次卖完
    assert only([ex("2026-09-01", "A", "buy", 5, 100.0), ex("2026-09-01", "A", "buy", 5, 100.2),
                 ex("2026-09-03", "A", "sell", 10, 104.0)]) == ("一次建仓", "一次平仓")
    # 跌了再买是摊低成本；分两天卖是分批平仓
    assert only([ex("2026-09-01", "A", "buy", 10, 100.0), ex("2026-09-02", "A", "buy", 10, 95.0),
                 ex("2026-09-03", "A", "sell", 10, 99.0), ex("2026-09-04", "A", "sell", 10, 101.0)]) == ("摊低成本", "分批平仓")
    # 涨了再买是顺势加仓；先卖掉一部分，再和剩下那批的成本比
    assert only([ex("2026-09-01", "A", "buy", 10, 100.0), ex("2026-09-02", "A", "sell", 5, 104.0),
                 ex("2026-09-02", "A", "buy", 5, 106.0, sequence=1), ex("2026-09-03", "A", "sell", 10, 110.0)]) == ("顺势加仓", "分批平仓")
    # 做空：涨了再卖空是摊低成本（价格对空头更差）
    assert only([ex("2026-09-01", "A", "sell", 10, 100.0), ex("2026-09-02", "A", "sell", 10, 105.0),
                 ex("2026-09-02", "A", "buy", 10, 103.0, sequence=1), ex("2026-09-03", "A", "buy", 10, 90.0)])[0] == "摊低成本"
    assert only([ex("2026-09-01", "A", "buy", 10, 100.0), ex("2026-09-02", "A", "buy", 10, 95.0),
                 ex("2026-09-03", "A", "buy", 10, 101.0), ex("2026-09-04", "A", "sell", 30, 103.0)])[0] == "摊低又加仓"


def test_trade_ids_number_trades_opened_the_same_day():
    trades = match_trades([
        ex("2026-09-01", "A", "buy", 10, 100.0, sequence=0), ex("2026-09-01", "A", "sell", 10, 101.0, sequence=1),
        ex("2026-09-01", "A", "buy", 10, 100.0, sequence=2), ex("2026-09-02", "A", "sell", 10, 99.0),
        ex("2026-09-01", "B", "buy", 1, 50.0),
    ])
    assert trade_ids(trades) == ["A-2026-09-01", "A-2026-09-01-2", "B-2026-09-01"]


def test_behavior_after_losses():
    executions = []
    # 9 月 1–5 日：B 每天一笔小交易（开仓 1000），都赚 10
    for i, day in enumerate(["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04", "2026-09-07"]):
        executions += [ex(day, "B", "buy", 10, 100.0, sequence=0), ex(day, "B", "sell", 10, 101.0, sequence=1)]
    # 9 月 8 日：A 亏损平仓（开仓 1000），当天 B 也赚一点，合计亏
    executions += [ex("2026-09-08", "A", "buy", 10, 100.0, sequence=0), ex("2026-09-08", "A", "sell", 10, 90.0, sequence=1)]
    # 9 月 9 日：重新买 A（3 倍仓位），前一天亏损、亏损后 1 天再进
    executions += [ex("2026-09-09", "A", "buy", 30, 100.0), ex("2026-09-10", "A", "sell", 30, 101.0)]
    trades = match_trades(executions)
    situations = dict(zip(trade_ids(trades), behavior(trades)))

    again = situations["A-2026-09-09"]
    assert (again["previous_day"], again["previous_day_pnl"]) == ("2026-09-08", -100.0)
    assert again["streak"] == -1  # 之前最近一笔亏了
    assert again["reentry_days"] == 1
    assert "flags" not in again and "size_ratio" not in again  # 仓位倍数按占净值算，在 trade_tags.measure 里
    first = situations["B-2026-09-01"]
    assert (first["previous_day"], first["streak"], first["reentry_days"]) == (None, 0, None)
    assert situations["B-2026-09-07"]["streak"] == 4  # 周一开仓，前面连赚 4 笔；周末不算断档
    assert situations["B-2026-09-07"]["previous_day"] == "2026-09-04"
    assert situations["A-2026-09-08"]["streak"] == 5



def test_cash_like_etfs_are_left_out_of_sizes_tags_and_streaks():
    from tradeledger.journal.journal import build_journal

    executions = []
    for day in ["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04", "2026-09-07"]:
        executions += [ex(day, "B", "buy", 10, 100.0, sequence=0), ex(day, "B", "sell", 10, 101.0, sequence=1)]
    executions += [ex("2026-09-08", "A", "buy", 10, 100.0, sequence=0), ex("2026-09-08", "A", "sell", 10, 90.0, sequence=1)]
    # 亏损第二天挪 3 万现金进 SGOV、摊低一次：不算仓位倍数，不打标签
    executions += [ex("2026-09-09", "SGOV", "buy", 300, 100.0), ex("2026-09-10", "SGOV", "buy", 10, 99.0),
                   ex("2026-09-11", "SGOV", "sell", 310, 100.1)]
    # 之后的交易：仓位基准只看之前的 B 和 A，不被 SGOV 拉高
    executions += [ex("2026-09-14", "C", "buy", 10, 100.0), ex("2026-09-15", "C", "sell", 10, 101.0)]
    trades = match_trades(executions)
    situations = dict(zip(trade_ids(trades), behavior(trades)))
    # SGOV 那几块钱的盈亏不打断连胜连亏：C 开仓前最近一笔是 A 亏的
    assert situations["C-2026-09-14"]["streak"] == -1

    account = {"series": [["2026-08-31", 10000.0, 10000.0, 10000.0, 0.0, 0.0, 1.0]]}
    data = build_journal(executions, [], {}, date(2026, 10, 20), account=account,
                         context={"trades": {"SGOV-2026-09-09": {"entry_move_pct": 5.0, "atr_pct": 1.0}}})
    sgov = next(t for t in data["trades"] if t["symbol"] == "SGOV")
    assert sgov["violations"] == [] and sgov["facets"] == {} and sgov["cash_like"] is True and sgov["scaling"] == "摊低成本"
    assert "measures" not in sgov and sgov["nav_pct"] is None
    c = next(t for t in data["trades"] if t["symbol"] == "C")
    assert "cash_like" not in c and c["size_ratio"] == 1.0  # 仓位基准只看之前的 B 和 A，不被 SGOV 的 3 万拉高


def test_open_trades_carry_violations_and_partial_exits():
    from tradeledger.journal.journal import build_journal

    # 摊低成本后卖掉一部分，还拿着 10 股：已实现的那部分只记在持仓上，不进统计
    executions = [ex("2026-10-01", "AMD", "buy", 10, 100.0), ex("2026-10-05", "AMD", "buy", 10, 90.0),
                  ex("2026-10-08", "AMD", "sell", 10, 95.0)]
    context = {"trades": {"AMD-2026-10-01": {"entry_location": 0.95, "entry_move_pct": 5.0, "entry_gap_pct": 0.5,
                                             "atr_pct": 3.0, "stock_trend": "MA50 和 MA200 上方", "rsi": 60.0}}}
    notes = {"trades": {"AMD-2026-10-01": {"mistakes": ["没设止损"]}}}
    data = build_journal(executions, [], {"AMD": 92.0}, date(2026, 10, 20), context=context, notes=notes)
    [holding], [position] = data["open_trades"], data["positions"]
    assert (holding["quantity"], holding["open_quantity"], holding["avg_exit"]) == (20.0, 10.0, 95.0)
    assert (holding["realized"], holding["unrealized"]) == (-50.0, 20.0)  # 先进先出：100 买的 10 股 95 卖
    # 盘中拉升 5% 买的：追高（只看成交时已知的涨幅，不看买在当天哪里）；D 组的面是「持仓中」
    assert holding["violations"] == position["violations"] == ["摊低成本", "追高"]
    assert (holding["facets"]["entry"], holding["facets"]["exit"], holding["facets"]["attribution"]) == ("盘中追涨", "持仓中", "持仓中")
    assert holding["entry_location"] == 0.95 and holding["note"]["mistakes"] == ["没设止损"]
    assert data["trades"] == [] and data["summary"]["closed_trades"] == 0


def test_build_journal_merges_context_and_notes():
    from tradeledger.journal.journal import build_journal

    executions = [ex("2026-09-01", "NVDA", "buy", 10, 100.0), ex("2026-09-10", "NVDA", "sell", 10, 90.0),
                  ex("2026-10-01", "AMD", "buy", 5, 200.0)]
    context = {"trades": {"NVDA-2026-09-01": {"unit_r": -1.2}}, "bars": {"NVDA": [["2026-09-01", 1, 2, 0.5, 1.5]]},
               "note": "1 个标的拿不到日线"}
    notes = {"path": "journal/notes.toml", "setups": {"突破": "放量突破"}, "errors": [],
             "trades": {"NVDA-2026-09-01": {"setup": "突破", "stop": 95, "mistakes": ["追高"]},
                        "AMD-2026-10-01": {"note": "还拿着"}, "TSLA-2026-01-01": {"setup": "突破"}}}
    data = build_journal(executions, [], {"AMD": 210.0}, date(2026, 10, 20), context=context, notes=notes,
                         reviews=[{"period": {"from": "2026-09-01", "to": "2026-09-30"}}], system_start="2026-10-20")
    [trade] = data["trades"]
    # 笔记写了止损 95，首日开仓 100：风险 10 股 × 5 = 50，亏 100，R = -2（2ATR 单位另是 -1.2）
    assert (trade["id"], trade["scaling"], trade["exit_style"], trade["r"]) == ("NVDA-2026-09-01", "一次建仓", "一次平仓", -2.0)
    assert trade["stop"] == {"price": 95.0, "source": "笔记"} and trade["unit_r"] == -1.2
    assert trade["facets"]["exit"] == "扛单后割肉" and trade["facets"]["stop"] == "亏损超过止损才走"
    assert (trade["note"]["setup"], trade["note"]["mistakes"]) == ("突破", ["追高"]) and trade["facets"]["setup"] == "突破"
    assert data["positions"][0]["id"] == "AMD-2026-10-01" and data["positions"][0]["note"]["text"] == "还拿着"
    assert data["bars"] == context["bars"] and data["context_note"] == "1 个标的拿不到日线"
    assert data["notes"]["setups"] == {"突破": "放量突破"}
    assert len(data["notes"]["warnings"]) == 1 and "TSLA-2026-01-01" in data["notes"]["warnings"][0]
    assert data["reviews"][0]["period"]["to"] == "2026-09-30" and data["system_start"] == "2026-10-20"


def test_split_restates_open_lots_and_closes_cleanly():
    """持仓跨 10 拆 1：拆股记录（pipeline.split_executions 插进来的）让没平的批次股数 × 10、价格 ÷ 10，拆股后卖出
    100 股正好平掉，盈亏按金额算；不调整的话会配成一笔巨亏加一笔永远不平的空单。"""
    from tradeledger.journal.journal import SPLIT
    trades = match_trades([
        ex("2026-06-01", "ZZAC", "buy", 10, 1500.0),
        Execution(date(2026, 6, 12), "ZZAC", SPLIT, 10.0, 0.0, amount=0.0, sequence=-(10**9)),
        ex("2026-06-15", "ZZAC", "sell", 100, 160.0),
    ])
    assert len(trades) == 1
    t = trades[0]
    assert t.closed and t.realized_pnl == pytest.approx(100 * 160.0 - 10 * 1500.0)
    assert t.avg_entry == pytest.approx(150.0) and t.avg_exit == pytest.approx(160.0)
    assert t.splits == [(date(2026, 6, 12), 10.0)] and t.fills[0].quantity == 10  # 成交记录留原样


def test_split_before_position_is_ignored():
    from tradeledger.journal.journal import SPLIT
    trades = match_trades([
        Execution(date(2026, 6, 12), "ZZAC", SPLIT, 10.0, 0.0, amount=0.0, sequence=-(10**9)),
        ex("2026-06-15", "ZZAC", "buy", 100, 160.0),
    ])
    assert len(trades) == 1 and trades[0].entered_quantity == 100 and trades[0].splits == []


def test_assignment_is_split_at_the_close_and_linked():
    """卖出看跌被指派：嘉信记成期权按 0 平、股票按行权价 90 买。按那天收盘 85 分账：期权按内在价值 5 平掉（亏 5 × 100 − 权利金），
    股票按 85 买进；两笔合计和原来一样，现金不动。"""
    from tradeledger.journal.pipeline import assignment_prices
    from tradeledger.journal.journal import build_journal

    put = "ACME261120P00090000"
    executions = [
        Execution(date(2026, 10, 1), put, "sell", 1, 3.0, amount=300.0, multiplier=100.0, action="Sell to Open"),
        Execution(date(2026, 11, 20), put, "close", 1, 0.0, amount=0.0, multiplier=100.0, action="Assigned"),
        Execution(date(2026, 11, 20), "ACME", "buy", 100, 90.0, amount=-9000.0, action="Assigned", sequence=1),
        Execution(date(2026, 11, 25), "ACME", "sell", 100, 88.0, amount=8800.0, action="Sell", sequence=2),
    ]
    split = assignment_prices(executions, lambda symbol, day: 85.0 if (symbol, day) == ("ACME", date(2026, 11, 20)) else None)
    assert [e.price for e in split] == [3.0, 5.0, 85.0, 88.0] and [e.amount for e in split] == [e.amount for e in executions]
    assert assignment_prices(executions, lambda symbol, day: None) == executions  # 没有收盘价：照原样
    data = build_journal(split, [], {}, date(2026, 12, 1))
    trades = {t["id"]: t for t in data["trades"]}
    option, stock = trades[f"{put}-2026-10-01"], trades["ACME-2026-11-20"]
    assert option["pnl"] == (3.0 - 5.0) * 100 and stock["pnl"] == (88.0 - 85.0) * 100
    assert option["pnl"] + stock["pnl"] == 300.0 - 200.0  # 合计：权利金 300，股票 90 接、88 卖亏 200
    assert stock["assignment"] == {"kind": "被指派", "option_id": option["id"], "combined_pnl": 100.0, "open": False}
    assert option["assignment"] == {"kind": "被指派", "stock_id": stock["id"], "combined_pnl": 100.0, "open": False}
