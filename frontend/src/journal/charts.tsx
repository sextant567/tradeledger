// 横轴不是日期的三种图：散点（每笔交易一个点）、直方图（分档由后端算好）、按第几笔的折线（对比页签两组的累计净盈亏）。
// 用 Recharts 画；横轴是日期的图用 Lightweight Charts（time-chart.tsx），和 K 线同一个库。
// 图上方是图例兼读数（和日期图一样），把鼠标放在点、柱子、线上看那一项；颜色都写成 var()，主题和涨跌色切换时跟着变

import { type ReactNode, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from "recharts";
import { isNum, num, rate } from "./lib/numbers";
import { moneyTick, trimZeros } from "./bits";
import type { Histogram as HistogramData, Trade } from "./types";

const AXIS = { fontSize: 12, fill: "var(--muted)" };
const MARGIN = { top: 10, right: 4, bottom: 0, left: 16 };  // 左边留出横轴第一个刻度的半个字

/** 刻度间隔：约分成 4 段，取 1、2、5、10 乘 10 的整数次方（和日期图、老页面一样） */
export function niceStep(span: number): number {
  const raw = span / 4, magnitude = 10 ** Math.floor(Math.log10(raw || 1)), ratio = raw / magnitude;
  return (ratio < 1.5 ? 1 : ratio < 3 ? 2 : ratio < 7 ? 5 : 10) * magnitude;
}

function ticks(lo: number, hi: number, step = niceStep(hi - lo)): number[] {
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step / 1e6; v += step) out.push(Math.abs(v) < step / 1e6 ? 0 : v);
  return out;
}

// 坐标范围取 1%–99% 分位（默认一定含 0），超出的点压在边上画成空心，几个极端值不会把其余的点挤成一团
function quantile(values: number[], q: number): number {
  const v = [...values].sort((a, b) => a - b), pos = (v.length - 1) * q, low = Math.floor(pos);
  return v[low] + (v[Math.min(low + 1, v.length - 1)] - v[low]) * (pos - low);
}
function range(values: number[], pad: number, zero = true): [number, number] {
  let lo = quantile(values, 0.01), hi = quantile(values, 0.99);
  if (zero) {
    lo = Math.min(lo, 0);
    hi = Math.max(hi, 0);
  }
  if (hi - lo < 1e-9) {
    lo -= 1;
    hi += 1;
  }
  const extra = (hi - lo) * pad;
  return [lo - extra, hi + extra];
}

function Readout({ children }: { children: ReactNode }) {
  return <div className="chart-legend" aria-live="polite">{children}</div>;
}

const tone = (pnl: number | undefined) => `var(${(pnl ?? 0) > 0 ? "--up" : (pnl ?? 0) < 0 ? "--down" : "--neutral"})`;

type Point = { t: Trade; x: number; y: number; cx: number; cy: number; clipped: boolean };

/** 散点图：每笔交易一个点，赚的用涨色、亏的用跌色。guides 画参考线（x、y 的某个值，或对角线）；zero 说坐标范围要不要包含 0
 * （RSI、VIX 这类离 0 很远的不包含） */
