import pytest

from tradeledger.journal import trade_tags
from tradeledger.journal.trade_tags import equity_lookup, instrument, position_value, size, tag


def entry(**kw) -> dict:
    """开仓这一侧：做多股票，开仓时净值 5 万。"""
    return {"id": "ACME-2026-09-01", "symbol": "ACME", "underlying": "ACME", "asset": "stock", "direction": "long",
            "strategy": "做多", "scaling": "一次建仓", "entry_date": "2026-09-01",
            "fills": [["2026-09-01", "buy", 10, 100.0], ["2026-09-03", "sell", 10, 101.0]], "cost": 1000.0, "multiplier": 1.0,
            "account_equity": 50000.0, "kind": "个股", **kw}


def test_position_value_is_the_peak_by_fill_order_and_sold_options_count_the_assignment():
    t = entry(fills=[["2026-09-01", "buy", 10, 100.0], ["2026-09-01", "sell", 5, 101.0], ["2026-09-02", "buy", 10, 102.0],
                     ["2026-09-03", "sell", 15, 103.0]])
    assert position_value(t) == 500 + 1020  # 先买 10 卖 5，再加 10：最多 15 股，成本 1520
    put = entry(symbol="ACME261120P00090000", asset="option", direction="short", strategy="卖出看跌", multiplier=100.0,
                fills=[["2026-09-01", "sell", 2, 3.0]])
    assert position_value(put) == 90 * 100 * 2  # 卖出看跌按担保额
    call = entry(symbol="ACME261120C00090000", asset="option", strategy="买入看涨", multiplier=100.0,
                 fills=[["2026-09-01", "buy", 2, 3.0]])
    assert position_value(call) == 600  # 买入期权按权利金


def test_instrument_and_size_buckets():
    assert instrument(entry()) == "个股"
    assert instrument(entry(kind="ETF")) == "ETF"
    assert instrument(entry(direction="short", strategy="做空")) == "做空"
    assert instrument(entry(strategy="卖出看跌")) == "卖期权"
    assert instrument(entry(strategy="买入看涨")) == "买期权"
    assert [size(x) for x in (None, 10, 10.1, 25, 50, 100, 150)] == [
        "无法计算", "轻仓 ≤10%", "标准 10–25%", "标准 10–25%", "偏重 25–50%", "重仓 50–100%", "超过净值 >100%"]


def test_tag_gives_the_two_groups_and_the_share_of_equity():
    t = tag(entry(fills=[["2026-09-01", "buy", 100, 150.0]]))  # $15,000 ÷ $50,000
    assert t["measures"]["share_pct"] == pytest.approx(30)
    assert t["facets"] == {"instrument": "个股", "size": "偏重 25–50%"}
    assert set(t["facets"]) == {key for key, _, _ in trade_tags.FACETS}
    assert tag(entry(account_equity=None))["facets"]["size"] == "无法计算"
    assert tag(entry(symbol="SGOV", cash_like=True)) == {"measures": {}, "facets": {}}  # 当现金用的短债 ETF 不分组


def test_account_equity_is_the_previous_close_plus_todays_deposit_rounded_to_thousands():
    series = [["2024-03-11", 7.0, 0, 0, 7.0], ["2024-03-18", 6240.0, 0, 0, 6233.0],
              ["2024-09-02", 38210.4, 0, 0, 0.0], ["2024-09-03", 38400.0, 0, 0, 2000.0]]
    at = equity_lookup(series)
    assert at("2024-03-01") is None          # 账户数据之前
    assert at("2024-03-12") is None          # 开户头几天只有几美元
    assert at("2024-03-19") == 6000.0
    assert at("2024-09-03") == 40000.0       # 前一天收盘 38,210 加上当天入金 2,000，取整到千位
    assert equity_lookup(None)("2024-09-03") is None
