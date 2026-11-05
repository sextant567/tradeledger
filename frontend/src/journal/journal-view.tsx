// 交易日志页的骨架：标题、页签、顶部筛选、提醒、各页签的内容。页头的数据和正在看的页签要的几份（统计、交易明细、账户、
// AI 复盘）由 pages/Journal.tsx 从接口分开取好传进来，还没取到的是 undefined；这里和各页签只负责显示。

import { type ReactNode, useMemo } from "react";
import { goTo, Link } from "./router";
import { Alert, TriangleAlert } from "./ui";
import { ErrorBoundary } from "../ui";
import { usePrivacy } from "./lib/privacy";
import { AccountTab } from "./account";
import { BehaviorTab } from "./behavior";
import { Warnings } from "./bits";
import { type CompareChoice, CompareTab } from "./compare";
import { DailyTab } from "./daily";
import { DaysTab } from "./days";
import { DEFAULT_FILTERS, FilterButton, FilterChips, RangeButton } from "./filters";
import { OverviewTab } from "./overview";
import { PlaybookTab } from "./playbook";
import { ReportPage, UNITS, WinLossPage, YearCalendar } from "./report";
import { ReportsTab } from "./reports";
import { TradePage } from "./trade-page";
import { TrendTab } from "./trend";
import { TradesTab } from "./trades";
import type { AccountView, Filters, JournalHead, JournalTrades, Review, Trade, TradeStats, Unit } from "./types";

export const TABS: [string, string][] = [["overview", "仪表盘"], ["trades", "交易记录"], ["days", "日记"], ["reports", "报表"], ["account", "账户"], ["daily", "每日盈亏"]];
// 一层页签；账户里还有每日盈亏。地址里是 /journal/<页签>，报表的子页签是 /journal/reports/<子页签>
export const GROUPS: [string, string[]][] = [["仪表盘", ["overview"]], ["交易记录", ["trades"]], ["日记", ["days"]], ["报表", ["reports"]], ["账户", ["account", "daily"]]];
export const REPORT_TABS: [string, string][] = [["trend", "走势"], ["time", "时间"], ["symbol", "标的"], ["risk", "风险"], ["setup", "策略"], ["option", "期权"], ["behavior", "行为"],
  ["winloss", "输赢对比"], ["calendar", "日历"], ["compare", "对比"], ["stats", "统计"], ["review", "复盘"]];
export const reportSub = (focus?: string | null) => (REPORT_TABS.some(([k]) => k === focus) ? focus! : "trend");
// 报表的子页签各要 journal_stats 的哪几份
export const REPORT_PARTS: Record<string, string[]> = { trend: [], time: ["report"], symbol: ["report"], risk: ["report"], setup: ["report"], option: ["report"],
  behavior: ["report", "behavior"], winloss: ["winloss"], calendar: [], compare: ["compare"], stats: ["reports"], review: ["playbook"] };
const USES_UNIT = new Set(["time", "symbol", "risk", "setup", "option", "behavior"]);  // 报表里管显示单位的页签；另外还有仪表盘
export const UNFILTERED = new Set(["account"]);  // 账户页签不受顶部筛选影响，也不用统计
// 要逐日净值的页签：算不出净值的账户（期货要从结算单取，还没接）没有这两个
const NEEDS_EQUITY = new Set(["account", "daily"]);
/** 这个账户有没有这个页签。没有的不显示，地址写着它时打开默认页签（pages/Journal.tsx） */
export const hasTab = (key: string, head: JournalHead) => TABS.some(([k]) => k === key) && (head.has_account || !NEEDS_EQUITY.has(key));
/** 要交易明细的页面：每日盈亏列出某天涉及的交易，仪表盘列最近交易、画散点，行为、对比的散点图按交易画 */
export const usesTrades = (tab: string, sub: string | null) => ["overview", "daily", "days", "trades"].includes(tab) || (tab === "reports" && (sub === "behavior" || sub === "compare"));
export { DEFAULT_FILTERS };

