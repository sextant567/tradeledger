"""和 TradeZella 对数（docs/tradezella-replace.md 第 7 节）。数都是编的。"""
from datetime import date
from decimal import Decimal

import pytest

from tradeledger.journal import tz_compare as tz

CSV = "﻿Open Date,Close Date,Symbol,Net P&L\n" \
      "08/01/2026,08/03/2026 15:59,AAA,\"$1,000.50\"\n" \
      "08/03/2026,08/03/2026,BBB,-$20.00\n" \
      "08/04/2026,2026-08-05,CCC,(5.25)\n" \
      "08/06/2026,,DDD,\n" \
      "08/20/2026,08/25/2026,AAA,$7.00\n"


def row(day, symbol, pnl, name=""):
    return tz.Row(day, symbol, Decimal(str(pnl)), name)


def test_columns_only_reads_the_first_line():
    assert tz.columns(CSV) == ["Open Date", "Close Date", "Symbol", "Net P&L"]


def test_read_export_understands_dates_and_money_and_skips_open_rows():
    rows, skipped = tz.read_export(CSV, "Close Date", "Symbol", "Net P&L")
    assert skipped == 1
    assert rows[0] == row("2026-08-03", "AAA", "1000.50") and rows[1].pnl == Decimal("-20.00")
    assert rows[2] == row("2026-08-05", "CCC", "-5.25")


def test_bad_input_says_what_is_wrong():
    with pytest.raises(ValueError, match="没有这些列：平仓.*有的是：Open Date"):
        tz.read_export(CSV, "平仓", "Symbol", "Net P&L")
    with pytest.raises(ValueError, match="认不出的日期"):
        tz.read_export("c,s,p\nmonday,A,1\n", "c", "s", "p")
    with pytest.raises(ValueError, match="认不出的金额"):
        tz.read_export("c,s,p\n2026-08-01,A,abc\n", "c", "s", "p")


def test_money_forms():
    assert tz.parse_money("$-12") == Decimal("-12") and tz.parse_money("-$1,234.5") == Decimal("-1234.5") and tz.parse_money(" 3 ") == Decimal("3")


def test_our_rows_use_the_underlying_and_net_pnl():
    data = {"trades": [{"id": "A260116C00100000-2026-01-02", "exit_date": "2026-01-05", "underlying": "A", "pnl": 12.5}], "open_trades": [{"id": "B-1"}]}
    assert tz.our_rows(data) == [row("2026-01-05", "A", "12.5", "A260116C00100000-2026-01-02")]


def test_compare_lists_every_difference_with_no_tolerance():
    theirs = [row("2026-08-03", "AAA", "100.00"), row("2026-08-04", "BBB", "50.00"), row("2026-08-05", "CCC", "10.00")]
    ours = [row("2026-08-03", "AAA", "100.00", "AAA-1"), row("2026-08-04", "BBB", "50.01", "BBB-1"), row("2026-08-06", "DDD", "1.00", "DDD-1")]
    r = tz.compare(theirs, ours, date(2026, 8, 21))
    assert (r["theirs"]["count"], r["ours"]["count"]) == (3, 3)
    assert r["theirs"]["net"] == Decimal("160.00") and r["ours"]["net"] == Decimal("151.01")
    assert r["days"]["same"] == 1 and [d["key"] for d in r["days"]["differ"]] == ["2026-08-04", "2026-08-05", "2026-08-06"]
    assert r["days"]["differ"][0]["diff"] == Decimal("0.01")  # 差一分也算对不上
    assert r["symbols"]["same"] == 1 and {d["key"] for d in r["symbols"]["differ"]} == {"BBB", "CCC", "DDD"}
    assert [x.name for x in r["details"]["2026-08-06"]["ours"]] == ["DDD-1"] and r["details"]["2026-08-05"]["ours"] == []


def test_same_net_but_different_count_still_differs():
    """一笔拆成两行（它一次成交一行）：钱一样，笔数不一样也摆出来。"""
    theirs = [row("2026-08-03", "AAA", "60"), row("2026-08-03", "AAA", "40")]
    r = tz.compare(theirs, [row("2026-08-03", "AAA", "100", "AAA-1")], date(2026, 8, 21))
    assert r["days"]["differ"][0]["diff"] == 0 and (r["days"]["differ"][0]["theirs_count"], r["days"]["differ"][0]["ours_count"]) == (2, 1)


def test_only_up_to_the_cutoff():
    rows, _ = tz.read_export(CSV, "Close Date", "Symbol", "Net P&L")
    r = tz.compare(rows, [row("2026-08-25", "AAA", "7")], date(2026, 8, 21))
    assert r["theirs"]["last"] == "2026-08-05" and r["ours"]["count"] == 0


def test_render_shows_totals_differences_and_both_sides():
    theirs = [row("2026-08-04", "BBB", "50.00")]
    ours = [row("2026-08-04", "BBB", "49.00", "BBB-2026-08-01")]
    text = tz.render(tz.compare(theirs, ours, date(2026, 8, 21)), 2)
    assert "跳过了 2 行" in text and "按天：一样的 0 个，对不上的 1 个" in text and "-1.00" in text
    assert "BBB-2026-08-01" in text
    clean = tz.render(tz.compare(ours, ours, date(2026, 8, 21)))
    assert "对不上的 0 个" in clean and "两边各有哪几笔" not in clean
