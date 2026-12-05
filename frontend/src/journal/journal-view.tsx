// 交易日志页的架子：标题、页签、顶部筛选、提醒、各页签的内容。页头的数据和正在看的页签要的几份（统计、交易明细、业绩）
// 由 pages/Journal.tsx 从接口分开取好传进来，还没取到的是 undefined；这里和各页签只负责显示。

import { type ReactNode, useMemo } from "react";
import { goTo, Link } from "./router";
import { Alert, TriangleAlert } from "./ui";
import { Wait } from "../busy";
import { ErrorBoundary } from "../ui";
import { usePrivacy } from "./lib/privacy";
import { AccountTab } from "./account";
import { Warnings } from "./bits";
import { DEFAULT_FILTERS, FilterButton, FilterChips, RangePeriod } from "./filters";
import { OverviewTab } from "./overview";
import { DistributionCards, ReportPage, UNITS } from "./report";
import { TradePage } from "./trade-page";
import { TradesTab } from "./trades";
import type { AccountView, Filters, JournalHead, JournalTrades, Trade, TradeStats, Unit } from "./types";

// 「业绩」是以前的「账户」页签（12-05 改名，免得和菜单的「账户」重名），「分析」是以前的「统计」；地址照旧（account、reports）
export const TABS: [string, string][] = [["overview", "概览"], ["account", "业绩"], ["trades", "交易记录"], ["reports", "分析"]];
// 分析的子页签：/journal/reports/<子页签>，都是同一个模板（report.py 的 TABS），风险下面另有每笔盈亏分布
export const REPORT_TABS: [string, string][] = [["symbol", "标的"], ["time", "时间"], ["risk", "风险"]];
export const reportSub = (focus?: string | null) => (REPORT_TABS.some(([k]) => k === focus) ? focus! : "symbol");
// 分析的子页签各要 journal_stats 的哪几份
export const REPORT_PARTS: Record<string, string[]> = { symbol: ["report"], time: ["report"], risk: ["report", "distribution"] };
export const UNFILTERED = new Set(["account"]);  // 业绩不受顶部筛选影响，也不用统计
/** 这个账户有没有这个页签：算不出净值的账户（期货要从结算单取，还没接）没有业绩。没有的不显示，地址写着它（或者已经删掉的页签）时打开概览 */
export const hasTab = (key: string, head: JournalHead) => TABS.some(([k]) => k === key) && (head.has_account || key !== "account");
/** 要交易明细的页面：概览列最近交易，交易记录列全部 */
export const usesTrades = (tab: string) => tab === "overview" || tab === "trades";
export { DEFAULT_FILTERS };

/** 页头：标题、看哪个账户，右边是这个页签的筛选和隐私、重算。股票、期货、还没数据的账户都用这一个，切账户时顶栏不变样 */
export function JournalTop({ switcher, children }: { switcher: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-title j-top">
      <div className="t"><h1>交易日志</h1><div className="j-head">{switcher}</div></div>
      <div className="j-controls">{children}</div>
    </header>
  );
}

