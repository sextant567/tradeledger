"""造一个全是编的数的库，用来在浏览器里检查页面（不碰真库）。库在本机 PG 上，叫 tradeledger_demo，归 tradeledger_demo 角色
（它能建库、连不了真库；scripts/pg_setup.sh 建的，docs/postgres.md 第 6 节）。

用法：uv run python scripts/demo_data.py                     删掉重建 tradeledger_demo、造编的数
看交易页哪个账户都没传过的样子：uv run python scripts/demo_data.py --no-journal
然后：.claude/launch.json 的 tradeledger-demo（TRADELEDGER_DB="dbname=tradeledger_demo user=tradeledger_demo" TRADELEDGER_FAKE_MARKET=1，8101 端口）
用完：uv run python scripts/demo_data.py --drop
--db 换一个库（只认 tradeledger_demo、tradeledger_demo_…、tradeledger_eval_… 这几种名字，别的不删不建）。
"""

import argparse
import hashlib
import json
import math
from datetime import date, timedelta

import pandas as pd
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from tradeledger import calc, db, importer
from tradeledger.journal import amp, fake_amp, fake_market, pipeline, store

CHECKLIST = {
    "accounts": [
        # 标签（第 28 节）：常用的每周问余额；工资卡是记收入默认进的；打了应急金的，「现金够付几个月」只算这几个（外币也算）
        {"ref": "cmb", "institution": "cmb", "last4": "0001", "tags": ["frequent", "salary", "emergency"]},
        # 开始记账以前就有、填了开户日期的：「各账户赚亏」写开了几年、年化；没填的从第一笔钱算，不到一年的不年化
        {"ref": "ant", "institution": "alipay", "name": "蚂蚁基金", "opened_on": "2023-03-15", "tags": ["frequent"]},
        {"ref": "hsbc", "institution": "hsbc_hk", "name": "汇丰港币", "tags": ["frequent"]},
        {"ref": "futu", "institution": "futu", "tags": ["frequent"]},
        {"ref": "dbs", "institution": "dbs"},
        {"ref": "misc", "name": "某某理财", "region": "cn", "kind": "wealth", "method": "balance"},
        {"ref": "nf", "institution": "southern"},
        # 下面几个是为了检查页面时什么样子都看得到：一个账户几种货币、很久没更新的、期货户、关掉的（名字长一点）
        {"ref": "icbc", "institution": "icbc", "last4": "0002", "tags": ["emergency"]},
        {"ref": "amp", "institution": "amp"},
        {"ref": "boc", "institution": "boc", "tags": ["to_close"]},  # 人民币、美元都填了 0：表里照样写一行 0，不另写一句；打算销的
        # 每周扣定投、余额不够扣的：每周那张「要扣的不够」有一行，账户表上自动标「扣定投」
        {"ref": "zx", "name": "中信借记卡", "region": "cn", "kind": "bank", "method": "balance", "last4": "0003"},
        # 照对账单从开户补了流水、第一次填的余额不勾期初：从第一笔流水起算，7 月起每月、报表就有这一格，10-25 填的比流水少 $35.50
        {"ref": "chase", "institution": "chase"},
        {"ref": "schwab2", "institution": "schwab", "name": "嘉信第二个户头"},  # 能导入但还没传的
        {"ref": "gone", "name": "以前用的香港券商账户（已转走）", "region": "hk", "kind": "broker", "opened_on": "2021-06-01", "closed_on": "2026-08-31"},
        # 打了中转、归档的：和关掉的一起收在账户表最下面一行。中银香港剩着 HK$300 没动，每周那张「中转账户剩着钱」列它
        {"ref": "bochk", "institution": "bochk", "tags": ["transit"]},
        {"ref": "wise", "institution": "wise", "tags": ["transit"]},
        # 账户页「各账户赚亏」：开始记以前就亏掉的钱记成一个现值 0、期初投入是当初投进去多少的账户，归档
        {"ref": "old", "name": "以前亏掉的（归档）", "region": "cn", "kind": "other", "method": "balance", "tags": ["archived"],
         "opened_on": "2019-05-01"},
        # 2020 年就开始记、一直只有几千块的：「每月」挑「全部」有六年多，按年合；总览的走势照样只画近 12 个月（12-05，记了几年图不压扁）
        {"ref": "ccb", "institution": "ccb"},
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
        # 还清了的排最后；外币贷款多一列折本位币；连着好几期没确认的有一条红色的提醒
        {"ref": "edu", "name": "教育贷", "currency": "CNY", "principal": "9000", "annual_rate_pct": "3", "months": 3,
         "first_due": "2026-02-10", "method": "annuity", "confirmed_through": "2026-04-30"},
        {"ref": "hkl", "name": "港币私人贷款", "currency": "HKD", "principal": "36000", "annual_rate_pct": "5.5", "months": 18,
         "first_due": "2026-07-12", "method": "annuity", "account": "hsbc"},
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
        {"account": "icbc", "currency": "CNY", "on_date": "2026-06-30", "amount": "3000", "is_opening": True},
        {"account": "icbc", "currency": "USD", "on_date": "2026-06-30", "amount": "1500", "is_opening": True},
        {"account": "icbc", "currency": "HKD", "on_date": "2026-06-30", "amount": "8000", "is_opening": True},
        {"account": "amp", "currency": "USD", "on_date": "2026-10-28", "amount": "6200", "is_opening": True},
        {"account": "boc", "currency": "CNY", "on_date": "2026-10-26", "amount": "0", "is_opening": True},
        {"account": "boc", "currency": "USD", "on_date": "2026-10-26", "amount": "0", "is_opening": True},
        {"account": "chase", "currency": "USD", "on_date": "2026-10-25", "amount": "3784.50"},
        {"account": "chase", "currency": "USD", "on_date": "2026-11-25", "amount": "3784.50"},
        {"account": "bochk", "currency": "HKD", "on_date": "2026-06-30", "amount": "300", "is_opening": True},
        {"account": "zx", "currency": "CNY", "on_date": "2026-11-01", "amount": "300", "is_opening": True},
        # 关掉的香港券商：当初投了 HK$52,000，记的时候剩 HK$40,000，转走 HK$39,800 以后销户
        {"account": "gone", "currency": "HKD", "on_date": "2026-06-30", "amount": "40000", "is_opening": True, "opening_invested": "52000"},
        {"account": "old", "currency": "CNY", "on_date": "2026-10-01", "amount": "0", "is_opening": True, "opening_invested": "15000"},
        {"account": "ccb", "currency": "CNY", "on_date": "2020-03-15", "amount": "4200", "is_opening": True},
        {"account": "ccb", "currency": "CNY", "on_date": "2021-06-30", "amount": "4600"},
        {"account": "ccb", "currency": "CNY", "on_date": "2022-12-31", "amount": "4750"},
        {"account": "ccb", "currency": "CNY", "on_date": "2024-06-30", "amount": "4880"},
        {"account": "ccb", "currency": "CNY", "on_date": "2026-06-30", "amount": "4908"},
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
        {"ref": "gold", "account": "ant", "name": "黄金ETF", "amount": "500", "currency": "CNY", "from_account": "cmb",
         "freq": "weekly", "day": 3, "start_on": "2026-09-02", "paused_on": "2026-09-15"},
        # 每周二从中信扣 ¥500，中信只剩 ¥300：从造库那天开始，过去的不用确认
        {"ref": "div", "account": "ant", "name": "红利低波", "amount": "500", "currency": "CNY", "from_account": "zx",
         "freq": "weekly", "day": 2, "start_on": calc.today_bj().isoformat()},
    ],
    "moves": [
        {"on_date": "2026-07-03", "from_account": None, "from_currency": "USD", "from_amount": "3000",
         "to_account": "chase", "to_currency": "USD", "to_amount": "3000", "note": "开户存的"},
        {"on_date": "2026-08-12", "from_account": "chase", "from_currency": "USD", "from_amount": "420",
         "to_account": None, "to_currency": "USD", "to_amount": "420", "note": "刷卡"},
        {"on_date": "2026-09-15", "from_account": None, "from_currency": "USD", "from_amount": "1500",
         "to_account": "chase", "to_currency": "USD", "to_amount": "1500", "income_name": "工资"},
        {"on_date": "2026-10-02", "from_account": "chase", "from_currency": "USD", "from_amount": "260",
         "to_account": None, "to_currency": "USD", "to_amount": "260"},
        # 汇到 AMP 的：和编的月结单里 10-22 那笔入金配对（汇款配对，期货账户的出入金也对）
        {"on_date": "2026-10-21", "from_account": None, "from_currency": "USD", "from_amount": "1500",
         "to_account": "chase", "to_currency": "USD", "to_amount": "1500", "income_name": "工资"},
        {"on_date": "2026-10-22", "from_account": "chase", "from_currency": "USD", "from_amount": "1500",
         "to_account": "amp", "to_currency": "USD", "to_amount": "1500"},
        {"on_date": "2026-08-20", "from_account": "gone", "from_currency": "HKD", "from_amount": "39800",
         "to_account": "hsbc", "to_currency": "HKD", "to_amount": "39800", "note": "以前的券商转回汇丰"},
        {"on_date": "2026-09-01", "from_account": None, "from_currency": "CNY", "from_amount": "272000",
         "to_account": "schwab", "to_currency": "USD", "to_amount": "40000", "is_opening": True,
         "note": "期初：嘉信的净入金，大概按 6.80 换的"},
        {"on_date": "2026-09-05", "from_account": "cmb", "from_currency": "CNY", "from_amount": "84900",
         "to_account": "futu", "to_currency": "HKD", "to_amount": "100000", "arrived_on": "2026-09-06", "note": "电汇"},
        {"on_date": "2026-09-08", "from_account": "cmb", "from_currency": "CNY", "from_amount": "1000",
         "to_account": "ant", "to_currency": "CNY", "to_amount": "1000", "dca_plan": "hs300", "dca_due": "2026-09-08"},
        {"on_date": "2026-09-15", "from_account": None, "from_currency": "CNY", "from_amount": "18230",
         "to_account": "cmb", "to_currency": "CNY", "to_amount": "18230", "income_name": "工资"},
        {"on_date": "2026-10-15", "from_account": None, "from_currency": "CNY", "from_amount": "19640",
         "to_account": "cmb", "to_currency": "CNY", "to_amount": "19640", "income_name": "工资"},
        # 名目空着的不算收入，是「其他进来的」（第 22 节）
        {"on_date": "2026-10-18", "from_account": None, "from_currency": "CNY", "from_amount": "3000",
         "to_account": "cmb", "to_currency": "CNY", "to_amount": "3000", "note": "朋友还的钱"},
        {"on_date": "2026-10-20", "from_account": None, "from_currency": "CNY", "from_amount": "6000",
         "to_account": "cmb", "to_currency": "CNY", "to_amount": "6000", "income_name": "奖金", "note": "三季度"},
        {"on_date": "2026-10-10", "from_account": "cmb", "from_currency": "CNY", "from_amount": "66800",
         "to_account": "cmb", "to_currency": "USD", "to_amount": "10000"},
        {"on_date": "2026-10-11", "from_account": "cmb", "from_currency": "USD", "from_amount": "10000",
         "to_account": "schwab", "to_currency": "USD", "to_amount": "9985", "arrived_on": "2026-10-14",
         "fees": [{"kind": "汇出行", "currency": "CNY", "amount": "150"}], "note": "电汇"},
        {"on_date": "2026-10-21", "from_account": "hsbc", "from_currency": "HKD", "from_amount": "10000",
         "to_account": "schwab", "to_currency": "USD", "to_amount": "1270", "note": "电汇"},
        # 渠道写在备注里，类型只看从哪到哪（方案第 30 节）：内地到香港走跨境支付通，当天到账
        {"on_date": "2026-10-16", "from_account": "cmb", "from_currency": "CNY", "from_amount": "5000",
         "to_account": "hsbc", "to_currency": "HKD", "to_amount": "5840", "arrived_on": "2026-10-16", "note": "跨境支付通"},
        # 贷的钱花出去了：内地的现金不够付 3 个月的月供（12-05 起定投不算进去），有一条 info 的提醒
        {"on_date": "2026-10-25", "from_account": "cmb", "from_currency": "CNY", "from_amount": "102000",
         "to_account": None, "to_currency": "CNY", "to_amount": "102000", "note": "装修款"},
        # 没填过美元余额的账户转出去美元：按流水算成负数，有一条提醒
        {"on_date": "2026-10-26", "from_account": "dbs", "from_currency": "USD", "from_amount": "500",
         "to_account": None, "to_currency": "USD", "to_amount": "500"},
    ],
}


