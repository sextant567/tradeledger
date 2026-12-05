// 期货账户（AMP）的交易页（方案第 21 节「期货」，口径见 docs/journal.md）：概览、交易记录、成交明细、月度汇总、品种。
// 数都是后端算好的（tradeledger/journal/futures.py）：一整份从 /api/journal/futures 取，概览和品种按期间、品种、方向从
// /api/journal/futures/stats 现算；交易记录在这里按同样的筛选挑。月度汇总、成交明细是整个账户的，不跟筛选。

import { Fragment, type ReactNode, useEffect, useMemo, useState } from "react";
import { Select } from "@mantine/core";
import { createColumnHelper, createPaginatedRowModel, createSortedRowModel, type RowData, rowPaginationFeature, rowSortingFeature, tableFeatures, useTable } from "@tanstack/react-table";
import { api as call } from "../api";
import { el } from "./lib/dom";
import { direction, isNum, num, rate } from "./lib/numbers";
import { Card, dayLabel, factor, Meter, money, Pnl, pnlNode, Ring, signedMoney, Tile, Warnings, WinGauge } from "./bits";
import { useQuery } from "./client";
import { JournalTop } from "./journal-view";
import { ChipRow, FilterPop, Segment } from "./filters";
import { isPeriod, Period, periodRange } from "../period";
import { todayBJ } from "../fmt";
import { Link } from "./router";
import { lineChart, TimeChart } from "./time-chart";
import { Alert, TriangleAlert } from "./ui";
import { Wait } from "../busy";
import { ErrorBoundary, Tag } from "../ui";
import { usePrivacy } from "./lib/privacy";
import type { Inf } from "./types";

// ---------- 接口的样子（futures.build、futures.stats） ----------

export type FuturesHead = { kind: "futures"; currency: string; as_of: string | null; built_at?: string; warnings: string[]; notes?: string[];
  executions: { count: number; first: string | null; last: string | null } };
type Contract = { root: string; name: string; exchange: string; multiplier: number | null; tick: number | null; tick_value: number | null };
// 成交：[日期, 单号, 合约, 品种, 买卖, 手数, 价格, 交易费, 交易所, 月结单, 页]
type Fill = [string, number, string, string, "buy" | "sell", number, number, number, string, string, number | null];
type FTrade = {
  id: string; symbol: string; root: string; direction: "long" | "short"; entry_date: string; exit_date: string | null; overnight: boolean;
  order: number; quantity: number; peak: number; entry: number; exit: number | null; points: number | null; ticks: number | null;
  gross: number; fees: number; net: number; multiplier: number; expiry: string | null;
  fills: [string, number, "buy" | "sell", number, number, number][];
};
type Check = { realized: number; fees: number; flows: number; open_equity: number } | { missing: true } | null;
type Month = {
  month: string; statement: string | null; days: number; trades: number; wins: number; win_rate: number | null; lots: number; sides: number;
  gross: number; fees: number; net: number; fee_parts: Record<string, number>; data_fees: number; deposits: number; withdrawals: number;
  other_flows: number; opening: number | null; equity: number | null; pnl: number | null; check: Check;
};
type Flow = { date: string; kind: "deposit" | "withdrawal" | "data_fee" | "other"; amount: number; description: string; file: string; page: number | null };
type FuturesData = FuturesHead & { contracts: Contract[]; fee_names: Record<string, string>; trades: FTrade[]; open_trades: FTrade[];
  fills: Fill[]; months: Month[]; flows: Flow[] };
type Group = { count: number; wins: number; losses: number; win_rate: number | null; net: number; gross: number; fees: number; avg: number | null;
  profit_factor: Inf | null; gross_profit: number; gross_loss: number; lots: number; fee_per_lot: number | null };