export type JournalViewProps = {
  head: JournalHead;
  stats?: TradeStats;          // 业绩页签不取
  trades?: JournalTrades;      // 概览、交易记录取
  account?: AccountView | null;  // 业绩、概览；null 是还没有账户数据
  loadError: Error | null;     // 这个页签要的数据没取到
  filters: Filters;            // 地址里的筛选；stats 是按它算的（还在算时是上一次的）
  computing: boolean;          // 换了筛选或页签，新的统计还在算
  statsError: Error | null;
  tab: string;
  sub: string | null;          // 分析的子页签
  unit: Unit;                  // 概览、分析的显示单位
  onUnit: (unit: Unit) => void;
  focus: string | null;        // 交易记录要打开的那笔
  accountName: string;
  tabUrl: (tab: string, focus?: string) => string;
  onFilters: (filters: Filters) => void;
  accountRange: string;
  onAccountRange: (range: string) => void;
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
  const listedOpens = tab === "trades" ? stats?.open_ids.length ?? 0 : 0;  // 只有交易记录列出持仓中的交易
  const known = TABS.some(([key]) => key === tab);
  const tabs = TABS.filter(([key]) => hasTab(key, head));
  const single = tab === "trades" && !!focus;  // 单笔页：筛选不显示，还带着（上一笔、下一笔在筛选以内走）
  const filterable = !UNFILTERED.has(tab) && known && !single;
  const count = `${closed} 笔已平仓` + (listedOpens ? `，另有 ${listedOpens} 笔持仓中` : "");
  const pending = <Wait />;  // 换了页签，这个页签的统计还在算
  const loading = props.loadError
    ? <Alert tone="bad"><TriangleAlert /><div>页签数据加载失败：{props.loadError.message}</div></Alert>
    : <Wait />;

  let content: ReactNode;
  if (!known) {
    content = <div className="card"><p className="muted">页签不存在</p></div>;
  } else if (tab === "account") {
    content = props.account === undefined ? loading : <AccountTab view={props.account} range={props.accountRange} onRange={props.onAccountRange} />;
  } else if (!stats) {
    content = loading;
  } else if (!closed && !listedOpens && tab !== "trades") {
    content = <div className="card"><p className="muted">当前筛选下无已平仓交易</p></div>;
  } else if (usesTrades(tab) && !byId) {
    content = loading;
  } else if (tab === "trades") {
    content = focus
      ? <TradePage id={focus} byId={byId!} order={[...opens, ...trades]} accountName={props.accountName} tabUrl={tabUrl} />
      : <TradesTab trades={trades} opens={opens} stats={stats} filters={props.filters} onFilters={props.onFilters} all={[...byId!.values()]} />;
  } else if (tab === "reports") {
    content = !stats.report || (sub === "risk" && !stats.distribution) ? pending : <>
      <ReportPage key={sub} part={stats.report} tab={sub ?? "symbol"} unit={unit} />
      {sub === "risk" ? <DistributionCards data={stats.distribution!} /> : null}
    </>;
  } else {
    const tradeUrl = (id: string) => tabUrl("trades", encodeURIComponent(id));
    content = <OverviewTab stats={stats} account={props.account} trades={trades} opens={opens} unit={unit}
      openTrade={(id) => { goTo(tradeUrl(id)); window.scrollTo(0, 0); }} tradeUrl={tradeUrl} tradesUrl={tabUrl("trades")} />;
  }

  return (
    <div className="report journal">
      <JournalTop switcher={props.switcher}>
        {filterable ? <RangePeriod filters={props.filters} stats={stats} onFilters={props.onFilters} /> : null}
        {filterable ? <FilterButton filters={props.filters} stats={stats} onFilters={props.onFilters} /> : null}
        {tab === "overview" || tab === "reports" ? (
          <div className="seg" role="group" aria-label="显示单位">
            {UNITS.map(([key, text]) => <button key={key} type="button" aria-pressed={unit === key} onClick={() => props.onUnit(key)}>{text}</button>)}
          </div>
        ) : null}
        {props.toolbar}
      </JournalTop>
      {props.notices}
      {!ex.count ? <p className="muted">暂无成交记录</p> : <>
        <div className="j-nav">
          <nav className="tabs journal-tabs" aria-label="交易日志页签">
            {tabs.map(([key, label]) => (
              <Link key={key} to={tabUrl(key)} aria-current={key === tab ? "page" : undefined}>{label}</Link>
            ))}
          </nav>
          <span className="muted small j-count">{props.statsError ? `计算失败：${props.statsError.message}` : props.computing ? "计算中…" : filterable ? count : `共 ${ex.count} 笔成交 · 数据截至 ${head.as_of}`}</span>
        </div>
        {tab === "reports" ? (
          <nav className="tabs pills journal-subtabs" aria-label="分析里的页签">
            {REPORT_TABS.map(([key, text]) => <Link key={key} to={tabUrl("reports", key)} aria-current={key === sub ? "page" : undefined}>{text}</Link>)}
          </nav>
        ) : null}
        <Warnings items={head.warnings} />
        {filterable ? <FilterChips filters={props.filters} onFilters={props.onFilters} /> : null}
        <ErrorBoundary resetKeys={[tab, sub, head, stats, props.trades, props.account]}>
          <div key={privacy ? "private" : "public"}>{content}</div>
        </ErrorBoundary>
      </>}
    </div>
  );
}
