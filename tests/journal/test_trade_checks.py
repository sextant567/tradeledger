"""开仓前有没有做下单前检查（tradeledger/journal/trade_checks.py）：交易日志每笔开仓配上那之前的检查，统计按它分组。"""
from datetime import date, datetime

import pytest

from tradeledger.journal import journal_stats, trade_checks
from tradeledger.journal.journal import Execution, build_journal, match_trades
from tradeledger.journal.market import NEW_YORK

MONDAY = date(2026, 10, 26)  # 前一个交易日是 10-23（周五），16:00 收盘


def at(day: str, hour: int, minute: int = 0) -> datetime:
    return datetime.fromisoformat(day).replace(hour=hour, minute=minute, tzinfo=NEW_YORK)


def check(symbol: str, when: datetime, decision: str | None = None, warnings: int = 0, job_id: int | None = 1) -> dict:
    return {"job_id": job_id, "symbol": symbol, "at": when, "decision": decision, "warnings": [f"提醒 {i}" for i in range(warnings)]}


def ex(day: str, symbol: str, side: str, quantity: float, price: float, multiplier: float = 1.0) -> Execution:
    return Execution(date.fromisoformat(day), symbol, side, quantity, price, multiplier=multiplier)


def test_a_check_counts_from_the_close_before_to_the_end_of_the_entry_day():
    def done(*checks) -> bool:
        return trade_checks.before_entry("NVDA", MONDAY, list(checks))["done"]

    assert not done(check("NVDA", at("2026-10-23", 15, 30)))  # 前一个交易日收盘以前查的：价格早变了
    assert done(check("NVDA", at("2026-10-23", 17)))          # 收盘以后
    assert done(check("NVDA", at("2026-10-24", 11)))          # 周末
    assert done(check("NVDA", at("2026-10-26", 14)))          # 开仓当天（没有成交时间，下单以后查的也算）
    assert not done(check("NVDA", at("2026-10-27", 9)))       # 开仓以后
    assert not done(check("AMD", at("2026-10-26", 9)))        # 别的股票
    assert trade_checks.before_entry("BRKB", MONDAY, [check("BRK-B", at("2026-10-26", 9))])["done"]  # 嘉信写 BRKB
    # 半天交易日 13:00 收盘：感恩节后的周五（11-27）下午查、下周一开仓也算
    assert trade_checks.window(date(2026, 11, 30))[0] == at("2026-11-27", 13)
    assert trade_checks.before_entry("NVDA", date(2026, 11, 30), [check("NVDA", at("2026-11-27", 14))])["done"]


def test_the_last_check_with_a_decision_is_the_one_that_counts():
    checks = [check("NVDA", at("2026-10-23", 20), "不下", warnings=2, job_id=7), check("NVDA", at("2026-10-26", 10), job_id=8)]
    assert trade_checks.before_entry("NVDA", MONDAY, checks) == {
        "done": True, "job_id": 7, "at": "2026-10-23T20:00-04:00", "decision": "不下", "warnings": 2, "times": 2,
        "stop": None, "setup": None}
    # 都没记决定：看最后一次
    plain = [check("NVDA", at("2026-10-23", 20), warnings=2, job_id=7), check("NVDA", at("2026-10-26", 10), job_id=8)]
    assert trade_checks.before_entry("NVDA", MONDAY, plain)["job_id"] == 8
    assert trade_checks.before_entry("NVDA", MONDAY, plain)["warnings"] == 0
    assert trade_checks.before_entry("NVDA", MONDAY, []) == {"done": False}


def test_only_long_stock_trades_since_the_records_start_are_matched():
    trades = match_trades([
        ex("2026-10-26", "NVDA", "buy", 10, 100.0), ex("2026-10-22", "AMD", "buy", 5, 200.0),
        ex("2026-10-26", "TSLA", "sell", 5, 300.0),                                # 做空
        ex("2026-10-26", "NVDA261121C00220000", "buy", 1, 5.0, multiplier=100.0),  # 期权
        ex("2026-10-26", "SGOV", "buy", 100, 100.0),                               # 当现金用的短债 ETF
    ])
    found = dict(zip([t.symbol for t in trades], trade_checks.attach(trades, [check("NVDA", at("2026-10-26", 9))])))
    assert found["NVDA"]["done"] and found["AMD"] is None and found["TSLA"] is None
    assert found["NVDA261121C00220000"] is None and found["SGOV"] is None
    assert trade_checks.attach(trades, None) == [None] * len(trades)  # 没读到检查记录：都不知道