export type JournalViewProps = {
  head: JournalHead;
  stats?: TradeStats;          // 账户页签不取
  trades?: JournalTrades;      // 只有 TRADE_TABS 取
  account?: AccountView | null;  // 账户页签、仪表盘；null 是还没有账户数据
  reviews?: Review[];          // 策略与复盘页签
  loadError: Error | null;     // 这个页签要的数据没取到
  filters: Filters;            // 地址里的筛选；stats 是按它算的（还在算时是上一次的）
  computing: boolean;          // 换了筛选或页签，新的统计还在算
  statsError: Error | null;
  tab: string;
  sub: string | null;          // 报表的子页签
  unit: Unit;                  // 报表模板的显示单位
  onUnit: (unit: Unit) => void;
  focus: string | null;        // 日记、每日盈亏要打开的那天，交易记录要打开的那笔
  accountName: string;
  tabUrl: (tab: string, focus?: string) => string;
  onFilters: (filters: Filters) => void;
  openDay: (day: string) => void;      // 打开每日复盘的那天
  pickDay: (day: string) => void;      // 每日盈亏看那天的明细
  scope: string;                       // 每日盈亏的仓位范围（全部 / 只看主动仓）
  onScope: (scope: string) => void;
  accountRange: string;
  onAccountRange: (range: string) => void;
  choice: CompareChoice;       // 对比、透视表选的维度
  onChoice: (patch: Partial<CompareChoice>) => void;
  switcher?: ReactNode;        // 看哪个账户，页头最前面
  toolbar?: ReactNode;
  notices?: ReactNode;         // 后台任务出错这类，放在标题下面
};

