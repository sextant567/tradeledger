"""第一次导入（方案第 3 节）：读 Claude 整理好、你确认过的清单（JSON），一次写进库。

清单的样子（每一类都可以没有；ref 是清单里自己起的名字，别的条目用它指账户、贷款、定投计划）：

    {
      "accounts":       [{"ref": "cmb", "institution": "cmb", "last4": "1234", "source": "招行对账单.pdf 第 1 页"},
                         {"ref": "x", "name": "某某理财", "region": "cn", "kind": "wealth", "method": "balance"}],
      "loans":          [{"ref": "car", "name": "车贷", "currency": "CNY", "principal": "100000",
                          "annual_rate_pct": "3.6", "months": 36, "first_due": "2026-01-15", "method": "annuity",
                          "account": "cmb", "confirmed_through": "2026-09-30", "source": "..."}],
      "loan_payments":  [{"loan": "car", "kind": "prepay", "paid_on": "2026-06-20", "amount": "30000", "recalc": "shorten"}],
      "balances":       [{"account": "cmb", "currency": "CNY", "on_date": "2026-10-24", "amount": "50000",
                          "is_opening": true, "opening_invested": null}],
      "positions":      [{"account": "futu", "on_date": "2026-10-24", "symbol": "0700.HK", "quantity": "200",
                          "avg_cost": "352.4"}],
      "trades":         [{"account": "futu", "on_date": "2026-10-26", "symbol": "0700.HK", "side": "buy",
                          "quantity": "100", "amount": "38150", "currency": "HKD"}],
      "dca_plans":      [{"ref": "hs300", "account": "ant", "name": "沪深300", "amount": "1000", "currency": "CNY",
                          "from_account": "cmb", "freq": "monthly", "day": 8, "start_on": "2026-11-01"}],
      "moves":          [{"on_date": "2026-10-10", "from_account": "cmb", "from_currency": "CNY", "from_amount": "66800",
                          "to_account": "cmb", "to_currency": "USD", "to_amount": "10000", "fees": []},
                         {"on_date": "2026-10-15", "from_account": null, "from_currency": "CNY", "from_amount": "18000",
                          "to_account": "cmb", "to_currency": "CNY", "to_amount": "18000", "income_name": "工资"}]
    }

- 账户写 institution（tradeledger/institutions.py 里的代号）的，没写的名称、地区、类型按机构填；清单里没有的机构不写 institution，三项自己写
- 自动同步的嘉信建库就有，不用加，别的条目直接用 "schwab" 指它；记法不用写（10-28 起不分，任何账户都能有余额和持仓）
- 持仓（positions）是那天一共多少股，avg_cost 是 App 上每股的平均成本（不写按那天的收盘价算）；买卖（trades）的 amount
  买的写一共付了多少（含佣金这些），卖的写扣完费用到手多少。港股代码写 00700.HK、0700.HK 都行
- 每条可以带 source（来源文件和页码）：写进备注，以后对得上
- 贷款的 confirmed_through：到那天为止的各期都按计划确认（「到上个月都按计划还了」）
- 贷款的放款日 disbursed_on、到期日 matures_on、计息 interest_basis（monthly 按月 / daily 按天）可以不写；银行按天计息、首末两期不满一个月的写上，还款计划才和银行一样
- 还款可以带 principal（其中本金）：银行写了本金多少的照填，剩下的算利息；没写的照计划分（提前还款全部算本金）
- 工资这类收入是从外面进来的流水，金额写税后到手的，income_name 写名目（工资、奖金……）
- 不存完整账号、卡号、身份证号：一串 12 位以上的数字整条拒掉，账号只要后四位
- 先用 --dry-run 看会写进去什么；不带 --dry-run 才写，全部成功或者一条都不写

用法：uv run python -m tradeledger.importer inbox/checklist.json [--dry-run] [--db data/tradeledger.db]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

from . import calc, db
from .server import MODELS, to_row

ORDER = ["accounts", "loans", "loan_payments", "balances", "positions", "trades", "dca_plans", "moves"]
REFS = {  # 清单里的字段 -> 指向哪一类
    "account": "accounts", "account_id": "accounts", "from_account": "accounts", "to_account": "accounts",
    "loan": "loans", "loan_id": "loans", "dca_plan": "dca_plans", "dca_plan_id": "dca_plans",
}
RENAME = {"account": "account_id", "loan": "loan_id", "dca_plan": "dca_plan_id"}


class ImportError_(Exception):
    pass


def load(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    unknown = set(data) - set(ORDER)
    if unknown:
        raise ImportError_(f"清单里有不认识的类：{', '.join(sorted(unknown))}")
    return data


def run(conn: sqlite3.Connection, checklist: dict, dry_run: bool = False) -> dict:
    """按顺序写进库，返回每一类写了几条。dry_run 时写完整个回滚，只用来检查。"""
    counts = {k: 0 for k in ORDER}
    refs: dict[str, dict[str, int]] = {k: {} for k in REFS.values()}
    refs["accounts"]["schwab"] = db.polaris_account(conn)["id"]
    through: list[tuple[int, str]] = []  # 贷款的 confirmed_through，等提前还款都写进去以后再按计划确认
    conn.execute("BEGIN")
    try:
        for kind in ORDER:
            for n, item in enumerate(checklist.get(kind, []), start=1):
                where = f"{kind} 第 {n} 条"
                try:
                    _one(conn, kind, dict(item), refs, through)
                except (db.Refused, ImportError_, ValueError, sqlite3.IntegrityError) as e:
                    raise ImportError_(f"{where}：{e}") from e
                except Exception as e:
                    detail = getattr(e, "detail", None) or str(e)
                    raise ImportError_(f"{where}：{detail}") from e
                counts[kind] += 1
        for loan_id, until in through:
            _confirm_through(conn, loan_id, calc.day(until))
        if dry_run:
            conn.rollback()
        else:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    return counts


def _one(conn, kind: str, item: dict, refs: dict, pending: list) -> None:
    ref = item.pop("ref", None)
    if ref and ref in refs.get(kind, {}):
        raise ImportError_(f"ref「{ref}」重复了" + ("（schwab 是自动同步的嘉信，建库就有，不用加）" if (kind, ref) == ("accounts", "schwab") else ""))
    source = item.pop("source", None)
    db.check_sensitive({k: v for k, v in item.items() if isinstance(v, str)} | ({"source": source} if source else {}))
    through = item.pop("confirmed_through", None) if kind == "loans" else None
    for field, target in REFS.items():
        if field in item and isinstance(item[field], str):
            if item[field] not in refs[target]:
                raise ImportError_(f"「{field}」指的 {item[field]} 在清单里没有")
            item[field] = refs[target][item[field]]
    for old, new in RENAME.items():
        if old in item:
            item[new] = item.pop(old)
    if source and "note" in MODELS[kind].model_fields:
        item["note"] = f"{item['note']}；来源：{source}" if item.get("note") else f"来源：{source}"
    row = to_row(kind, item)
    new = db.insert_in_tx(conn, kind, row)
    if ref:
        refs.setdefault(kind, {})[ref] = new["id"]
    if through:
        calc.day(through)
        pending.append((new["id"], through))


def _confirm_through(conn, loan_id: int, until: date) -> None:
    """「到那天都按计划还了」：没确认的各期按计划的金额和日期记上（提前还款已经算在计划里）。"""
    loan = db.get(conn, "loans", loan_id)
    pays = db.rows(conn, "SELECT * FROM loan_payments WHERE loan_id = ?", (loan_id,))
    for p in calc.loan_schedule(loan, pays)["periods"]:
        if p["due"] <= until and not p["confirmed"]:
            db.insert_in_tx(conn, "loan_payments", {
                "loan_id": loan_id, "period": p["period"], "paid_on": p["due"].isoformat(),
                "amount": str(p["payment"]), "kind": "scheduled", "recalc": None, "note": "导入时按计划确认"})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="第一次导入：把确认过的清单写进库")
    ap.add_argument("checklist")
    ap.add_argument("--dry-run", action="store_true", help="只检查，不写")
    ap.add_argument("--db", default=None, help="库文件，默认 data/tradeledger.db")
    args = ap.parse_args(argv)
    conn = db.connect(args.db)
    try:
        counts = run(conn, load(args.checklist), dry_run=args.dry_run)
    except ImportError_ as e:
        print(f"没写进去：{e}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    head = "检查通过，会写进去" if args.dry_run else "写进去了"
    print(head + "：" + "，".join(f"{k} {v} 条" for k, v in counts.items() if v))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
