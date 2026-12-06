"""编的行情和编的嘉信导出：只给测试和检查页面（scripts/demo_data.py）用，不联网。代号有真的（SPY、AMD），价格都是编的。"""
from __future__ import annotations

import json
import random
import zlib
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pandas as pd

from . import market, pipeline, renames, trade_context

START = "2024-01-02"
LEVELS = {"^IRX": 4.4}  # 指数按这个水平上下走
# 编的拆股：账户页签的拆股表要有东西看（1.046 是把公司分拆记成拆股的样子）。实际成交价在这天断开，比例在 Split 列
SPLITS = {"ANET": ("2025-12-01", 2.0), "CRDO": ("2026-02-02", 1.046)}


def bars(symbol: str, end: date | None = None) -> pd.DataFrame:
    """一只的编的日线：同一个代码每次都一样，从 START 到 end（默认今天）每个工作日一根。"""
    index = pd.bdate_range(START, end or date.today())
    rng = np.random.default_rng(zlib.crc32(symbol.encode()))
    moves = rng.normal(0.0006, 0.016, len(index))
    base = LEVELS.get(symbol, 40.0 + zlib.crc32(symbol.encode()) % 160)
    close = base * np.exp(np.cumsum(moves)) if symbol not in LEVELS else base + np.cumsum(moves) * 4 % 6
    spread = close * rng.uniform(0.005, 0.02, len(index))
    open_ = close * (1 + rng.normal(0, 0.004, len(index)))
    high = np.maximum(open_, close) + spread / 2
    low = np.minimum(open_, close) - spread / 2
    df = pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close,
                       "Volume": rng.integers(500_000, 5_000_000, len(index)).astype(float), "Split": 1.0}, index=index)
    if symbol in SPLITS and pd.Timestamp(SPLITS[symbol][0]) in df.index:
        day, ratio = pd.Timestamp(SPLITS[symbol][0]), SPLITS[symbol][1]
        df.loc[df.index < day, ["Open", "High", "Low", "Close"]] *= ratio
        df.loc[day, "Split"] = ratio
    return df


def fetch_prices(symbols: list[str], *, period: str | None = None, start: date | None = None, as_traded: bool = False,
                 fill_empty: bool = True) -> dict[str, pd.DataFrame]:
    """和 market.fetch_prices 一样的样子；期权的代码没有行情（Yahoo 过期就删）。"""
    out = {}
    for symbol in symbols:
        if pipeline.parse_option(symbol) is not None:
            continue
        df = bars(symbol)
        if start is not None:
            df = df[df.index >= pd.Timestamp(start)]
        elif period == "1mo":
            df = df.tail(22)
        out[symbol] = df if as_traded else df.drop(columns=["Split"])
    return out


def fetch_fund(symbol: str, start: date, end: date, name: bool = False) -> dict:
    """和 tradeledger.market.fetch_fund 一样的样子：编的单位净值（同一个代码每次都一样，2 块上下），每月 26 号前后的那个工作日
    暂停申购（扣款明细要看这种样子）。检查页面（TRADELEDGER_FAKE_MARKET）用它，不连天天基金。"""
    close = bars(symbol, end)["Close"]
    close = 2 * (close / close[close.index >= "2026-01-01"].iloc[0]) ** 0.5  # 走势减半，2026 年初是 2 块
    rows = [(d.date(), Decimal(f"{v:.4f}")) for d, v in close.items() if start <= d.date() <= end]
    paused = {d for d, _ in rows if d.day in (26, 27) and not any(x.day == 26 and x.month == d.month and x < d for x, _ in rows)}
    out = {"currency": "CNY", "bars": rows, "status": {d: "暂停申购" if d in paused else "开放申购" for d, _ in rows},
           "price": None, "price_date": None}
    if name:
        out["name"] = "某某纳斯达克100指数(QDII)C"
    return out


