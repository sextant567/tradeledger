"""账户的标签（方案第 28 节，12-05 定的）：写在代码里，库里的账户只存代号（accounts.tags，一个列表）。

三组：状态（常用、归档，最多一个；销户跟着销户日期带出来，不存）、用途（可以几个）、自动的（看贷款、定投的扣款账户带出来，
不能改，也不存）。打了归档、中转的账户在账户表里折到最下面一行，问数时不列（12-05 以前是 accounts.tucked「折叠」）。
"""

from __future__ import annotations

import json

TAGS: list[dict] = [
    {"key": "frequent", "name": "常用", "group": "status",
     "hint": "每周维护时核对余额（嘉信为导入交易记录）；新增流水、更新余额时排在前面"},
    {"key": "archived", "name": "归档", "group": "status",
     "hint": "停用、未销户：账户表收进最后一行，问数时不列出，仍计入资产"},
    {"key": "transit", "name": "中转", "group": "use",
     "hint": "资金过路（购汇用的内地卡、Wise）：收进最后一行；每周检查留存的余额"},
    {"key": "salary", "name": "工资卡", "group": "use",
     "hint": "记录收入时的默认入账账户"},
    {"key": "emergency", "name": "应急金", "group": "use",
     "hint": "现金覆盖月数只计这些账户；都未标记时计内地全部现金"},
    {"key": "to_close", "name": "待销户", "group": "use",
     "hint": "计划销户：列在「本周账户核对」底部，销户后填写销户日期"},
]
# 自动的：不存，页面上标出来（看 auto）
AUTO: list[dict] = [
    {"key": "loan_debit", "name": "扣还款", "group": "auto", "hint": "贷款的扣款账户：每周检查下周扣款是否足额"},
    {"key": "dca_debit", "name": "扣定投", "group": "auto", "hint": "定投的扣款账户：每周检查下周扣款是否足额"},
]
KEYS = [t["key"] for t in TAGS]
NAMES = {t["key"]: t["name"] for t in TAGS + AUTO}
STATUS = {t["key"] for t in TAGS if t["group"] == "status"}
FOLDED = {"archived", "transit"}  # 账户表折到最下面、问数时不列的


def of(a: dict) -> list[str]:
    """账户上存的标签（库里是 jsonb，读出来是列表；以前的修改记录、旧的行可能没有）。"""
    v = a.get("tags")
    if isinstance(v, str):
        v = json.loads(v)
    return [k for k in v or [] if k in NAMES]


def has(a: dict, key: str) -> bool:
    return key in of(a)


def folded(a: dict) -> bool:
    """归档、中转的：账户表折到最下面一行，问数时不列。销户另看 closed_on。"""
    return bool(FOLDED & set(of(a)))


def clean(v) -> list[str]:
    """存以前：认得的代号、去重、按清单的先后；常用和归档只能挑一个。"""
    if v is None:
        return []
    if isinstance(v, str):
        v = json.loads(v)
    if not isinstance(v, list) or not all(isinstance(k, str) for k in v):
        raise ValueError("标签要写成一串代号")
    unknown = [k for k in v if k not in KEYS]
    if unknown:
        raise ValueError(f"没有这些标签：{'、'.join(unknown)}")
    if len(STATUS & set(v)) > 1:
        raise ValueError("常用和归档只能挑一个")
    return [k for k in KEYS if k in v]


def auto(a: dict, data: dict, today) -> list[str]:
    """自动的标签：还没结清的贷款从这里扣、还在扣的定投从这里扣。"""
    from . import calc  # calc 也 import 这里
    out = []
    if any(ln["account_id"] == a["id"] and not ln.get("settled_on") for ln in data["loans"]):
        out.append("loan_debit")
    if any(p["from_account"] == a["id"] and calc.dca_active(p, today) for p in data["dca_plans"]):
        out.append("dca_debit")
    return out


def words(a: dict) -> str:
    """对话里给模型看的：「常用、工资卡」。"""
    return "、".join(NAMES[k] for k in of(a))
