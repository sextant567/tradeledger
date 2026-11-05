// 交易表（TanStack Table：排序、翻页、选列）：点一行右边滑出预览，再点进单笔页（trade-page.tsx）。交易记录页签和日记、每日盈亏的每一天都用它。
// 哪些交易在表里由后端按筛选给出（trade_ids、open_ids），这里只排序、分页和显示。

import { type ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { columnVisibilityFeature, createColumnHelper, createPaginatedRowModel, createSortedRowModel, rowPaginationFeature, rowSortingFeature, tableFeatures, useTable } from "@tanstack/react-table";
import { Checkbox, Drawer, Popover } from "@mantine/core";
import { Link } from "./router";
import { Delta } from "./ui";
import { isNum, num, rate } from "./lib/numbers";
import { amount, factor, FlagCell, Kv, Meter, money, Pnl, RMultiple, strategy, Tile, WinGauge } from "./bits";
import { MarkBadges, RunningChart, StatusBadge, totalPnl, useTradeChart } from "./trade-page";
import type { Filters, Trade, TradeStats } from "./types";

const PAGE = 50;  // 一页画多少笔：交易多了以后几千行一次画出来会卡
const COLUMNS_KEY = "tradeledger.journal.trade-columns";  // 选的列记在这个浏览器里

const features = tableFeatures({ rowSortingFeature, columnVisibilityFeature, rowPaginationFeature, sortedRowModel: createSortedRowModel(), paginatedRowModel: createPaginatedRowModel() });
const helper = createColumnHelper<typeof features, Trade>();

type Sortable = { getValue: (k: string) => unknown };
// 没有数的排在最后，不管升序降序
const byValue = (id: string) => (a: Sortable, b: Sortable) => {
  const x = a.getValue(id), y = b.getValue(id);
  if (x == null || x === "") return y == null || y === "" ? 0 : 1;
  if (y == null || y === "") return -1;
  return typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
};

// [键, 表头, 排序用的值, 怎么显示, 靠右不]；前面几列默认显示，后面的在「列」里勾
type Col = [id: string, header: string, value: (t: Trade) => unknown, cell: (t: Trade) => ReactNode, right?: boolean];
const SHOWN: Col[] = [
  ["entry_date", "开仓日", (t) => t.entry_date, (t) => <span className="num">{t.entry_date}</span>],
  ["symbol", "代码", (t) => t.label || t.symbol, (t) => <b>{t.label || t.symbol}</b>],
  ["status", "状态", (t) => (t.open ? 2 : Math.sign(t.pnl ?? 0)), (t) => <StatusBadge t={t} />],
  // 持仓中的按平仓日排在所有已平仓的前面
  ["exit_date", "平仓日", (t) => (t.open ? "9999" : t.exit_date), (t) => <span className="num">{t.open ? "—" : t.exit_date}</span>],
  ["avg_entry", "入场价", (t) => t.avg_entry, (t) => num(t.avg_entry), true],
  ["avg_exit", "出场价", (t) => t.avg_exit, (t) => num(t.avg_exit), true],
  ["pnl", "净盈亏", totalPnl, (t) => <Pnl value={totalPnl(t)} />, true],
  ["return_pct", "收益率", (t) => t.return_pct, (t) => <Delta value={t.return_pct} />, true],
  ["marks", "标记", (t) => t.marks?.length ?? 0, (t) => (t.marks?.length ? <span className="badge" title={t.marks.join("、")}>{t.marks.length}</span> : <span className="muted">—</span>), true],
];
const OPTIONAL: Col[] = [
  ["direction", "方向", (t) => strategy(t), (t) => strategy(t)],
  ["days", "天数", (t) => t.days, (t) => num(t.days, 0), true],
  ["quantity", "数量", (t) => t.quantity, (t) => (t.open && t.open_quantity !== t.quantity
    ? `${amount(t, t.quantity)} · 剩 ${num(t.open_quantity, (t.open_quantity ?? 0) % 1 ? 4 : 0)}` : amount(t, t.quantity)), true],
  ["cost", "开仓金额", (t) => t.cost, (t) => money(t.cost), true],
  ["fees", "手续费", (t) => t.fees, (t) => money(t.fees), true],
  ["nav_pct", "占净值", (t) => t.nav_pct, (t) => <Delta value={t.nav_pct} digits={2} />, true],
  ["r", "R", (t) => t.r, (t) => (isNum(t.r) ? <RMultiple value={t.r} /> : <span className="muted">—</span>), true],
  ["mae_pct", "MAE", (t) => t.mae_pct, (t) => <Delta value={t.mae_pct} />, true],
  ["mfe_pct", "MFE", (t) => t.mfe_pct, (t) => <Delta value={t.mfe_pct} />, true],
  ["setup", "策略", (t) => t.note?.setup, (t) => t.note?.setup ?? <span className="muted">—</span>],
  ["rating", "评分", (t) => t.rating, (t) => (isNum(t.rating) ? num(t.rating, 1) : <span className="muted">—</span>), true],
  ["reviewed", "已复盘", (t) => (t.reviewed ? 1 : 0), (t) => (t.reviewed ? "是" : <span className="muted">—</span>)],
  ["flags", "违规", (t) => (t.violations?.length ?? 0) + (t.note?.mistakes.length ?? 0), (t) => <FlagCell t={t} />],
];
const ALL = [...SHOWN, ...OPTIONAL];
const RIGHT = new Set(ALL.filter((c) => c[4]).map((c) => c[0]));

const columns = ALL.map(([id, header, value, cell]) => helper.accessor((t) => value(t) ?? null, {
  id, header, sortFn: byValue(id) as never, sortDescFirst: true, cell: (info) => cell(info.row.original),
}));

type Visibility = Record<string, boolean>;
const DEFAULT_VISIBLE: Visibility = Object.fromEntries(OPTIONAL.map(([id]) => [id, false]));

function loadVisible(): Visibility {
  try {
    return { ...DEFAULT_VISIBLE, ...JSON.parse(localStorage.getItem(COLUMNS_KEY) ?? "{}") };
  } catch {
    return DEFAULT_VISIBLE;
  }
}

function useVisibleColumns(): [Visibility, (next: Visibility) => void] {
  const [visible, setVisible] = useState(loadVisible);
  const set = useCallback((next: Visibility) => {
    setVisible(next);
    try {
      localStorage.setItem(COLUMNS_KEY, JSON.stringify(next));
    } catch {
      /* 存不了下次回到默认的列 */
    }
  }, []);
  return [visible, set];
}

export function TradeTable({ rows, visible }: { rows: Trade[]; visible?: Visibility }) {
  const [own] = useVisibleColumns();
  const [picked, setPicked] = useState<Trade | null>(null);
  const table = useTable({
    features, columns: columns as never, data: rows, getRowId: (t) => t.id,
    initialState: { sorting: [{ id: "exit_date", desc: true }], pagination: { pageIndex: 0, pageSize: PAGE } },
    state: { columnVisibility: visible ?? own },
  });
  const shown = table.getRowModel().rows;
  const pages = table.getPageCount();
  const at = table.state.pagination.pageIndex;
  useEffect(() => {  // 换了筛选、行变少了，停在最后一页
    if (pages > 0 && at >= pages) table.setPageIndex(pages - 1);
  }, [pages, at, table]);
  const span = table.getVisibleLeafColumns().length;
  return (
    <>
      <div className="table-wrap">
        <table className="trades">
          <thead>
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {group.headers.map((header) => {
                  const sorted = header.column.getIsSorted();
                  return (
                    <th key={header.id} className={RIGHT.has(header.column.id) ? "r" : ""} aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : undefined}>
                      <button type="button" className="j-sort" onClick={header.column.getToggleSortingHandler()}>
                        <table.FlexRender header={header} />{sorted === "asc" ? " ↑" : sorted === "desc" ? " ↓" : ""}
                      </button>
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {shown.map((row) => (
              <tr key={row.id} className="clickable" tabIndex={0} onClick={() => setPicked(row.original)}
                onKeyDown={(e) => { if (e.key === "Enter") setPicked(row.original); }}>
                {row.getVisibleCells().map((cell) => <td key={cell.id} className={RIGHT.has(cell.column.id) ? "r num" : ""}><table.FlexRender cell={cell} /></td>)}
              </tr>
            ))}
            {!shown.length ? <tr><td colSpan={span} className="muted">没有符合条件的交易</td></tr> : null}
          </tbody>
        </table>
      </div>
      {pages > 1 ? (
        <nav className="pager" aria-label="交易分页">
          <button type="button" disabled={!table.getCanPreviousPage()} onClick={() => table.previousPage()}>上一页</button>
          <span className="muted small">{`第 ${at + 1} / ${pages} 页 · 第 ${at * PAGE + 1}–${at * PAGE + shown.length} 笔，共 ${rows.length} 笔`}</span>
          <button type="button" disabled={!table.getCanNextPage()} onClick={() => table.nextPage()}>下一页</button>
        </nav>
      ) : null}
      <TradePreview t={picked} onClose={() => setPicked(null)} />
    </>
  );
}

/** 右边滑出的预览：要紧的数、标记、按天的盈亏、笔记；再点进单笔页 */
function TradePreview({ t, onClose }: { t: Trade | null; onClose: () => void }) {
  return (
    <Drawer opened={!!t} onClose={onClose} position="right" size="min(420px, 100vw)" className="report journal" zIndex={300} padding={0}
      title={t ? <span className="tp-title"><b>{t.label || t.symbol}</b><StatusBadge t={t} /><Pnl value={totalPnl(t)} /></span> : null}>
      {t ? <PreviewBody key={t.id} t={t} /> : null}
    </Drawer>
  );
}

function PreviewBody({ t }: { t: Trade }) {
  const chart = useTradeChart(t);
  const url = `/journal/trades/${encodeURIComponent(t.id)}${window.location.search}`;
  return (
    <div className="tp-preview">
      <MarkBadges t={t} />
      <Kv rows={[
        ["方向", strategy(t)],
        ["开仓日", t.entry_date],
        ["平仓日", t.exit_date ?? null],
        ["持仓", `${t.days} 天`],
        ["数量", amount(t, t.quantity)],
        ["入场均价", num(t.avg_entry)],
        ["出场均价", num(t.avg_exit)],
        ["收益率", <Delta value={t.return_pct} />],
        ["R", isNum(t.r) ? <RMultiple value={t.r} /> : null],
        ["策略", t.note?.setup ?? null],
        ["评分", isNum(t.rating) ? num(t.rating, 1) : null],
        ["已复盘", t.reviewed ? "是" : null],
      ]} />
      <RunningChart data={chart.data} cost={t.cost} height={150} />
      {t.note?.text ? <p className="tp-note small">{t.note.text}</p> : null}
      <Link to={url} className="btn primary tp-open">打开单笔页</Link>
    </div>
  );
}

// ---------- 交易记录页签 ----------

const mondayOf = (day: string) => {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7));
  return d.toISOString().slice(0, 10);
};
const sundayOf = (monday: string) => {
  const d = new Date(`${monday}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + 6);
  return d.toISOString().slice(0, 10);
};

/** 按日、按周就是把时间范围设成那一天、那一周（后端照常按筛选算）；‹ › 在有平仓的日子之间跳 */
function PeriodSwitch({ filters, onFilters, closedDays }: { filters: Filters; onFilters: (f: Filters) => void; closedDays: string[] }) {
  const { start, end } = filters;
  const custom = filters.range === "custom" && !!start && !!end;
  const mode = custom && start === end ? "day" : custom && mondayOf(start) === start && sundayOf(start) === end ? "week" : "all";
  const days = closedDays, weeks = useMemo(() => [...new Set(days.map(mondayOf))], [days]);  // 都是升序
  const list = mode === "week" ? weeks : days;
  const at = list.indexOf(start);
  // 这一段没有平仓（筛选换过了）时，从最接近的地方接着跳
  const earlier = at >= 0 ? list[at - 1] : [...list].reverse().find((d) => d < start);
  const later = at >= 0 ? list[at + 1] : list.find((d) => d > start);
  const setDay = (day: string) => onFilters({ ...filters, range: "custom", start: day, end: day });
  const setWeek = (monday: string) => onFilters({ ...filters, range: "custom", start: monday, end: sundayOf(monday) });
  const go = mode === "week" ? setWeek : setDay;
  const last = days.at(-1);
  return (
    <div className="tp-period">
      <div className="seg" role="group" aria-label="看哪段时间">
        <button type="button" aria-pressed={mode === "day"} disabled={!last} onClick={() => { if (last && mode !== "day") setDay(last); }}>日</button>
        <button type="button" aria-pressed={mode === "week"} disabled={!last} onClick={() => { if (last && mode !== "week") setWeek(mondayOf(last)); }}>周</button>
        <button type="button" aria-pressed={mode === "all"} onClick={() => { if (mode !== "all") onFilters({ ...filters, range: "all", start: "", end: "" }); }}>全部</button>
      </div>
      {mode !== "all" ? (
        <div className="tp-step">
          <button type="button" className="btn small" disabled={!earlier} aria-label="更早" onClick={() => earlier && go(earlier)}>‹</button>
          <span className="num small">{mode === "day" ? start : `${start.slice(5)} – ${end.slice(5)}`}</span>
          <button type="button" className="btn small" disabled={!later} aria-label="更晚" onClick={() => later && go(later)}>›</button>
        </div>
      ) : null}
    </div>
  );
}

/** 选显示哪些列 */
function ColumnPicker({ visible, onChange }: { visible: Visibility; onChange: (next: Visibility) => void }) {
  return (
    <Popover position="bottom-end" shadow="md" withinPortal>
      <Popover.Target><button type="button" className="btn j-drop">列</button></Popover.Target>
      <Popover.Dropdown className="j-pop">
        <div className="tp-columns">
          {ALL.map(([id, header]) => (
            <Checkbox key={id} size="xs" label={header} checked={visible[id] !== false} onChange={(e) => onChange({ ...visible, [id]: e.currentTarget.checked })} />
          ))}
        </div>
      </Popover.Dropdown>
    </Popover>
  );
}

/** 交易记录页签：四张小卡、日 / 周 / 全部、选列，下面是表 */
export function TradesTab({ trades, opens, stats, filters, onFilters, all }: {
  trades: Trade[]; opens: Trade[]; stats: TradeStats; filters: Filters; onFilters: (f: Filters) => void; all: Trade[];
}) {
  const [visible, setVisible] = useVisibleColumns();
  const closedDays = useMemo(() => [...new Set(all.filter((t) => t.exit_date && !t.open).map((t) => t.exit_date as string))].sort(), [all]);
  const rows = useMemo(() => [...opens, ...trades], [opens, trades]);
  const s = stats.summary;
  return (
    <section id="trades">
      <div className="tiles">
        <Tile label="净盈亏" value={<Pnl value={s.net} />} note={`${s.count} 笔已平仓`} />
        <Tile label="利润因子" value={factor(s.profit_factor)} extra={<Meter parts={[[s.gross_profit, "--up", "总盈利"], [s.gross_loss, "--down", "总亏损"]]} />} />
        <Tile label="胜率" value={rate(s.win_rate)} extra={<WinGauge win={s.wins} flat={s.flat} loss={s.losses} unit="笔" />} />
        <Tile label="盈亏比" value={num(s.payoff)} note={`平均赚 ${money(s.avg_win)} · 平均亏 ${money(s.avg_loss)}`}
          extra={<Meter parts={[[s.avg_win || 0, "--up", "平均盈利"], [-(s.avg_loss || 0), "--down", "平均亏损"]]} />} />
      </div>
      <div className="card">
        <div className="filters tp-bar">
          <PeriodSwitch filters={filters} onFilters={onFilters} closedDays={closedDays} />
          <ColumnPicker visible={visible} onChange={setVisible} />
        </div>
        <TradeTable rows={rows} visible={visible} />
      </div>
    </section>
  );
}
