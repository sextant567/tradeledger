// 分析的模板（标的、时间、风险三个子页签，docs/tradezella-replace.md 第 4.3 节）：每个维度同一个样子：四张卡、两张能换指标的图、
// 汇总表、和前 10 个标的的交叉矩阵；风险下面另有每笔盈亏分布。数都是后端 report.py、journal_stats.distribution 算好的，这里只挑单位、挑指标显示。

import { useCallback, useMemo, useState, type ReactNode } from "react";
import { createColumnHelper, createSortedRowModel, rowSortingFeature, tableFeatures, useTable } from "@tanstack/react-table";
import { Select } from "@mantine/core";
import { axisText, baseOption, type ChartColors, EChart, niceStep } from "../echart";
import { compact, isNum, num, rate, signed } from "./lib/numbers";
import { Card, factor, money, Pnl, Tile } from "./bits";
import { HistogramChart } from "./charts";
import type { Distribution, ReportDim, ReportPart, ReportRow, Unit } from "./types";

export const UNITS: [Unit, string][] = [["pnl", "美元"], ["nav", "占净值"]];

const showUnit = (unit: Unit) => (x: number | null | undefined) => (unit === "pnl" ? money(x) : isNum(x) ? signed(x, 2) : "—");
const tickUnit = (unit: Unit) => (x: number) => (unit === "pnl" ? compact(x) : `${num(x, Math.abs(x) < 10 ? 1 : 0)}%`);

type Metric = { key: string; name: string; get: (r: ReportRow) => number | null | undefined; show: (x: number | null | undefined) => string; tick: (x: number) => string; signed?: boolean; color?: "up"; full?: number };

function metrics(unit: Unit): Metric[] {
  const value = (r: ReportRow) => r[unit];
  return [
    { key: "net", name: "净盈亏", get: value, show: showUnit(unit), tick: tickUnit(unit), signed: true },
    { key: "count", name: "笔数", get: (r) => r.count, show: (x) => num(x, 0), tick: (x) => num(x, 0) },
    { key: "win_rate", name: "胜率", get: (r) => (r.count ? r.win_rate : null), show: (x) => rate(x), tick: (x) => `${num(x, 0)}%`, color: "up", full: 100 },
    { key: "avg_win", name: "平均盈利", get: (r) => r.avg_win, show: (x) => money(x), tick: (x) => compact(x), color: "up" },
    { key: "avg_loss", name: "平均亏损", get: (r) => r.avg_loss, show: (x) => money(x), tick: (x) => compact(x), signed: true },
    { key: "profit_factor", name: "利润因子", get: (r) => r.profit_factor, show: (x) => num(x), tick: (x) => num(x, 1) },
    { key: "avg_quantity", name: "平均数量", get: (r) => r.avg_quantity, show: (x) => num(x, 0), tick: (x) => num(x, 0) },
  ];
}

