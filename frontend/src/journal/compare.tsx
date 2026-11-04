// 对比：按一个维度分出 A、B 两组并排比；透视表：两个维度交叉。选了哪个维度、哪两组记在地址里，后端按选的现算
// （journal_stats.compare_part）；透视表看哪个指标只是换个显示，不用重算

import { direction, isNum, num, rate, signed } from "./lib/numbers";
import { compactMoney, factor, fmtR, fmtUnit, money } from "./bits";
import { SeriesChart } from "./charts";
import { FreeScatter, SCATTER_DEFAULT } from "./scatter";
import type { ComparePart, PivotCell, Trade, TradeStats } from "./types";

const MIN_SAMPLE = 30;
// sx、sy 是散点图横轴、纵轴选的两项，只在页面上换，不用后端重算
export type CompareChoice = { key: string; a: string; b: string; rows: string; cols: string; metric: string; sx: string; sy: string };
export const DEFAULT_CHOICE: CompareChoice = { key: "", a: "", b: "", rows: "hold", cols: "scaling", metric: "nav_avg", ...SCATTER_DEFAULT };
export const SCATTER_KEYS: (keyof CompareChoice)[] = ["sx", "sy"];
const METRICS: [string, string][] = [["nav_avg", "每笔占净值"], ["pnl", "净盈亏"], ["count", "笔数"], ["win_rate", "胜率"], ["avg", "平均每笔（美元）"],
  ["profit_factor", "利润因子"]];
const FORMAT: Record<string, (x: number | null) => string> = {
  count: (x) => num(x, 0), money, rate: (x) => rate(x), num: (x) => num(x), r: fmtR, unit: fmtUnit, pct2: (x) => signed(x, 2),
  pct3: (x) => signed(x, 3), pct: (x) => rate(x, 1), num1: (x) => num(x, 1),
};

