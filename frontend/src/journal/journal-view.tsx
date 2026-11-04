// 交易日志页的骨架：标题、页签、顶部筛选、提醒、各页签的内容。页头的数据和正在看的页签要的几份（统计、交易明细、账户、
// AI 复盘）由 pages/Journal.tsx 从接口分开取好传进来，还没取到的是 undefined；这里和各页签只负责显示。

import { type ReactNode, useEffect, useMemo, useState } from "react";
import { Link } from "./router";
import { Alert, DateInput, Input, isDay, TriangleAlert } from "./ui";
import { usePrivacy } from "./lib/privacy";
import { AccountTab } from "./account";
import { BehaviorTab } from "./behavior";
import { Warnings } from "./bits";
import { type CompareChoice, CompareTab } from "./compare";
import { DailyTab } from "./daily";
import { DaysTab } from "./days";
import { ContextTab, ExecutionTab } from "./execution";
import { OverviewTab } from "./overview";
import { PlaybookTab } from "./playbook";
import { ReportsTab } from "./reports";
import { TradesTab } from "./trades";
import type { AccountView, Filters, JournalHead, JournalTrades, Review, Trade, TradeStats } from "./types";

export const TABS: [string, string][] = [["account", "账户"], ["overview", "概览"], ["daily", "每日盈亏"], ["days", "每日复盘"], ["trades", "交易记录"],
  ["reports", "报表"], ["behavior", "行为"], ["execution", "进出场"], ["context", "环境"], ["compare", "对比"], ["playbook", "策略与复盘"]];
// 页签分四组。地址里还是具体页签的名字（/journal/behavior）；点组打开组里第一个
export const GROUPS: [string, string[]][] = [["账户", ["account"]], ["交易", ["trades", "days"]],
  ["分析", ["overview", "daily", "reports", "behavior", "execution", "context", "compare"]], ["复盘", ["playbook"]]];
export const UNFILTERED = new Set(["account"]);  // 账户页签不受顶部筛选影响，也不用统计
// 要逐日净值的页签：算不出净值的账户（期货要从结算单取，还没接）没有这两个
const NEEDS_EQUITY = new Set(["account", "daily"]);
/** 这个账户有没有这个页签。没有的不显示，地址写着它时打开默认页签（pages/Journal.tsx） */
export const hasTab = (key: string, head: JournalHead) => head.has_account || !NEEDS_EQUITY.has(key);
// 要交易明细的页签：每日盈亏列出某天涉及的交易，对比页签的散点图按交易画
export const TRADE_TABS = new Set(["daily", "days", "trades", "behavior", "execution", "compare"]);
export const DEFAULT_FILTERS: Filters = { range: "all", start: "", end: "", asset: "", direction: "", symbol: "" };
const RANGES: [string, string][] = [["all", "全部"], ["ytd", "今年"], ["90", "近 90 天"], ["30", "近 30 天"], ["7", "近 7 天"]];

export type JournalViewProps = {
  head: JournalHead;
  stats?: TradeStats;          // 账户页签不取
  trades?: JournalTrades;      // 只有 TRADE_TABS 取
  account?: AccountView | null;  // 账户页签；null 是还没有账户数据
  reviews?: Review[];          // 策略与复盘页签
  loadError: Error | null;     // 这个页签要的数据没取到
  filters: Filters;            // 地址里的筛选；stats 是按它算的（还在算时是上一次的）
  computing: boolean;          // 换了筛选或页签，新的统计还在算
  statsError: Error | null;
  tab: string;
  focus: string | null;        // 每日复盘、每日盈亏要打开的那天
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
  const { head, stats, tab, focus, tabUrl } = props;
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
  } else if (!closed && !listedOpens && tab !== "playbook" && tab !== "daily") {
    content = <div className="card"><p className="muted">这个筛选条件下没有已平仓的交易</p></div>;
  } else if (TRADE_TABS.has(tab) && !byId) {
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
    content = <DaysTab key={JSON.stringify(stats.filters)} stats={stats} byId={byId!} focus={focus} />;
  } else if (tab === "trades") {
    content = <TradesTab trades={trades} opens={opens} />;
  } else if (tab === "reports") {
    content = stats.reports ? <ReportsTab stats={stats} /> : pending;
  } else if (tab === "behavior") {
    content = stats.behavior ? <BehaviorTab stats={stats} trades={trades} /> : pending;
  } else if (tab === "execution") {
    content = stats.execution ? <ExecutionTab stats={stats} trades={trades} contextNote={head.context_note} /> : pending;
  } else if (tab === "context") {
    content = stats.context ? <ContextTab stats={stats} contextNote={head.context_note} /> : pending;
  } else if (tab === "compare") {
    content = stats.compare
      ? <CompareTab stats={stats} trades={trades} systemStart={head.system_start} choice={props.choice} onChoice={props.onChoice} /> : pending;
  } else if (tab === "playbook") {
    content = !stats.playbook ? pending : props.reviews ? <PlaybookTab stats={stats} notes={head.notes} reviews={props.reviews} /> : loading;
  } else {
    content = <OverviewTab stats={stats} openDay={props.openDay} events={head.events ?? []} />;
  }

  return (
    <div className="report journal">
      <header className="page-head">
        <div className="j-head">
          {props.switcher}
          <span className="meta">{ex.count ? `共 ${ex.count} 笔成交（${ex.first} – ${ex.last}）· 数据截至 ${head.as_of}` : "还没有成交记录"}</span>
        </div>
        {props.toolbar}
      </header>
      {props.notices}
      {!ex.count ? null : <>
        <nav className="tabs journal-tabs" aria-label="交易日志页签">
          {groups.map(([label, tabs]) => (
            <Link key={label} to={tabUrl(tabs[0])} aria-current={tabs.includes(tab) ? "page" : undefined}>{label}</Link>
          ))}
        </nav>
        {group && group[1].length > 1 ? (
          <nav className="tabs pills journal-subtabs" aria-label={`${group[0]}里的页签`}>
            {group[1].map((key) => <Link key={key} to={tabUrl(key)} aria-current={key === tab ? "page" : undefined}>{label(key)}</Link>)}
          </nav>
        ) : null}
        <Warnings items={head.warnings} />
        {!UNFILTERED.has(tab) && known && stats ? (
          <FilterBar stats={stats} filters={props.filters} onFilters={props.onFilters} computing={props.computing} error={props.statsError}
            count={tab === "daily" && stats.daily && "days" in stats.daily ? `${stats.daily.days.length} 个有盈亏的交易日`
              : `${closed} 笔已平仓交易` + (listedOpens ? `，另有 ${listedOpens} 笔持仓中（不进统计）` : "")} />
        ) : null}
        <div key={privacy ? "private" : "public"}>{content}</div>
      </>}
      <footer>
        K 线图使用 <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer">TradingView</a> 的 Lightweight Charts™（Copyright (c) 2026 TradingView, Inc.，Apache-2.0）。
      </footer>
    </div>
  );
}