/** 一张图：第一个指标画柱子，加的第二个画线（右边的轴） */
function MetricChart({ rows, name, unit, first, second, onFirst, onSecond }: {
  rows: ReportRow[]; name: string; unit: Unit; first: string; second: string | null; onFirst: (k: string) => void; onSecond: (k: string | null) => void;
}) {
  const all = useMemo(() => metrics(unit), [unit]);
  const a = all.find((m) => m.key === first) ?? all[0], b = second ? all.find((m) => m.key === second) ?? null : null;
  const signature = JSON.stringify([rows.map((r) => [r.name, a.get(r), b?.get(r)]), a.key, b?.key, unit]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const axis = (m: Metric, position: "left" | "right", grid: boolean) => {
      const values = rows.map(m.get).filter(isNum);  // 胜率的轴固定 0–100%（full）
      const low = Math.min(0, ...values), high = m.full ?? Math.max(0, ...values), step = niceStep(high - low || 1);
      return { type: "value", position, min: Math.floor(low / step) * step, max: Math.ceil(high / step) * step, interval: step,
        axisLabel: { ...axisText(c), formatter: m.tick }, splitLine: { show: grid, lineStyle: { color: c.grid } } };
    };
    return {
      ...baseOption(c),
      grid: { left: 6, right: 6, top: 14, bottom: 2, containLabel: true },
      tooltip: { trigger: "axis", confine: true, backgroundColor: c.surface, borderColor: c.grid, textStyle: { color: c.text, fontSize: 12 }, axisPointer: { type: "shadow", shadowStyle: { color: c.grid, opacity: 0.5 } },
        formatter: (ps: { dataIndex: number }[]) => {
          const r = rows[ps[0].dataIndex];
          return [`<b>${r.name}</b>`, `${a.name} ${a.show(a.get(r))}`, ...(b ? [`${b.name} ${b.show(b.get(r))}`] : [])].join("<br/>");
        } },
      xAxis: { type: "category", data: rows.map((r) => r.name), axisLine: { lineStyle: { color: c.grid } }, axisTick: { show: false }, axisLabel: { ...axisText(c), hideOverlap: true } },
      yAxis: b ? [axis(a, "left", true), axis(b, "right", false)] : [axis(a, "left", true)],
      series: [
        { type: "bar", name: a.name, barMaxWidth: 44, data: rows.map(a.get),
          itemStyle: { color: (p: { value: number }) => (a.signed ? (p.value >= 0 ? c.up : c.down) : a.color === "up" ? c.up : c.v("--cat-1") || c.muted), borderRadius: 3 } },
        ...(b ? [{ type: "line", name: b.name, yAxisIndex: 1, data: rows.map(b.get), symbol: "circle", symbolSize: 7, connectNulls: true, lineStyle: { width: 2, color: c.v("--bench") }, itemStyle: { color: c.v("--bench") } }] : []),
      ],
    };
  }, [signature]);
  const options = all.map((m) => ({ value: m.key, label: m.name }));
  return (
    <div className="card">
      <div className="j-metric">
        <Select size="xs" allowDeselect={false} data={options} value={a.key} onChange={(v) => v && onFirst(v)} aria-label="指标" comboboxProps={{ withinPortal: true }} />
        <Select size="xs" clearable placeholder="+ 添加指标" data={options.filter((m) => m.value !== a.key)} value={b?.key ?? null} onChange={onSecond} aria-label="第二个指标" comboboxProps={{ withinPortal: true }} />
      </div>
      <EChart build={build} height={260} label={`${name}：${a.name}${b ? `、${b.name}` : ""}`} />
    </div>
  );
}

const features = tableFeatures({ rowSortingFeature, sortedRowModel: createSortedRowModel() });
const helper = createColumnHelper<typeof features, ReportRow>();
// 没有数的排在最后，不管升序降序
const byNumber = (id: string) => (a: { getValue: (k: string) => unknown }, b: { getValue: (k: string) => unknown }) => {
  const x = a.getValue(id), y = b.getValue(id);
  if (!isNum(x)) return isNum(y) ? 1 : 0;
  if (!isNum(y)) return -1;
  return x - y;
};

