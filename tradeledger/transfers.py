"""汇款配对（方案第 22 节）：汇到导入账户的流水和券商记录的入金一条对一条，代替只比累计数。

金额一样、日期最近的自动配上；配不上的、有两个一样近的留给人点（手动配的存在 transfer_links）。两个导入账户之间转账两边都是券商记录，
互相配。开始用账本以前（journal_check_from）券商之间来回转的钱没记成流水，不拿来对；比券商记录新的流水（还没导入）也不算没对上。
"""

from __future__ import annotations

from datetime import date

from .calc import D, arrival_day, day, move_kind
from .journal.account import flow_kind


def _flows(data: dict, since: date) -> list[dict]:
    out = []
    for f in data.get("cash_flows") or []:
        amount = D(f["amount"])
        if flow_kind(f["action"], float(amount)) in ("deposit", "withdrawal") and day(f["flow_date"]) >= since:
            out.append({"account_id": f["account_id"], "id": f["id"], "date": day(f["flow_date"]), "amount": amount,
                        "description": f.get("description") or f["action"]})
    return out


def _legs(data: dict, accounts: dict, imported: set[int], since: date, covered: dict[int, str]) -> list[dict]:
    """一条流水在导入账户那头的一笔：转进去的按到账那天、到账金额，转出来的按流水那天、付出金额。"""
    out = []
    for m in data["moves"]:
        if m.get("is_opening"):
            continue
        for aid, sign, key, cur in ((m["to_account"], 1, "to_amount", m["to_currency"]), (m["from_account"], -1, "from_amount", m["from_currency"])):
            if aid not in imported or m["from_account"] == m["to_account"]:
                continue
            d = arrival_day(m, move_kind(m, accounts)) if sign > 0 else day(m["on_date"])
            if d is None or d < since or d.isoformat() > covered.get(aid, ""):  # 还在路上、开始用账本以前、比导入的记录新的
                continue
            out.append({"move_id": m["id"], "account_id": aid, "date": d, "amount": sign * D(m[key]), "currency": cur,
                        "note": m.get("note"), "other": m["from_account"] if sign > 0 else m["to_account"]})
    return sorted(out, key=lambda x: (x["date"], x["move_id"]))


def _nearest(candidates: list[dict], d: date) -> dict | None:
    """日期最近的一条；有两条一样近的不替人挑。"""
    if not candidates:
        return None
    ranked = sorted(candidates, key=lambda f: abs((f["date"] - d).days))
    if len(ranked) > 1 and abs((ranked[0]["date"] - d).days) == abs((ranked[1]["date"] - d).days):
        return None
    return ranked[0]


def reconcile(data: dict) -> dict:
    """配好的和没配上的。没有导入过、还没定从哪天算（journal_check_from）的什么都不对。"""
    empty = {"pairs": [], "open_moves": [], "open_flows": []}
    start = (data.get("settings") or {}).get("journal_check_from")
    covered = data.get("journal_record_days") or {}
    if not start or not covered:
        return empty
    since = day(start)
    accounts = {a["id"]: a for a in data["accounts"]}
    flows = _flows(data, since)
    legs = _legs(data, accounts, set(covered), since, covered)
    free = {(f["account_id"], f["id"]): f for f in flows}
    pairs = []
    open_legs = []

    def take(account_id, flow_id):
        return free.pop((account_id, flow_id), None)

    # 手动配的先算
    linked_moves = set()
    for link in data.get("transfer_links") or []:
        take(link["account_id"], link["flow_id"])
        if link.get("other_flow_id"):
            take(link["other_account_id"], link["other_flow_id"])
        if link.get("move_id"):
            linked_moves.add((link["move_id"], link["account_id"]))
        pairs.append({**{k: link[k] for k in ("id", "version", "move_id", "account_id", "flow_id", "other_account_id", "other_flow_id")}, "manual": True})
    # 两个导入账户之间：一边转出、一边转入，同一天、金额一样
    for f in [x for x in flows if x["amount"] < 0 and (x["account_id"], x["id"]) in free]:
        mirror = [g for g in free.values() if g["account_id"] != f["account_id"] and g["amount"] == -f["amount"] and g["date"] == f["date"]]
        if len(mirror) == 1:
            take(f["account_id"], f["id"])
            take(mirror[0]["account_id"], mirror[0]["id"])
            pairs.append({"move_id": None, "account_id": f["account_id"], "flow_id": f["id"], "other_account_id": mirror[0]["account_id"],
                          "other_flow_id": mirror[0]["id"], "manual": False})
    # 流水对券商记录
    for leg in legs:
        if (leg["move_id"], leg["account_id"]) in linked_moves:
            continue
        same = [f for f in free.values() if f["account_id"] == leg["account_id"] and f["amount"] == leg["amount"]]
        got = _nearest(same, leg["date"])
        if got:
            take(got["account_id"], got["id"])
            pairs.append({"move_id": leg["move_id"], "account_id": leg["account_id"], "flow_id": got["id"], "manual": False})
        else:
            open_legs.append(leg)
    left = sorted(free.values(), key=lambda f: f["date"])
    name = lambda aid: accounts[aid]["name"] if aid in accounts else "外部"  # noqa: E731
    return {
        "pairs": pairs,
        "open_moves": [{**leg, "account": name(leg["account_id"]), "other": name(leg["other"]),
                        "candidates": [f for f in left if f["account_id"] == leg["account_id"] and (f["amount"] > 0) == (leg["amount"] > 0)]}
                       for leg in open_legs],
        "open_flows": [{**f, "account": name(f["account_id"])} for f in left],
    }


def add_to_summary(s: dict, data: dict) -> dict:
    """流水页列出没对上的；提醒只写一条（记账维护的，kind 是 upkeep，calc.build_alerts）。"""
    r = reconcile(data)
    s["transfers"] = r
    moves, flows = len(r["open_moves"]), len(r["open_flows"])
    if moves or flows:
        parts = [f"{moves} 笔流水未匹配券商出入金" if moves else "", f"{flows} 笔券商出入金未记流水" if flows else ""]
        s["alerts"] = [*s["alerts"], {"level": "warn", "kind": "upkeep", "tab": "moves", "text": "，".join(x for x in parts if x)}]
    return s