type Keyed = Group & { key: string | number; label: string };
type Product = Group & Contract & { avg_points?: number | null; avg_ticks?: number | null; breakeven_ticks?: number | null };
type FuturesStats = {
  summary: Group & { avg_win: number | null; avg_loss: number | null; payoff: number | null; largest_win: number | null; largest_loss: number | null;
    max_drawdown: number | null; win_streak: number; loss_streak: number; days: number; win_days: number; best_day: number | null; worst_day: number | null };
  curve: [string, number, number, number, number, number][];  // [日期, 当天净盈亏, 累计, 笔数, 毛盈亏, 交易费]
  products: Product[]; directions: Keyed[]; weekdays: Keyed[]; orders: Keyed[]; sizes: Keyed[]; holds: Keyed[];
};
type Filter = { period: string; root: string; direction: string };  // period 是期间选择器（period.tsx）的写法，默认全部

const withAccount = (path: string, account: number, query: Record<string, string> = {}) => `${path}?${new URLSearchParams({ ...query, account: String(account) })}`;
const TABS: [string, string][] = [["overview", "概览"], ["trades", "交易记录"], ["fills", "成交明细"], ["months", "月度汇总"], ["products", "品种"]];
const FILTERED = new Set(["overview", "trades", "products"]);
const SIDE: Record<string, string> = { buy: "买入", sell: "卖出" };
const DIRECTION: Record<string, string> = { long: "做多", short: "做空" };
const DIRECTIONS: [string, string][] = [["", "全部"], ["long", "做多"], ["short", "做空"]];
const FLOW: Record<Flow["kind"], string> = { deposit: "入金", withdrawal: "出金", data_fee: "行情费", other: "其他" };
const PAGE = 50;

const price = (x: unknown) => (isNum(x) ? String(Number(x.toFixed(6))) : "—");
const points = (x: unknown) => (isNum(x) ? `${x > 0 ? "+" : ""}${Number(x.toFixed(4))}` : "—");

