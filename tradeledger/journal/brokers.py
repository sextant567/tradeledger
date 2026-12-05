"""哪家券商的导出能导入（按账户的机构 accounts.institution）。

每家一条：怎么解析（parse）、怎么去掉账号（clean）、净值从记录倒推（records_equity）还是要另算、交易页用哪一套（kind）。
AMP 以后传 CQG Desktop 导出的成交，格式还没人看过，解析留到拿到有成交的样本以后；以前的成交和出入金 12-05 用月结单的 PDF
一次补上（scripts/import_amp.py 存进 journal_files，parse 读的是存着的字，出入金和华美的汇款配对），网页、飞书不收（upload）。期货每日结算加保证金，净值不按
account.py 从开户起倒推，权益一直在账本里照月结单填（方案第 5 节「期货」），日历也要换（夜盘跨午夜，交易日划分和 XNYS 不同）。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from . import amp, schwab
from .schwab import ParseResult


@dataclass(frozen=True)
class Broker:
    name: str
    parse: Callable[[str, str], ParseResult] | None  # (文件名, 文本) → 解析结果；不是这家的格式抛 ValueError
    clean: Callable[[str, str], str] | None = None   # 去掉账号那几行，只留交易记录
    records_equity: bool = True                      # 净值从开户起的记录倒推（account.py）
    kind: str = "stocks"                             # futures：交易页换成期货的页签（futures.py）
    upload: bool = True                              # 网页「导入交易记录」、飞书能传


BROKERS: dict[str, Broker] = {
    "schwab": Broker("嘉信", schwab.parse_file, schwab.clean_file),
    "amp": Broker("AMP", amp.parse_file, records_equity=False, kind="futures", upload=False),
}


def of(account: dict) -> Broker | None:
    return BROKERS.get(account.get("institution") or "")
