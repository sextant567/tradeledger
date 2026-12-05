"""AMP 的月结单（PDF）和期货的交易分析：月结单是编的（fake_amp，排版照真的），走和真的一样的路 PDF → 字 → 成交 → 交易。"""
from collections import Counter
from datetime import date

import pytest

from tradeledger.journal import amp, fake_amp, futures


@pytest.fixture(scope="module")
def book():
    return fake_amp.book()


@pytest.fixture(scope="module")
def parsed():
    return [(name, amp.parse_file(name, amp.read_pdf(raw))) for name, raw in fake_amp.statements()]


@pytest.fixture(scope="module")
def data(parsed):
    return futures.build(parsed)


def test_reading_drops_the_name_and_account_and_marks_buy_and_sell(book):
    """买、卖两列只靠位置区分：读成字时写明 BUY、SELL；姓名、账号那几行去掉。"""
    _, raw = fake_amp.statements()[0]
    text = amp.read_pdf(raw)
    assert text.startswith(amp.MARK)
    assert fake_amp.NAME not in text and fake_amp.ACCOUNT not in text
    june = [f for f in book.fills if f.day.month == 6]
    assert text.count(" BUY ") >= sum(f.side == "BUY" for f in june)


def test_other_files_are_refused():
    with pytest.raises(ValueError, match="读不了这个 PDF"):
        amp.read_pdf(b"a,b\n1,2\n")
    with pytest.raises(ValueError, match="不是 AMP 的月结单"):
        amp.read_pdf(fake_amp._pdf([[(20.0, 20.0, "HELLO WORLD")]]))
    with pytest.raises(ValueError, match="月结单要传 PDF"):
        amp.parse_file("history.csv", "a,b\n")


def test_a_statement_becomes_fills_fees_and_cash_flows(book, parsed):
    name, result = parsed[0]
    assert name == "2026-06-01_MonthlyStatement.pdf" and result.coverage == (date(2026, 6, 1), date(2026, 6, 30))
    june = sorted((f for f in book.fills if f.day.month == 6), key=lambda f: f.number)
    got = sorted(result.executions, key=lambda e: e.sequence)
    assert [(e.trade_date, e.sequence, e.side, e.quantity, e.price) for e in got] == [
        (f.day, f.number, f.side.lower(), f.qty, f.price) for f in june]
    assert {futures.root_of(e.symbol) for e in got} <= set(fake_amp.PRODUCTS)
    mes = next(e for e in got if e.symbol.startswith("MES"))
    assert mes.multiplier == 5 and mes.description.endswith(" · CME") and mes.symbol[-2:] == "26"
    # 费用按手数摊到每笔成交：每边 0.62（交易所费 + NFA 费 + 清算费 + 路由费 + 佣金）
    assert mes.fees == pytest.approx(0.62 * mes.quantity)
    assert sum(e.fees for e in got) == pytest.approx(sum(r["amount"] for r in result.statement["fees"]))
    assert [(f.flow_date, f.action, f.amount) for f in result.cash_flows] == [
        (date(2026, 6, 1), "Deposit", 6000.0), (date(2026, 6, 1), "Market Data Fee", -15.0)]
    s = result.statement["summary"]
    assert s["opening_cash"] == 0 and s["payments"] == 5985 and s["equity"] == s["cash"]
    assert all(isinstance(p, int) and p >= 1 for p in result.statement["pages"])


def test_the_build_reconciles_with_every_statement(book, data):
    """按成交算的毛盈亏、交易费用、出入金和每份月结单对上；缺的 9 月当月没成交、没出入金，前后月的现金接得上：当 0 手的
    月份，不提示。"""
    months = {m["month"]: m for m in data["months"]}
    assert list(months) == ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
    for key, m in months.items():
        if key == "2026-09":
            assert m["check"] is None and m["statement"] is None and m["trades"] == m["lots"] == 0
            assert m["equity"] == m["opening"] == months["2026-08"]["equity"] and m["pnl"] == 0
            continue
        assert m["check"] == {"realized": 0, "fees": 0, "flows": 0, "open_equity": 0}
        # 账户盈亏 = 期末权益 − 期初权益 − 净入金 = 净盈亏 − 行情费
        assert m["pnl"] == pytest.approx(m["net"] - m["data_fees"] + m["other_flows"], abs=0.01)
    keys = list(months)
    for before, after in zip(keys, keys[1:]):
        assert months[after]["opening"] == months[before]["equity"] or months[before]["equity"] is None
    assert months["2026-10"]["opening"] == months["2026-08"]["equity"]
    assert data["warnings"] == []
    assert sum(m["net"] for m in data["months"]) == pytest.approx(sum(t["net"] for t in data["trades"]), abs=0.05)
    assert len(data["fills"]) == len(book.fills) and data["open_trades"] == []
    assert all(f[9].endswith("_MonthlyStatement.pdf") and f[10] >= 1 for f in data["fills"])
    assert sum(t["overnight"] for t in data["trades"]) == 2
    assert [c["root"] for c in data["contracts"]] == ["ES", "MCL", "MES", "MGC", "MNQ"]


