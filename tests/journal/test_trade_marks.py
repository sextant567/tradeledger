"""自动标记（docs/tradezella-replace.md 第 4.7 节）。按每天收盘打的那六种 11-27 删了。"""
from tradeledger.journal import trade_marks


def view(id_: str = "A-1", days: int = 5, pnl: float | None = 100.0, quantity: float = 10, **more) -> dict:
    out = {"id": id_, "days": days, "quantity": quantity, "asset": "stock", "streak": 0, "entry_style": "一次建仓", "exit_style": "一次平仓", **more}
    if pnl is not None:
        out["pnl"] = pnl
    return out


def marks(*views: dict) -> list[list[str]]:
    trade_marks.attach(list(views))
    return [v["marks"] for v in views]


def test_held_losers_and_longer_than_average():
    wins = [view(f"W-{i}", days=2, pnl=10.0) for i in range(3)]
    [*_, kept, short] = marks(*wins, view("L-1", days=5, pnl=-10.0), view("L-2", days=3, pnl=-10.0))
    assert "亏损持有过久" in kept and "亏损持有过久" not in short  # 盈利单平均 2 天，超过两倍才算
    assert "超过平均持仓" in kept and "超过平均持仓" not in marks(*wins)[0]


def test_same_day_round_trips_stay_out_of_the_averages():
    wins = [view(f"W-{i}", days=10, pnl=10.0) for i in range(2)]
    quick = view("Q-1", days=0, pnl=-5.0, streak=-1, entry_style="分批建仓", exit_style="分批平仓")
    [*_, got] = marks(*wins, quick)
    assert got == ["连续亏损", "分批建仓", "分批平仓"]  # 比平均的那些不看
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


def test_open_trades_count_realized_and_floating_and_cash_like_gets_nothing():
    assert "连续亏损" in marks(view(pnl=None, realized=10.0, unrealized=-20.0, streak=-1))[0]
    cash = view(pnl=-1.0, streak=-1, cash_like=True, entry_style="分批建仓")
    assert marks(cash)[0] == []
    # 现金类不进平均
    assert "超过平均持仓" in marks(view("B-1", days=5, pnl=10.0), view("B-2", days=9, pnl=10.0), view("C-1", days=100, pnl=1.0, cash_like=True))[1]