DEMO = "dbname=tradeledger_demo user=tradeledger_demo"


def _name(target: str) -> str:
    name = conninfo_to_dict(target).get("dbname") or ""
    if not (name == "tradeledger_demo" or name.startswith(("tradeledger_demo_", "tradeledger_eval_"))):
        raise SystemExit(f"只删、建编的库（tradeledger_demo、tradeledger_demo_…、tradeledger_eval_…），不碰「{name}」")
    return name


def drop(target: str = DEMO) -> None:
    name = _name(target)
    with psycopg.connect(make_conninfo(target, dbname="postgres"), autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def recreate(target: str = DEMO) -> None:
    """删掉重建一个空库：排序按字节（和真库一样，docs/postgres.md 第 2 节）。"""
    drop(target)
    with psycopg.connect(make_conninfo(target, dbname="postgres"), autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{_name(target)}" TEMPLATE template0 ENCODING \'UTF8\' '
                  "LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8'")


def main(target: str = DEMO, journal: bool = True) -> None:
    recreate(target)
    conn = db.connect(target)
    print(importer.run(conn, CHECKLIST))
    with conn.transaction():
        # 以前每天的汇率（编的，当作 10-28 以前从 Yahoo 取的收盘价）；外汇交易中心只给现在的，服务起来再取今天的。
        # 2025 年以前的从建行开始记那天起慢慢涨到 7.3，本位币切成美元、港币时早年的月份也折得了
        early = date(2020, 3, 1)
        n = (date(2025, 1, 1) - early).days
        for k in range(n):
            usd = 6.45 + 0.85 * k / n + 0.02 * math.sin(k / 9)
            for cur, v in (("USD", round(usd, 4)), ("HKD", round(usd / 7.8, 5))):
                conn.execute("INSERT INTO rates (on_date, currency, quote, rate, source) VALUES (%s, %s, 'CNY', %s, 'yahoo')",
                             ((early + timedelta(days=k)).isoformat(), cur, str(v)))
        first = date(2025, 1, 1)
        for k in range((date(2026, 10, 27) - first).days + 1):
            usd = 7.3 - 0.6 * k / 665 + 0.02 * math.sin(k / 9)
            for cur, v in (("USD", round(usd, 4)), ("HKD", round(usd / (7.83 + 0.01 * math.sin(k / 23)), 5))):
                conn.execute("INSERT INTO rates (on_date, currency, quote, rate, source) VALUES (%s, %s, 'CNY', %s, 'yahoo')",
                             ((first + timedelta(days=k)).isoformat(), cur, str(v)))
        # 手记账户的股票：港股每周一个编的收盘价；汇丰港币里还买了美股（和嘉信有同一只），落袋、合并持仓才看得到
        start = date(2026, 8, 31)
        for k in range(0, (date.today() - start).days + 1, 7):
            on = (start + timedelta(days=k)).isoformat()
            for sym, level in (("0005.HK", 90), ("0700.HK", 385), ("2800.HK", 25.3)):
                conn.execute("INSERT INTO prices (on_date, symbol, currency, close) VALUES (%s, %s, 'HKD', %s)",
                             (on, sym, str(round(level * (1 + 0.004 * k / 7 + 0.01 * math.sin(k / 11)), 2))))
        amd = fake_market.bars("AMD")["Close"]
        for k in range(0, (date.today() - start).days + 1):
            d = start + timedelta(days=k)
            if d.weekday() < 5:
                conn.execute("INSERT INTO prices (on_date, symbol, currency, close) VALUES (%s, 'AMD', 'USD', %s)",
                             (d.isoformat(), str(round(float(amd.asof(pd.Timestamp(d))), 2))))
        hsbc = conn.execute("SELECT id FROM accounts WHERE name = '汇丰港币'").fetchone()[0]
        bought = date(2026, 9, 9)
        cost = round(10 * float(amd.asof(pd.Timestamp(bought))) + 5, 2)
        conn.execute("INSERT INTO balances (account_id, currency, on_date, amount, is_opening) VALUES (%s, 'USD', '2026-09-01', '5000', 1)", (hsbc,))
        conn.execute("INSERT INTO trades (account_id, on_date, symbol, side, quantity, amount, currency) VALUES (%s, %s, 'AMD', 'buy', '10', %s, 'USD')",
                     (hsbc, bought.isoformat(), str(cost)))
        # 汇丰港币里的美股标成资产在美国：总览的资产构成按地区看，才有「按账户开在哪」那一行
        conn.execute("INSERT INTO asset_tags (key, region) VALUES ('AMD', 'us')")
    # 编的飞书：设置页上看得到提醒、每周的账户下次什么时候推。检查页面（TRADELEDGER_FAKE_MARKET）不连飞书，编的 App ID 发不出去
    db.set_setting(conn, "feishu", json.dumps({"app_id": "cli_demo0000000000", "secret": "demo-not-a-real-secret-0000",
                                               "user": "ou_demo0000000000"}))
    if not journal:
        return
    # 嘉信的交易日志：编的导出、编的行情，不联网。净值和累计入金从这里写进账本
    fake_market.install()
    schwab = db.journal_account(conn)["id"]
    db.set_setting(conn, pipeline.CHECK_FROM, "2026-10-01")  # 从这天起对汇款（10-21 那笔券商记录里没有，有一条没对上）
    export = json.loads(fake_market.schwab_export())
    # 还拿着的期权：单笔页要看这种样子
    bought = (date.today() - timedelta(days=30)).strftime("%m/%d/%Y")
    expiry = (date.today() + timedelta(days=60)).strftime("%m/%d/%Y")
    export["BrokerageTransactions"].insert(0, {"Date": bought, "Action": "Buy to Open", "Symbol": f"AMD {expiry} 150.00 C", "Description": "CALL 编的公司",
                                               "Quantity": "2", "Price": "$6.40", "Fees & Comm": "$1.30", "Amount": "-$1,281.30"})
    pipeline.add_file(conn, schwab, "编的导出.json", json.dumps(export, ensure_ascii=False))
    pipeline.update_journal(conn, schwab)
    # 编的笔记：报表的策略、错误、情绪和 R 才有东西看
    setups, mistakes, moods = ["突破", "回踩", "财报后漂移"], [["追高"], ["没等回踩", "仓位太大"], ["拿不住"]], ["平静", "急", "犹豫"]
    done = store.load_journal(conn, schwab)["trades"]
    for i, t in enumerate(x for x in done if x["asset"] == "stock" and x["direction"] == "long"):
        if i % 3 == 0:
            db.insert(conn, "trade_notes", {
                "account_id": schwab, "trade_id": t["id"], "setup": setups[i % 9 // 3], "stop": str(round(t["avg_entry"] * 0.96, 2)), "target": None,
                "mistakes": json.dumps(mistakes[i % 9 // 3], ensure_ascii=False) if i % 2 == 0 else None,
                "emotion": moods[i % 9 // 3], "note": "回调到位才进的，第二天放量确认。\n卖早了一点，下次等收盘。" if i % 6 == 0 else None,
                "rating": 3.5 if i % 6 == 0 else None, "reviewed": 1 if i % 6 == 0 else 0})
    print(pipeline.update_journal(conn, schwab))
    # AMP 以前的成交：编的月结单（PDF）一次存进去，和 scripts/import_amp.py 一样；9 月没有月结单（当月没动过）
    amp_id = conn.execute("SELECT id FROM accounts WHERE institution = 'amp'").fetchone()[0]
    for name, raw in fake_amp.statements():
        text = amp.read_pdf(raw)
        store.add_file(conn, amp_id, name, hashlib.sha256(text.encode()).hexdigest(), text)
    pipeline.import_inbox(conn, amp_id)
    pipeline.update_journal(conn, amp_id)
    # 编的日记：一天有交易的，一天没交易的（周末写的计划），月历和走势里才看得到
    closed = sorted({t["exit_date"] for t in store.load_journal(conn, schwab)["trades"]})
    bold = {"type": "text", "marks": [{"type": "bold"}], "text": "今天没追高"}
    red = {"type": "text", "marks": [{"type": "textStyle", "attrs": {"color": "var(--bad)"}}], "text": "下午那笔进早了"}
    item = lambda text: {"type": "listItem", "content": [{"type": "paragraph", "content": [text]}]}  # noqa: E731
    body = {"type": "doc", "content": [{"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "复盘"}]}, {"type": "paragraph", "content": [bold]},
                                       {"type": "bulletList", "content": [item(red), item({"type": "text", "text": "止损都按计划"})]}]}
    plan = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "下周只看半导体。"}]}]}
    days = {closed[-1]: body, closed[-3]: body, (date.fromisoformat(closed[-2]) + timedelta(days=(5 - date.fromisoformat(closed[-2]).weekday()) % 7 or 7)).isoformat(): plan}
    for day, doc in days.items():
        db.insert(conn, "journal_days", {"day": day, "body": json.dumps(doc, ensure_ascii=False), "updated_at": f"{day}T20:00:00+08:00"})
    # 比券商记录新的转账（编的导出只到昨天）：净值还没算，先算进嘉信的现值和投入（calc.synced_pending），账户和每月的页面上写明
    today = calc.today_bj().isoformat()
    from_hsbc = conn.execute("SELECT id FROM accounts WHERE name = '汇丰港币'").fetchone()[0]
    db.insert(conn, "moves", {"on_date": today, "from_account": from_hsbc, "from_currency": "USD", "from_amount": "800", "to_account": schwab,
                              "to_currency": "USD", "to_amount": "800", "arrived_on": today, "fees": "[]", "is_opening": 0})
    for name, rules in (("趋势回调", "回调到 MA20、缩量企稳以后买，止损放前低下面"), ("财报后漂移", "财报超预期、高开不补缺的，第二天买，拿 10 个交易日")):
        db.insert(conn, "setups", {"name": name, "rules": rules, "position": 0})


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEMO, help="编的库的连接串")
    ap.add_argument("--no-journal", action="store_true", help="哪个账户都没传过交易记录")
    ap.add_argument("--drop", action="store_true", help="删掉编的库")
    a = ap.parse_args()
    if a.drop:
        drop(a.db)
    else:
        main(a.db, not a.no_journal)
