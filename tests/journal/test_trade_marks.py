"""自动标记（docs/tradezella-replace.md 第 4.7 节）。"""
from tradeledger.journal import trade_marks


def view(id_: str = "A-1", days: int = 5, pnl: float | None = 100.0, quantity: float = 10, **more) -> dict:
    out = {"id": id_, "days": days, "quantity": quantity, "asset": "stock", "streak": 0, "entry_style": "一次建仓", "exit_style": "一次平仓", **more}
    if pnl is not None:
        out["pnl"] = pnl
    return out


def marks(*views: dict, running: dict | None = None) -> list[list[str]]:
    trade_marks.attach(list(views), running or {})
    return [v["marks"] for v in views]


def line(*values: float) -> list[list]:
    return [[f"2026-01-{i + 1:02d}", x] for i, x in enumerate(values)]


def test_flip_from_green_to_red_and_red_to_green():
    assert "由绿转红" in marks(view(pnl=-30.0), running={"A-1": line(50.0, 10.0, -30.0)})[0]
    assert "由红转绿" in marks(view(pnl=30.0), running={"A-1": line(-50.0, -10.0, 30.0)})[0]
    assert not {"由绿转红", "由红转绿"} & set(marks(view(pnl=30.0), running={"A-1": line(50.0, 10.0, 30.0)})[0])


def test_most_of_the_time_underwater_counts_closes_while_held():
    # 平仓那天不算持仓：四个收盘里四个浮亏
    assert "大部分时间浮亏" in marks(view(pnl=30.0), running={"A-1": line(-1.0, -2.0, -3.0, -4.0, 30.0)})[0]
    # 五个里四个，正好八成
    assert "大部分时间浮亏" in marks(view(pnl=30.0), running={"A-1": line(1.0, -2.0, -3.0, -4.0, -5.0, 30.0)})[0]
    assert "大部分时间浮亏" not in marks(view(pnl=30.0), running={"A-1": line(1.0, 2.0, -3.0, -4.0, -5.0, 30.0)})[0]


def test_never_below_cost():
    assert "全程没浮亏" in marks(view(), running={"A-1": line(0.0, 5.0, 100.0)})[0]
    assert "全程没浮亏" not in marks(view(), running={"A-1": line(-1.0, 5.0, 100.0)})[0]


def test_drawdown_bigger_than_the_gain():
    assert "回撤大过盈利" in marks(view(pnl=30.0), running={"A-1": line(-50.0, 30.0)})[0]
    assert "回撤大过盈利" not in marks(view(pnl=30.0), running={"A-1": line(-20.0, 30.0)})[0]
    assert "回撤大过盈利" not in marks(view(pnl=-30.0), running={"A-1": line(-50.0, -30.0)})[0]  # 只看赚钱的单子


def test_gave_back_past_the_average_win():
    """平均盈利 100：浮盈到过 150，收在 50。"""
    trades = [view("W-1", pnl=150.0), view("W-2", pnl=50.0)]
    assert "平均以上回落" in marks(*trades, running={"W-2": line(150.0, 50.0)})[1]
    assert "平均以上回落" not in marks(*trades, running={"W-2": line(90.0, 50.0)})[1]
    assert "平均以上回落" not in marks(*trades, running={"W-1": line(160.0, 150.0)})[0]  # 收在平均以上


def test_held_losers_and_longer_than_average():
    wins = [view(f"W-{i}", days=2, pnl=10.0) for i in range(3)]
    [*_, kept, short] = marks(*wins, view("L-1", days=5, pnl=-10.0), view("L-2", days=3, pnl=-10.0))
    assert "拿着亏的" in kept and "拿着亏的" not in short  # 盈利单平均 2 天，超过两倍才算
    assert "超过平均持仓" in kept and "超过平均持仓" not in marks(*wins)[0]


def test_same_day_round_trips_stay_out_of_the_averages_and_only_get_the_last_three():
    wins = [view(f"W-{i}", days=10, pnl=10.0) for i in range(2)]
    quick = view("Q-1", days=0, pnl=-5.0, streak=-1, entry_style="分批建仓", exit_style="分批平仓")
    [*_, got] = marks(*wins, quick, running={"Q-1": line(50.0, -5.0)})
    assert got == ["连续亏损", "分批进", "分批出"]  # 按收盘的那些、比平均的那些都不看
    # 0 天不进平均：两笔 10 天的还是不超过平均，平均也没被拉低
    assert "超过平均持仓" not in marks(*wins, quick)[0]


def test_losing_streak_needs_this_one_lost_too():
    assert "连续亏损" in marks(view(pnl=-1.0, streak=-1))[0]
    assert "连续亏损" not in marks(view(pnl=1.0, streak=-1))[0]
    assert "连续亏损" not in marks(view(pnl=-1.0, streak=2))[0]


def test_large_size_is_the_top_quarter_within_stocks_or_options():
    stocks = [view(f"S-{i}", quantity=q) for i, q in enumerate([10, 20, 30, 40, 50])]
    assert ["大仓位" in m for m in marks(*stocks)] == [False, False, False, False, True]
    same = [view(f"S-{i}", quantity=10) for i in range(4)]
    assert not any("大仓位" in m for m in marks(*same))  # 都一样大就谈不上大
    option = view("O-1", quantity=5, asset="option")
    assert "大仓位" not in marks(*stocks, option)[-1]  # 只有一笔期权，没得比


def test_open_trades_use_the_latest_close_and_cash_like_gets_nothing():
    held = view(pnl=None, realized=0.0, unrealized=-20.0)
    assert "由绿转红" in marks(held, running={"A-1": line(30.0, -20.0)})[0]
    assert "大部分时间浮亏" in marks(view(pnl=None, realized=0.0, unrealized=-20.0), running={"A-1": line(-30.0, -20.0)})[0]  # 最新这天也算持仓
    no_price = view(pnl=None, realized=-1.0, unrealized=None)  # 现价没取到：不把手续费当成转亏
    assert "由绿转红" not in marks(no_price, running={"A-1": line(30.0, 50.0)})[0]
    cash = view(pnl=-1.0, streak=-1, cash_like=True, entry_style="分批建仓")
    assert marks(cash, running={"A-1": line(-1.0, -1.0)})[0] == []
    # 现金类不进平均
    assert "超过平均持仓" in marks(view("B-1", days=5, pnl=10.0), view("B-2", days=9, pnl=10.0), view("C-1", days=100, pnl=1.0, cash_like=True))[1]


def test_no_daily_closes_only_skips_the_ones_that_need_them():
    assert marks(view(pnl=-10.0, streak=-1))[0] == ["连续亏损"]
