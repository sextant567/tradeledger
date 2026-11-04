"""哪家券商的导出能导入（按账户的机构 accounts.institution）。

每家一条：怎么解析（parse）、怎么去掉账号（clean）、净值从记录倒推（records_equity）还是要另算。AMP 的导出格式还没人看过，
解析留到拿到样本以后；期货每日结算加保证金，净值不能按 account.py 从开户起倒推，到时候从结算单取权益，日历也要换
（夜盘跨午夜，交易日划分和 XNYS 不同）。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from . import schwab
from .schwab import ParseResult


@dataclass(frozen=True)
class Broker:
    name: str
    parse: Callable[[str, str], ParseResult] | None  # (文件名, 文本) → 解析结果；不是这家的格式抛 ValueError
    clean: Callable[[str, str], str] | None = None   # 去掉账号那几行，只留交易记录
    records_equity: bool = True                      # 净值从开户起的记录倒推（account.py）


BROKERS: dict[str, Broker] = {
    "schwab": Broker("嘉信", schwab.parse_file, schwab.clean_file),
    "amp": Broker("AMP", None, records_equity=False),
}


def of(account: dict) -> Broker | None:
    return BROKERS.get(account.get("institution") or "")
