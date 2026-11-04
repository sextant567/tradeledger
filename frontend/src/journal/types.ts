// 交易日志接口（tradeledger/journal/api.py）的数据。字段太多，接口只说是对象，类型写在这里；数字都是后端算好的
// （tradeledger/journal/journal_stats.py），页面只负责显示。没有亏损时利润因子、恢复因子是 "inf"

export type Inf = number | "inf" | null;
/** [日期, buy / sell, 数量, 价格] */
export type Fill = [string, string, number, number];

export type SignalView = {
  as_of: string;
  swing_stance: string;
  swing_confidence: number;
  position_stance: string;
  position_confidence: number;
};

export type TradeNote = {
  setup?: string | null;
  stop?: number | null;
  target?: number | null;
  plan_rr?: number | null;
  mistakes: string[];
  emotion?: string | null;
  text?: string | null;
  problems: string[];
};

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
  ai: SignalView | null;
  relation: string;
  scaling: string;
  exit_style: string;
  previous_day: string | null;
  previous_day_pnl: number | null;
  streak: number;
  /** 开仓当天的仓位占净值 ÷ 之前 20 笔同一类品种的中位数（trade_tags.measure） */
  size_ratio?: number | null;
  reentry_days: number | null;
  /** 开仓当天账户一共开了几笔、同一标的当天开了几笔（这笔是第几笔）、开仓时的账户净值（取整到千位） */
  day_entries?: number;
  same_symbol_day?: { total: number; nth: number };
  account_equity?: number | null;
  /** 开仓前的下单前检查（tradeledger/journal/trade_checks.py）：检查记录以前开的、期权、做空、现金类没有这一项 */
  check?: TradeCheck;
  /** 交易标签 v2（tradeledger/journal/trade_tags.py）：每个面一个值（FACETS 的键 → 值，现金类是空的），违规清单多选 */
  facets?: Record<string, string>;
  violations?: string[];
  leveraged?: boolean;
  /** 要跨交易算的数：仓位、开仓风险占净值和按什么算的、仓位倍数、开仓那天的总风险、回撤、现金 */
  measures?: {
    share_pct: number | null; day_share_pct: number | null; risk_pct: number | null; risk_basis: string | null;
    levered_pct: number | null; size_ratio?: number | null; heat_pct?: number | null; drawdown_pct: number | null;
    cash: number | null; switches: number;
  };
  /** 写下的止损（笔记、交易计划、下单前检查，按这个先后），R 按它算 */
  stop?: { price: number; source: string };
  stop_problem?: string;
  /** 开仓时有效的交易计划 */
  plan?: { id: string; stop: number; target: number | null; setup: string | null; since: string; until: string | null };
  first_price?: number | null;
  first_quantity?: number | null;
  /** 被指派、行权连成的仓位：期权那笔和接来（交出）的股票那笔，合起来的盈亏（期权按内在价值平、股票按当天收盘价成交） */
  assignment?: { kind: string; option_id?: string; stock_id?: string; combined_pnl?: number; open?: boolean };
  note?: TradeNote;
  pnl?: number;
  nav_pct?: number | null;      // 盈亏占开仓时净值（%）；持仓中的按收盘估值
  return_pct?: number | null;
  r?: number | null;            // 真正的 R：写了止损才有
  mae_r?: number | null;
  mfe_r?: number | null;
  unit_r?: number | null;       // 2×ATR 波动单位（不是 R）
  mae_unit?: number | null;
  mfe_unit?: number | null;
  mae_pct?: number | null;
  mfe_pct?: number | null;
  beta?: number | null;
  efficiency_pct?: number | null;
  after_pct?: Record<string, number | null>;
  entry_location?: number | null;
  entry_move_pct?: number | null;
  entry_gap_pct?: number | null;
  exit_location?: number | null;
  spy_pct?: number | null;
  excess_pct?: number | null;
  spy_trend?: string | null;
  vix?: number | null;
  stock_trend?: string | null;
  rsi?: number | null;
  vs_ma50_atr?: number | null;
  from_high_pct?: number | null;
  atr_pct?: number | null;
  sector?: string | null;
  earnings?: string | null;
  lists?: string[] | null;
  /** 开仓那天的成交量 ÷ 之前 50 个交易日的平均（期权看标的） */
  rel_volume?: number | null;
  /** 没拿到的钱（trade_context.leftover，隔夜持有的股票）：持仓期间从最大浮盈回吐的（占首日开仓价 %、金额、占最大浮盈 %），
   * 卖出后 5 个交易日又朝持仓方向走出的（占平仓价 %、金额、几个 ATR，和同一只平时任意一天卖出的几个 ATR） */
  giveback_pct?: number | null;
  giveback_usd?: number | null;
  giveback_share?: number | null;
  early_pct?: number | null;
  early_usd?: number | null;
  early_atr?: number | null;
  early_base_atr?: number | null;
  /** 按日期记的已实现盈亏（卖出那天记平掉那部分，手续费记在成交那天） */
  realized_by_day?: [string, number][];
  open?: boolean;
  open_quantity?: number;
  last?: number | null;
  realized?: number | null;
  unrealized?: number | null;
};

