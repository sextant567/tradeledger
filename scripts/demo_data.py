"""造一个全是编的数的库，用来在浏览器里检查页面（不碰 data/ledger.db）。

用法：uv run python scripts/demo_data.py data/demo.db
然后：LEDGER_DB=data/demo.db LEDGER_POLARIS_URL=off uv run uvicorn ledger.server:app --host 127.0.0.1 --port 8100
用完删掉 data/demo.db。
"""

import math
import sys
from datetime import date, timedelta
from pathlib import Path

from ledger import db, importer

CHECKLIST = {
    "accounts": [
        {"ref": "cmb", "institution": "cmb", "last4": "0001"},
        {"ref": "ant", "institution": "alipay", "name": "蚂蚁基金"},
        {"ref": "hsbc", "institution": "hsbc_hk", "name": "汇丰港币"},
        {"ref": "futu", "institution": "futu"},
        {"ref": "dbs", "institution": "dbs"},
        {"ref": "misc", "name": "某某理财", "region": "cn", "kind": "wealth", "method": "balance"},
        {"ref": "nf", "institution": "southern"},
    ],
    "loans": [
        {"ref": "car", "name": "车贷", "currency": "CNY", "principal": "100000", "annual_rate_pct": "3.6", "months": 12,
         "first_due": "2026-01-15", "method": "annuity", "account": "cmb", "confirmed_through": "2026-09-30"},
        {"ref": "xfd", "name": "消费贷", "currency": "CNY", "principal": "60000", "annual_rate_pct": "4.2", "months": 24,
         "first_due": "2026-03-08", "method": "linear", "account": "cmb", "confirmed_through": "2026-08-31"},
        {"ref": "jyd", "name": "经营贷", "currency": "CNY", "principal": "120000", "annual_rate_pct": "3.9", "months": 12,
         "disbursed_on": "2026-04-08", "first_due": "2026-05-20", "matures_on": "2027-04-08", "method": "interest_only",
         "interest_basis": "daily", "account": "cmb", "confirmed_through": "2026-09-30"},
        # 10-22 放款进招行：每月里和多欠的对消；9 月那笔没填扣款账户，多欠的算新记的
        {"ref": "zxd", "name": "装修贷", "currency": "CNY", "principal": "50000", "annual_rate_pct": "3.5", "months": 24,
         "disbursed_on": "2026-10-22", "first_due": "2026-11-22", "method": "linear", "account": "cmb"},
        {"ref": "xyd", "name": "信用贷", "currency": "CNY", "principal": "20000", "annual_rate_pct": "4", "months": 12,
         "disbursed_on": "2026-09-20", "first_due": "2026-10-20", "method": "annuity", "confirmed_through": "2026-10-20"},
    ],
    "loan_payments": [
        {"loan": "car", "kind": "prepay", "paid_on": "2026-06-20", "amount": "30000", "recalc": "shorten"},
        # 应还日以前就把第 7 期还了，接着又连利息提前还了一笔
        {"loan": "xfd", "kind": "scheduled", "period": 7, "paid_on": "2026-08-28", "amount": "2640.00", "principal": "2500.00"},
        {"loan": "xfd", "kind": "prepay", "paid_on": "2026-09-03", "amount": "10030.00", "principal": "10000.00",
         "recalc": "reduce"},
    ],
    "balances": [
        {"account": "cmb", "currency": "CNY", "on_date": "2026-09-01", "amount": "200000", "is_opening": True},
        {"account": "cmb", "currency": "CNY", "on_date": "2026-09-30", "amount": "120000"},
        {"account": "cmb", "currency": "CNY", "on_date": "2026-10-20", "amount": "62000"},
        {"account": "ant", "currency": "CNY", "on_date": "2026-09-01", "amount": "52000", "is_opening": True,
         "opening_invested": "50000"},
        {"account": "ant", "currency": "CNY", "on_date": "2026-09-10", "amount": "53100"},
        {"account": "ant", "currency": "CNY", "on_date": "2026-09-30", "amount": "53600"},
        {"account": "hsbc", "currency": "HKD", "on_date": "2026-09-01", "amount": "20000", "is_opening": True},
        {"account": "hsbc", "currency": "HKD", "on_date": "2026-09-30", "amount": "19500"},
        {"account": "futu", "currency": "HKD", "on_date": "2026-10-05", "amount": "25000"},
        {"account": "dbs", "currency": "SGD", "on_date": "2026-10-01", "amount": "8000", "is_opening": True},
        {"account": "misc", "currency": "CNY", "on_date": "2026-10-01", "amount": "30000", "is_opening": True},
        {"account": "nf", "currency": "CNY", "on_date": "2026-10-09", "amount": "3200", "is_opening": True},
    ],
    "positions": [
        {"account": "futu", "on_date": "2026-10-05", "symbol": "0700.HK", "quantity": "200"},
        # 香港的银行里也买股票：类型还是银行，股票按持仓算；平均成本照 App 抄的
        {"account": "hsbc", "on_date": "2026-09-01", "symbol": "00005.HK", "quantity": "400", "avg_cost": "88.5"},
    ],
    "trades": [
        {"account": "hsbc", "on_date": "2026-10-09", "symbol": "02800.HK", "side": "buy", "quantity": "200",
         "amount": "5060", "currency": "HKD"},
        {"account": "futu", "on_date": "2026-10-16", "symbol": "0700.HK", "side": "sell", "quantity": "50",
         "amount": "19850", "currency": "HKD"},
    ],
    "dca_plans": [
        {"ref": "hs300", "account": "ant", "name": "沪深300", "symbol": "510300.SS", "amount": "1000", "currency": "CNY",
         "from_account": "cmb", "freq": "monthly", "day": 8, "start_on": "2026-09-01"},
        # 每个交易日扣的：打开页面时自动记到今天（放假安排、上证指数的日线联网取）
        {"ref": "ndq", "account": "nf", "name": "纳斯达克", "amount": "200", "currency": "CNY", "from_account": "cmb",
         "freq": "daily", "skip_us_holidays": True, "start_on": "2026-10-12"},
    ],
    "moves": [
        {"on_date": "2026-09-01", "from_account": None, "from_currency": "CNY", "from_amount": "272000",
         "to_account": "schwab", "to_currency": "USD", "to_amount": "40000", "is_opening": True,
         "note": "期初：嘉信的累计入金，大概按 6.80 换的"},
        {"on_date": "2026-09-05", "from_account": "cmb", "from_currency": "CNY", "from_amount": "84900",
         "to_account": "futu", "to_currency": "HKD", "to_amount": "100000", "arrived_on": "2026-09-06"},
        {"on_date": "2026-09-08", "from_account": "cmb", "from_currency": "CNY", "from_amount": "1000",
         "to_account": "ant", "to_currency": "CNY", "to_amount": "1000", "dca_plan": "hs300", "dca_due": "2026-09-08"},
        {"on_date": "2026-09-15", "from_account": None, "from_currency": "CNY", "from_amount": "18230",
         "to_account": "cmb", "to_currency": "CNY", "to_amount": "18230", "income_name": "工资"},
        {"on_date": "2026-10-15", "from_account": None, "from_currency": "CNY", "from_amount": "19640",
         "to_account": "cmb", "to_currency": "CNY", "to_amount": "19640", "income_name": "工资"},
        {"on_date": "2026-10-20", "from_account": None, "from_currency": "CNY", "from_amount": "6000",
         "to_account": "cmb", "to_currency": "CNY", "to_amount": "6000", "income_name": "奖金", "note": "三季度"},
        {"on_date": "2026-10-10", "from_account": "cmb", "from_currency": "CNY", "from_amount": "66800",
         "to_account": "cmb", "to_currency": "USD", "to_amount": "10000"},
        {"on_date": "2026-10-11", "from_account": "cmb", "from_currency": "USD", "from_amount": "10000",
         "to_account": "schwab", "to_currency": "USD", "to_amount": "9985", "arrived_on": "2026-10-14",
         "fees": [{"kind": "汇出行", "currency": "CNY", "amount": "150"}]},
        {"on_date": "2026-10-21", "from_account": "hsbc", "from_currency": "HKD", "from_amount": "10000",
         "to_account": "schwab", "to_currency": "USD", "to_amount": "1270"},
    ],
}


