"""嘉信理财（Charles Schwab）网站导出的交易历史，CSV 和 JSON 两种格式的列相同。

股票成交（买入、卖出、卖空、买回、股息再投资）和期权成交（开平仓、到期作废、行权、被指派）给交易日志；
出入金、分红、利息、融资利息、预扣税等有金额的其他记录是资金流水，给账户汇总算现金和收益率。
两者都没有的（比如账户之间成对划转股票的 Journal）计入"跳过"统计。文件里的账号信息不读取、不保存。

期权代码转成 OCC 格式（和 Yahoo 一致），方便拿期权行情。导出时类型要选 All Transactions，
否则不含到期、行权和指派记录，过期的期权会一直显示为持仓。
"""
from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime

from .account import CashFlow
from .journal import Execution, OptionContract

# 嘉信的 Action 列 → 买卖方向
STOCK_ACTIONS = {
    "buy": "buy",
    "sell": "sell",
    "sell short": "sell",
    "buy to cover": "buy",
    "reinvest shares": "buy",
}
OPTION_ACTIONS = {
    "buy to open": "buy",
    "sell to close": "sell",
    "sell to open": "sell",
    "buy to close": "buy",
}
# 期权到期作废、行权、被指派：期权按 0 价平仓
OPTION_CLOSE_ACTIONS = {"expired", "exchange or exercise", "assigned"}
# 标准期权一张对应 100 股
OPTION_MULTIPLIER = 100.0
# 嘉信的期权代码形如 "NVDA 11/21/2026 220.00 C"
OPTION_SYMBOL = re.compile(r"(?P<underlying>\S+) (?P<expiry>\d{1,2}/\d{1,2}/\d{4}) (?P<strike>[\d.]+) (?P<right>[CP])")
DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}")
COLUMNS = {
    "date": ("date",),
    "action": ("action",),
    "symbol": ("symbol",),
    "description": ("description",),
    "quantity": ("quantity",),
    "price": ("price",),
    "fees": ("fees",),
    "amount": ("amount",),
}


@dataclass
class ParseResult:
    executions: list[Execution] = field(default_factory=list)
    cash_flows: list[CashFlow] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)  # 跳过的行：Action → 行数
    coverage: tuple[date, date] | None = None  # 导出的起止日期，只有 JSON 有（FromDate、ToDate）
    warnings: list[str] = field(default_factory=list)
    statement: dict | None = None  # 结单里另外的数：月末权益、经纪商的平仓盈亏、费用明细……（期货的月结单才有，amp.py）


def clean_file(name: str, text: str) -> str:
    """去掉账号信息，只留交易记录再存进库（账本不存完整账号）：JSON 只留起止日期和 BrokerageTransactions，CSV 从表头那行起。
    不是这家的格式抛 ValueError。"""
    if name.lower().endswith(".json"):
        try:
            data = json.loads(text.lstrip("\ufeff"))
        except ValueError:
            data = None
        if not isinstance(data, dict) or not isinstance(data.get("BrokerageTransactions"), list):
            raise ValueError("没找到 BrokerageTransactions，看起来不是嘉信导出的交易历史 JSON")
        kept = {k: data[k] for k in ("FromDate", "ToDate", "BrokerageTransactions") if k in data}
        return json.dumps(kept, ensure_ascii=False)
    lines = text.lstrip("\ufeff").splitlines()
    for i, line in enumerate(lines):
        row = next(csv.reader([line]), [])
        if {"date", "action"} <= {c.strip().lower() for c in row}:
            return "\n".join(lines[i:])
    raise ValueError("没找到包含 Date 和 Action 的表头，看起来不是嘉信导出的交易历史 CSV")


def parse_file(name: str, text: str) -> ParseResult:
    """按扩展名选格式：.json 是交易历史页面的 JSON 导出，其余按 CSV 解析。"""
    return parse_json(text) if name.lower().endswith(".json") else parse_csv(text)


def parse_csv(text: str) -> ParseResult:
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    header_at = next((i for i, row in enumerate(rows) if {"date", "action"} <= {c.strip().lower() for c in row}), None)
    if header_at is None:
        raise ValueError("没找到包含 Date 和 Action 的表头，看起来不是嘉信导出的交易历史 CSV")
    return _parse_rows(rows[header_at], rows[header_at + 1:])


def parse_json(text: str) -> ParseResult:
    """{"FromDate": ..., "ToDate": ..., "BrokerageTransactions": [{"Date": ..., "Action": ..., ...}]}，
    每条记录的键就是 CSV 的列名；FromDate、ToDate 是导出时选的时间范围，用来检查几份导出之间有没有缺口。"""
    try:
        data = json.loads(text.lstrip("\ufeff"))
        records = data.get("BrokerageTransactions")
    except (ValueError, AttributeError):
        records = None
    if not isinstance(records, list):
        raise ValueError("没找到 BrokerageTransactions，看起来不是嘉信导出的交易历史 JSON")
    header = list(records[0]) if records else list(COLUMNS)
    result = _parse_rows(header, [[str(record.get(key) or "") for key in header] for record in records])
    start, end = parse_date(str(data.get("FromDate") or "")), parse_date(str(data.get("ToDate") or ""))
    if start and end:
        result.coverage = (start, end)
    return result