/** 开仓日当天、或前一个交易日收盘以后查过这只没有。查了几次的看最后一次记了决定的（都没记看最后一次）：任务编号（任务被清掉了
 * 是 null）、时间（美东）、记下的决定（没记是 null）、「要停下来想一想」有几条、一共查了几次 */
export type TradeCheck = { done: false } | {
  done: true; job_id: number | null; at: string; decision: string | null; warnings: number; times: number;
  stop?: number | null; setup?: string | null;
};

export type TradeRef = { id: string; label: string; pnl: number; nav?: number | null; exit_date: string };
export type DayRef = { day: string; pnl: number; count: number };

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
  breakeven: number | null;  // 按这个盈亏比，胜率高于它才赚钱
  profit_factor: Inf;
  expectancy: number | null;
  largest_win: TradeRef | null;
  largest_loss: TradeRef | null;
  hold_win: number | null;
  hold_loss: number | null;
  green_days: number;
  red_days: number;
  flat_days: number;
  day_count: number;
  day_win_rate: number | null;
  avg_day: number | null;
  best_day: DayRef | null;
  worst_day: DayRef | null;
  max_drawdown: number;
  recovery: Inf;
  week_win_rate: number | null;
  win_streak: number;
  loss_streak: number;
  green_streak: number;
  red_streak: number;
  drawdown_pct: number | null;    // 回撤占账户：每笔占开仓时账户净值的百分比按平仓日累加，最深的一次
  drawdown_pct_from?: string | null;  // 那次从哪天开始往下（从起点就往下时是 null）、到哪天最低；10-22 以前的存档没有
  drawdown_pct_to?: string | null;
  account_basis?: "equity" | "config" | null;  // 账户规模来自逐日净值，还是设置页「账户」的账户规模（以前在 config.toml）
  trades_per_day: number | null;
  fees_share: number | null;      // 手续费占总盈利
  // 占开仓时净值（%）：合计、每笔平均和它的 95% 区间（按开仓那一周整块重抽）、标准差、SQN、大亏 / 大赚笔数
  nav?: number | null;
  nav_avg?: number | null;
  nav_low?: number | null;
  nav_high?: number | null;
  nav_sd?: number | null;
  nav_count?: number;
  sqn?: number | null;
  big_losses?: number;
  big_wins?: number;
  open?: { count: number; pnl: number; nav: number };  // 持仓中的按收盘估值（已实现 + 浮动），不进别的统计
};

export type DayStats = {
  day: string;
  pnl: number;
  nav?: number | null;  // 当天平仓的交易各占开仓时净值，加起来（%）
  count: number;
  wins: number;
  losses: number;
  win_rate: number | null;
  cost: number;
  fees: number;
  ids: string[];
};

export type Filters = { range: string; start: string; end: string; asset: string; direction: string; symbol: string };

/** 按筛选算的概览、每日复盘、交易记录（journal_stats.trade_stats） */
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
  drawdown: [string, number][];
  score: {
    expectancy: number | null; low: number | null; high: number | null; verdict: string | null; sqn: number | null;
    count: number; total: number | null; big_losses: number; big_wins: number;
  };
  insights: string[];
  calendar: {
    month: string;
    pnl: number;
    days: number;
    green_days: number;
    max_abs: number;
    weeks: { days: (string | null)[]; pnl: number | null; count: number }[];
  }[];
  day_cards: { day: string; open_ids: string[] }[];
  // 其余页签：存好的那份全有，按筛选现算时只有正在看的那个
  daily?: DailyPart | { missing: true } | null;  // 没有账户数据时是 null；账户数据是加这个页签以前算的是 missing
  reports?: ReportsPart;
  behavior?: BehaviorPart;
  execution?: ExecutionPart;
  context?: ContextPart;
  compare?: ComparePart;
  playbook?: PlaybookPart;
};