export function ScatterPlot({ trades, x, y, xTick, yTick, label, describe, guides = {}, zero = { x: true, y: true } }: {
  trades: Trade[];
  x: (t: Trade) => number | null | undefined;
  y: (t: Trade) => number | null | undefined;
  xTick: (v: number) => string;
  yTick: (v: number) => string;
  label: string;
  describe: (t: Trade) => ReactNode;
  guides?: { x?: number; y?: number; diagonal?: boolean };
  zero?: { x: boolean; y: boolean };
}) {
  const [active, setActive] = useState<Point | null>(null);
  const raw = trades.map((t) => ({ t, x: x(t), y: y(t) })).filter((p): p is { t: Trade; x: number; y: number } => isNum(p.x) && isNum(p.y));
  if (raw.length < 3) return <p className="muted">数据太少，画不出来</p>;
  const [x0, x1] = range(raw.map((p) => p.x), 0.04, zero.x), [y0, y1] = range(raw.map((p) => p.y), 0.06, zero.y);
  const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
  const points: Point[] = raw.map((p) => ({ ...p, cx: clamp(p.x, x0, x1), cy: clamp(p.y, y0, y1), clipped: p.x < x0 || p.x > x1 || p.y < y0 || p.y > y1 }))
    .sort((a, b) => a.x - b.x);
  const clipped = points.filter((p) => p.clipped).length;
  const diagonal: [number, number] = [Math.max(x0, y0), Math.min(x1, y1)];
  return (
    <div>
      <Readout>
        {active ? <>{describe(active.t)}{active.clipped ? <span className="muted">超出坐标范围，画在边上</span> : null}</>
          : <span className="muted">{`${points.length} 笔，把鼠标放在点上看是哪一笔` + (clipped ? `；空心的 ${clipped} 个点超出坐标范围，压在边上` : "")}</span>}
      </Readout>
      <div className="chart-box" role="img" aria-label={label}>
        <ResponsiveContainer width="100%" height={260}>
          <ScatterChart margin={MARGIN} onMouseLeave={() => setActive(null)}>
            <CartesianGrid stroke="var(--grid)" />
            <XAxis type="number" dataKey="cx" domain={[x0, x1]} ticks={ticks(x0, x1)} tickFormatter={(v) => trimZeros(xTick(v))} tick={AXIS}
              axisLine={false} tickLine={false} allowDataOverflow />
            <YAxis type="number" dataKey="cy" domain={[y0, y1]} ticks={ticks(y0, y1)} tickFormatter={(v) => trimZeros(yTick(v))} tick={AXIS}
              orientation="right" width={52} axisLine={false} tickLine={false} allowDataOverflow />
            <ReferenceLine x={0} stroke="var(--axis)" />
            <ReferenceLine y={0} stroke="var(--axis)" />
            {isNum(guides.x) ? <ReferenceLine x={guides.x} stroke="var(--text-2)" strokeDasharray="4 4" /> : null}
            {isNum(guides.y) ? <ReferenceLine y={guides.y} stroke="var(--text-2)" strokeDasharray="4 4" /> : null}
            {guides.diagonal && diagonal[1] > diagonal[0]
              ? <ReferenceLine segment={[{ x: diagonal[0], y: diagonal[0] }, { x: diagonal[1], y: diagonal[1] }]} stroke="var(--text-2)" strokeDasharray="4 4" /> : null}
            <Tooltip content={() => null} cursor={false} />
            <Scatter data={points} isAnimationActive={false}
              onMouseEnter={(entry: { payload?: Point }) => setActive(entry.payload ?? null)}
              shape={(props: { cx?: number; cy?: number; payload?: Point }) => {
                const p = props.payload!, color = tone(p.t.pnl), on = active === p;
                return (
                  <g>
                    <circle cx={props.cx} cy={props.cy} r={4} fill={p.clipped ? "none" : color} fillOpacity={0.7}
                      stroke={p.clipped ? color : "var(--surface)"} strokeWidth={p.clipped ? 1.5 : 1} />
                    {on ? <circle cx={props.cx} cy={props.cy} r={7} fill="none" stroke="var(--text)" strokeWidth={1.5} /> : null}
                  </g>
                );
              }} />
          </ScatterChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** 直方图：分档由后端算好（两端的档含所有更大的值）；档的中点大于 0 用涨色、小于 0 用跌色 */
export function HistogramChart({ data, format, tick = format, label }: { data: HistogramData; format: (v: number) => string; tick?: (v: number) => string; label: string }) {
  const [active, setActive] = useState<number | null>(null);
  const { bins, total, start, width } = data;
  const count = bins.length;
  const name = (i: number) => (i === 0 ? `${format(bins[i].high)} 以下` : i === count - 1 ? `${format(bins[i].low)} 以上`
    : `${format(bins[i].low)} ~ ${format(bins[i].high)}`);
  const rows = bins.map((b, i) => ({ i, mid: (b.low + b.high) / 2, n: b.n }));
  const top = Math.max(...bins.map((b) => b.n), 1), step = Math.max(1, niceStep(top));
  // 横轴刻度标在分档的边界上，一定标出 0
  const zeroEdge = Math.round(-start / width), every = Math.max(1, Math.ceil(count / 12));
  const edges = Array.from({ length: count + 1 }, (_, e) => e).filter((e) => !((e - zeroEdge) % every))
    .map((e) => (e === zeroEdge ? 0 : start + e * width));
  return (
    <div>
      <Readout>
        {active == null ? <span className="muted">{`${total} 笔，把鼠标放在柱子上看`}</span>
          : <><b>{name(active)}</b><span>{`${bins[active].n} 笔（${rate(total ? (100 * bins[active].n) / total : null)}）`}</span></>}
      </Readout>
      <div className="chart-box" role="img" aria-label={label}>
        <ResponsiveContainer width="100%" height={200}>
          <BarChart data={rows} margin={MARGIN} barCategoryGap={1}
            onMouseMove={(state) => setActive(isNum(state?.activeTooltipIndex) ? Number(state.activeTooltipIndex) : null)}
            onMouseLeave={() => setActive(null)}>
            <CartesianGrid stroke="var(--grid)" vertical={false} />
            <XAxis type="number" dataKey="mid" domain={[start, start + count * width]} ticks={edges} tickFormatter={(v) => trimZeros(tick(v))}
              tick={AXIS} axisLine={false} tickLine={false} interval={0} />
            <YAxis type="number" domain={[0, top * 1.08]} ticks={ticks(0, top * 1.08, step)} tickFormatter={(v) => num(v, 0)} tick={AXIS}
              orientation="right" width={52} axisLine={false} tickLine={false} />
            <Tooltip content={() => null} cursor={{ fill: "var(--hover)" }} />
            <Bar dataKey="n" radius={[4, 4, 0, 0]} isAnimationActive={false}>
              {rows.map((r) => <Cell key={r.i} fill={r.mid > 0 ? "var(--up)" : "var(--down)"} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** 横轴是第几笔的折线：对比页签两组各自的累计净盈亏，末端一个点 */
export function SeriesChart({ series, label, format, xLabel }: {
  series: { name: string; color: string; values: number[] }[];
  label: string;
  format: (v: number) => string;
  xLabel: string;   // "第 N 笔"
}) {
  const [active, setActive] = useState<number | null>(null);
  const length = Math.max(...series.map((s) => s.values.length));
  const rows = Array.from({ length }, (_, i) => ({ n: i + 1, ...Object.fromEntries(series.map((s, k) => [`s${k}`, s.values[i]])) }));
  const values = series.flatMap((s) => s.values);
  let lo = Math.min(0, ...values), hi = Math.max(0, ...values);
  const pad = (hi - lo) * 0.08 || 1;
  lo -= pad;
  hi += pad;
  const key = (s: (typeof series)[number], text: string) => (
    <span key={s.name} className="key" style={{ "--key": `var(${s.color})` } as React.CSSProperties}>{`${s.name} `}<span className="num">{text}</span></span>
  );
  return (
    <div>
      <Readout>
        {active == null
          ? <><b>合计</b>{series.map((s) => key(s, s.values.length ? `${format(s.values[s.values.length - 1])}（${s.values.length} 笔）` : "—"))}</>
          : <><b>{xLabel.replace("N", String(active + 1))}</b>{series.map((s) => key(s, isNum(s.values[active]) ? format(s.values[active]) : "—"))}</>}
      </Readout>
      <div className="chart-box" role="img" aria-label={label}>
        <ResponsiveContainer width="100%" height={220}>
          <LineChart data={rows} margin={MARGIN}
            onMouseMove={(state) => setActive(isNum(state?.activeTooltipIndex) ? Number(state.activeTooltipIndex) : null)}
            onMouseLeave={() => setActive(null)}>
            <CartesianGrid stroke="var(--grid)" vertical={false} />
            <XAxis type="number" dataKey="n" domain={[1, Math.max(length, 2)]} ticks={[1, ...ticks(0, length).filter((n) => n > 1 && n <= length)]}
              tickFormatter={(v) => num(v, 0)} tick={AXIS} axisLine={false} tickLine={false} />
            <YAxis type="number" domain={[lo, hi]} ticks={ticks(lo, hi)} tickFormatter={(v) => trimZeros(moneyTick(v))} tick={AXIS}
              orientation="right" width={52} axisLine={false} tickLine={false} />
            <ReferenceLine y={0} stroke="var(--axis)" />
            <Tooltip content={() => null} cursor={{ stroke: "var(--axis)" }} />
            {[...series].reverse().map((s, r) => {
              const k = series.length - 1 - r;
              return (
                <Line key={s.name} dataKey={`s${k}`} stroke={`var(${s.color})`} strokeWidth={2} isAnimationActive={false} connectNulls={false}
                  dot={(props: { cx?: number; cy?: number; index?: number }) => (props.index === s.values.length - 1
                    ? <circle key={props.index} cx={props.cx} cy={props.cy} r={4} fill={`var(${s.color})`} stroke="var(--surface)" strokeWidth={2} />
                    : <g key={props.index} />)}
                  activeDot={{ r: 4, fill: `var(${s.color})`, stroke: "var(--surface)", strokeWidth: 2 }} />
              );
            })}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
