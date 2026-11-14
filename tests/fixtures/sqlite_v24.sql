-- SQLite 第 24 版建完的样子（换库以前的 tradeledger/db.py 跑完全部升级，从 sqlite_master 导出来的）。
-- 只给换库的测试用（tests/test_pg_schema.py）：搬家脚本删的时候一起删（docs/postgres.md 第 8 节 6）。
CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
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
, disbursed_on TEXT, matures_on TEXT, interest_basis TEXT CHECK (interest_basis IS NULL OR interest_basis IN ('monthly', 'daily')));
CREATE TABLE loan_payments (
  id INTEGER PRIMARY KEY,
  loan_id INTEGER NOT NULL REFERENCES loans(id),
  period INTEGER,
  paid_on TEXT NOT NULL,
  amount TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('scheduled', 'prepay')),
  recalc TEXT CHECK (recalc IS NULL OR recalc IN ('shorten', 'reduce')),
  note TEXT,
  version INTEGER NOT NULL DEFAULT 1, principal TEXT,
  CHECK ((kind = 'scheduled' AND period IS NOT NULL) OR (kind = 'prepay' AND period IS NULL))
);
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
, avg_cost TEXT);
CREATE TABLE prices (
  on_date TEXT NOT NULL,
  symbol TEXT NOT NULL,
  currency TEXT NOT NULL,
  close TEXT NOT NULL,
  PRIMARY KEY (on_date, symbol)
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
CREATE TABLE "moves" (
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
CREATE TABLE "dca_plans" (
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
CREATE TABLE chats (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
, model TEXT);
CREATE TABLE chat_messages (
  id INTEGER PRIMARY KEY,
  chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
  content TEXT NOT NULL,
  tool_calls TEXT,
  at TEXT NOT NULL
);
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
CREATE TABLE "rates" (
  on_date TEXT NOT NULL,
  currency TEXT NOT NULL,
  quote TEXT NOT NULL,
  rate TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('cfets', 'yahoo', 'manual')),
  PRIMARY KEY (on_date, currency, quote)
);
CREATE TABLE "accounts" (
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
, purpose TEXT CHECK (purpose IS NULL OR purpose IN ('dca', 'active')));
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
  version INTEGER NOT NULL DEFAULT 1, rating REAL CHECK (rating IS NULL OR (rating >= 0.5 AND rating <= 5)), reviewed INTEGER NOT NULL DEFAULT 0 CHECK (reviewed IN (0, 1)),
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
  name TEXT,
  missing_on TEXT,
  country TEXT);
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
CREATE TABLE "polaris_reads" (
  id INTEGER PRIMARY KEY,
  fetched_at TEXT NOT NULL,
  day TEXT NOT NULL,
  equity TEXT NOT NULL,
  deposits TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'polaris' CHECK (source IN ('polaris', 'history', 'manual', 'journal'))
);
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
CREATE TABLE monthly_archive (
  month TEXT NOT NULL,
  base TEXT NOT NULL,
  body TEXT NOT NULL,
  archived_at TEXT NOT NULL,
  PRIMARY KEY (month, base)
);
CREATE TABLE journal_days (
  id INTEGER PRIMARY KEY,
  day TEXT NOT NULL UNIQUE,
  body TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX loan_payments_one_per_period ON loan_payments(loan_id, period) WHERE period IS NOT NULL;
CREATE UNIQUE INDEX moves_one_per_dca_due ON moves(dca_plan_id, dca_due) WHERE dca_plan_id IS NOT NULL;
CREATE INDEX chat_messages_chat ON chat_messages (chat_id, id);
CREATE INDEX chat_drafts_message ON chat_drafts (message_id);
CREATE INDEX executions_day ON executions (account_id, trade_date);
