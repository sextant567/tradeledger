"""每月存档（方案第 22 节）：过完的月份自动存一份结果，之后重算和存的不一样时写差多少、为什么。不用手动关账，也不进提醒。

全部是现算的（第 13 节），补填余额、重新导入、行情改了，过去月份的数都会变。存一份才看得出变没变。
过完的月份，月底余额都填了或者过了下个月 10 号（monthly.FILL_WAIT_UNTIL_DAY）才存；只存功能上线那个月以后的。
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from . import db, ledger, monthly
from .calc import ZERO, D, add_months, day, month_end, month_key

FROM_KEY = "monthly_archive_from"
TABLES = {"moves": "流水", "balances": "余额", "positions": "持仓", "trades": "买卖", "loan_payments": "还款", "loans": "贷款", "accounts": "账户"}
DATE_FIELDS = ("on_date", "paid_on", "first_due")


def _body(m: dict) -> str:
    keep = {"net_end": m["net_end"], "change": m["change"], "opening": m["opening"], "components": m["components"]}
    return json.dumps(keep, default=str)


def _due(m: dict, today: date) -> bool:
    if m["partial"]:
        return False
    first = date(int(m["month"][:4]), int(m["month"][5:7]), 1)
    grace = add_months(first, 1).replace(day=monthly.FILL_WAIT_UNTIL_DAY)
    return not m["missing_fills"] or today > grace


def sync(conn: db.Connection, today: date, report: dict | None = None) -> list[str]:
    """该存的存上；第一次跑记下从哪个月开始（上线那个月，以前的不存）。返回这次存了哪几个月。
    report 是按人民币的整份每月（ledger.load_monthly，有的话不再读一遍）。"""
    start = db.setting(conn, FROM_KEY)
    if not start:
        db.set_setting(conn, FROM_KEY, month_key(today))
        return []
    have = {r[0] for r in conn.execute("SELECT DISTINCT month FROM monthly_archive")}
    if report is None:
        report = ledger.load_monthly(conn, today, "CNY")
    due = [m["month"] for m in report["months"] if m["month"] >= start and m["month"] not in have and _due(m, today)]
    if due:
        _store(conn, today, due)
    return due


def _store(conn: db.Connection, today: date, months: list[str]) -> None:
    at = db.now_bj().isoformat(timespec="seconds")
    # 存补算时算好的几种本位币（人民币、美元、港币和设置页上挑的）：别的要现算，r76s 上一种零点几秒。
    # 后来换成的本位币，换以前过完的月份没有存档，「每月」上不比
    bases = ledger.past_bases(conn)
    reports = {base: ledger.load_monthly(conn, today, base) for base in bases}  # 先读好：读表要自己开事务
    with conn.transaction():
        for base in bases:
            for m in reports[base]["months"]:
                if m["month"] in months:
                    conn.execute("""INSERT INTO monthly_archive (month, base, body, archived_at) VALUES (%s, %s, %s, %s)
                                    ON CONFLICT (month, base) DO UPDATE SET body = excluded.body, archived_at = excluded.archived_at""",
                                 (m["month"], base, _body(m), at))


def accept(conn: db.Connection, today: date, month: str) -> None:
    """按现在的存：认了现在的数。"""
    if not conn.execute("SELECT 1 FROM monthly_archive WHERE month = %s", (month,)).fetchone():
        raise db.NotFound(f"{month} 还没有存档")
    _store(conn, today, [month])


def _cents(x) -> Decimal:
    return D(x).quantize(Decimal("0.01"))


def _when(x: str) -> datetime:
    d = datetime.fromisoformat(x)
    return d if d.tzinfo else d.replace(tzinfo=db.BJ)


def _record_changes(conn: db.Connection, month: str, at: datetime) -> list[dict]:
    """存档以后改过的、日子在这个月或以前的记录。"""
    end = month_end(date(int(month[:4]), int(month[5:7]), 1))
    out = []
    for r in db.rows(conn, "SELECT tbl, pk, op, before, after, at FROM changes ORDER BY id"):
        if r["tbl"] not in TABLES or _when(r["at"]) <= at:
            continue
        row = json.loads(r["after"] or r["before"] or "{}")
        when = next((row[k] for k in DATE_FIELDS if row.get(k)), None)
        if when and day(when) <= end:
            out.append({"table": TABLES[r["tbl"]], "date": when, "op": {"insert": "加了", "update": "改了", "delete": "删了"}[r["op"]]})
    return out


def attach(conn: db.Connection, report: dict) -> dict:
    """每个存过的月份和现在比；不一样的那个月加 archive：差多少、为什么。"""
    saved = {r["month"]: r for r in db.rows(conn, "SELECT month, body, archived_at FROM monthly_archive WHERE base = %s ORDER BY month", (report["base"],))}
    if not saved:
        return report
    imports = [_when(r[0]) for r in conn.execute("SELECT uploaded_at FROM journal_files ORDER BY id")]
    for m in report["months"]:
        s = saved.get(m["month"])
        if not s:
            continue
        old = json.loads(s["body"])
        diff = {k: _cents(m["components"].get(k, ZERO)) - _cents(v) for k, v in old["components"].items()}
        diff = {k: v for k, v in diff.items() if v}
        net = _cents(m["net_end"]) - _cents(old["net_end"])
        if not diff and not net:
            continue
        at = _when(s["archived_at"])
        records = _record_changes(conn, m["month"], at)
        imported = any(x > at for x in imports)
        m["archive"] = {"archived_at": s["archived_at"], "net_end": net, "components": diff, "records": records[-10:], "records_total": len(records),
                        "imported": imported, "market": not records and not imported}
    return report