export function FuturesView({ head, account, tab: rawTab, params, setParams, tabUrl, switcher, toolbar, notices }: {
  head: FuturesHead; account: number; tab?: string; params: URLSearchParams;
  setParams: (next: URLSearchParams, options?: { replace?: boolean }) => void; tabUrl: (tab: string) => string;
  switcher: ReactNode; toolbar: ReactNode; notices: ReactNode;
}) {
  const [privacy] = usePrivacy();
  const tab = TABS.some(([k]) => k === rawTab) ? rawTab! : "overview";
  const period = params.get("period") ?? "";
  const filter: Filter = { period: isPeriod(period) ? period : "all", root: params.get("root") ?? "", direction: params.get("direction") ?? "" };
  const today = todayBJ();
  const [start, end] = filter.period === "all" ? ["", ""] : periodRange(filter.period, today);
  const query: Record<string, string> = {
    ...(start ? { start } : {}), ...(end ? { end } : {}),
    ...(filter.root ? { root: filter.root } : {}), ...(filter.direction ? { direction: filter.direction } : {}),
  };
  const data = useQuery({ queryKey: ["journal-futures", account], queryFn: () => call<FuturesData>("GET", withAccount("/api/journal/futures", account)) });
  const stats = useQuery({
    queryKey: ["journal-futures-stats", account, query], placeholderData: true, enabled: FILTERED.has(tab) && tab !== "trades",
    queryFn: () => call<FuturesStats>("GET", withAccount("/api/journal/futures/stats", account, query)),
  });
  const onFilter = (patch: Partial<Filter>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v && !(k === "period" && v === "all")) next.set(k, v);
      else next.delete(k);
    }
    setParams(next, { replace: true });
  };
  const trades = useMemo(() => (data.data?.trades ?? []).filter((t) => (!start || (t.exit_date ?? "") >= start) && (!end || (t.exit_date ?? "") <= end)
    && (!filter.root || t.root === filter.root) && (!filter.direction || t.direction === filter.direction)), [data.data, start, end, filter.root, filter.direction]);

  const failed = data.error ?? (FILTERED.has(tab) && tab !== "trades" && !stats.data ? stats.error : null);
  let content: ReactNode;
  if (failed) content = <Alert tone="bad"><TriangleAlert /><div>页签数据加载失败：{failed.message}</div></Alert>;
  else if (!data.data || (tab !== "trades" && FILTERED.has(tab) && !stats.data)) content = <Wait />;
  else if (tab === "trades") content = <TradeTable trades={trades} contracts={data.data.contracts} />;
  else if (tab === "fills") content = <FillTable fills={data.data.fills} />;
  else if (tab === "months") content = <MonthTable data={data.data} />;
  else if (!stats.data!.summary.count) content = <div className="card"><p className="muted">当前筛选下无已平仓交易</p></div>;
  else if (tab === "products") content = <ProductTable rows={stats.data!.products} />;
  else content = <Overview stats={stats.data!} />;

  const filterable = FILTERED.has(tab);
  const roots = data.data?.contracts.map((c) => ({ value: c.root, label: `${c.root} · ${c.name}` })) ?? [];
  const years: string[] = [];  // 「更多」里的往年：去年起往前到第一笔成交那年
  for (let y = Number(today.slice(0, 4)) - 1; y >= Number((head.executions.first ?? today).slice(0, 4)); y--) years.push(String(y));
  const chips = [
    ...(filter.root ? [{ key: "root", text: roots.find((r) => r.value === filter.root)?.label ?? filter.root, clear: () => onFilter({ root: "" }) }] : []),
    ...(filter.direction ? [{ key: "direction", text: DIRECTION[filter.direction] ?? filter.direction, clear: () => onFilter({ direction: "" }) }] : []),
  ];
  const count = filterable ? `${tab === "trades" ? trades.length : stats.data?.summary.count ?? 0} 笔已平仓`
    : `共 ${head.executions.count} 笔成交 · 数据截至 ${head.as_of ?? "—"}`;
  return (
    <div className="report journal">
      <JournalTop switcher={switcher}>
        {filterable ? <>
          <Period value={filter.period} onChange={(k) => onFilter({ period: k })} years={years} max={today} />
          <FilterPop value={{ root: filter.root, direction: filter.direction }} count={chips.length} onApply={onFilter}
            cleared={() => ({ root: "", direction: "" })}>
            {(draft, set) => <>
              <div className="j-field">
                <span className="j-field-name">品种</span>
                <Select size="xs" searchable clearable comboboxProps={{ withinPortal: false }} placeholder="全部" data={roots} value={draft.root || null}
                  onChange={(v) => set({ root: v ?? "" })} aria-label="品种" />
              </div>
              <Segment name="方向" value={draft.direction} options={DIRECTIONS} onChange={(direction) => set({ direction })} />
            </>}
          </FilterPop>
        </> : null}
        {toolbar}
      </JournalTop>
      {notices}
      {!head.executions.count ? <p className="muted">暂无成交记录</p> : <>
        <div className="j-nav">
          <nav className="tabs journal-tabs" aria-label="交易日志页签">
            {TABS.map(([key, label]) => <Link key={key} to={tabUrl(key)} aria-current={key === tab ? "page" : undefined}>{label}</Link>)}
          </nav>
          <span className="muted small j-count">{stats.isPlaceholderData && filterable && tab !== "trades" ? "计算中…" : count}</span>
        </div>
        <Warnings items={head.warnings} />
        {filterable ? <ChipRow items={chips} onClearAll={() => onFilter({ root: "", direction: "" })} /> : null}
        {head.notes?.length ? <p className="muted small">{head.notes.join("；")}</p> : null}
        <ErrorBoundary resetKeys={[tab, data.data, stats.data]}>
          <div key={privacy ? "private" : "public"}>{content}</div>
        </ErrorBoundary>
      </>}
    </div>
  );
}

// ---------- 概览 ----------

