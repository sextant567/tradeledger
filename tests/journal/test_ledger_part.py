"""账本的每月拆投资涨跌（方案第 22 节）：导入账户的明细从交易日志来，几项加起来等于投资涨跌。数都是编的。"""
from datetime import date

import pytest

from tradeledger import db as ledger_db, monthly
from tradeledger.journal import fake_market, pipeline, store

TODAY = date.today()


@pytest.fixture
def imported(db, account, monkeypatch):
    fake_market.install(monkeypatch.setattr)
    pipeline.add_file(db, account, "编的.json", fake_market.schwab_export())
    assert pipeline.update_journal(db, account)["sync"]["synced"]
    return db


def report(conn, base="CNY"):
    return monthly.build_monthly(ledger_db.load_all(conn), TODAY, base)


def rows_of(report_, account):
    return [(m, next((r for r in m["accounts"] if r["account_id"] == account and r["currency"] == "USD"), None))
            for m in report_["months"]]


def parts(d):
    return sum(d[k] for k in monthly.INVEST_PARTS)


@pytest.mark.parametrize("base", ["CNY", "USD", "HKD"])
def test_parts_add_up_to_the_invest_component(imported, base):
    for m in report(imported, base)["months"]:
        d = m["invest_detail"]
        assert abs(parts(d) - m["components"]["invest"]) < 1e-9, m["month"]
        assert abs(d["price_realized"] + d["price_unrealized"] - d["price"]) < 1e-9, m["month"]
        assert abs(sum(m["components"].values()) - m["change"]) < 1e-9, m["month"]


def test_every_day_of_a_month_adds_up_to_its_invest_change(imported, account):
    """投资涨跌是净值算的，每天按代码的盈亏加收入是另一条路算的，两边比到分。"""
    days = store.load_part(imported, account, "ledger", store.load_journal(imported, account)["built_at"])["days"]
    compared = 0
    for m, row in rows_of(report(imported, "USD"), account):
        if row is None:
            continue
        lo, hi = row["from_day"].isoformat(), m["to"].isoformat()
        total = sum(sum(x[1] for x in d["moves"]) + sum(x[2] for x in d["income"]) for d in days if lo < d["date"] <= hi)
        assert round(float(row["residual_invest"]), 2) == round(total, 2), m["month"]
        compared += 1
    assert compared > 12


def test_each_kind_of_income_lands_in_its_own_part(imported, account):
    flows = store.cash_flows(imported, account)
    total = {k: sum(f.amount for f in flows if f.kind == k) for k in ("dividend", "interest", "margin_interest", "tax")}
    assert total["tax"] < 0 and total["margin_interest"] < 0 and total["dividend"] > 0
    months = report(imported, "USD")["months"]
    # 第一天的不算：开始那天的数是新记的
    first = min(f.flow_date for f in flows)
    on_first = {k: sum(f.amount for f in flows if f.kind == k and f.flow_date == first) for k in total}
    for k, v in total.items():
        got = sum(float(m["invest_detail"][k]) for m in months)
        assert round(got, 2) == round(v - on_first[k], 2), k
    assert sum(float(m["invest_detail"]["fees"]) for m in months) < 0


def test_a_position_sold_across_a_new_year_books_each_half_in_its_own_month(imported, account):
    """12 月卖一半、1 月卖完：落袋按卖的那天算，不是整笔算在最后平仓那天。"""
    executions = pipeline.load_executions(imported, account)
    only_mu = [e for e in executions if e.symbol == "MU" and e.trade_date >= date(2025, 11, 17) and e.trade_date <= date(2026, 1, 12)
               and e.quantity in (40, 20)]
    assert only_mu
    ledger = pipeline.ledger_part(only_mu, {})
    realized = {d["date"]: d["realized"] for d in ledger["days"]}
    assert set(realized) >= {"2025-12-15", "2026-01-12"}
    assert realized["2025-12-15"] != 0 and realized["2026-01-12"] != 0
    # 卖出那天的手续费单算，落袋里不含
    assert {d["date"]: d["fees"] for d in ledger["days"]}["2025-12-15"] == 0.03


def test_not_split_when_the_equity_is_not_from_the_journal(imported, account):
    """那段的净值不是交易日志算的（比如手填的），明细和净值不是一回事，不拆，整块写没记的。"""
    imported.execute("UPDATE polaris_reads SET source = 'manual'")
    imported.commit()
    for m in report(imported, "USD")["months"]:
        d = m["invest_detail"]
        assert d["price"] == 0 and d["dividend"] == 0
        assert abs(parts(d) - m["components"]["invest"]) < 1e-9


def test_not_split_before_the_first_rebuild(imported, account):
    """上线后还没重算过的账户没有这份明细：投资涨跌照旧，不拆。"""
    imported.execute("DELETE FROM journal_cache WHERE part = 'ledger'")
    imported.commit()
    months = report(imported, "USD")["months"]
    assert any(m["invest_detail"]["unrecorded"] for m in months)
    assert all(m["invest_detail"]["price"] == 0 for m in months)