class _Ticker:
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.info = {"quoteType": "ETF" if symbol in ("SPY", "QQQ", "SMH", "SGOV", "VOO") else "EQUITY",
                     "shortName": symbol}
        if self.info["quoteType"] == "EQUITY":
            self.info["country"] = {"0700.HK": "China", "0005.HK": "United Kingdom"}.get(symbol, "United States")


def install(setattr_=setattr) -> None:
    """把取行情的都换成编的。测试传 monkeypatch.setattr（测完换回去），scripts/demo_data.py 直接换。"""
    setattr_(market, "fetch_prices", fetch_prices)
    setattr_(pipeline, "fetch_prices", fetch_prices)
    setattr_(renames, "fetch_prices", fetch_prices)
    setattr_(renames, "fetch_symbol_changes", lambda: [])
    setattr_(renames, "search_yahoo", lambda query: [])
    setattr_(trade_context, "yf", SimpleNamespace(Ticker=_Ticker))
    setattr_(trade_context, "PAUSE", 0)


def _row(day: date, action: str, symbol: str, description: str, quantity, price, fees, amount) -> dict:
    money = lambda x: "" if x is None else (f"-${abs(x):,.2f}" if x < 0 else f"${x:,.2f}")  # noqa: E731
    return {"Date": day.strftime("%m/%d/%Y"), "Action": action, "Symbol": symbol, "Description": description,
            "Quantity": "" if quantity is None else f"{quantity:g}", "Price": money(price), "Fees & Comm": money(fees),
            "Amount": money(amount)}