function Overview({ stats }: { stats: FuturesStats }) {
  const s = stats.summary;
  const curve = useMemo(() => lineChart(stats.curve.map((r) => [r[0], r[2]]), {
    label: "累计净盈亏曲线", pnl: true,
    describe: (i) => [el("b", {}, dayLabel(stats.curve[i][0])), el("span", {}, "累计 "), pnlNode(stats.curve[i][2]), el("span", {}, " 当天 "), pnlNode(stats.curve[i][1])],
  }), [stats.curve]);
  return (
    <div>
      <section>
        <div className="tiles">
          <Tile label="净盈亏" value={<Pnl value={s.net} digits={0} />} note={`毛盈亏 ${money(s.gross, 0)} · 交易费 ${money(s.fees, 0)}`} />
          <Tile label="胜率" value={rate(s.win_rate)} extra={<WinGauge win={s.wins} flat={s.count - s.wins - s.losses} loss={s.losses} unit="笔" />} />
          <Tile label="利润因子" value={factor(s.profit_factor ?? undefined)}
            extra={<Ring gain={s.gross_profit} loss={s.gross_loss} label={`总盈利 ${money(s.gross_profit)}，总亏损 ${money(s.gross_loss)}`} />} />
          <Tile label="盈亏比" value={num(s.payoff)} note={`平均盈利 ${money(s.avg_win)} · 平均亏损 ${money(s.avg_loss)}`}
            extra={<Meter parts={[[s.avg_win || 0, "--up", "平均盈利"], [-(s.avg_loss || 0), "--down", "平均亏损"]]} />} />
          <Tile label="最大回撤" value={<Pnl value={s.max_drawdown} digits={0} />} note={`最长连亏 ${s.loss_streak} 笔 · 最长连胜 ${s.win_streak} 笔`} />
          <Tile label="平均每笔" value={<Pnl value={s.avg} />} note={`${s.count} 笔 · ${num(s.lots, 0)} 手 · 每手交易费 ${money(s.fee_per_lot, 2)}`} />
        </div>
      </section>
      <section>
        <Card title="累计净盈亏">{stats.curve.length > 1 ? <TimeChart options={curve} /> : <p className="muted">数据不足，无法绘图</p>}</Card>
      </section>
      <section className="dash-account">
        <Groups title="品种" rows={stats.products.map((p) => ({ ...p, label: `${p.root} · ${p.name}` }))} />
        <Groups title="方向" rows={stats.directions} />
        <Groups title="当天第几笔" rows={stats.orders} />
        <Groups title="持仓手数" rows={stats.sizes} />
        <Groups title="星期" rows={stats.weekdays} />
        <Groups title="日内和隔夜" rows={stats.holds} />
      </section>
    </div>
  );
}

