"""造一个全是编的数的库，用来在浏览器里检查页面（不碰 data/ledger.db）。

用法：uv run python scripts/demo_data.py data/demo.db
然后：LEDGER_DB=data/demo.db LEDGER_POLARIS_URL=off uv run uvicorn ledger.server:app --host 127.0.0.1 --port 8100
用完删掉 data/demo.db。
"""

import sys
from pathlib import Path

from ledger import db, importer

CHECKLIST = {
    "accounts": [
        {"ref": "cmb", "name": "招行", "region": "cn", "kind": "bank", "method": "balance", "last4": "0001"},
        {"ref": "ant", "name": "蚂蚁基金", "region": "cn", "kind": "fund", "method": "balance"},
        {"ref": "hsbc", "name": "汇丰港币", "region": "hk", "kind": "bank", "method": "balance"},
        {"ref": "futu", "name": "富途", "region": "hk", "kind": "broker", "method": "holdings"},
        {"ref": "schwab", "name": "嘉信", "region": "us", "kind": "broker", "method": "polaris"},
    ],
    "loans": [
        {"ref": "car", "name": "车贷", "currency": "CNY", "principal": "100000", "annual_rate_pct": "3.6", "months": 12,
         "first_due": "2026-01-15", "method": "annuity", "account": "cmb", "confirmed_through": "2026-09-30"},
        {"ref": "xfd", "name": "消费贷", "currency": "CNY", "principal": "60000", "annual_rate_pct": "4.2", "months": 24,
         "first_due": "2026-03-08", "method": "linear", "account": "cmb", "confirmed_through": "2026-08-31"},
        {"ref": "jyd", "name": "经营贷", "currency": "CNY", "principal": "120000", "annual_rate_pct": "3.9", "months": 12,
         "first_due": "2026-05-20", "method": "interest_only", "account": "cmb", "confirmed_through": "2026-09-30"},
    ],
    "loan_payments": [
        {"loan": "car", "kind": "prepay", "paid_on": "2026-06-20", "amount": "30000", "recalc": "shorten"},
    ],
    "balances": [
        {"account": "cmb", "currency": "CNY", "on_date": "2026-09-01", "amount": "80000", "is_opening": True},
        {"account": "cmb", "currency": "CNY", "on_date": "2026-10-20", "amount": "62000"},
        {"account": "ant", "currency": "CNY", "on_date": "2026-09-01", "amount": "52000", "is_opening": True,
         "opening_invested": "50000"},
        {"account": "ant", "currency": "CNY", "on_date": "2026-09-10", "amount": "53100"},
        {"account": "hsbc", "currency": "HKD", "on_date": "2026-09-01", "amount": "20000", "is_opening": True},
        {"account": "futu", "currency": "HKD", "on_date": "2026-10-05", "amount": "25000"},
    ],
    "positions": [
        {"account": "futu", "on_date": "2026-10-05", "symbol": "0700.HK", "quantity": "200"},
    ],
    "dca_plans": [
        {"ref": "hs300", "account": "ant", "name": "沪深300", "symbol": "510300.SS", "amount": "1000", "currency": "CNY",
         "from_account": "cmb", "freq": "monthly", "day": 8, "start_on": "2026-09-01"},
    ],
    "moves": [
        {"on_date": "2026-09-01", "from_account": None, "from_currency": "CNY", "from_amount": "272000",
         "to_account": "schwab", "to_currency": "USD", "to_amount": "40000", "is_opening": True,
         "note": "期初：嘉信的累计入金，大概按 6.80 换的"},
        {"on_date": "2026-09-05", "from_account": "cmb", "from_currency": "CNY", "from_amount": "84900",
         "to_account": "futu", "to_currency": "HKD", "to_amount": "100000", "arrived_on": "2026-09-06"},
        {"on_date": "2026-09-08", "from_account": "cmb", "from_currency": "CNY", "from_amount": "1000",
         "to_account": "ant", "to_currency": "CNY", "to_amount": "1000", "dca_plan": "hs300", "dca_due": "2026-09-08"},
        {"on_date": "2026-10-10", "from_account": "cmb", "from_currency": "CNY", "from_amount": "66800",
         "to_account": "cmb", "to_currency": "USD", "to_amount": "10000"},
        {"on_date": "2026-10-11", "from_account": "cmb", "from_currency": "USD", "from_amount": "10000",
         "to_account": "schwab", "to_currency": "USD", "to_amount": "9985", "arrived_on": "2026-10-14",
         "fees": [{"kind": "汇出行", "currency": "CNY", "amount": "150"}]},
        {"on_date": "2026-10-21", "from_account": "hsbc", "from_currency": "HKD", "from_amount": "10000",
         "to_account": "schwab", "to_currency": "USD", "to_amount": "1270"},
    ],
    "foreign_income": [
        {"account": "futu", "year": 2025, "currency": "HKD", "realized": "-5000", "dividends": "1200",
         "source": "编的"},
    ],
}


def main(path: str) -> None:
    p = Path(path)
    if p.exists():
        p.unlink()
    conn = db.connect(p)
    print(importer.run(conn, CHECKLIST))
    with conn:
        for day, equity, deposits in [("2026-09-01", "45000", "40000"), ("2026-10-23", "50600", "49985")]:
            conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES (?, ?, ?, ?, 'manual')",
                         (day + "T09:00:00+08:00", day, equity, deposits))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/demo.db")