export type MonthCalendar = TradeStats["calendar"][number];

/** 每日盈亏的一天（journal_stats.daily_part）：账户口径的盈亏、占本钱 %、赚钱的仓位合计（含正的收入）、亏钱的合计、
 * 分红利息这些收入、当天平仓的已实现、赚 / 亏的仓位个数、有没有按成交价估算的价格 */
export type DailyDay = {
  day: string; pnl: number; pct: number | null; up: number; down: number; up_pct: number | null; down_pct: number | null;
  income: number; realized: number; wins: number; losses: number; estimated: boolean;
};
export type DailyRef = { day: string; pnl: number; pct: number | null };
export type DailySummary = {
  days: number; green: number; red: number; flat: number; win_rate: number | null;
  net: number; up: number; down: number; income: number; realized: number;
  green_sum: number; red_sum: number; profit_factor: Inf;
  avg_green: number | null; avg_red: number | null; avg_green_pct: number | null; avg_red_pct: number | null; payoff: number | null;
  best: DailyRef | null; worst: DailyRef | null;
  green_streak: number; red_streak: number; current: number;  // current > 0 是到最后一天连续盈利几天，< 0 是连续亏损
  compound: number | null;  // 不筛选、全部仓位时，每天的百分比连乘（这几天账户的时间加权收益）
};
/** 某一天的明细：moves 是 [代码, 名称, 盈亏, 占本钱 %, 收盘时的数量, 交易编号, 估算]，income 是 [类别, 代码, 金额]，
 * realized 是 [交易编号, 名称, 金额] */
export type DailyDetail = {
  base: number | null;  // 当天的本钱（前一天收盘净值 + 当天出入金的一半）；太小时不算百分比
  moves: [string, string, number, number | null, number, string | null, boolean][];
  income: [string, string, number][];
  realized: [string, string, number][];
};
export type DailySymbol = {
  name: string; pnl: number; up_days: number; down_days: number; share: number | null;
  best: { day: string; pnl: number }; worst: { day: string; pnl: number };
};
export type DailyPart = {
  scope: "all" | "active";
  narrowed: boolean;        // 筛了品种、方向或标的
  income_shown: boolean;    // 分红利息算没算进来（筛了或者只看主动仓时不算）
  skipped: string[];        // 只看主动仓时去掉的代码（核心仓和现金类）
  summary: DailySummary;
  days: DailyDay[];
  details: Record<string, DailyDetail>;
  calendar: MonthCalendar[];
  symbols: { gains: DailySymbol[]; losses: DailySymbol[] };
  estimated: string[];
};

/** 月历上标的宏观日程（tradeledger/journal/macro_events.py） */
export type MacroEvent = { day: string; kind: "CPI" | "FOMC"; text: string };

/** 分组表的一行（journal_stats.grouped）；setup 表多两列 */
export type GroupRow = {
  name: string;
  count: number;
  win_rate?: number | null;
  pnl?: number;
  avg?: number;
  profit_factor?: Inf;
  // 占开仓时净值（%）：合计、每笔平均和 95% 区间、大亏笔数，和其余的差、p、BH 校正后的 q
  nav?: number | null;
  nav_avg?: number | null;
  nav_low?: number | null;
  nav_high?: number | null;
  big?: number;
  diff?: number | null;
  p?: number | null;
  q?: number | null;
  alone?: number | null;      // 违规清单：只有这一项的笔数
  avg_r?: number | null;      // 打法表：写了止损的平均 R
  avg_unit?: number | null;   // 打法表：平均 2ATR 单位
};

export type Histogram = { start: number; width: number; bins: { low: number; high: number; n: number }[]; total: number };

/** 两组并排比：values 和 columns 对齐；kind 是显示格式 */
export type Contrast = { columns: { name: string; count: number }[]; rows: { label: string; kind: string; values: (number | null)[] }[] };

