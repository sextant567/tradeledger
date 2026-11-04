import math
from datetime import date

import pandas as pd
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


def test_mix_index_needs_a_price_on_the_first_day():
    days = [D("2026-10-12"), D("2026-10-13")]
    late = pd.Series([10.0], index=pd.DatetimeIndex(["2026-10-13"]))
    assert pf.mix_index({"NEW": late}, {"NEW": 1.0}, days) == (None, [])
    assert pf.mix_index({}, {"SPY": 1.0}, days) == (None, [])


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


def test_relative_recovers_a_known_beta_and_alpha():
    bench = [0.01 * math.sin(i) for i in range(60)]
    account = [0.0002 + 2 * b for b in bench]
    rel = pf.relative(account, bench, [0.0] * 60)
    assert rel["beta"] == pytest.approx(2.0) and rel["alpha_bp"] == pytest.approx(2.0)
    assert rel["correlation"] == pytest.approx(1.0) and rel["alpha_annual"] is None  # 不满一年不年化
    assert rel["tracking_error"] == pytest.approx(pf._sd([a - b for a, b in zip(account, bench)]) * math.sqrt(252) * 100)
    up = [(a, b) for a, b in zip(account, bench) if b > 0]
    expected = pf._geo_mean([a for a, _ in up]) / pf._geo_mean([b for _, b in up]) * 100
    assert rel["up_capture"] == pytest.approx(expected) and rel["up_capture"] > 200
    assert pf.relative(account[:10], bench[:10], [0.0] * 10) is None  # 不到 20 天
    assert pf.relative([None] * 30, bench[:30], [0.0] * 30) is None


def test_capture_has_no_value_when_a_day_lost_everything():
    """几何平均遇到 -100% 及以下的一天没有定义：那一边的捕获没有数，别的照算，不能整个重算都崩（math domain error）。"""
    bench = [0.01 * math.sin(i + 1) for i in range(60)]
    account = [2 * b for b in bench]
    down = next(i for i, b in enumerate(bench) if b < 0)
    for lost in (-1.0, -3.0):
        account[down] = lost
        rel = pf.relative(account, bench, [0.0] * 60)
        assert rel["down_capture"] is None and rel["up_capture"] == pytest.approx(200, rel=0.01)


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
