"""建表和升级、修改记录（方案第 13 节）。

金额、汇率、数量都按字符串存（Decimal 的写法），算的时候再转，不经过浮点数。
能在页面上改的表都有 version 一列：改的时候带上读到的版本，对不上说明别的页面改过了，不覆盖。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

BJ = ZoneInfo("Asia/Shanghai")
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "data" / "tradeledger.db"

# 按编号往后加，跑过的记在 schema_migrations 里，不改已经发出去的
MIGRATIONS: list[tuple[int, str | Callable[[sqlite3.Connection], None]]] = [
    (1, """
CREATE TABLE accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  region TEXT NOT NULL CHECK (region IN ('cn', 'hk', 'us', 'other')),
  kind TEXT NOT NULL CHECK (kind IN ('bank', 'broker', 'fund', 'wealth', 'other')),
  method TEXT NOT NULL CHECK (method IN ('polaris', 'holdings', 'balance')),
  last4 TEXT CHECK (last4 IS NULL OR length(last4) <= 4),
  note TEXT,
  closed_on TEXT,
  version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE loans (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  currency TEXT NOT NULL,
  principal TEXT NOT NULL,
  annual_rate_pct TEXT NOT NULL,
  months INTEGER NOT NULL CHECK (months > 0),
  first_due TEXT NOT NULL,
  method TEXT NOT NULL CHECK (method IN ('annuity', 'linear', 'interest_only')),
  contract_payment TEXT,
  account_id INTEGER REFERENCES accounts(id),
  note TEXT,
  settled_on TEXT,
  version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE loan_payments (
  id INTEGER PRIMARY KEY,
  loan_id INTEGER NOT NULL REFERENCES loans(id),
  period INTEGER,
  paid_on TEXT NOT NULL,
  amount TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('scheduled', 'prepay')),
  recalc TEXT CHECK (recalc IS NULL OR recalc IN ('shorten', 'reduce')),
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  CHECK ((kind = 'scheduled' AND period IS NOT NULL) OR (kind = 'prepay' AND period IS NULL))
);
CREATE UNIQUE INDEX loan_payments_one_per_period ON loan_payments(loan_id, period) WHERE period IS NOT NULL;