/** 顶部筛选：时间（按平仓日）、品种、方向、标的。换了以后由后端按新的筛选重算 */
function FilterBar({ stats, filters, onFilters, computing, error, count }: {
  stats: TradeStats; filters: Filters; onFilters: (filters: Filters) => void; computing: boolean; error: Error | null; count: string;
}) {
  const [start, end] = stats.bounds;
  const [symbol, setSymbol] = useState(filters.symbol);
  useEffect(() => setSymbol(filters.symbol), [filters.symbol]);
  const set = (patch: Partial<Filters>) => onFilters({ ...filters, ...patch });
  const applySymbol = (value: string, always: boolean) => {
    const next = value.trim().toUpperCase();
    if (next === filters.symbol || (!always && next && !stats.underlyings.includes(next))) return;
    set({ symbol: next });
  };
  const segment = (label: string, key: keyof Filters, options: [string, string][]) => (
    <div className="seg" role="group" aria-label={label}>
      {options.map(([value, text]) => (
        <button key={value} type="button" aria-pressed={filters[key] === value} onClick={() => set({ [key]: value })}>{text}</button>
      ))}
    </div>
  );
  // 改了起止日期就是自定义范围：另一头照当前的范围
  const date = (key: "start" | "end", label: string) => (
    <DayField label={label} value={(key === "start" ? start : end) || (key === "start" ? stats.first : stats.end)}
      onApply={(day) => onFilters({ ...filters, range: "custom", start, end, [key]: day })} />
  );
  return (
    <div className="filterbar">
      {segment("时间范围", "range", RANGES)}
      <span className="dates">{date("start", "开始日期")}–{date("end", "结束日期")}</span>
      {segment("品种", "asset", [["", "全部品种"], ["stock", "股票"], ["option", "期权"]])}
      {/* 期权按开仓方向算：卖出看跌是卖出开仓，虽然它押的是上涨 */}
      {segment("开仓方向", "direction", [["", "买卖都看"], ["long", "买入开仓"], ["short", "卖出开仓"]])}
      <Input size="sm" type="search" list="journal-symbols" placeholder="标的，如 NVDA" aria-label="按标的筛选" className="w-36" value={symbol}
        onChange={(e) => { setSymbol(e.target.value); applySymbol(e.target.value, false); }}  // 从候选里选中或清空时立即生效
        onBlur={(e) => applySymbol(e.target.value, true)} onKeyDown={(e) => { if (e.key === "Enter") applySymbol(symbol, true); }} />
      <datalist id="journal-symbols">{stats.underlyings.map((s) => <option key={s} value={s} />)}</datalist>
      <span className="muted small">{error ? `没算出来：${error.message}` : computing ? "计算中…" : count}</span>
    </div>
  );
}

/** 起止日期：网站别处的日期框（ui/input.tsx），筛选条里用小的一档。写完整以后离开输入框或回车才生效，写错了还原 */
function DayField({ label, value, onApply }: { label: string; value: string; onApply: (day: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const apply = () => {
    const day = text.trim();
    if (isDay(day)) {
      if (day !== value) onApply(day);
    } else setText(value);
  };
  return (
    <DateInput size="sm" aria-label={label} className="w-28" value={text} onChange={(e) => setText(e.target.value)} onBlur={apply}
      onKeyDown={(e) => { if (e.key === "Enter") apply(); }} />
  );
}
