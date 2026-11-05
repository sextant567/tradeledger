"""和 TradeZella 对数（docs/tradezella-replace.md 第 7 节）。结果里有真实成交，在 TradeLedger 里开的会话跑，别在记在 Polaris 名下的会话里跑。

只给文件：只写列名，不碰下面的数据
  uv run python scripts/compare_tradezella.py inbox/tradezella.csv
说清哪三列：比到 8 月 21 日（TradeZella 的同步那天断的），写到屏幕上
  uv run python scripts/compare_tradezella.py inbox/tradezella.csv --close "列名" --symbol "列名" --pnl "列名"

只读库，不改东西。默认读嘉信那条（--account 换一个）、data/tradeledger.db（--db 换一个）。对完连 tradeledger/journal/tz_compare.py 一起删。
"""
import argparse
import sqlite3
import sys
from datetime import date
from pathlib import Path

from tradeledger import db
from tradeledger.journal import store, tz_compare


def main() -> int:
    parser = argparse.ArgumentParser(description="和 TradeZella 对数")
    parser.add_argument("file", type=Path)
    parser.add_argument("--close", help="平仓日那一列")
    parser.add_argument("--symbol", help="代码那一列")
    parser.add_argument("--pnl", help="净盈亏那一列")
    parser.add_argument("--until", type=date.fromisoformat, default=date(2026, 8, 21))
    parser.add_argument("--account", type=int)
    parser.add_argument("--db", type=Path, default=db.db_path())
    args = parser.parse_args()
    text = args.file.read_text(encoding="utf-8")
    if not (args.close and args.symbol and args.pnl):
        print("\n".join(tz_compare.columns(text)))
        return 0
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    account = args.account or conn.execute("SELECT id FROM accounts WHERE method = 'polaris'").fetchone()[0]
    data = store.load_journal(conn, account)
    if data is None:
        print(f"账户 {account} 还没有交易日志的数据，先导入、重算", file=sys.stderr)
        return 1
    try:
        theirs, skipped = tz_compare.read_export(text, args.close, args.symbol, args.pnl)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    print(tz_compare.render(tz_compare.compare(theirs, tz_compare.our_rows(data), args.until), skipped))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