CREATE TABLE balances (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  currency TEXT NOT NULL,
  on_date TEXT NOT NULL,
  amount TEXT NOT NULL,
  is_opening INTEGER NOT NULL DEFAULT 0,
  opening_invested TEXT,
  version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE positions (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  on_date TEXT NOT NULL,
  symbol TEXT NOT NULL,
  quantity TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE dca_plans (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  name TEXT NOT NULL,
  symbol TEXT,
  amount TEXT NOT NULL,
  currency TEXT NOT NULL,
  from_account INTEGER REFERENCES accounts(id),
  freq TEXT NOT NULL CHECK (freq IN ('monthly', 'weekly', 'biweekly')),
  day INTEGER NOT NULL,
  start_on TEXT NOT NULL,
  end_on TEXT,
  paused_on TEXT,
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE moves (
  id INTEGER PRIMARY KEY,
  on_date TEXT NOT NULL,
  from_account INTEGER REFERENCES accounts(id),
  from_currency TEXT NOT NULL,
  from_amount TEXT NOT NULL,
  to_account INTEGER REFERENCES accounts(id),
  to_currency TEXT NOT NULL,
  to_amount TEXT NOT NULL,
  arrived_on TEXT,
  fees TEXT NOT NULL DEFAULT '[]',
  is_opening INTEGER NOT NULL DEFAULT 0,
  dca_plan_id INTEGER REFERENCES dca_plans(id),
  dca_due TEXT,
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX moves_one_per_dca_due ON moves(dca_plan_id, dca_due) WHERE dca_plan_id IS NOT NULL;

CREATE TABLE rates (
  on_date TEXT NOT NULL,
  currency TEXT NOT NULL,
  cny TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('yahoo', 'manual')),
  PRIMARY KEY (on_date, currency)
);

CREATE TABLE prices (
  on_date TEXT NOT NULL,
  symbol TEXT NOT NULL,
  currency TEXT NOT NULL,
  close TEXT NOT NULL,
  PRIMARY KEY (on_date, symbol)
);

CREATE TABLE polaris_reads (
  id INTEGER PRIMARY KEY,
  fetched_at TEXT NOT NULL,
  day TEXT NOT NULL,
  equity TEXT NOT NULL,
  deposits TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'polaris' CHECK (source IN ('polaris', 'manual'))
);

CREATE TABLE foreign_income (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  year INTEGER NOT NULL,
  currency TEXT NOT NULL,
  realized TEXT,
  dividends TEXT,
  tax_withheld TEXT,
  source TEXT,
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  UNIQUE (account_id, year, currency)
);

CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE changes (
  id INTEGER PRIMARY KEY,
  tbl TEXT NOT NULL,
  pk TEXT NOT NULL,
  op TEXT NOT NULL CHECK (op IN ('insert', 'update', 'delete')),
  before TEXT,
  after TEXT,
  at TEXT NOT NULL
);
"""),
    # 账户加「机构」（tradeledger/institutions.py 里的代号）、地区加新加坡。SQLite 改不了 CHECK，只能重建这张表
    (2, """
CREATE TABLE accounts_new (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  institution TEXT,
  region TEXT NOT NULL CHECK (region IN ('cn', 'hk', 'us', 'sg', 'other')),
  kind TEXT NOT NULL CHECK (kind IN ('bank', 'broker', 'fund', 'wealth', 'other')),
  method TEXT NOT NULL CHECK (method IN ('polaris', 'holdings', 'balance')),
  last4 TEXT CHECK (last4 IS NULL OR length(last4) <= 4),
  note TEXT,
  closed_on TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
INSERT INTO accounts_new (id, name, region, kind, method, last4, note, closed_on, version)
  SELECT id, name, region, kind, method, last4, note, closed_on, version FROM accounts;
DROP TABLE accounts;
ALTER TABLE accounts_new RENAME TO accounts;
"""),
    # 工资这类每月进来的钱：一个收入计划，每期点「到账了」记一条从外面进来的流水，和定投一样
    (3, """
CREATE TABLE income_plans (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  name TEXT NOT NULL,
  amount TEXT NOT NULL,
  currency TEXT NOT NULL,
  freq TEXT NOT NULL CHECK (freq IN ('monthly', 'weekly', 'biweekly')),
  day INTEGER NOT NULL,
  start_on TEXT NOT NULL,
  end_on TEXT,
  paused_on TEXT,
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
ALTER TABLE moves ADD COLUMN income_plan_id INTEGER REFERENCES income_plans(id);
ALTER TABLE moves ADD COLUMN income_due TEXT;
CREATE UNIQUE INDEX moves_one_per_income_due ON moves(income_plan_id, income_due) WHERE income_plan_id IS NOT NULL;
"""),
    # 收入每月不一样，不要计划了：到账一次记一笔税后的，流水上写个名目（工资、奖金……）。
    # 带外键的列删不掉，重建流水这张表；以前按计划确认的，名目用计划的名称
    (4, """
CREATE TABLE moves_new (
  id INTEGER PRIMARY KEY,
  on_date TEXT NOT NULL,
  from_account INTEGER REFERENCES accounts(id),
  from_currency TEXT NOT NULL,
  from_amount TEXT NOT NULL,
  to_account INTEGER REFERENCES accounts(id),
  to_currency TEXT NOT NULL,
  to_amount TEXT NOT NULL,
  arrived_on TEXT,
  fees TEXT NOT NULL DEFAULT '[]',
  is_opening INTEGER NOT NULL DEFAULT 0,
  dca_plan_id INTEGER REFERENCES dca_plans(id),
  dca_due TEXT,
  income_name TEXT,
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
INSERT INTO moves_new (id, on_date, from_account, from_currency, from_amount, to_account, to_currency, to_amount,
                       arrived_on, fees, is_opening, dca_plan_id, dca_due, income_name, note, version)
  SELECT m.id, m.on_date, m.from_account, m.from_currency, m.from_amount, m.to_account, m.to_currency, m.to_amount,
         m.arrived_on, m.fees, m.is_opening, m.dca_plan_id, m.dca_due, p.name, m.note, m.version
  FROM moves m LEFT JOIN income_plans p ON p.id = m.income_plan_id;
DROP TABLE moves;
ALTER TABLE moves_new RENAME TO moves;
CREATE UNIQUE INDEX moves_one_per_dca_due ON moves(dca_plan_id, dca_due) WHERE dca_plan_id IS NOT NULL;
DROP TABLE income_plans;
DELETE FROM changes WHERE tbl = 'income_plans';
"""),
    # 嘉信自动同步（读 Polaris）是固定的一条：建库就有，加不了第二条、删不了、记法改不了（在 insert、update、delete 里拦）
    (5, """
INSERT INTO accounts (name, institution, region, kind, method)
  SELECT '嘉信', 'schwab', 'us', 'broker', 'polaris' WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE method = 'polaris');
"""),
    # 境外收益按年汇总（报个税用）不做了（10-24 定的）：表和它的修改记录一起删
    (6, """
DROP TABLE foreign_income;
DELETE FROM changes WHERE tbl = 'foreign_income';
"""),
    # Polaris 返回里每天的历史（series 的日期、净值、累计入金）也存下来，来源记成 history（10-24 定的）。
    # SQLite 改不了 CHECK，只能重建这张表
    (7, """
CREATE TABLE polaris_reads_new (
  id INTEGER PRIMARY KEY,
  fetched_at TEXT NOT NULL,
  day TEXT NOT NULL,
  equity TEXT NOT NULL,
  deposits TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'polaris' CHECK (source IN ('polaris', 'history', 'manual'))
);
INSERT INTO polaris_reads_new (id, fetched_at, day, equity, deposits, source)
  SELECT id, fetched_at, day, equity, deposits, source FROM polaris_reads;
DROP TABLE polaris_reads;
ALTER TABLE polaris_reads_new RENAME TO polaris_reads;
"""),
    # 贷款加放款日、到期日、计息方式（10-25 定的）：银行按天计息的、首末两期不满一个月的，还款计划和银行一分不差。
    # 计息空着算按月（以前记的修改放回去时新列是空的）
    (8, """
ALTER TABLE loans ADD COLUMN disbursed_on TEXT;
ALTER TABLE loans ADD COLUMN matures_on TEXT;
ALTER TABLE loans ADD COLUMN interest_basis TEXT CHECK (interest_basis IS NULL OR interest_basis IN ('monthly', 'daily'));
"""),
    # 还款加「其中本金」（10-25 定的）：银行写了本金多少的照填，剩下的都是利息；提前还了当期、扣了贴息的，利息差几块不算多还少还。
    # 空着的照以前算（以前记的修改放回去时也是空的）
    (9, """
ALTER TABLE loan_payments ADD COLUMN principal TEXT;
"""),
    # 定投加「每个交易日」（10-25 定的）：不用填哪天，到了扣款日自动记流水；没扣成的那天标出来（dca_skips）；
    # 勾了「美股休市也不扣」的美股放假那天也不扣（空着算不勾，以前记的修改放回去时是空的）。
    # 哪天放假按国务院每年的放假安排，联网取了存在 cn_holidays（一年一行，days 是空的说明还没发）。
    # SQLite 改不了 CHECK，重建定投计划这张表
    (10, """
CREATE TABLE dca_plans_new (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  name TEXT NOT NULL,
  symbol TEXT,
  amount TEXT NOT NULL,
  currency TEXT NOT NULL,
  from_account INTEGER REFERENCES accounts(id),
  freq TEXT NOT NULL CHECK (freq IN ('monthly', 'weekly', 'biweekly', 'daily')),
  day INTEGER CHECK (day IS NOT NULL OR freq = 'daily'),
  skip_us_holidays INTEGER,
  start_on TEXT NOT NULL,
  end_on TEXT,
  paused_on TEXT,
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
INSERT INTO dca_plans_new (id, account_id, name, symbol, amount, currency, from_account, freq, day, start_on, end_on,
                           paused_on, note, version)
  SELECT id, account_id, name, symbol, amount, currency, from_account, freq, day, start_on, end_on, paused_on, note, version
  FROM dca_plans;
DROP TABLE dca_plans;
ALTER TABLE dca_plans_new RENAME TO dca_plans;
CREATE TABLE dca_skips (
  id INTEGER PRIMARY KEY,
  plan_id INTEGER NOT NULL REFERENCES dca_plans(id),
  due TEXT NOT NULL,
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  UNIQUE (plan_id, due)
);
CREATE TABLE cn_holidays (
  year INTEGER PRIMARY KEY,
  days TEXT NOT NULL,
  fetched_at TEXT NOT NULL
);
"""),
    # 对话（10-26 加的，方案第 19 节）：「对话」页签的历史会话、说过的话、模型填的草稿。不是账，不记修改记录；
    # 删一个会话连它的话和草稿一起删（草稿存进账本的那几条不受影响）。tool_calls 是模型调的工具，原样存着，下一轮发回给它
    (11, """
CREATE TABLE chats (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE chat_messages (
  id INTEGER PRIMARY KEY,
  chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
  content TEXT NOT NULL,
  tool_calls TEXT,
  at TEXT NOT NULL
);
CREATE INDEX chat_messages_chat ON chat_messages (chat_id, id);
CREATE TABLE chat_drafts (
  id INTEGER PRIMARY KEY,
  message_id INTEGER NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
  call_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  data TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'saved', 'dropped')),
  saved TEXT,
  at TEXT NOT NULL
);
CREATE INDEX chat_drafts_message ON chat_drafts (message_id);
"""),
    # 股票（10-28 定的，方案第 5 节「股票」）：任何账户都能有持仓，不再分按持仓、按余额两种记法（都存成 balance，
    # 只有 polaris 是自动同步那条）；加「买卖」（买了、卖了多少股，付了、收到多少钱），现金和股数一起变；持仓加平均成本（每股，
    # App 上照抄，空着的按那天的收盘价算）。港股代码统一成 Yahoo 的写法：四位，00700.HK 存成 0700.HK（五位的 Yahoo 取不到）；
    # 上海写成 .SH 的改成 .SS。价格表不用改：写成五位、.SH 的从来没取到过价格
    (12, """
CREATE TABLE trades (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  on_date TEXT NOT NULL,
  symbol TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
  quantity TEXT NOT NULL,
  amount TEXT NOT NULL,
  currency TEXT NOT NULL,
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
ALTER TABLE positions ADD COLUMN avg_cost TEXT;
UPDATE accounts SET method = 'balance' WHERE method = 'holdings';
UPDATE positions SET symbol = printf('%04d.HK', CAST(substr(symbol, 1, length(symbol) - 3) AS INTEGER))
  WHERE symbol GLOB '?*.HK' AND substr(symbol, 1, length(symbol) - 3) NOT GLOB '*[^0-9]*';
UPDATE positions SET symbol = substr(symbol, 1, length(symbol) - 3) || '.SS' WHERE symbol GLOB '?*.SH';
"""),
    # 汇率按货币对存（10-28 定的，方案第 9 节）：1 currency 合多少 quote。人民币、美元、港币两两之间都直接从 Yahoo 取，
    # 不再用两种对人民币的相除（相除的美元兑港币和直接取的差到小数第三位，有的天差 0.03）。以前存的都是对人民币的；
    # 主键变了，SQLite 只能重建这张表
    (13, """
CREATE TABLE rates_new (
  on_date TEXT NOT NULL,
  currency TEXT NOT NULL,
  quote TEXT NOT NULL,
  rate TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('yahoo', 'manual')),
  PRIMARY KEY (on_date, currency, quote)
);
INSERT INTO rates_new (on_date, currency, quote, rate, source) SELECT on_date, currency, 'CNY', cny, source FROM rates;
DROP TABLE rates;
ALTER TABLE rates_new RENAME TO rates;
"""),
    # 汇率只从中国外汇交易中心取（10-28 晚上定的，方案第 9 节）：只存和人民币之间的，美元兑港币删掉，美元和港币之间用
    # 两个对人民币的相除。来源多一种 cfets，以前从 Yahoo 取的留着；CHECK 改了，SQLite 只能重建这张表
    (14, """
CREATE TABLE rates_new (
  on_date TEXT NOT NULL,
  currency TEXT NOT NULL,
  quote TEXT NOT NULL,
  rate TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('cfets', 'yahoo', 'manual')),
  PRIMARY KEY (on_date, currency, quote)
);
INSERT INTO rates_new (on_date, currency, quote, rate, source)
  SELECT on_date, currency, quote, rate, source FROM rates WHERE 'CNY' IN (currency, quote);
DROP TABLE rates;
ALTER TABLE rates_new RENAME TO rates;
"""),
    # 对话的模型只填一个接口地址和 key，不分是哪家的（10-28 夜里定的，方案第 20 节）；设置页上挑默认模型，
    # 对话页上换的只换那一个对话（记在 chats 的 model，空着是用默认模型）。以前存的见 _one_llm
    (15, "ALTER TABLE chats ADD COLUMN model TEXT"),
    (16, lambda conn: _one_llm(conn)),
    # 类型加「期货」（10-29 定的，方案第 5 节）：期货公司、期货商按机构定是期货，不算券商；内地的期货户不算进「内地的现金」，
    # 不记股票的持仓、买卖。SQLite 改不了 CHECK，只能重建这张表
    (17, """
CREATE TABLE accounts_new (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  institution TEXT,
  region TEXT NOT NULL CHECK (region IN ('cn', 'hk', 'us', 'sg', 'other')),
  kind TEXT NOT NULL CHECK (kind IN ('bank', 'broker', 'futures', 'fund', 'wealth', 'other')),
  method TEXT NOT NULL CHECK (method IN ('polaris', 'holdings', 'balance')),
  last4 TEXT CHECK (last4 IS NULL OR length(last4) <= 4),
  note TEXT,
  closed_on TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
INSERT INTO accounts_new (id, name, institution, region, kind, method, last4, note, closed_on, version)
  SELECT id, name, institution, region, kind, method, last4, note, closed_on, version FROM accounts;
DROP TABLE accounts;
ALTER TABLE accounts_new RENAME TO accounts;
"""),
    # 交易日志（11-03 定的，方案第 21 节）：从 Polaris 搬过来，成交、流水、快照、笔记都按账户分开。金额、数量照规矩按字符串存，
    # 日线是行情不是账，按 REAL 存。嘉信的净值以后从交易日志算（读数的来源加 journal），不再读 Polaris（第 2 节）
    (18, """
CREATE TABLE journal_files (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  name TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  content TEXT NOT NULL,
  uploaded_at TEXT NOT NULL,
  UNIQUE (account_id, sha256)
);
CREATE TABLE executions (
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  id TEXT NOT NULL,
  trade_date TEXT NOT NULL,
  sequence INTEGER NOT NULL,
  symbol TEXT NOT NULL,
  side TEXT NOT NULL,
  quantity TEXT NOT NULL,
  price TEXT NOT NULL,
  fees TEXT NOT NULL,
  amount TEXT,
  action TEXT NOT NULL,
  description TEXT,
  multiplier TEXT NOT NULL DEFAULT '1',
  source TEXT NOT NULL,
  imported_at TEXT NOT NULL,
  PRIMARY KEY (account_id, id)
);
CREATE INDEX executions_day ON executions (account_id, trade_date);
CREATE TABLE cash_flows (
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  id TEXT NOT NULL,
  flow_date TEXT NOT NULL,
  action TEXT NOT NULL,
  symbol TEXT,
  description TEXT,
  amount TEXT NOT NULL,
  source TEXT NOT NULL,
  imported_at TEXT NOT NULL,
  PRIMARY KEY (account_id, id)
);
CREATE TABLE account_snapshots (
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  day TEXT NOT NULL,
  equity REAL NOT NULL,
  cash REAL NOT NULL,
  net_deposits REAL NOT NULL,
  positions TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (account_id, day)
);
CREATE TABLE trade_notes (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  trade_id TEXT NOT NULL,
  setup TEXT,
  stop TEXT,
  target TEXT,
  mistakes TEXT,
  emotion TEXT,
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  UNIQUE (account_id, trade_id)
);
CREATE TABLE setups (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  rules TEXT,
  hold_days INTEGER,
  stop TEXT,
  risk_pct TEXT,
  entry TEXT,
  exit TEXT,
  position INTEGER NOT NULL DEFAULT 0,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE trade_reviews (
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  period_end TEXT NOT NULL,
  period_start TEXT NOT NULL,
  model TEXT,
  body TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (account_id, period_end)
);
CREATE TABLE symbol_renames (
  old TEXT PRIMARY KEY,
  new TEXT NOT NULL,
  effective TEXT,
  name TEXT,
  source TEXT,
  added TEXT
);
CREATE TABLE symbol_profiles (
  symbol TEXT PRIMARY KEY,
  type TEXT,
  sector TEXT,
  name TEXT,
  missing_on TEXT,
  earnings TEXT,
  earnings_on TEXT
);
CREATE TABLE journal_bars (
  symbol TEXT NOT NULL,
  day TEXT NOT NULL,
  open REAL NOT NULL,
  high REAL NOT NULL,
  low REAL NOT NULL,
  close REAL NOT NULL,
  volume REAL NOT NULL,
  split REAL NOT NULL DEFAULT 1,
  PRIMARY KEY (symbol, day)
) WITHOUT ROWID;
CREATE TABLE journal_cache (
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  part TEXT NOT NULL,
  built_at TEXT NOT NULL,
  body TEXT NOT NULL,
  PRIMARY KEY (account_id, part)
);
CREATE TABLE polaris_reads_new (
  id INTEGER PRIMARY KEY,
  fetched_at TEXT NOT NULL,
  day TEXT NOT NULL,
  equity TEXT NOT NULL,
  deposits TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'polaris' CHECK (source IN ('polaris', 'history', 'manual', 'journal'))
);
INSERT INTO polaris_reads_new (id, fetched_at, day, equity, deposits, source)
  SELECT id, fetched_at, day, equity, deposits, source FROM polaris_reads;
DROP TABLE polaris_reads;
ALTER TABLE polaris_reads_new RENAME TO polaris_reads;
DELETE FROM settings WHERE key IN ('polaris_url', 'polaris_error');
"""),
    # 账本重构（11-04 定的，方案第 22 节）：资产在哪看标的，股票的发行人所在国从 Yahoo 取（'' 是问过了没有），ETF、基金、理财取不到真实分布，
    # 手动标（key 是代码，或者 a<账户编号>）；汇到导入账户的流水和券商记录的入金一条对一条，手动配的存在这里
    (19, """
ALTER TABLE symbol_profiles ADD COLUMN country TEXT;
CREATE TABLE asset_tags (
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  region TEXT NOT NULL CHECK (region IN ('cn', 'hk', 'us', 'sg', 'other')),
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE transfer_links (
  id INTEGER PRIMARY KEY,
  move_id INTEGER REFERENCES moves(id),
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  flow_id TEXT NOT NULL,
  other_account_id INTEGER REFERENCES accounts(id),
  other_flow_id TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  UNIQUE (account_id, flow_id)
);
"""),
    # 用途（第 22 节）：投资页里分开比定投和主动，空着的按有没有定投计划定
    (20, "ALTER TABLE accounts ADD COLUMN purpose TEXT CHECK (purpose IS NULL OR purpose IN ('dca', 'active'))"),
    # 每月存档（第 22 节）：过完的月份存一份结果，之后变了才看得出来；不是账，不进修改记录
    (21, """
CREATE TABLE monthly_archive (
  month TEXT NOT NULL,
  base TEXT NOT NULL,
  body TEXT NOT NULL,
  archived_at TEXT NOT NULL,
  PRIMARY KEY (month, base)
);
"""),
    (22, """
ALTER TABLE symbol_profiles DROP COLUMN sector;
ALTER TABLE symbol_profiles DROP COLUMN earnings;
ALTER TABLE symbol_profiles DROP COLUMN earnings_on;
"""),
    (23, """
ALTER TABLE trade_notes ADD COLUMN rating REAL CHECK (rating IS NULL OR (rating >= 0.5 AND rating <= 5));
ALTER TABLE trade_notes ADD COLUMN reviewed INTEGER NOT NULL DEFAULT 0 CHECK (reviewed IN (0, 1));
"""),
    (24, """
CREATE TABLE journal_days (
  id INTEGER PRIMARY KEY,
  day TEXT NOT NULL UNIQUE,
  body TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1
);
"""),
]

# 10-28 晚上那版设置页：智谱、千问云分开填，接口地址没改过的不存（用下面这两个），没挑过模型的用那家的这个
_OLD_LLM = {"glm": ("https://open.bigmodel.cn/api/paas/v4", "glm-5.3-flashx"),
            "qianwen": ("https://maas.qianwenaiapi.com/compatible-mode/v1", "qwen3.7-plus")}

# 页面上能增改删的表和它们的列（除了 id、version）；表名、列名只从这里来，不拼用户给的字符串
COLUMNS: dict[str, list[str]] = {
    "accounts": ["name", "institution", "region", "kind", "method", "last4", "note", "closed_on", "purpose"],
    "loans": ["name", "currency", "principal", "annual_rate_pct", "months", "first_due", "method",
              "contract_payment", "account_id", "note", "settled_on", "disbursed_on", "matures_on", "interest_basis"],
    "loan_payments": ["loan_id", "period", "paid_on", "amount", "kind", "recalc", "note", "principal"],
    "balances": ["account_id", "currency", "on_date", "amount", "is_opening", "opening_invested"],
    "positions": ["account_id", "on_date", "symbol", "quantity", "avg_cost"],
    "trades": ["account_id", "on_date", "symbol", "side", "quantity", "amount", "currency", "note"],
    "dca_plans": ["account_id", "name", "symbol", "amount", "currency", "from_account", "freq", "day",
                  "skip_us_holidays", "start_on", "end_on", "paused_on", "note"],
    "dca_skips": ["plan_id", "due", "note"],
    "moves": ["on_date", "from_account", "from_currency", "from_amount", "to_account", "to_currency",
              "to_amount", "arrived_on", "fees", "is_opening", "dca_plan_id", "dca_due", "income_name", "note"],
    "trade_notes": ["account_id", "trade_id", "setup", "stop", "target", "mistakes", "emotion", "note", "rating", "reviewed"],
    "setups": ["name", "rules", "hold_days", "stop", "risk_pct", "entry", "exit", "position"],
    "journal_days": ["day", "body", "updated_at"],
    "asset_tags": ["key", "region"],
    "transfer_links": ["move_id", "account_id", "flow_id", "other_account_id", "other_flow_id"],
}

# 删一行时一起删的下级（都记修改记录，放回去时能一起回来）
CHILDREN: dict[str, list[tuple[str, str]]] = {
    "loans": [("loan_payments", "loan_id")],
    "dca_plans": [("dca_skips", "plan_id")],
    "moves": [("transfer_links", "move_id")],
}


class NotFound(Exception):
    pass


class Conflict(Exception):
    """版本对不上：这一条在别处改过了。"""


class Refused(Exception):
    """不让存：比如像完整卡号的数字、还有记录的账户要删。"""


def now_bj() -> datetime:
    return datetime.now(BJ)


def db_path() -> Path:
    return Path(os.environ.get("TRADELEDGER_DB", DEFAULT_PATH))


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(path) if path else db_path()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    todo = [(v, sql) for v, sql in MIGRATIONS if v not in done]
    if not todo:
        return
    # 重建表的升级要先关外键（在事务里关不了），每一版升级完查一遍外键对得上再提交
    fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for version, sql in todo:
            conn.execute("BEGIN")
            try:
                if callable(sql):
                    sql(conn)
                else:
                    for stmt in _split(sql):
                        conn.execute(stmt)
                bad = conn.execute("PRAGMA foreign_key_check").fetchall()
                if bad:
                    raise RuntimeError(f"升级到第 {version} 版以后有 {len(bad)} 处外键对不上，没升级")
                conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                             (version, now_bj().isoformat(timespec="seconds")))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    finally:
        conn.execute(f"PRAGMA foreign_keys = {'ON' if fk else 'OFF'}")


def _split(sql: str) -> list[str]:
    return [s.strip() for s in sql.split(";") if s.strip()]


def _one_llm(conn: sqlite3.Connection) -> None:
    """第 16 版：以前智谱、千问云分开存的（settings 的 llm 是 {"glm": {base, key}, "qianwen": …}，chat_model 是挑的
    {platform, model}，chat_models 是各家取到的列表），留现在用的那家：对话页上挑过、那家还有 key 的；没挑过的先智谱后
    千问云，和以前一样。它的接口地址（没改过的写上默认的）和 key 成了唯一的那个，挑的模型（没挑过的是那家默认的）成了默认模型。
    哪家都没 key 的清掉，在设置页上重新填。"""
    def read(key: str):
        try:
            return json.loads(setting(conn, key) or "null")
        except ValueError:
            return None

    old, pick, lists = read("llm"), read("chat_model"), read("chat_models")
    old, pick, lists = (x if isinstance(x, dict) else {} for x in (old, pick, lists))
    have = [p for p in _OLD_LLM if isinstance(old.get(p), dict) and old[p].get("key")]
    if not have:
        for key in ("llm", "chat_model", "chat_models"):
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        return
    p = pick.get("platform") if pick.get("platform") in have else have[0]
    base, model = _OLD_LLM[p]
    if pick.get("platform") == p and isinstance(pick.get("model"), str) and pick["model"]:
        model = pick["model"]
    for key, value in (("llm", json.dumps({"base": old[p].get("base") or base, "key": old[p]["key"]})),
                       ("chat_model", model),
                       ("chat_models", json.dumps(lists[p], ensure_ascii=False) if isinstance(lists.get(p), dict) else None)):
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                     (key, value))


# ---------- 读 ----------

def rows(conn: sqlite3.Connection, sql: str, args: tuple | list = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, args)]


def get(conn: sqlite3.Connection, table: str, id: int) -> dict | None:
    _check_table(table)
    r = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (id,)).fetchone()
    return dict(r) if r else None


def polaris_account(conn: sqlite3.Connection) -> dict:
    """净值从交易日志算的嘉信那条：第 5 版升级建的，固定一条。"""
    return rows(conn, "SELECT * FROM accounts WHERE method = 'polaris'")[0]


def load_all(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """算页面要的数时一次读全部（个人账本，几千行以内）。"""
    out = {t: rows(conn, f"SELECT * FROM {t} ORDER BY id") for t in COLUMNS}
    out["rates"] = rows(conn, "SELECT * FROM rates ORDER BY currency, quote, on_date")
    out["prices"] = rows(conn, "SELECT * FROM prices ORDER BY symbol, on_date")
    out["polaris_reads"] = rows(conn, "SELECT * FROM polaris_reads ORDER BY day, id")
    out["cn_holidays"] = rows(conn, "SELECT * FROM cn_holidays ORDER BY year")
    # 资产类别、资产在哪（第 22 节）：嘉信的现金和持仓在快照里，股票的类别和所在国在 symbol_profiles
    out["symbol_profiles"] = rows(conn, "SELECT symbol, type, name, country FROM symbol_profiles")
    out["journal_snapshots"] = rows(conn, "SELECT account_id, day, cash, positions FROM account_snapshots")
    # 汇款配对（第 22 节）：券商记录的资金流水
    out["cash_flows"] = rows(conn, "SELECT account_id, id, flow_date, action, symbol, description, amount FROM cash_flows ORDER BY flow_date, id")
    # 券商记录到哪天（汇款配对：比这新的流水还没导入，不算没对上）
    out["journal_record_days"] = {r[0]: r[1] for r in conn.execute(
        "SELECT account_id, max(d) FROM (SELECT account_id, flow_date d FROM cash_flows UNION ALL SELECT account_id, trade_date d FROM executions) GROUP BY account_id")}
    # 导入账户每天的明细，每月拆投资涨跌用（第 22 节）：只读账本要的这一份，不读整份交易日志
    out["journal_ledger"] = {r["account_id"]: json.loads(r["body"]) for r in
                             conn.execute("SELECT account_id, body FROM journal_cache WHERE part = 'ledger'")}
    # 对话的 key（settings 的 llm）只在调模型时读（chat.config），不跟着整页的数走
    out["settings"] = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings WHERE key != 'llm'")}
    return out


def setting(conn: sqlite3.Connection, key: str) -> str | None:
    r = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return r[0] if r else None


def set_setting(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    with conn:
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))


# ---------- 改，每改一行记一条 ----------

# 连续 12 位以上的数字（中间的空格、横线不算）像完整卡号、账号；18 位带 X 结尾的像身份证号
_LONG_DIGITS = re.compile(r"\d{12,}|\d{17}[Xx]")


def check_sensitive(data: dict) -> None:
    for k, v in data.items():
        if k not in ("flow_id", "other_flow_id") and isinstance(v, str) and _LONG_DIGITS.search(re.sub(r"[\s-]", "", v)):  # 这两个是算出来的指纹
            raise Refused(f"「{k}」里有一串像完整卡号、账号或身份证号的数字，不存；账户只存名称和后四位")
    last4 = data.get("last4")
    if last4 is not None and len(str(last4)) > 4:
        raise Refused("账号只存后四位")


def log_change(conn: sqlite3.Connection, table: str, pk: str, op: str,
               before: dict | None, after: dict | None) -> None:
    conn.execute(
        "INSERT INTO changes (tbl, pk, op, before, after, at) VALUES (?, ?, ?, ?, ?, ?)",
        (table, pk, op,
         json.dumps(before, ensure_ascii=False) if before is not None else None,
         json.dumps(after, ensure_ascii=False) if after is not None else None,
         now_bj().isoformat(timespec="seconds")),
    )


def insert(conn: sqlite3.Connection, table: str, data: dict) -> dict:
    with conn:
        return insert_in_tx(conn, table, data)


def insert_in_tx(conn: sqlite3.Connection, table: str, data: dict) -> dict:
    """不自己提交，给导入用（一份清单全部成功或者一条都不写）。"""
    cols = _clean(table, data)
    check_sensitive(cols)
    if table == "accounts" and cols.get("method") == "polaris":
        raise Refused("净值从交易日志算的账户只有一条，建库时就有了")
    names = ", ".join(cols)
    marks = ", ".join("?" for _ in cols)
    cur = conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", list(cols.values()))
    row = get(conn, table, cur.lastrowid)
    log_change(conn, table, str(row["id"]), "insert", None, row)
    return row


def update(conn: sqlite3.Connection, table: str, id: int, data: dict, version: int) -> dict:
    with conn:
        return update_in_tx(conn, table, id, data, version)


def update_in_tx(conn: sqlite3.Connection, table: str, id: int, data: dict, version: int) -> dict:
    """不自己提交，给对话里存草稿用（改、撤销刚才那张和存这张一起成、一起不成）。"""
    cols = _clean(table, data)
    check_sensitive(cols)
    before = get(conn, table, id)
    if before is None:
        raise NotFound(f"{table} 没有编号 {id}")
    if before["version"] != version:
        raise Conflict(f"这一条在别处改过了（现在是第 {before['version']} 版），刷新以后再改")
    if table == "accounts" and (before["method"] == "polaris") != (cols.get("method", before["method"]) == "polaris"):
        raise Refused("净值从交易日志算的那条记法改不了；别的账户也改不成这种记法")
    sets = ", ".join(f"{c} = ?" for c in cols)
    conn.execute(f"UPDATE {table} SET {sets}, version = version + 1 WHERE id = ?", [*cols.values(), id])
    after = get(conn, table, id)
    log_change(conn, table, str(id), "update", before, after)
    return after


def delete(conn: sqlite3.Connection, table: str, id: int, version: int | None = None) -> None:
    with conn:
        delete_in_tx(conn, table, id, version)


def delete_in_tx(conn: sqlite3.Connection, table: str, id: int, version: int | None = None) -> None:
    _check_table(table)
    before = get(conn, table, id)
    if before is None:
        raise NotFound(f"{table} 没有编号 {id}")
    if version is not None and before["version"] != version:
        raise Conflict(f"这一条在别处改过了（现在是第 {before['version']} 版），刷新以后再删")
    if table == "accounts" and before["method"] == "polaris":
        raise Refused("净值从交易日志算的那条删不了；不用了可以填「关掉的日期」")
    for child, fk in CHILDREN.get(table, []):
        for c in rows(conn, f"SELECT * FROM {child} WHERE {fk} = ?", (id,)):
            conn.execute(f"DELETE FROM {child} WHERE id = ?", (c["id"],))
            log_change(conn, child, str(c["id"]), "delete", c, None)
    try:
        conn.execute(f"DELETE FROM {table} WHERE id = ?", (id,))
    except sqlite3.IntegrityError:
        raise Refused("还有别的记录用着这一条（比如账户下面的余额、流水），删不了；账户可以填「关掉的日期」")
    log_change(conn, table, str(id), "delete", before, None)


def list_changes(conn: sqlite3.Connection, limit: int = 200) -> list[dict]:
    out = rows(conn, "SELECT * FROM changes ORDER BY id DESC LIMIT ?", (limit,))
    for c in out:
        c["before"] = json.loads(c["before"]) if c["before"] else None
        c["after"] = json.loads(c["after"]) if c["after"] else None
    return out


def revert(conn: sqlite3.Connection, change_id: int) -> None:
    """把一条修改放回去：插入的删掉，改过的改回去，删掉的加回来（还用原来的编号）。放回去本身也记一条。"""
    with conn:
        revert_in_tx(conn, change_id)


def revert_in_tx(conn: sqlite3.Connection, change_id: int, strict: bool = False) -> None:
    """strict：那一条后来又改过的不放回去（对话里撤销、改刚存的那张用，免得把页面上后来改的盖掉）。"""
    c = conn.execute("SELECT * FROM changes WHERE id = ?", (change_id,)).fetchone()
    if c is None:
        raise NotFound(f"没有第 {change_id} 条修改记录")
    table, op = c["tbl"], c["op"]
    before = json.loads(c["before"]) if c["before"] else None
    after = json.loads(c["after"]) if c["after"] else None
    _check_table(table)
    pk = int(c["pk"])
    current = get(conn, table, pk)
    if strict and op != "delete" and current is not None and current["version"] != after["version"]:
        raise Conflict("这一条存了以后在页面上又改过，在这里撤销不了，去页面上改")
    if op == "insert":
        if current is None:
            raise Conflict("这一条已经不在了")
        delete_in_tx(conn, table, pk)
    elif op == "update":
        if current is None:
            raise Conflict("这一条已经删掉了，先放回删除那一条")
        # 加列以前记的修改没有新列，按空的放回去
        update_in_tx(conn, table, pk, {k: before.get(k) for k in COLUMNS[table]}, current["version"])
    else:
        if current is not None:
            raise Conflict("这个编号已经有一条了")
        cols = {"id": pk, **{k: before.get(k) for k in COLUMNS[table]}, "version": before["version"] + 1}
        names = ", ".join(cols)
        conn.execute(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' for _ in cols)})", list(cols.values()))
        log_change(conn, table, str(pk), "insert", None, get(conn, table, pk))


# ---------- 小工具 ----------

def _check_table(table: str) -> None:
    if table not in COLUMNS:
        raise NotFound(f"没有 {table} 这张表")


def _clean(table: str, data: dict) -> dict:
    _check_table(table)
    unknown = set(data) - set(COLUMNS[table])
    if unknown:
        raise Refused(f"{table} 没有这些列：{', '.join(sorted(unknown))}")
    return {k: _store(v) for k, v in data.items()}


def _store(v):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    if v is None or isinstance(v, (int, str)):
        return v
    return str(v)