def _parse_rows(header: list[str], rows: list[list[str]]) -> ParseResult:
    header = [c.strip().lower() for c in header]
    index = {name: next((i for i, h in enumerate(header) if h.startswith(prefixes)), None)
             for name, prefixes in COLUMNS.items()}

    def cell(row: list[str], name: str) -> str:
        i = index[name]
        return row[i].strip() if i is not None and i < len(row) else ""

    parsed = []  # (行号, 日期, 行)
    for position, row in enumerate(rows):
        day = parse_date(cell(row, "date"))
        if day is not None:  # 末尾的 "Transactions Total" 汇总行等没有日期
            parsed.append((position, day, row))

    # 嘉信默认新的在前；同一天的成交按文件顺序推断先后，所以先判断文件是倒序还是正序。整份只有一天时首末行日期一样、
    # 看不出来，按嘉信默认的新的在前：当成正序会把这一天的先后整个反过来，当天进出的交易就配错了
    newest_first = not parsed or parsed[0][1] >= parsed[-1][1]
    result = ParseResult()
    journaled: Counter = Counter()  # 账户之间划转的股票：(日期, 代码) → 净股数，成对出现时为 0
    for position, day, row in parsed:
        action = cell(row, "action")
        symbol = cell(row, "symbol").upper()
        quantity, price = parse_money(cell(row, "quantity")), parse_money(cell(row, "price"))
        amount = parse_money(cell(row, "amount"))
        option = parse_option_symbol(symbol)
        side, multiplier = classify(action.lower(), option is not None, amount)
        if side is None and amount:
            flow = CashFlow(day, action, amount, symbol, cell(row, "description"))
            result.cash_flows.append(flow)
            if flow.kind == "other":
                result.warnings.append(f"{day} {symbol or ''} 有无法识别的资金记录（{action}），已按收益计入账户盈亏；"
                                       "如为收购的现金对价、零股折现等公司行动，持仓股数未随之调整，需自行核对")
            continue
        if side == "close":
            price = 0.0
        if side is None or not symbol or not quantity or price is None or (price <= 0 and side != "close"):
            result.skipped[action or "（空）"] += 1
            if action.lower() == "journal" and symbol and quantity:
                journaled[(day, symbol)] += quantity
            elif "split" in action.lower():
                result.warnings.append(f"{day} {symbol} 导出中有拆股记录（{action}），未采用该行，股数按日线的拆股比例调整，"
                                       "需自行核对")
            elif side is None and symbol and quantity:
                # 分拆、换股合并、证券转入转出这类：股数变了，没有成交价，跳过以后持仓就对不上了
                result.warnings.append(f"{day} {symbol} 有「{action}」记录（{quantity:g} 股），未处理，"
                                       "持仓股数、账户净值和该股票的交易记录可能不准确，需自行核对")
            continue
        result.executions.append(Execution(
            trade_date=day,
            symbol=option.symbol if option else symbol,
            side=side,
            quantity=abs(quantity),
            price=price,
            fees=abs(parse_money(cell(row, "fees")) or 0.0),
            amount=amount,
            action=action,
            description=cell(row, "description"),
            sequence=-position if newest_first else position,
            multiplier=multiplier,
        ))
    for (day, symbol), shares in sorted(journaled.items()):
        if abs(shares) > 1e-9:
            result.warnings.append(f"{day} {symbol} 有 {shares:+g} 股从其他账户转入或转出（Journal），未计入账户净值")
    return result


def classify(action: str, is_option: bool, amount: float | None) -> tuple[str | None, float]:
    """一行记录 → (方向, 合约乘数)。方向为 None 表示不是成交，跳过。"""
    if is_option:
        if action in OPTION_ACTIONS:
            return OPTION_ACTIONS[action], OPTION_MULTIPLIER
        return ("close" if action in OPTION_CLOSE_ACTIONS else None), OPTION_MULTIPLIER
    if action in STOCK_ACTIONS:
        return STOCK_ACTIONS[action], 1.0
    if action in OPTION_CLOSE_ACTIONS and amount:
        # 行权或指派得到 / 交出的股票：付钱是买入，收钱是卖出
        return ("buy" if amount < 0 else "sell"), 1.0
    return None, 1.0


def parse_option_symbol(symbol: str) -> OptionContract | None:
    """"NVDA 11/21/2026 220.00 C" → 期权合约；股票代码返回 None。"""
    found = OPTION_SYMBOL.fullmatch(symbol.strip())
    if not found:
        return None
    return OptionContract(found["underlying"], datetime.strptime(found["expiry"], "%m/%d/%Y").date(),
                          found["right"], float(found["strike"]))


def parse_date(text: str) -> date | None:
    """"10/17/2026"，或者 "10/18/2026 as of 10/17/2026"（取 as of 后面的实际日期）。"""
    found = DATE.findall(text)
    if not found:
        return None
    chosen = found[1] if "as of" in text.lower() and len(found) > 1 else found[0]
    return datetime.strptime(chosen, "%m/%d/%Y").date()


def parse_money(text: str) -> float | None:
    """"$1,234.56"、"-$1,234.56"、"($1,234.56)"、"1,000" → 数字；空串 → None。"""
    value = text.strip().replace("$", "").replace(",", "")
    if not value:
        return None
    negative = value.startswith("(") and value.endswith(")")
    try:
        number = float(value.strip("()"))
    except ValueError:
        return None
    return -number if negative else number