/** 一种分组：笔数、胜率、净盈亏、平均每笔、利润因子 */
function Groups({ title, rows }: { title: string; rows: (Group & { label: string })[] }) {
  return (
    <div className="card">
      <h3>{title}</h3>
      {rows.length ? <div className="table-wrap">
        <table className="groups">
          <thead><tr>{["分组", "笔数", "胜率", "净盈亏", "平均每笔", "利润因子"].map((h, i) => <th key={h} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.label}>
                <td>{r.label}</td>
                <td className="r num">{r.count}</td>
                <td className="r num">{rate(r.win_rate)}</td>
                <td className="r"><Pnl value={r.net} /></td>
                <td className="r"><Pnl value={r.avg} /></td>
                <td className="r num">{factor(r.profit_factor ?? undefined)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div> : <p className="muted">暂无数据</p>}
    </div>
  );
}

// ---------- 排序、翻页的表（TanStack Table） ----------

const features = tableFeatures({ rowSortingFeature, rowPaginationFeature, sortedRowModel: createSortedRowModel(), paginatedRowModel: createPaginatedRowModel() });
type Sortable = { getValue: (k: string) => unknown };
const byValue = (id: string) => (a: Sortable, b: Sortable) => {
  const x = a.getValue(id), y = b.getValue(id);
  if (x == null || x === "") return y == null || y === "" ? 0 : 1;
  if (y == null || y === "") return -1;
  return typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
};
// [键, 表头, 排序用的值, 怎么显示, 靠右不]
type Col<T> = [id: string, header: string, value: (t: T) => unknown, cell: (t: T) => ReactNode, right?: boolean];

function SortedTable<T extends RowData>({ rows, cols, sort, rowId, detail, label, empty }: {
  rows: T[]; cols: Col<T>[]; sort: string; rowId: (t: T) => string; detail?: (t: T) => ReactNode; label: string; empty: string;
}) {
  const [openId, setOpenId] = useState<string | null>(null);
  const columns = useMemo(() => {
    const helper = createColumnHelper<typeof features, T>();
    return cols.map(([id, header, value, cell]) => helper.accessor((t: T) => value(t) ?? null, {
      id, header, sortFn: byValue(id) as never, sortDescFirst: true, cell: (info: { row: { original: T } }) => cell(info.row.original),
    }));
  }, [cols]);
  const right = useMemo(() => new Set(cols.filter((c) => c[4]).map((c) => c[0])), [cols]);
  const table = useTable({
    features, columns: columns as never, data: rows, getRowId: rowId,
    initialState: { sorting: [{ id: sort, desc: true }], pagination: { pageIndex: 0, pageSize: PAGE } },
  });
  const shown = table.getRowModel().rows;
  const pages = table.getPageCount();
  const at = table.state.pagination.pageIndex;
  useEffect(() => {  // 换了筛选、行变少了，停在最后一页
    if (pages > 0 && at >= pages) table.setPageIndex(pages - 1);
  }, [pages, at, table]);
  return (
    <div className="card">
      <div className="scroll">
        <table className="tight">
          <thead>
            <tr>
              {table.getHeaderGroups()[0].headers.map((header) => {
                const sorted = header.column.getIsSorted();
                return (
                  <th key={header.id} className={right.has(header.column.id) ? "r" : ""} aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : undefined}>
                    <button type="button" className="j-sort" onClick={header.column.getToggleSortingHandler()}>
                      <table.FlexRender header={header} />{sorted === "asc" ? " ↑" : sorted === "desc" ? " ↓" : ""}
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {shown.map((row) => {
              const open = detail && openId === row.id;
              return (
                <Fragment key={row.id}>
                  <tr className={detail ? "click" + (open ? " open" : "") : undefined} tabIndex={detail ? 0 : undefined}
                    onClick={detail ? () => setOpenId(open ? null : row.id) : undefined}
                    onKeyDown={detail ? (e) => { if (e.key === "Enter") setOpenId(open ? null : row.id); } : undefined}>
                    {row.getAllCells().map((cell, i) => (
                      <td key={cell.id} className={right.has(cell.column.id) ? "r num" : ""}>{i === 0 && detail ? <span className="chev" /> : null}<table.FlexRender cell={cell} /></td>
                    ))}
                  </tr>
                  {open ? <tr className="detail"><td colSpan={cols.length}><div className="detail-body">{detail!(row.original)}</div></td></tr> : null}
                </Fragment>
              );
            })}
            {!shown.length ? <tr><td colSpan={cols.length} className="muted">{empty}</td></tr> : null}
          </tbody>
        </table>
      </div>
      {pages > 1 ? (
        <nav className="pager" aria-label={`${label}分页`}>
          <button type="button" disabled={!table.getCanPreviousPage()} onClick={() => table.previousPage()}>上一页</button>
          <span className="muted small">{`第 ${at + 1} / ${pages} 页 · 共 ${rows.length} 条`}</span>
          <button type="button" disabled={!table.getCanNextPage()} onClick={() => table.nextPage()}>下一页</button>
        </nav>
      ) : null}
    </div>
  );
}

// ---------- 交易记录 ----------

const TRADE_COLS: Col<FTrade>[] = [
  ["exit_date", "平仓日", (t) => t.exit_date, (t) => <span className="date">{t.exit_date}</span>],
  ["symbol", "合约", (t) => t.symbol, (t) => <b>{t.symbol}</b>],
  ["direction", "方向", (t) => t.direction, (t) => DIRECTION[t.direction]],
  ["quantity", "手数", (t) => t.quantity, (t) => num(t.quantity, 0), true],
  ["entry", "开仓均价", (t) => t.entry, (t) => price(t.entry), true],
  ["exit", "平仓均价", (t) => t.exit, (t) => price(t.exit), true],
  ["points", "点数", (t) => t.points, (t) => <span className={direction(t.points, 4)}>{points(t.points)}</span>, true],
  ["ticks", "跳数", (t) => t.ticks, (t) => <span className={direction(t.ticks, 1)}>{points(t.ticks)}</span>, true],
  ["gross", "毛盈亏", (t) => t.gross, (t) => <Pnl value={t.gross} />, true],
  ["fees", "交易费", (t) => t.fees, (t) => money(t.fees, 2), true],
  ["net", "净盈亏", (t) => t.net, (t) => <Pnl value={t.net} />, true],
  ["order", "当天第几笔", (t) => t.order, (t) => num(t.order, 0), true],
  ["overnight", "持仓", (t) => (t.overnight ? 1 : 0), (t) => (t.overnight ? "隔夜" : "日内")],
];

function TradeTable({ trades, contracts }: { trades: FTrade[]; contracts: Contract[] }) {
  const specs = useMemo(() => new Map(contracts.map((c) => [c.root, c])), [contracts]);
  const detail = (t: FTrade) => {
    const spec = specs.get(t.root);
    return <>
      <section className="wide">
        <h4>成交</h4>
        <table className="mini">
          <thead><tr><th>成交日</th><th className="r num">单号</th><th>买卖</th><th className="r num">手数</th><th className="r num">成交价</th><th className="r num">交易费</th></tr></thead>
          <tbody>
            {t.fills.map((f) => (
              <tr key={f[1]}><td className="date">{f[0]}</td><td className="r num">{f[1]}</td><td>{SIDE[f[2]]}</td><td className="r num">{num(f[3], 0)}</td>
                <td className="r num">{price(f[4])}</td><td className="r num">{money(f[5], 2)}</td></tr>
            ))}
          </tbody>
        </table>
      </section>
      <section>
        <h4>合约</h4>
        <table className="mini">
          <tbody>
            <tr><td>品种</td><td className="r">{spec ? `${spec.name} · ${spec.exchange}` : t.root}</td></tr>
            <tr><td>开仓日</td><td className="r num">{t.entry_date}</td></tr>
            <tr><td>合约乘数</td><td className="r num">{num(t.multiplier, t.multiplier % 1 ? 2 : 0)}</td></tr>
            {spec?.tick ? <tr><td>最小变动价位</td><td className="r num">{`${price(spec.tick)} · 每跳 ${money(spec.tick_value, 2)}`}</td></tr> : null}
            {t.expiry ? <tr><td>到期日</td><td className="r num">{t.expiry}</td></tr> : null}
          </tbody>
        </table>
      </section>
    </>;
  };
  return <SortedTable rows={trades} cols={TRADE_COLS} sort="exit_date" rowId={(t) => t.id} detail={detail} label="交易记录" empty="没有符合条件的交易" />;
}

// ---------- 成交明细 ----------

const FILL_COLS: Col<Fill>[] = [
  ["date", "成交日", (f) => `${f[0]}|${String(f[1]).padStart(12, "0")}`, (f) => <span className="date">{f[0]}</span>],
  ["number", "单号", (f) => f[1], (f) => f[1], true],
  ["symbol", "合约", (f) => f[2], (f) => <b>{f[2]}</b>],
  ["side", "买卖", (f) => f[4], (f) => SIDE[f[4]]],
  ["qty", "手数", (f) => f[5], (f) => num(f[5], 0), true],
  ["price", "成交价", (f) => f[6], (f) => price(f[6]), true],
  ["fees", "交易费", (f) => f[7], (f) => money(f[7], 2), true],
  ["exchange", "交易所", (f) => f[8], (f) => f[8]],
  ["source", "来源", (f) => `${f[9]}|${String(f[10] ?? 0).padStart(3, "0")}`, (f) => <span className="muted">{f[10] ? `${f[9]} · 第 ${f[10]} 页` : f[9]}</span>],
];

function FillTable({ fills }: { fills: Fill[] }) {
  return <SortedTable rows={fills} cols={FILL_COLS} sort="date" rowId={(f) => `${f[0]}-${f[1]}-${f[2]}`} label="成交明细" empty="暂无成交" />;
}

// ---------- 月度汇总 ----------

function checkText(c: Check): ReactNode {
  if (!c) return <span className="muted">—</span>;
  if ("missing" in c) return <Tag>缺月结单</Tag>;
  const diffs = ([["realized", "已实现盈亏"], ["fees", "交易费"], ["flows", "出入金"]] as const).filter(([k]) => Math.abs(c[k]) >= 0.01);
  return diffs.length ? <span title={diffs.map(([k, label]) => `${label}差 ${money(c[k])}`).join("，")}><Tag kind="warn">不一致</Tag></span>
    : <span className="muted">一致</span>;
}

function MonthTable({ data }: { data: FuturesData }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const months = [...data.months].reverse();
  const sum = (k: "trades" | "lots" | "gross" | "fees" | "net" | "data_fees" | "pnl") => data.months.reduce((n, m) => n + (m[k] ?? 0), 0);
  const netIn = (m: Month) => m.deposits - m.withdrawals;
  const wins = data.months.reduce((n, m) => n + m.wins, 0);
  const total = sum("trades");
  const last = [...data.months].reverse().find((m) => isNum(m.equity));
  const span = 12;
  return (
    <div className="card">
      <div className="scroll">
        <table className="tight">
          <thead>
            <tr><th>月份</th><th className="r num">交易笔数</th><th className="r num">胜率</th><th className="r num">手数</th><th className="r num">毛盈亏</th>
              <th className="r num">交易费</th><th className="r num">净盈亏</th><th className="r num">行情费</th><th className="r num">净入金</th>
              <th className="r num">期末权益</th><th className="r num">账户盈亏</th><th>核对</th></tr>
          </thead>
          <tbody>
            {months.map((m) => {
              const open = openId === m.month;
              const flows = data.flows.filter((f) => f.date.startsWith(m.month));
              return (
                <Fragment key={m.month}>
                  <tr className={"click" + (open ? " open" : "") + (!m.trades && !flows.length ? " dim" : "")} tabIndex={0}
                    onClick={() => setOpenId(open ? null : m.month)} onKeyDown={(e) => { if (e.key === "Enter") setOpenId(open ? null : m.month); }}>
                    <td className="date"><span className="chev" />{m.month}</td>
                    <td className="r num">{m.trades}</td>
                    <td className="r num">{m.trades ? rate(m.win_rate) : "—"}</td>
                    <td className="r num">{num(m.lots, 0)}</td>
                    <td className="r num">{m.trades ? <Pnl value={m.gross} /> : "—"}</td>
                    <td className="r num">{m.fees ? money(m.fees, 2) : "—"}</td>
                    <td className="r num">{m.trades || m.fees ? <Pnl value={m.net} /> : "—"}</td>
                    <td className="r num">{m.data_fees ? money(m.data_fees, 2) : "—"}</td>
                    <td className="r num">{netIn(m) ? signedMoney(netIn(m)) : "—"}</td>
                    <td className="r num">{money(m.equity)}</td>
                    <td className="r num">{isNum(m.pnl) ? <Pnl value={m.pnl} /> : "—"}</td>
                    <td>{checkText(m.check)}</td>
                  </tr>
                  {open ? (
                    <tr className="detail"><td colSpan={span}><div className="detail-body">
                      <section>
                        <h4>权益</h4>
                        <table className="mini">
                          <tbody>
                            <tr><td>期初权益</td><td className="r num">{money(m.opening)}</td></tr>
                            <tr><td>净盈亏</td><td className="r num"><Pnl value={m.net} /></td></tr>
                            <tr><td>行情费</td><td className="r num">{money(-m.data_fees)}</td></tr>
                            {m.other_flows ? <tr><td>其他</td><td className="r num">{signedMoney(m.other_flows)}</td></tr> : null}
                            {m.deposits ? <tr><td>入金</td><td className="r num">{money(m.deposits)}</td></tr> : null}
                            {m.withdrawals ? <tr><td>出金</td><td className="r num">{money(-m.withdrawals)}</td></tr> : null}
                            <tr><td>期末权益</td><td className="r num">{money(m.equity)}</td></tr>
                            <tr><td>月结单</td><td className="r num">{m.statement ?? "—"}</td></tr>
                          </tbody>
                        </table>
                      </section>
                      <section>
                        <h4>交易费构成</h4>
                        {Object.keys(m.fee_parts).length ? (
                          <table className="mini">
                            <tbody>
                              {Object.entries(m.fee_parts).map(([k, v]) => <tr key={k}><td>{data.fee_names[k] ?? "其他"}</td><td className="r num">{money(v)}</td></tr>)}
                            </tbody>
                          </table>
                        ) : <p className="muted">当月无成交</p>}
                      </section>
                      {flows.length ? (
                        <section className="wide">
                          <h4>资金流水</h4>
                          <table className="mini">
                            <thead><tr><th>日期</th><th>类型</th><th className="r num">金额</th><th>摘要</th><th>来源</th></tr></thead>
                            <tbody>
                              {flows.map((f, i) => (
                                <tr key={i}><td className="date">{f.date}</td><td>{FLOW[f.kind]}</td><td className="r num">{signedMoney(f.amount)}</td>
                                  <td>{f.description}</td><td className="muted">{f.page ? `${f.file} · 第 ${f.page} 页` : f.file}</td></tr>
                              ))}
                            </tbody>
                          </table>
                        </section>
                      ) : null}
                    </div></td></tr>
                  ) : null}
                </Fragment>
              );
            })}
          </tbody>
          <tfoot>
            <tr className="total"><td>合计</td><td className="r num">{total}</td><td className="r num">{total ? rate((100 * wins) / total) : "—"}</td>
              <td className="r num">{num(sum("lots"), 0)}</td><td className="r num"><Pnl value={sum("gross")} /></td><td className="r num">{money(sum("fees"))}</td>
              <td className="r num"><Pnl value={sum("net")} /></td><td className="r num">{money(sum("data_fees"))}</td>
              <td className="r num">{signedMoney(data.months.reduce((n, m) => n + netIn(m), 0))}</td>
              <td className="r num">{money(last?.equity)}</td><td className="r num"><Pnl value={sum("pnl")} /></td><td /></tr>
          </tfoot>
        </table>
      </div>
    </div>
  );
}

// ---------- 品种 ----------

function ProductTable({ rows }: { rows: Product[] }) {
  return (
    <div className="card">
      <div className="scroll">
        <table className="tight">
          <thead>
            <tr><th>品种</th><th>交易所</th><th className="r num">合约乘数</th><th className="r num">最小变动价位</th><th className="r num">每跳价值</th>
              <th className="r num">笔数</th><th className="r num">胜率</th><th className="r num">净盈亏</th><th className="r num">利润因子</th>
              <th className="r num">每手往返交易费</th><th className="r num">每手平均跳数</th><th className="r num">保本跳数</th></tr>
          </thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.root}>
                <td><b>{p.root}</b> <span className="muted">{p.name}</span></td>
                <td>{p.exchange || "—"}</td>
                <td className="r num">{isNum(p.multiplier) ? num(p.multiplier, p.multiplier % 1 ? 2 : 0) : "—"}</td>
                <td className="r num">{price(p.tick)}</td>
                <td className="r num">{money(p.tick_value)}</td>
                <td className="r num">{p.count}</td>
                <td className="r num">{rate(p.win_rate)}</td>
                <td className="r num"><Pnl value={p.net} /></td>
                <td className="r num">{factor(p.profit_factor ?? undefined)}</td>
                <td className="r num">{money(p.fee_per_lot)}</td>
                <td className="r num"><span className={direction(p.avg_ticks, 2)}>{points(p.avg_ticks)}</span></td>
                <td className="r num">{isNum(p.breakeven_ticks) ? num(p.breakeven_ticks, 2) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