def test_journal_trades_carry_the_check_and_the_stats_group_by_it():
    executions = [ex("2026-10-26", "NVDA", "buy", 10, 100.0), ex("2026-10-27", "NVDA", "sell", 10, 110.0),
                  ex("2026-10-26", "AMD", "buy", 10, 100.0), ex("2026-10-27", "AMD", "sell", 10, 95.0),
                  ex("2026-10-26", "MU", "buy", 10, 100.0), ex("2026-10-28", "MU", "sell", 10, 90.0),
                  ex("2026-10-01", "META", "buy", 1, 700.0), ex("2026-10-02", "META", "sell", 1, 710.0),
                  ex("2026-10-28", "AVGO", "buy", 1, 300.0)]
    checks = [check("NVDA", at("2026-10-26", 9), "下单"), check("AMD", at("2026-10-23", 21), warnings=3)]
    data = build_journal(executions, [], {"AVGO": 310.0}, date(2026, 10, 28), checks=checks)
    by_id = {t["id"]: t for t in [*data["trades"], *data["open_trades"]]}
    assert by_id["NVDA-2026-10-26"]["check"] == {"done": True, "job_id": 1, "at": "2026-10-26T09:00-04:00",
                                                 "decision": "下单", "warnings": 0, "times": 1, "stop": None, "setup": None}
    assert by_id["AMD-2026-10-26"]["check"]["warnings"] == 3 and by_id["MU-2026-10-26"]["check"] == {"done": False}
    assert "check" not in by_id["META-2026-10-01"]  # 检查记录以前开的：不知道
    assert by_id["AVGO-2026-10-28"]["check"] == {"done": False} and data["checks_since"] == "2026-10-23"
    assert build_journal(executions, [], {}, date(2026, 10, 28))["checks_since"] is None

    stats = journal_stats.trade_stats(data, parts=("reports", "compare"),
                                      choice=journal_stats.Choice(key="check", a="做了检查", b="没做"))
    rows = {r["name"]: (r["count"], r["pnl"]) for r in journal_stats.group_trades(data["trades"], journal_stats.check_label, journal_stats.CHECK_ORDER)}
    assert list(rows) == ["做了检查", "提醒了还下", "没做"] and rows["没做"] == (1, -100.0)  # 还拿着的 AVGO 不进统计
    assert stats["reports"]["checks_since"] == "2026-10-23"
    compare = stats["compare"]
    assert ["check", "开仓前的下单前检查"] in compare["dimensions"]
    assert (compare["a"], compare["b"], compare["body"]["counts"]) == ("做了检查", "没做", [1, 1])
    assert [o["value"] for o in compare["options"]] == ["做了检查", "提醒了还下", "没做"]  # META 不分进这一栏


def test_coverage_only_lists_recent_ones():
    journal = {"checks_since": "2026-10-23", "trades": [], "open_trades": [
        {"id": "A-2026-10-23", "symbol": "A", "entry_date": "2026-10-23", "check": {"done": False}, "open": True},
        {"id": "B-2026-11-20", "symbol": "B", "entry_date": "2026-11-20", "check": {"done": False}, "open": True}]}
    got = trade_checks.coverage(journal, "2026-11-10")
    assert got["opened"] == 2 and [m["trade_id"] for m in got["missed"]] == ["B-2026-11-20"]
    assert trade_checks.coverage({"trades": []}, None) is None


@pytest.mark.parametrize("symbol, expected", [("BRK-B", "BRKB"), ("brk.b", "BRKB"), ("BRK/B", "BRKB"), ("NVDA", "NVDA")])
def test_codes_compare_without_separators(symbol, expected):
    assert trade_checks.code(symbol) == expected