export function CompareTab({ stats, trades, systemStart, choice, onChoice }: {
  stats: TradeStats;
  trades: Trade[];   // 顶部筛选出来的已平仓交易（散点图按它画）
  systemStart: string | null;
  choice: CompareChoice;
  onChoice: (patch: Partial<CompareChoice>) => void;
}) {
  const c = stats.compare!;
  const presets = [
    systemStart ? ["period", "上线前", "上线后", `系统上线前 vs 后（${systemStart}）`] : null,
    ["discipline", "合规", "1 项", "合规 vs 违规 1 项"],
    ["scaling", "一次建仓", "摊低成本", "一次建仓 vs 摊低成本"],
    ["hold", "当天平仓", "4–14 天", "当天平仓 vs 持有 4–14 天"],
    ["asset", "股票", "期权", "股票 vs 期权"],
    ["previous", "前一个交易日盈利", "前一个交易日亏损", "前一天赚 vs 前一天亏"],
  ].filter((p): p is string[] => !!p);
  const current = [c.key, c.a, c.b].join("|");
  const option = (v: { value: string; count: number }) => <option key={v.value} value={v.value}>{`${v.value}（${v.count}）`}</option>;
  return (
    <div>
      <section>
        <div className="card">
          <h3 style={{ marginBottom: 8 }}>两组对比</h3>
          <div className="controls-row">
            <div className="seg" role="group" aria-label="常用对比">
              {presets.map(([key, a, b, text]) => (
                <button key={key} type="button" aria-pressed={current === [key, a, b].join("|")} onClick={() => onChoice({ key, a, b })}>{text}</button>
              ))}
            </div>
          </div>
          <div className="controls-row">
            <span className="muted small">按</span>
            <select aria-label="对比的维度" value={c.key} onChange={(e) => onChoice({ key: e.target.value, a: "", b: "" })}>
              {c.dimensions.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
            </select>
            <span className="muted small">分组，A =</span>
            <select aria-label="A 组" value={c.a ?? ""} onChange={(e) => onChoice({ key: c.key, a: e.target.value, b: c.b ?? "" })}>{c.options.map(option)}</select>
            <span className="muted small">B =</span>
            <select aria-label="B 组" value={c.b ?? ""} onChange={(e) => onChoice({ key: c.key, a: c.a ?? "", b: e.target.value })}>{c.options.map(option)}</select>
          </div>
          <CompareBody compare={c} />
        </div>
      </section>
      <section><Pivot compare={c} metric={choice.metric} onChoice={onChoice} /></section>
      <section><FreeScatter trades={trades} sx={choice.sx} sy={choice.sy} onChange={onChoice} /></section>
    </div>
  );
}

function CompareBody({ compare }: { compare: ComparePart }) {
  const body = compare.body;
  if (!body) return <p className="muted">两组里至少有一组没有交易</p>;
  return (
    <div>
      <div className="table-wrap">
        <table className="groups">
          <thead><tr>{["", `A：${compare.a}`, `B：${compare.b}`, "B − A"].map((h, i) => <th key={i} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
          <tbody>
            {body.rows.map((row) => {
              const format = FORMAT[row.kind];
              const diff = row.diff;
              const cls = isNum(diff) && row.better ? direction(diff * row.better, 2) : "";
              return (
                <tr key={row.label}>
                  <td>{row.label}</td>
                  <td className="r num">{format(row.a)}</td>
                  <td className="r num">{format(row.b)}</td>
                  <td className={`r num ${cls}`}>{isNum(diff) ? (diff > 0 ? "+" : diff < 0 ? "-" : "") + format(Math.abs(diff)).replace(/^[-+]/, "") : "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="chart-note">
        {(body.intervals ? `每笔平均占净值的 95% 区间：A ${span(body.intervals[0])}，B ${span(body.intervals[1])}。` : "")
          + (body.test && isNum(body.test.p) ? `B − A 每笔占净值差 ${signed(body.test.diff, 3)}，p = ${num(body.test.p, 3)}`
            + `（按开仓那一周聚类的 t 检验）：${body.test.p < 0.05 ? "差别站得住" : "差别和 0 分不开"}。` : "差别算不了（不到 5 周）。")
          + (body.counts.some((n) => n < MIN_SAMPLE) ? `有一组不到 ${MIN_SAMPLE} 笔，只能描述。` : "")}
      </p>
      <h3 style={{ margin: "16px 0 8px" }}>按交易顺序的累计占净值</h3>
      <SeriesChart series={[{ name: `A：${compare.a}`, color: "--accent", values: body.series[0] }, { name: `B：${compare.b}`, color: "--bench", values: body.series[1] }]}
        label="两组按交易顺序的累计盈亏占净值" format={(x) => signed(x, 2)} xLabel="第 N 笔" />
    </div>
  );
}

const span = ([low, high]: [number | null, number | null]) => (isNum(low) && isNum(high) ? `${signed(low, 2)} ~ ${signed(high, 2)}` : "笔数太少");

/** 透视表：格子的颜色按每笔平均占净值，灰色的格子不到 5 笔 */
function Pivot({ compare, metric, onChoice }: { compare: ComparePart; metric: string; onChoice: (patch: Partial<CompareChoice>) => void }) {
  const p = compare.pivot;
  const show = (g: NonNullable<PivotCell>) => {
    const value = g[metric as keyof typeof g];
    return metric === "pnl" || metric === "avg" ? compactMoney(value as number) : metric === "win_rate" ? rate(value, 0)
      : metric === "nav_avg" ? signed(value, 2) : metric === "profit_factor" ? factor(value as never) : num(value, 0);
  };
  const cell = (g: PivotCell, key: string, total = false) => {
    if (!g) return <td key={key} className="r muted">·</td>;
    const thin = g.count < 5;
    const shade = g.nav_avg ?? 0;
    const tint = thin ? undefined : `color-mix(in srgb, var(${shade >= 0 ? "--up" : "--down"}) ${Math.round(6 + (34 * Math.min(Math.abs(shade) / p.max_abs, 1)))}%, transparent)`;
    return (
      <td key={key} className={`r num${thin ? " muted" : ""}${total ? " total" : ""}`} style={tint ? { background: tint } : undefined}
        title={`${g.count} 笔 · 每笔占净值 ${signed(g.nav_avg, 3)} · 净 ${money(g.pnl)} · 胜率 ${rate(g.win_rate)} · 利润因子 ${factor(g.profit_factor)}`}>
        {show(g)}
        {metric !== "count" ? <div className="muted small">{`${g.count} 笔`}</div> : null}
      </td>
    );
  };
  const select = (value: string, options: [string, string][], label: string, onChange: (v: string) => void) => (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
      {options.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
    </select>
  );
  return (
    <div className="card">
      <h3 style={{ marginBottom: 8 }}>透视表</h3>
      <div className="controls-row">
        <span className="muted small">行</span>{select(p.rows_key, compare.dimensions, "行的维度", (rows) => onChoice({ rows }))}
        <span className="muted small">列</span>{select(p.cols_key, compare.dimensions, "列的维度", (cols) => onChoice({ cols }))}
        <span className="muted small">看</span>{select(metric, METRICS, "指标", (m) => onChoice({ metric: m }))}
      </div>
      {!p.rows.length || !p.cols.length ? <p className="muted">这两个维度下没有数据</p> : (
        <div className="table-wrap">
          <table className="pivot">
            <thead>
              <tr>
                <th>{`${p.row_name} \\ ${p.col_name}`}</th>
                {p.cols.map((c) => <th key={c} className="r">{c}</th>)}
                <th className="r">合计</th>
              </tr>
            </thead>
            <tbody>
              {p.rows.map((r, i) => (
                <tr key={r}>
                  <td>{r}</td>
                  {p.cols.map((c, j) => cell(p.cells[i][j], c))}
                  {cell(p.row_totals[i], "total", true)}
                </tr>
              ))}
              <tr>
                <td><b>合计</b></td>
                {p.cols.map((c, j) => cell(p.col_totals[j], c, true))}
                <td />
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