export type ReportsPart = {
  distribution: {
    histogram: Histogram;
    median: number | null;
    mean: number | null;
    top10: number | null;
    bottom10: number | null;
    without: { drop: number; nav: number; profit_factor: Inf }[];
    best_day: number | null;
    top3_symbols: number | null;
  };
  rolling: { n: number; win_rate: [string, number][]; expectancy: [string, number][] } | null;
  monte_carlo: {
    runs: number;
    block: number;      // 按几个交易日一块重抽
    days: number;
    actual: number;     // 实际的回撤（占净值累加）
    worse: number;      // 重抽里比实际更差的比例
    median: number;
    p05: number;
    streak_median: number;
    streak_p95: number;
  } | null;
  groups: Record<"weekday" | "hold" | "day_count" | "strategy" | "price" | "size" | "ai" | "month", GroupRow[]>
    & { check?: GroupRow[] };  // 按开仓前的下单前检查：10-23 以前存的统计没有
  checks_since?: string | null;  // 检查记录从哪天起才有；交易日志还没配过检查时是 null
  symbols: GroupRow[];
};

type Side = { count: number; nav_avg: number | null; nav_low: number | null; nav_high: number | null; pnl: number };
type Test = { diff: number; t: number | null; p: number | null; clusters: number } | null;
type Edge = { count: number; avg: number | null; low: number | null; high: number | null; verdict?: string | null } | null;
export type BehaviorPart = {
  tiles: {
    averaged_down: Side & { rest: Side; test: Test };
    after_loss: Side & { after_win: Side };
    reentry: Side;
    violated: Side & { clean: Side; test: Test };
    days: { median: number | null; same_day: number | null; long: number | null };
    size: { median: number | null; winners: number | null; losers: number | null };
  };
  violations: GroupRow[];
  mistakes: GroupRow[];
  groups: Record<"scaling" | "exit" | "previous" | "streak" | "size_ratio" | "size" | "risk" | "drawdown" | "recent" | "reentry", GroupRow[]>;
  trade_contrast: Contrast;
  day_contrast: Contrast;
  // 处置效应（Odean）：兑现盈利的比例 PGR、兑现亏损的比例 PLR（%），差和 t 值
  disposition?: { rg: number; rl: number; pg: number; pl: number; days: number; pgr: number; plr: number; diff: number; t: number | null } | null;
  // 择时：开仓后 / 每笔加仓后 5、20 个交易日的走势减同一只的基线（%）
  timing?: { entry: Record<"5" | "20", Edge>; exit?: Record<"5" | "20", Edge>; adds: Record<string, Record<"5" | "20", Edge>> };
};

type AfterCell = { avg: number | null; continued: number | null } | null;
export type ExecutionPart = {
  measured: number;
  with_stop: number;
  tiles?: {
    avg_unit: number;
    median_unit: number;
    sqn: number | null;
    avg_r: number | null;
    efficiency: number | null;
    beyond: { count: number; pnl: number; share: number | null };
    residual: number | null;       // 持有期间扣掉 Beta × SPY 的收益（%）
    residual_count: number;
  };
  insights?: string[];
  histogram?: Histogram;
  after?: { name: string; count: number; days: Record<"1" | "5" | "20", AfterCell> }[];
  spy_after?: Record<"1" | "5" | "20", number | null>;
  groups?: Record<"location" | "move" | "gap" | "exit_location" | "efficiency" | "exit" | "stop" | "after", GroupRow[]>;
  leftover?: Leftover | null;  // 加回吐、走早以前存的统计没有
};

/** 没拿到的钱（journal_stats.leftover_part）：一行是盈利单、亏损单、全部；百分比是每笔平均 */
export type LeftoverRow = {
  name: string; count: number; nav_avg: number | null; mfe_avg: number | null;
  giveback_count: number; giveback_avg: number | null; giveback_share: number | null; giveback_half: number | null; giveback: number;
  early_count: number; early_avg: number | null; early_atr: number | null; early_base: number | null; early_excess: number | null;
  early_far: number | null; early: number;
};
export type Leftover = {
  rows: LeftoverRow[]; half: number; atr: number;
  excess_low: number | null; excess_high: number | null; verdict: string | null;  // 全部交易「走早多出的 ATR」的 95% 区间
};

export type ContextPart = {
  covered: number;
  groups: Record<"spy" | "vix" | "stock" | "rsi" | "ma50" | "from_high" | "atr" | "earnings" | "sector" | "lists" | "scans", GroupRow[]>
    & { volume?: GroupRow[] };  // 入场当天的相对成交量：加它以前存的统计没有
};