/** 汇总表：点表头排序 */
function SummaryTable({ rows, name, unit }: { rows: ReportRow[]; name: string; unit: Unit }) {
  const columns = useMemo(() => {
    const show = showUnit(unit);
    const number = (id: string, header: string, get: (r: ReportRow) => number | null | undefined, cell: (x: number | null | undefined) => ReactNode) =>
      helper.accessor((r) => get(r) ?? null, { id, header, sortFn: byNumber(id) as never, sortDescFirst: true, cell: (info) => cell(info.getValue() as number | null) });
    return [
      helper.accessor("name", { id: "name", header: name, enableSorting: false, cell: (info) => info.getValue() }),
      number("win", "胜率", (r) => (r.count ? r.win_rate : null), (x) => rate(x)),
      number("net", "净盈亏", (r) => r[unit], (x) => (unit === "pnl" ? <Pnl value={x} /> : show(x))),
      number("count", "笔数", (r) => r.count, (x) => num(x, 0)),
      number("avg_quantity", "平均数量", (r) => r.avg_quantity, (x) => num(x, 0)),
      number("avg_win", "平均盈利", (r) => r.avg_win, (x) => money(x)),
      number("avg_loss", "平均亏损", (r) => r.avg_loss, (x) => money(x)),
      number("pf", "利润因子", (r) => r.profit_factor, (x) => num(x)),
    ];
  }, [name, unit]);
  const table = useTable({ features, columns: columns as never, data: rows });
  return (
    <div className="card">
      <h3>汇总</h3>
      <div className="table-wrap">
        <table className="groups">
          <thead>
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {group.headers.map((header, i) => {
                  const sorted = header.column.getIsSorted();
                  return (
                    <th key={header.id} className={i ? "r" : ""} aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : undefined}>
                      {header.column.getCanSort()
                        ? <button type="button" className="j-sort" onClick={header.column.getToggleSortingHandler()}>
                          <table.FlexRender header={header} />{sorted === "asc" ? " ↑" : sorted === "desc" ? " ↓" : ""}
                        </button>
                        : <table.FlexRender header={header} />}
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {table.getRowModel().rows.map((row) => (
              <tr key={row.id}>
                {row.getAllCells().map((cell, i) => <td key={cell.id} className={i ? "r num" : ""}><table.FlexRender cell={cell} /></td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** 交叉矩阵：这个维度的每一档 × 前 10 个标的，颜色深浅表示大小 */
function CrossMatrix({ dim, name, unit }: { dim: ReportDim; name: string; unit: Unit }) {
  const [show, setShow] = useState<"net" | "win" | "count">("net");
  const { symbols, cells } = dim.cross;
  const value = (c: ReportDim["cross"]["cells"][number][number]) => (show === "net" ? c[unit] : show === "win" ? (c.count ? c.win_rate : null) : c.count);
  const top = Math.max(1, ...cells.flat().map((c) => Math.abs((show === "win" ? ((c.win_rate ?? 50) - 50) : value(c)) ?? 0)));
  const text = (c: ReportDim["cross"]["cells"][number][number]) => (show === "net" ? showUnit(unit)(c[unit]) : show === "win" ? rate(c.win_rate, 0) : num(c.count, 0));
  const tint = (c: ReportDim["cross"]["cells"][number][number]) => {
    if (!c.count) return undefined;
    const shade = show === "win" ? (c.win_rate ?? 50) - 50 : value(c) ?? 0;
    if (show === "count") return `color-mix(in srgb, var(--seq-2) ${Math.round(6 + (34 * shade) / top)}%, transparent)`;
    return shade ? `color-mix(in srgb, var(${shade > 0 ? "--up" : "--down"}) ${Math.round(6 + (34 * Math.abs(shade)) / top)}%, transparent)` : undefined;
  };
  if (!symbols.length) return null;
  return (
    <div className="card">
      <div className="j-card-head">
        <h3>{`${name} × 前 ${symbols.length} 个标的`}</h3>
        <div className="seg" role="group" aria-label="矩阵指标">
          {([["net", "盈亏"], ["win", "胜率"], ["count", "笔数"]] as const).map(([key, text]) => <button key={key} type="button" aria-pressed={show === key} onClick={() => setShow(key)}>{text}</button>)}
        </div>
      </div>
      <div className="table-wrap">
        <table className="pivot">
          <thead><tr><th />{symbols.map((s) => <th key={s} className="r">{s}</th>)}</tr></thead>
          <tbody>
            {dim.rows.map((row, i) => (
              <tr key={row.name}>
                <td className="long-name">{row.name}</td>
                {cells[i].map((c, k) => <td key={k} className="r num" style={{ background: tint(c) }}>{c.count ? text(c) : <span className="muted">·</span>}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ReportCards({ dim, name, unit }: { dim: ReportDim; name: string; unit: Unit }) {
  const row = (n: string | null | undefined) => dim.rows.find((r) => r.name === n);
  const show = showUnit(unit);
  const { best, worst } = dim.cards[unit];
  const note = (r?: ReportRow) => (r ? `${r.count} 笔 · ${show(r[unit])}` : undefined);
  const active = row(dim.cards.active), win = row(dim.cards.win);
  return (
    <div className="tiles quad">
      <Tile label={`最佳${name}`} value={best ?? "—"} note={note(row(best))} />
      <Tile label={`最差${name}`} value={worst ?? "—"} note={note(row(worst))} />
      <Tile label={`最活跃${name}`} value={active?.name ?? "—"} note={active ? `${active.count} 笔` : undefined} />
      <Tile label="胜率最高" value={win?.name ?? "—"} note={win ? `${rate(win.win_rate)} · ${win.count} 笔` : undefined} />
    </div>
  );
}

/** 一个报表页签：上面切维度，下面是模板 */
export function ReportPage({ part, tab, unit }: { part: ReportPart; tab: string; unit: Unit }) {
  const meta = part.tabs.find((t) => t.key === tab) ?? part.tabs[0];
  const [picked, setPicked] = useState(meta.dims[0].key);
  const [top, setTop] = useState(10);
  const [left, setLeft] = useState<[string, string | null]>(["net", "count"]);
  const [right, setRight] = useState<[string, string | null]>(["win_rate", null]);
  const key = meta.dims.some((d) => d.key === picked) ? picked : meta.dims[0].key;
  const name = meta.dims.find((d) => d.key === key)!.name;
  const dim = part.dims[key];
  const limited = key === "symbol";
  const rows = limited ? dim.rows.slice(0, top) : dim.rows;
  const shown = rows.filter((r) => r.count || !limited);
  const hasData = dim.rows.some((r) => r.count);
  return (
    <div>
      <div className="j-dims">
        {meta.dims.length > 1 ? (
          <div className="seg" role="group" aria-label="维度">
            {meta.dims.map((d) => <button key={d.key} type="button" aria-pressed={d.key === key} onClick={() => setPicked(d.key)}>{d.name}</button>)}
          </div>
        ) : <span />}
        {limited ? (
          <div className="seg" role="group" aria-label="显示数量">
            {[10, 20, 1000].map((n) => <button key={n} type="button" aria-pressed={top === n} onClick={() => setTop(n)}>{n === 1000 ? "全部" : `前 ${n}`}</button>)}
          </div>
        ) : null}
      </div>
      {!hasData ? <div className="card"><p className="muted">{key === "dte" ? "区间内无期权交易" : `区间内无${name}数据`}</p></div> : <>
        <section><ReportCards dim={dim} name={name} unit={unit} /></section>
        <section className="grid-2">
          <MetricChart rows={shown} name={name} unit={unit} first={left[0]} second={left[1]} onFirst={(k) => setLeft([k, left[1] === k ? null : left[1]])} onSecond={(k) => setLeft([left[0], k])} />
          <MetricChart rows={shown} name={name} unit={unit} first={right[0]} second={right[1]} onFirst={(k) => setRight([k, right[1] === k ? null : right[1]])} onSecond={(k) => setRight([right[0], k])} />
        </section>
        <section><SummaryTable key={`${key}-${unit}`} rows={shown} name={name} unit={unit} /></section>
        {dim.cross.symbols.length ? <section><CrossMatrix dim={dim} name={name} unit={unit} /></section> : null}
      </>}
    </div>
  );
}

const WITHOUT: Record<number, string> = {
  0: "全部", 1: "剔除最差 1 笔", 5: "剔除最差 5 笔", 10: "剔除最差 10 笔", [-1]: "剔除最佳 1 笔", [-5]: "剔除最佳 5 笔", [-10]: "剔除最佳 10 笔",
};

/** 风险子页签下面：每笔盈亏占开仓时净值的分布，和剔除最好、最差几笔以后的合计（结果是不是靠一两笔撑着、被一两笔拖垮） */
export function DistributionCards({ data: d }: { data: Distribution }) {
  return (
    <section className="grid-2">
      <Card title="每笔盈亏分布（占开仓时净值）" note={`中位数 ${signed(d.median, 3)}，平均 ${signed(d.mean, 3)}。最佳 10 笔占总盈利 ${rate(d.top10)}，`
        + `最差 10 笔占总亏损 ${rate(d.bottom10)}`}>
        <HistogramChart data={d.histogram} format={(x) => signed(x, 2)} label="每笔盈亏占净值的分布" />
      </Card>
      <Card title="剔除极端值后" note={`最佳单日占总盈利 ${rate(d.best_day)}，前 3 个标的占净盈亏 ${rate(d.top3_symbols)}`}>
        <div className="table-wrap">
          <table className="groups">
            <thead><tr>{["", "合计占净值", "利润因子"].map((h, i) => <th key={i} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
            <tbody>
              {d.without.map((w) => (
                <tr key={w.drop}><td>{WITHOUT[w.drop]}</td><td className="r num">{signed(w.nav, 2)}</td><td className="r num">{factor(w.profit_factor)}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </section>
  );
}
