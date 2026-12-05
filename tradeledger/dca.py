"""每个交易日扣的定投（方案第 7 节）：到了扣款日自动记一条流水，不用点「已扣」。

从计划开始到今天的每个扣款日（交易日看 calc.TradingDays），去掉标了「没扣」的：库里没有的记上，金额、扣款账户
用计划现在的；库里有、却不再是扣款日的，没改过的（版本还是 1）删掉——后来取到了放假安排、上证指数那天其实没开盘、
计划的开始暂停结束改了，都这样对上。单改过金额的那天留着；标了「没扣」的改没改过都删。

自动记、自动删的不进修改记录（一个交易日一条，会把修改记录挤满）；标「没扣」、改计划进。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from . import calc, db


def sync(conn: db.Connection, today: date, data: dict | None = None) -> int:
    """记上、删掉了几条。打开页面（GET /api/summary、/api/monthly）和改计划、标没扣时跑。data 是刚读的 load_all（没给的这里读）。"""
    data = db.load_all(conn) if data is None else data
    plans = [p for p in data["dca_plans"] if p["freq"] == "daily"]
    if not plans:
        return 0
    cal = calc.trading_days(data)
    skipped = {(s["plan_id"], s["due"]) for s in data["dca_skips"]}
    have: dict[int, dict[str, dict]] = defaultdict(dict)
    for m in data["moves"]:
        if m.get("dca_plan_id"):
            have[m["dca_plan_id"]][m["dca_due"]] = m
    n = 0
    with conn.transaction():
        for p in plans:
            dues = {d.isoformat() for d in calc.dca_dues(p, calc.day(p["start_on"]), today, cal)} - \
                   {d for pid, d in skipped if pid == p["id"]}
            mine = have[p["id"]]
            for d in sorted(dues - set(mine)):
                conn.execute(
                    "INSERT INTO moves (on_date, from_account, from_currency, from_amount, to_account, to_currency, "
                    "to_amount, fees, is_opening, dca_plan_id, dca_due) VALUES (%s, %s, %s, %s, %s, %s, %s, '[]', 0, %s, %s)",
                    (d, p["from_account"], p["currency"], p["amount"], p["account_id"], p["currency"], p["amount"], p["id"], d))
                n += 1
            for d, m in mine.items():
                if d not in dues and (m["version"] == 1 or (p["id"], d) in skipped):
                    conn.execute("DELETE FROM moves WHERE id = %s", (m["id"],))
                    n += 1
    return n


def auto_moves(conn: db.Connection, plan_id: int) -> list[dict]:
    """一个计划自动记的、没改过的流水（删计划时一起删）。"""
    return db.rows(conn, "SELECT * FROM moves WHERE dca_plan_id = %s AND version = 1 ORDER BY id", (plan_id,))