export function JournalView(props: JournalViewProps) {
  const { head, stats, tab, sub, unit, focus, tabUrl } = props;
  const [privacy] = usePrivacy();  // 金额的格式化直接问隐私开关，切换以后整个页签重画（下面按它换 key）
  const ex = head.executions || { count: 0, first: null, last: null };
  const byId = useMemo(() => props.trades
    ? new Map<string, Trade>([...props.trades.trades, ...props.trades.open_trades].map((t) => [t.id, t])) : null, [props.trades]);
  const [trades, opens] = useMemo(() => {
    if (!stats || !byId) return [[], []];
    const pick = (ids: string[]) => ids.map((id) => byId.get(id)).filter((t): t is Trade => !!t);
    return [pick(stats.trade_ids), pick(stats.open_ids)];
  }, [stats, byId]);
  const closed = stats?.trade_ids.length ?? 0;
  const openByEntry = stats?.day_cards.reduce((n, c) => n + c.open_ids.length, 0) ?? 0;
  const listedOpens = tab === "days" ? openByEntry : tab === "trades" ? stats?.open_ids.length ?? 0 : 0;  // 只有这两个页签列出持仓中的交易
  const known = TABS.some(([key]) => key === tab);
  const groups = GROUPS.map(([name, tabs]): [string, string[]] => [name, tabs.filter((key) => hasTab(key, head))]).filter(([, tabs]) => tabs.length > 0);
  const group = groups.find(([, tabs]) => tabs.includes(tab));
  const single = tab === "trades" && !!focus;  // 单笔页：筛选不显示，还带着（上一笔、下一笔在筛选以内走）
  const filterable = !UNFILTERED.has(tab) && known && !single;
  const count = tab === "daily" && stats?.daily && "days" in stats.daily ? `${stats.daily.days.length} 个有盈亏的交易日`
    : `${closed} 笔已平仓` + (listedOpens ? `，另有 ${listedOpens} 笔持仓中` : "");
  const label = (key: string) => TABS.find(([k]) => k === key)?.[1] ?? key;
  const pending = <div className="card"><p className="muted">计算中…</p></div>;  // 换了页签，这个页签的统计还在算
  const loading = props.loadError
    ? <Alert tone="bad"><TriangleAlert /><div>读不到这个页签的数据：{props.loadError.message}</div></Alert>
    : <div className="card"><p className="muted">加载中…</p></div>;

  let content: ReactNode;
  if (!known) {
    content = <div className="card"><p className="muted">没有这个页签</p></div>;
  } else if (tab === "account") {
    content = props.account === undefined ? loading : <AccountTab view={props.account} range={props.accountRange} onRange={props.onAccountRange} />;
  } else if (!stats) {
    content = loading;
  } else if (!closed && !listedOpens && sub !== "review" && tab !== "daily" && tab !== "trades" && tab !== "days") {
    content = <div className="card"><p className="muted">这个筛选条件下没有已平仓的交易</p></div>;
  } else if (usesTrades(tab, sub) && !byId) {
    content = loading;
  } else if (tab === "daily") {
    const daily = stats.daily;
    content = daily === undefined
      ? pending
      : daily === null ? <div className="card"><p className="muted">还没有账户数据</p></div>
      : "missing" in daily
        ? <div className="card"><p className="muted">点「重算」以后才有</p></div>
        : <DailyTab part={daily} events={head.events ?? []} scope={props.scope} onScope={props.onScope} byId={byId!} focus={focus}
          pickDay={props.pickDay} tabUrl={tabUrl} />;
  } else if (tab === "days") {
    content = <DaysTab key={JSON.stringify(stats.filters)} stats={stats} byId={byId!} focus={focus} openDay={props.openDay} />;
  } else if (tab === "trades") {
    content = focus
      ? <TradePage id={focus} byId={byId!} order={[...opens, ...trades]} head={head} accountName={props.accountName} tabUrl={tabUrl} />
      : <TradesTab trades={trades} opens={opens} stats={stats} filters={props.filters} onFilters={props.onFilters} all={[...byId!.values()]} />;
  } else if (tab === "reports") {
    if (sub === "trend") content = <TrendTab filters={props.filters} />;
    else if (sub === "stats") content = stats.reports ? <ReportsTab stats={stats} /> : pending;
    else if (sub === "winloss") content = stats.winloss ? <WinLossPage part={stats.winloss} /> : pending;
    else if (sub === "calendar") content = <YearCalendar stats={stats} openDay={props.openDay} />;
    else if (sub === "compare") {
      content = stats.compare
        ? <CompareTab stats={stats} trades={trades} systemStart={head.system_start} choice={props.choice} onChoice={props.onChoice} />
        : pending;
    } else if (sub === "review") {
      content = !stats.playbook ? pending : props.reviews ? <PlaybookTab stats={stats} notes={head.notes} reviews={props.reviews} />
        : loading;
    } else if (sub === "behavior") {
      content = stats.report && stats.behavior ? <>
        <BehaviorTab stats={stats} trades={trades} />
        <section><ReportPage part={stats.report} tab="behavior" unit={unit} /></section>
      </> : pending;
    } else content = stats.report ? <ReportPage key={sub} part={stats.report} tab={sub ?? "time"} unit={unit} /> : pending;
  } else {
    const tradeUrl = (id: string) => tabUrl("trades", encodeURIComponent(id));
    content = <OverviewTab stats={stats} account={props.account} trades={trades} opens={opens} unit={unit} openDay={props.openDay} openTrade={(id) => { goTo(tradeUrl(id)); window.scrollTo(0, 0); }}
      tradeUrl={tradeUrl} tradesUrl={tabUrl("trades")} events={head.events ?? []} />;
  }

  return (
    <div className="report journal">
      <header className="page-head j-top">
        <div className="j-head">{props.switcher}</div>
        <div className="j-controls">
          {filterable ? <RangeButton filters={props.filters} stats={stats} onFilters={props.onFilters} /> : null}
          {filterable ? <FilterButton filters={props.filters} stats={stats} onFilters={props.onFilters} /> : null}
          {tab === "overview" || (sub && USES_UNIT.has(sub)) ? (
            <div className="seg" role="group" aria-label="显示单位">
              {UNITS.map(([key, text]) => <button key={key} type="button" aria-pressed={unit === key} onClick={() => props.onUnit(key)}>{text}</button>)}
            </div>
          ) : null}
          {props.toolbar}
        </div>
      </header>
      {props.notices}
      {!ex.count ? <p className="muted">还没有成交记录</p> : <>
        <div className="j-nav">
          <nav className="tabs journal-tabs" aria-label="交易日志页签">
            {groups.map(([label, tabs]) => (
              <Link key={label} to={tabUrl(tabs[0])} aria-current={tabs.includes(tab) ? "page" : undefined}>{label}</Link>
            ))}
          </nav>
          <span className="muted small j-count">{props.statsError ? `没算出来：${props.statsError.message}` : props.computing ? "计算中…" : filterable ? count : `共 ${ex.count} 笔成交 · 数据截至 ${head.as_of}`}</span>
        </div>
        {group && group[1].length > 1 ? (
          <nav className="tabs pills journal-subtabs" aria-label={`${group[0]}里的页签`}>
            {group[1].map((key) => <Link key={key} to={tabUrl(key)} aria-current={key === tab ? "page" : undefined}>{label(key)}</Link>)}
          </nav>
        ) : null}
        {tab === "reports" ? (
          <nav className="tabs pills journal-subtabs" aria-label="报表里的页签">
            {REPORT_TABS.map(([key, text]) => <Link key={key} to={tabUrl("reports", key)} aria-current={key === sub ? "page" : undefined}>{text}</Link>)}
          </nav>
        ) : null}
        <Warnings items={head.warnings} />
        {filterable ? <FilterChips filters={props.filters} onFilters={props.onFilters} /> : null}
        <ErrorBoundary resetKeys={[tab, sub, head, stats, props.trades, props.account, props.reviews]}>
          <div key={privacy ? "private" : "public"}>{content}</div>
        </ErrorBoundary>
      </>}
      <footer>
        K 线图使用 <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer">TradingView</a> 的 Lightweight Charts™（Copyright (c) 2026 TradingView, Inc.，Apache-2.0）。
      </footer>
    </div>
  );
}
