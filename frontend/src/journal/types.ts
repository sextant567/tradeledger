// 交易日志接口（tradeledger/journal/api.py）的数据。字段太多，接口只说是对象，类型写在这里；数字都是后端算好的
// （tradeledger/journal/journal_stats.py），页面只负责显示。没有亏损时利润因子、恢复因子是 "inf"

export type Inf = number | "inf" | null;
/** [日期, buy / sell, 数量, 价格] */
export type Fill = [string, string, number, number];

/** 一笔交易（journal.build_journal）：已平仓的有 exit_date、pnl；持仓中的 open 为真，有 open_quantity、last、realized、unrealized */
export type Trade = {
  id: string;
  symbol: string;
  label: string;
  underlying: string;
  asset: "stock" | "option";
  direction: "long" | "short";
  strategy?: string;
  entry_date: string;
  exit_date?: string;
  days: number;
  quantity: number;
  cost: number | null;
  avg_entry: number | null;
  avg_exit: number | null;
  fees: number | null;
  fills: Fill[];
  /** 开仓时的账户净值（前一个交易日收盘，取整到千位） */
  account_equity?: number | null;
  /** 交易标签（tradeledger/journal/trade_tags.py）：品种和方向、仓位分档；现金类是空的 */
  facets?: { instrument?: string; size?: string };
  /** 最大持仓占开仓时净值（%） */
  measures?: { share_pct: number | null };
  /** 被指派、行权连成的仓位：期权那笔和接来（交出）的股票那笔，合起来的盈亏（期权按内在价值平、股票按当天收盘价成交） */
  assignment?: { kind: string; option_id?: string; stock_id?: string; combined_pnl?: number; open?: boolean };
  pnl?: number;
  nav_pct?: number | null;      // 盈亏占开仓时净值（%）；持仓中的按收盘估值
  return_pct?: number | null;
  gross_pnl?: number | null;    // 不扣手续费的盈亏
  open?: boolean;
  open_quantity?: number;
  last?: number | null;
  realized?: number | null;
  unrealized?: number | null;
};

export type TradeRef = { id: string; label: string; pnl: number; nav?: number | null; exit_date: string };

export type Summary = {
  count: number;
  wins: number;
  losses: number;
  flat: number;
  net: number;
  gross_profit: number;
  gross_loss: number;
  fees: number;
  win_rate: number | null;
  avg_win: number | null;
  avg_loss: number | null;
  payoff: number | null;
  profit_factor: Inf;
  nav?: number | null;  // 每笔占开仓时净值加起来（%）
  largest_win: TradeRef | null;
  largest_loss: TradeRef | null;
  open?: { count: number; pnl: number; nav: number };  // 持仓中的按收盘估值（已实现 + 浮动），不进别的统计
};

export type DayStats = {
  day: string;
  pnl: number;
  nav?: number | null;  // 当天平仓的交易各占开仓时净值，加起来（%）
};

export type Filters = {
  range: string; start: string; end: string; asset: string; direction: string; symbol: string;
  status: string; outcome: string; hold_min: string; hold_max: string;
};

/** 分析模板的显示单位：美元、占开仓时净值 */
export type Unit = "pnl" | "nav";
export type ReportRow = {
  name: string; count: number; wins: number; losses: number; win_rate: number | null; pnl: number; nav: number | null;
  avg_win: number | null; avg_loss: number | null; avg_quantity: number | null; profit_factor: number | null;
};
export type ReportCell = { count: number; win_rate: number | null; pnl: number; nav: number | null };
export type ReportDim = {
  rows: ReportRow[];
  cards: Record<Unit, { best: string | null; worst: string | null }> & { active: string | null; win: string | null };
  cross: { symbols: string[]; cells: ReportCell[][] };
};
export type ReportPart = { tabs: { key: string; name: string; dims: { key: string; name: string }[] }[]; dims: Record<string, ReportDim> };

/** 按筛选算的概览、交易记录、分析（journal_stats.trade_stats） */
export type TradeStats = {
  filters: Filters;
  bounds: [string, string];
  end: string;
  first: string;
  underlyings: string[];
  trade_ids: string[];
  open_ids: string[];
  summary: Summary;
  days: DayStats[];
  curve: [string, number][];
  // 分析的子页签：存好的那份全有，按筛选现算时只有正在看的那几份
  report?: ReportPart;
  distribution?: Distribution;
};

export type Histogram = { start: number; width: number; bins: { low: number; high: number; n: number }[]; total: number };

