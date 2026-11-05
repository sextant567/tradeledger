import math
from datetime import date

import pytest

from tradeledger.journal import performance as pf

D = date.fromisoformat


def test_dietz_counts_flows_at_midday_and_opening_day_flows_at_the_open():
    assert pf.dietz(1000.0, -500.0, 550.0) == pytest.approx(50 / 750)  # 出金一半权重
    assert pf.dietz(1000.0, 0.0, 1100.0) == pytest.approx(0.1)
    assert pf.dietz(0.0, 100.0, 101.0) == pytest.approx(0.01)  # 开户那天：入金按开盘前到账
    assert pf.dietz(0.0, 0.0, 0.0) is None


def test_dietz_has_no_return_once_the_capital_is_gone():
    """亏到本钱没了：净值指数只能是正数，乘不过这一天。导出没从开户起时最常见（入金不在里面，净值算成负的）。"""
    assert pf.dietz(100.0, 0.0, 1.0) == pytest.approx(-0.99)
    assert pf.dietz(100.0, 0.0, 0.0) is None
    assert pf.dietz(100.0, 0.0, -5000.0) is None
    assert pf.dietz(-5000.0, 0.0, -4000.0) is None  # 前一天就是负的


def test_same_flows_and_money_weighted_return():
    assert pf.same_flows([1.0, 1.1, 1.21], [100.0, 0.0, 50.0], 0, 100.0) == pytest.approx([100.0, 110.0, 171.0])
    assert pf.same_flows([1.0, 1.1, 1.21], [100.0, 0.0, 50.0], 1, 300.0) == pytest.approx([300.0, 380.0])
    # 第 0 天 1000、第 50 天再进 1000、第 100 天值 2100：1000(1+R) + 1000(1+R)^0.5 = 2100
    x = (-1 + math.sqrt(1 + 8.4)) / 2
    assert pf.money_weighted(1000.0, [(50, 1000.0)], 2100.0, 100) == pytest.approx(x * x - 1, abs=1e-9)
    assert pf.money_weighted(1000.0, [], 1100.0, 30) == pytest.approx(0.1, abs=1e-9)
    assert pf.money_weighted(0.0, [(0, 1000.0)], 1100.0, 30) == pytest.approx(0.1, abs=1e-9)  # 从开户算
    assert pf.money_weighted(1000.0, [], 1100.0, 0) is None


def test_riskfree_daily_accrues_calendar_days():
    days = [D("2026-10-09"), D("2026-10-12"), D("2026-10-13")]  # 周五、周一、周二
    assert pf.riskfree_daily(days, [3.65, None, 3.65]) == pytest.approx([0.0, 0.0365 * 3 / 365, 0.0])


def test_sharpe_interval_and_drawdown():
    excess = [0.001 * ((-1) ** i) + 0.0005 for i in range(100)]
    s = pf.sharpe(excess)
    assert s["low"] < s["value"] < s["high"]
    daily = 0.0005 / pf._sd(excess)
    se = math.sqrt((1 + daily * daily / 2) / 100)
    assert s["high"] - s["value"] == pytest.approx(1.959964 * se * math.sqrt(252))
    assert pf.sharpe([0.001] * 30) is None  # 没有波动
    assert pf.max_drawdown([1.0, 1.2, 0.9, 1.3]) == pytest.approx(-25.0)
    assert pf.geometric_excess(44.0, 20.0) == pytest.approx(20.0)
    assert pf.geometric_excess(None, 20.0) is None