def schwab_export(start: date = date(2025, 3, 3), end: date | None = None, seed: int = 7, trades: int = 90) -> str:
    """编一份嘉信的 JSON 导出：先入金，之后一笔笔股票波段（有加仓、分批卖、做 T），几笔卖出看跌、分红、利息、一次取钱。"""
    end = end or date.today() - timedelta(days=1)
    rng = random.Random(seed)
    symbols = ["AMD", "NVDA", "MU", "AVGO", "CRDO", "TSLA", "META", "SMH", "SOXL", "QQQ", "PLTR", "ANET"]
    days = [d.date() for d in pd.bdate_range(start, end)]
    rows: list[dict] = [_row(days[0], "MoneyLink Transfer", "", "编的入金", None, None, None, 60000.0)]
    cash_in_day = days[1:]
    for _ in range(trades):
        symbol = rng.choice(symbols)
        i = rng.randrange(0, max(1, len(cash_in_day) - 25))
        hold = rng.choice([0, 1, 2, 3, 5, 8, 13, 21])
        frame = bars(symbol)
        open_day, close_day = cash_in_day[i], cash_in_day[min(i + hold, len(cash_in_day) - 1)]
        if pd.Timestamp(open_day) not in frame.index or pd.Timestamp(close_day) not in frame.index:
            continue
        px = lambda d: round(float(frame.loc[pd.Timestamp(d), "Close"]) * (1 + rng.uniform(-0.004, 0.004)), 2)  # noqa: E731
        qty = rng.choice([5, 10, 15, 20, 30, 50])
        name = f"{symbol} 编的公司"
        p0 = px(open_day)
        rows.append(_row(open_day, "Buy", symbol, name, qty, p0, None, -round(qty * p0, 2)))
        added = 0
        if hold >= 3 and rng.random() < 0.3:  # 中途加一次仓
            d = cash_in_day[i + rng.randrange(1, hold)]
            if pd.Timestamp(d) in frame.index:
                added = rng.choice([5, 10])
                p = px(d)
                rows.append(_row(d, "Buy", symbol, name, added, p, None, -round(added * p, 2)))
        total = qty + added
        if hold >= 5 and rng.random() < 0.4:  # 分两次卖
            d = cash_in_day[i + rng.randrange(1, hold)]
            if pd.Timestamp(d) in frame.index:
                part = total // 2
                p = px(d)
                rows.append(_row(d, "Sell", symbol, name, part, p, 0.02, round(part * p - 0.02, 2)))
                total -= part
        p1 = px(close_day)
        rows.append(_row(close_day, "Sell", symbol, name, total, p1, 0.05, round(total * p1 - 0.05, 2)))
    # 卖出看跌：到期作废、平仓各几笔
    for k in range(4):
        i = rng.randrange(0, max(1, len(cash_in_day) - 40))
        sold = cash_in_day[i]
        expiry = sold + timedelta(days=(4 - sold.weekday()) % 7 + 21)
        if expiry >= end:
            continue
        code = f"AMD {expiry:%m/%d/%Y} {100 + 10 * k:.2f} P"
        premium = round(rng.uniform(1.0, 4.0), 2)
        rows.append(_row(sold, "Sell to Open", code, "PUT 编的公司", 1, premium, 0.65, round(premium * 100 - 0.65, 2)))
        rows.append(_row(expiry, "Expired", code, "PUT 编的公司", 1, None, None, None))
    # 跨年分批卖：12 月卖一半、过了年卖完，落袋按卖的那天算
    frame = bars("MU")
    bought, half, rest = date(2025, 11, 17), date(2025, 12, 15), date(2026, 1, 12)
    if end > rest:
        at = lambda d: round(float(frame.loc[pd.Timestamp(d), "Close"]), 2)  # noqa: E731
        rows.append(_row(bought, "Buy", "MU", "MU 编的公司", 40, at(bought), None, -round(40 * at(bought), 2)))
        rows.append(_row(half, "Sell", "MU", "MU 编的公司", 20, at(half), 0.03, round(20 * at(half) - 0.03, 2)))
        rows.append(_row(rest, "Sell", "MU", "MU 编的公司", 20, at(rest), 0.03, round(20 * at(rest) - 0.03, 2)))
    for m in range(0, len(days), 63):  # 一季一次分红（预扣一成）、一月一次利息、两个月一次融资利息
        dividend = round(rng.uniform(5, 40), 2)
        rows.append(_row(days[m], "Qualified Dividend", "SMH", "编的分红", None, None, None, dividend))
        rows.append(_row(days[m], "NRA Tax Adj", "SMH", "编的预扣税", None, None, None, -round(dividend * 0.1, 2)))
    for m in range(0, len(days), 21):
        rows.append(_row(days[m], "Credit Interest", "", "编的利息", None, None, None, round(rng.uniform(1, 9), 2)))
    for m in range(10, len(days), 42):
        rows.append(_row(days[m], "Margin Interest", "", "编的融资利息", None, None, None, -round(rng.uniform(3, 20), 2)))
    rows.append(_row(days[len(days) // 2], "MoneyLink Transfer", "", "编的取钱", None, None, None, -8000.0))
    # 还拿着的：合并持仓、资产类别才看得到（SGOV 是当现金用的短债 ETF）
    for symbol, qty, back in (("AMD", 30, 40), ("SGOV", 100, 60), ("SPY", 12, 30)):
        d = days[max(0, len(days) - back)]
        px = round(float(bars(symbol).loc[pd.Timestamp(d), "Close"]), 2)
        rows.append(_row(d, "Buy", symbol, f"{symbol} 编的", qty, px, None, -round(qty * px, 2)))
    # 汇款配对：编的库里 10-14 到账的 $9,985 对得上这条，10-20 这条流水里没记（scripts/demo_data.py）
    for d, amount in ((date(2026, 10, 14), 9985.0), (date(2026, 10, 20), 500.0)):
        if start <= d <= end:
            rows.append(_row(d, "Wire Funds Received", "", "编的电汇", None, None, None, amount))
    rows.sort(key=lambda r: tuple(reversed(r["Date"].split("/"))), reverse=True)  # 嘉信默认新的在前
    return json.dumps({"FromDate": start.strftime("%m/%d/%Y"), "ToDate": end.strftime("%m/%d/%Y"),
                       "TotalTransactionsAmount": "$0.00", "BrokerageTransactions": rows}, ensure_ascii=False)