def test_trades_carry_futures_columns(data):
    """每笔交易：点数 = 每手价差，跳数 = 点数 ÷ 最小变动价位；毛盈亏 − 交易费用 = 净盈亏；当天第几笔从 1 数。"""
    for t in data["trades"]:
        spec = next(c for c in data["contracts"] if c["root"] == t["root"])
        assert t["net"] == pytest.approx(t["gross"] - t["fees"], abs=0.01)
        assert t["ticks"] == pytest.approx(t["points"] / spec["tick"], abs=0.01)
        assert t["order"] >= 1 and t["peak"] >= t["quantity"] / 2
    orders = Counter(t["entry_date"] for t in data["trades"])
    day, n = orders.most_common(1)[0]
    assert sorted(t["order"] for t in data["trades"] if t["entry_date"] == day) == list(range(1, n + 1))


def test_stats_follow_the_filters(data):
    everything = futures.stats(data)
    s = everything["summary"]
    assert s["count"] == len(data["trades"]) and s["net"] == pytest.approx(sum(t["net"] for t in data["trades"]), abs=0.01)
    assert everything["curve"][-1][2] == pytest.approx(s["net"], abs=0.01)
    assert s["max_drawdown"] <= 0 and s["wins"] + s["losses"] <= s["count"]
    assert sum(g["count"] for g in everything["products"]) == s["count"]
    assert sum(g["count"] for g in everything["holds"]) == s["count"] and len(everything["holds"]) == 2
    assert [g["label"] for g in everything["directions"]] == ["做多", "做空"]
    mes = futures.stats(data, root="MES")
    [p] = mes["products"]
    # MES 每边 0.62，每手往返 1.24；每跳 1.25 美元：保本要 0.99 跳
    assert (p["tick_value"], p["fee_per_lot"], p["breakeven_ticks"]) == (1.25, 1.24, 0.99)
    short = futures.stats(data, start="2026-10-01", end="2026-10-31", direction="short")
    assert {t["direction"] for t in data["trades"] if "2026-10" in t["exit_date"]} >= {"short"}
    assert short["summary"]["count"] == sum(1 for t in data["trades"]
                                            if t["exit_date"][:7] == "2026-10" and t["direction"] == "short")


def test_period_summary_for_chat(data):
    s = futures.period_summary(data, "2026-06-01", "2026-06-30", "MES")
    june = [t for t in data["trades"] if t["exit_date"][:7] == "2026-06" and t["root"] == "MES"]
    assert s["count"] == len(june) and s["net"] == pytest.approx(sum(t["net"] for t in june), abs=0.01)
    best = max(june, key=lambda t: t["net"])
    assert s["largest_win"] == {"id": best["id"], "label": best["symbol"], "pnl": best["net"], "nav": None,
                                "exit_date": best["exit_date"]}  # 和嘉信那条一个样子，卡片照样画
    assert futures.period_summary(data, "2026-06-01", "2026-06-30", june[0]["symbol"])["count"] >= 1


def test_months_after_the_last_statement_are_not_checked(parsed):
    """月结单只补历史（传一次），以后的成交从别的导出来（CQG Desktop，还没做）：最后一份以后的月份不核对、不提示缺月结单。"""
    from tradeledger.journal.journal import Execution
    from tradeledger.journal.schwab import ParseResult
    later = ParseResult(executions=[
        Execution(date(2026, 12, 2), "MESH27", side, 1, price, 0.62, None, side.title(), "MES Future MAR 27 · CME", n, 5)
        for n, (side, price) in enumerate([("buy", 6200.0), ("sell", 6204.0)], start=1)])
    data = futures.build(parsed[:2] + [("later.csv", later)])
    december = data["months"][-1]
    assert december["month"] == "2026-12" and december["check"] is None and december["net"] == pytest.approx(20 - 1.24)
    assert [m["month"] for m in data["months"] if m["check"] is None] == ["2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
    assert data["warnings"] == []