def main(path: str) -> None:
    p = Path(path)
    if p.exists():
        p.unlink()
    conn = db.connect(p)
    print(importer.run(conn, CHECKLIST))
    with conn:
        # 美股那天收盘是北京时间第二天早上，取到的时间写在那以后
        for day, fetched, equity, deposits in [("2026-09-01", "2026-09-02T05:12:00+08:00", "45000", "40000"),
                                               ("2026-10-23", "2026-10-24T05:12:00+08:00", "50600", "49985")]:
            conn.execute("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES (?, ?, ?, ?, 'polaris')",
                         (fetched, day, equity, deposits))
        # 以前每天的汇率（编的，当作 10-28 以前从 Yahoo 取的收盘价）；外汇交易中心只给现在的，服务起来再取今天的
        first = date(2025, 1, 1)
        for k in range((date(2026, 10, 27) - first).days + 1):
            usd = 7.3 - 0.6 * k / 665 + 0.02 * math.sin(k / 9)
            for cur, v in (("USD", round(usd, 4)), ("HKD", round(usd / (7.83 + 0.01 * math.sin(k / 23)), 5))):
                conn.execute("INSERT INTO rates (on_date, currency, quote, rate, source) VALUES (?, ?, 'CNY', ?, 'yahoo')",
                             ((first + timedelta(days=k)).isoformat(), cur, str(v)))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/demo.db")
