"""日线下载：Yahoo 最新一天只给成交量时补上的那根。数都是编的，不联网。带拆股比例的那种见 test_store.py。"""
from datetime import datetime

import pandas as pd

from tradeledger.journal import market
from tradeledger.journal.trading_calendar import last_closed_session


def test_adjusted_prices_are_filled_too_and_have_no_split_column(monkeypatch):
    last = pd.Timestamp(last_closed_session(datetime.now(market.NEW_YORK)))
    days = pd.bdate_range(end=last, periods=5)
    raw = pd.DataFrame({"Open": 10.0, "High": 11.0, "Low": 9.0, "Close": 10.0, "Volume": 100.0}, index=days)
    raw.loc[last, ["Open", "High", "Low", "Close"]] = float("nan")
    raw.columns = pd.MultiIndex.from_product([["ABC"], raw.columns])
    monkeypatch.setattr(market.yf, "download", lambda chunk, **kw: raw)
    monkeypatch.setattr(market, "fill_bar", lambda symbol, day, volume=None: pd.DataFrame(
        {"Open": [5.0], "High": [6.0], "Low": [4.0], "Close": [5.0], "Volume": [100.0]}, index=pd.DatetimeIndex([pd.Timestamp(day)])))
    got = market.fetch_prices(["ABC"])["ABC"]
    assert got.loc[last, "Close"] == 5.0 and market.SPLIT_COLUMN not in got