/** 每笔盈亏占开仓时净值的分布，和剔除最好、最差几笔以后的合计（journal_stats.distribution） */
export type Distribution = {
  histogram: Histogram;
  median: number | null;
  mean: number | null;
  top10: number | null;
  bottom10: number | null;
  without: { drop: number; nav: number; profit_factor: Inf }[];
  best_day: number | null;
  top3_symbols: number | null;
};

/** 区间里账户对一组基准（journal_stats._versus，口径见 tradeledger/journal/performance.py） */
export type Versus = {
  key: string;
  name: string;
  ret: number | null;            // 基准的区间收益（%，含分红）
  excess: number | null;         // 几何超额（%）：(1 + 账户) ÷ (1 + 基准) − 1
  drawdown: number;              // 基准区间内的最大回撤（%）
  shadow_end: number | null;     // 同样的出入金都买它：期末市值
  shadow_pnl: number | null;     // 同样的出入金都买它：赚了多少
  gap: number | null;            // 账户期末 − 同样出入金买它的期末
  shadow_mwr: number | null;     // 同样出入金买它的资金加权收益（%，整段、不年化）
};

export type AccountRange = {
  start: number;
  all: boolean;
  from: string;
  to: string;
  trading_days: number;
  ret: number | null;
  mwr: number | null;            // 资金加权收益（%，整段、不年化）
  pnl: number;
  flow: number;
  drawdown: number;
  drawdown_from: string | null;
  drawdown_to: string | null;
  account_curve: (number | null)[];
  versus: Versus[];
  risk: {
    days: number;
    annual: number | null;       // 满 252 个交易日才年化
    volatility: number;
    sharpe: number | null;
    sharpe_low: number | null;
    sharpe_high: number | null;
    sortino: number | null;
    calmar: number | null;
    worst_day: number;
    worst_5pct: number;
  } | null;
  underwater: [string, number][];
  worst: { peak: string; trough: string; depth: number; down_days: number; recovered: string | null; recover_days: number | null }[];
  flows: {
    totals: { kind: string; name: string; count: number; total: number }[];
    items: { day: string; kind: string; name: string; action: string; symbol: string; value: number }[];
  };
};

export type PeriodRow = {
  name: string; ret: number | null; pnl: number; flow: number; equity: number;
  versus: Record<string, { ret: number | null; excess: number | null }>;
};

/** 一组对比基准：每天收盘的指数（第一天 = 1，和 series 一天对一天） */
export type Benchmark = { key: string; name: string; weights: Record<string, number>; missing: string[]; index: (number | null)[] };

/** 账户页签（journal_stats.account_view）：series 是逐日数据，各档范围从 ranges[*].start 起截 */
export type AccountView = {
  splits?: [string, string, number][];  // 按日线比例调过股数的拆股：日期、代码、比例
  benchmark: string;
  benchmarks: Benchmark[];
  series: {
    day: string[];
    equity: number[];
    deposits: number[];
    flow: number[];
    pnl: number[];
    shadow: (number | null)[];
    long: (number | null)[];
    short: (number | null)[];
    count: (number | null)[];
    exposure: (number | null)[];
  };
  last: { day: string; equity: number; cash: number; invested: number; deposits: number; pnl: number; change: number | null };
  ranges: Record<string, AccountRange>;
  months: PeriodRow[];
  years: PeriodRow[];
  holdings: { name: string; estimated: boolean; asset: string | null; quantity: number | null; price: number | null; value: number; share: number | null }[];
  notices: { warnings: string[]; notes: string[] };
};

/** /api/journal：页头和各页签都要的几项。各页签的数据另取：统计（TradeStats）、交易明细（JournalTrades）、业绩（AccountView） */
export type JournalHead = {
  kind?: "futures";        // 期货账户（AMP）：页面换成 futures.tsx 的那一套，下面股票的几项没有
  as_of: string;
  generated_at?: string;   // 存档才有
  warnings: string[];
  context_note: string | null;
  executions: { count: number; first: string | null; last: string | null };
  summary?: JournalSummary;
  stats_saved: boolean;    // 不筛选时的统计是存好的；false 是现算的（还没存，或者上次重算以后统计的代码改过）
  has_account: boolean;    // 有没有账户数据：没有时没有业绩页签
};

export type JournalSummary = { unrealized_pnl?: number | null; open_trades?: number; realized_pnl_all?: number | null };  // journal.summarize

/** /api/journal/trades：已平仓的和持仓中的交易，哪些算进来看统计的 trade_ids、open_ids */
export type JournalTrades = { trades: Trade[]; open_trades: Trade[] };
