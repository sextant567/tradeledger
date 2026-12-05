"""AMP 以前的成交从月结单（PDF）一次补进交易日志（12-05 定的：PDF 只用这一次，以后传 CQG Desktop 的导出）。

    uv run python scripts/import_amp.py ~/Downloads/*_MonthlyStatement.pdf --dry-run
    uv run python scripts/import_amp.py ~/Downloads/*_MonthlyStatement.pdf

读成字（去掉姓名和账号）、配成交易，先列每月的成交、费用、权益和跟月结单的核对给人看；不带 --dry-run 才存进 AMP 那个账户
（journal_files，和网页传的导出一样导入：成交、出入金进库，出入金和华美的汇款配对），再重算交易页的数。已经存过的同一份跳过。
连哪个库看 TRADELEDGER_DB（或 --db），没写的不连。
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tradeledger import db  # noqa: E402
from tradeledger.journal import amp, futures, pipeline, store  # noqa: E402


def read(paths: list[Path]) -> list[tuple[str, str]]:
    out = []
    for p in paths:
        try:
            out.append((p.name, amp.read_pdf(p.read_bytes())))
        except ValueError as e:
            raise SystemExit(f"{p.name}：{e}") from e
    return out


def show(files: list[tuple[str, str]]) -> None:
    data = futures.build([(name, amp.parse_file(name, text)) for name, text in files])
    print(f"{len(files)} 份月结单，{data['executions']['count']} 笔成交（{data['executions']['first']} 到 {data['executions']['last']}），"
          f"{len(data['trades'])} 笔交易，{len(data['flows'])} 条资金流水")
    print("月份     结单                               交易  手数   毛盈亏    交易费用   净盈亏    行情费   出入金    月末权益   核对")
    for m in data["months"]:
        check = m["check"] or {}
        diff = "缺结单" if check.get("missing") else ("—" if not check else
                                                    "对上" if not any(check.get(k) for k in ("realized", "fees", "flows")) else
                                                    f"差 {check}")
        print(f"{m['month']}  {(m['statement'] or '—'):32} {m['trades']:4} {m['lots'] or 0:5g} {m['gross']:9,.2f} {m['fees']:9,.2f} "
              f"{m['net']:9,.2f} {m['data_fees']:8,.2f} {m['deposits'] - m['withdrawals']:9,.2f} "
              f"{m['equity'] if m['equity'] is not None else '—':>10} {diff}")
    for w in data["warnings"]:
        print("提醒：" + w)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pdfs", nargs="+", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="只列出来，不写库")
    ap.add_argument("--db", help="连哪个库（libpq 连接串），没给用 TRADELEDGER_DB")
    args = ap.parse_args()
    files = read(args.pdfs)
    show(files)
    if args.dry_run:
        return
    conn = db.connect(args.db)
    found = db.rows(conn, "SELECT * FROM accounts WHERE institution = 'amp' ORDER BY id")
    if len(found) != 1:
        raise SystemExit(f"库里机构是 amp 的账户有 {len(found)} 个，要正好一个")
    acct = found[0]
    added = sum(store.add_file(conn, acct["id"], name, hashlib.sha256(text.encode()).hexdigest(), text) for name, text in files)
    got = pipeline.import_inbox(conn, acct["id"])  # 成交、出入金进库（出入金和华美的汇款配对）
    built = pipeline.update_journal(conn, acct["id"])
    print(f"存进{acct['name']} {added} 份（{len(files) - added} 份以前存过），新增 {got['added']} 笔成交、"
          f"{got['flows_added']} 条资金流水；交易页的数算到 {built['as_of']}")


if __name__ == "__main__":
    main()