export type PivotCell = { count: number; win_rate: number | null; pnl: number; avg: number; profit_factor: Inf; nav_avg?: number | null } | null;
export type ComparePart = {
  dimensions: [string, string][];
  key: string;
  a: string | null;
  b: string | null;
  options: { value: string; count: number }[];
  body: {
    counts: [number, number];
    rows: { label: string; kind: string; better: number; a: number | null; b: number | null; diff: number | null }[];
    series: [number[], number[]];   // 按占净值累加
    intervals?: [[number | null, number | null], [number | null, number | null]];  // 两组每笔平均占净值的 95% 区间
    test?: { diff: number; t: number | null; p: number | null } | null;  // B − A，按开仓那一周聚类
  } | null;
  pivot: {
    rows_key: string;
    cols_key: string;
    row_name: string;
    col_name: string;
    rows: string[];
    cols: string[];
    cells: PivotCell[][];
    row_totals: PivotCell[];
    col_totals: PivotCell[];
    max_abs: number;
  };
};

export type PlaybookPart = {
  noted: number;
  with_setup: number;
  planned: number;
  setups: GroupRow[];
  mistakes: GroupRow[];
  emotions: GroupRow[];
  plan: { avg_r: number | null; beyond: number; beyond_pnl: number; avg_rr: number | null } | null;
};

/** AI 复盘的一条（analyst.ReviewPoint）。以前的 evidence 是一段话，没有 impact、trades */
export type ReviewPoint = { title: string; evidence: string | string[]; impact?: number | null; trades?: string[] };
export type ReviewStats = {
  count?: number; wins?: number; losses?: number; net?: number; win_rate_pct?: number | null; profit_factor?: number | null; avg_r?: number | null;
  nav_avg_pct?: number | null; nav_ci_pct?: [number, number] | null;
};

/** AI 复盘（review.py 存的；compare、trade_refs 是 load_reviews 从存着的输入里取的，页面数据是那以后生成的才有） */
export type Review = {
  period: { from: string; to: string };
  model?: string;
  cost_usd?: number;
  stats?: ReviewStats;
  compare?: { previous: ReviewStats | null; baseline: ReviewStats | null };
  trade_refs?: Record<string, { count: number; pnl: number }>;
  review?: {
    headline?: string;
    summary?: string;
    went_well?: (string | ReviewPoint)[];
    problems?: (string | ReviewPoint)[];
    rules?: (string | { rule: string; check: string })[];
    watch?: string[];
  };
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
  beta: number | null;
  alpha_bp: number | null;       // 每天的 Alpha（基点）
  alpha_t: number | null;
  alpha_annual: number | null;   // 满一年才有（%）
  correlation: number | null;
  tracking_error: number | null; // 年化（%）
  info_ratio: number | null;
  active_t: number | null;       // 每天主动收益均值的 t 值（Newey–West）
  up_capture: number | null;     // %
  down_capture: number | null;   // %
  paired_days: number | null;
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
  benchmark: string;
  benchmarks: Benchmark[];
  primary: string | null;        // 主动仓的主基准（账户规矩的 benchmark）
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

/** /api/journal 和 /api/journal/archives/<日期>：页头和各页签都要的几项。各页签的数据另取：统计（TradeStats）、
 * 交易明细（JournalTrades）、账户（AccountView）、AI 复盘（Review[]） */
export type JournalHead = {
  as_of: string;
  generated_at?: string;   // 存档才有
  account_size: number | null;
  warnings: string[];
  context_note: string | null;
  system_start: string | null;
  executions: { count: number; first: string | null; last: string | null };
  summary?: JournalSummary;
  notes?: { path?: string | null; setups?: Record<string, string>; warnings?: string[] };
  stats_saved: boolean;    // 不筛选时的统计是存好的；false 是现算的（10-22 以后的存档都是现算）
  has_account: boolean;    // 有没有账户数据：没有时没有账户、每日盈亏这两个页签，默认打开概览
  events?: MacroEvent[];   // 月历上标的 CPI、FOMC
};

export type JournalSummary = { unrealized_pnl?: number | null; open_trades?: number; realized_pnl_all?: number | null };  // journal.summarize

/** /api/journal/trades：已平仓的和持仓中的交易，哪些算进来看统计的 trade_ids、open_ids */
export type JournalTrades = { trades: Trade[]; open_trades: Trade[] };

/** /api/journal/trades/<编号>/chart：单笔 K 线。bars 是 [日期, 开, 高, 低, 收]，没有标的的日线时是空的 */
export type TradeChart = {
  bars: [string, number, number, number, number][];
  shade: { from: string; to: string } | null;
  lines: { price: number; title: string; tone: "buy" | "sell" | "warn" | "text2"; style: "solid" | "dotted" | "dashed" }[];
  fills_at_price: boolean;
};
