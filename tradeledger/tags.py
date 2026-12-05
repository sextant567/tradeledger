"""账户的标签（方案第 28 节，12-05 定的）：写在代码里，库里的账户只存代号（accounts.tags，一个列表）。

两组（12-05 晚上改的，方案第 28 节「标签改成状态和用途」）：
- 状态：常用、归档、待销户，最多一个（单选，都没打的是「一般」）；销户跟着销户日期带出来，不存
- 用途：工资卡、应急金、中转，可以几个；每个都让账本做一件事
另有自动的（看贷款、定投的扣款账户带出来，不能改，也不存）。打了归档、中转的账户在账户表里折到最下面一行，问数时不列
（12-05 以前是 accounts.tucked「折叠」）。只分类、不管事的八个（日常消费、储蓄、养老、教育金、定期、税优、高风险、家人名下）
同一天加了又删了（PG 第 14 版从库里去掉）。hint 只给模型看（改账户的工具里写着），页面上只写名字。
"""

from __future__ import annotations

import json

TAGS: list[dict] = [
    # 状态：最多一个（STATUS）
    {"key": "frequent", "name": "常用", "group": "state", "hint": "每周核对余额；挑账户时排在前面"},
    {"key": "archived", "name": "归档", "group": "state", "hint": "不用了、没销户：账户表收进最后一行，问数时不列"},
    {"key": "to_close", "name": "待销户", "group": "state", "hint": "打算销户：账户表名字后面标出来，列在每周核对最下面"},
    # 用途
    {"key": "salary", "name": "工资卡", "group": "use", "hint": "记收入时默认进这个账户"},
    {"key": "emergency", "name": "应急金", "group": "use", "hint": "现金覆盖月数只算这些；都没打的算内地全部现金"},
    {"key": "transit", "name": "中转", "group": "use", "hint": "钱只是路过（购汇用的内地卡、Wise）：收进最后一行，每周看剩没剩钱"},
]
# 自动的：不存，页面上标出来（看 auto）
AUTO: list[dict] = [
    {"key": "loan_debit", "name": "扣还款", "group": "auto", "hint": "贷款的扣款账户：每周检查下周扣款是否足额"},
    {"key": "dca_debit", "name": "扣定投", "group": "auto", "hint": "定投的扣款账户：每周检查下周扣款是否足额"},
]
KEYS = [t["key"] for t in TAGS]
NAMES = {t["key"]: t["name"] for t in TAGS + AUTO}
STATUS = {"frequent", "archived", "to_close"}  # 最多一个
# 以前能一起打的（12-05 晚上以前待销户可以和常用、归档一起打）留哪个：待销户在前
STATUS_FIRST = ["to_close", "archived", "frequent"]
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
    """存以前：认得的代号、去重、按清单的先后；状态（常用、归档、待销户）最多一个。"""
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
        raise ValueError("常用、归档、待销户只能挑一个")
    return [k for k in KEYS if k in v]


def tidy(v) -> list[str]:
    """以前存的（修改记录里的、第 14 版以前的）按现在的规矩放回去：删掉的标签不要，状态几个的留一个（STATUS_FIRST）。"""
    if isinstance(v, str):
        v = json.loads(v)
    have = [k for k in v or [] if k in KEYS]
    keep = next((k for k in STATUS_FIRST if k in have), None)
    return [k for k in KEYS if k in have and (k not in STATUS or k == keep)]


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
