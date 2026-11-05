"""日线下载：Yahoo 最新一天只给成交量时补上的那根。数都是编的，不联网。"""
from datetime import datetime

import pandas as pd
import pytest

from tradeledger.journal import market, store
from tradeledger.journal.trading_calendar import last_closed_session


@pytest.fixture
def empty_last_bar(monkeypatch):
    """下载到的日线最后一天（最近一个已收盘的交易日）只有成交量；那天的拆股比例由测试给。"""
    def make(ratio: float) -> pd.Timestamp:
        last = pd.Timestamp(last_closed_session(datetime.now(market.NEW_YORK)))
        days = pd.bdate_range(end=last, periods=5)
        raw = pd.DataFrame({"Open": 10.0, "High": 11.0, "Low": 9.0, "Close": 10.0, "Adj Close": 10.0, "Volume": 100.0,
                            "Dividends": 0.0, "Stock Splits": 0.0}, index=days)
        raw.loc[last, ["Open", "High", "Low", "Close", "Adj Close"]] = float("nan")
        raw.loc[last, "Stock Splits"] = ratio
        raw.columns = pd.MultiIndex.from_product([["ABC"], raw.columns])
        monkeypatch.setattr(market.yf, "download", lambda chunk, **kw: raw)
        monkeypatch.setattr(market, "fill_bar", lambda symbol, day, volume=None: pd.DataFrame(
            {"Open": [5.0], "High": [6.0], "Low": [4.0], "Close": [5.0], "Volume": [100.0]}, index=pd.DatetimeIndex([pd.Timestamp(day)])))
        return last
    return make


def test_filled_bar_can_be_stored(db, empty_last_bar):
    """补上的那根也有拆股比例：这一列库里不许空，缺了整次重算都崩（11-04 碰到）。"""
    last = empty_last_bar(0.0)
    got = market.fetch_prices(["ABC"], as_traded=True)["ABC"]
    assert got.loc[last, "Close"] == 5.0 and got.loc[last, market.SPLIT_COLUMN] == 1.0
    cache = store.BarCache(db)
    cache.save("ABC", got)
    assert cache.load("ABC").loc[last, market.SPLIT_COLUMN] == 1.0


def test_filled_bar_keeps_the_split_of_that_day(db, empty_last_bar):
    """补的那天正好拆股：比例用空日线那行的，不能当成没拆。"""
    last = empty_last_bar(2.0)
    got = market.fetch_prices(["ABC"], as_traded=True)["ABC"]
    assert got.loc[last, market.SPLIT_COLUMN] == 2.0
    assert market.split_events(got) == [(last.date(), 2.0)]
    store.BarCache(db).save("ABC", got)


def test_adjusted_prices_have_no_split_column(empty_last_bar):
    last = empty_last_bar(0.0)
    got = market.fetch_prices(["ABC"])["ABC"]
    assert got.loc[last, "Close"] == 5.0 and market.SPLIT_COLUMN not in got
