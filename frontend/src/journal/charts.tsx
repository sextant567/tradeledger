// 横轴不是日期的三种图：散点（每笔交易一个点）、直方图（分档由后端算好）、按第几笔的折线（对比页签）。
// 用 ECharts 画（../echart.tsx）；图上方是图例兼读数，把鼠标放在点、柱子、线上看那一项。

import { type ReactNode, useCallback, useState } from "react";
import { axisText, baseOption, type ChartColors, EChart, niceStep } from "../echart";
import { isNum, num, rate } from "./lib/numbers";
import { moneyTick, trimZeros } from "./bits";
import type { Histogram as HistogramData, Trade } from "./types";

export { niceStep };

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

type Point = { t: Trade; x: number; y: number; cx: number; cy: number; clipped: boolean };

/** 散点图：每笔交易一个点，赚的用涨色、亏的用跌色。guides 画参考线（x、y 的某个值，或对角线）；zero 是坐标范围要不要含 0
 * （离 0 很远的不包含） */
export function ScatterPlot({ trades, x, y, xTick, yTick, label, describe, guides = {}, zero = { x: true, y: true }, onPick }: {
  trades: Trade[];
  x: (t: Trade) => number | null | undefined;
  y: (t: Trade) => number | null | undefined;
  xTick: (v: number) => string;
  yTick: (v: number) => string;
  label: string;
  describe: (t: Trade) => ReactNode;
  guides?: { x?: number; y?: number; diagonal?: boolean };
  zero?: { x: boolean; y: boolean };
  onPick?: (t: Trade) => void;  // 点一个点
}) {
  const [active, setActive] = useState<number | null>(null);
  const raw = trades.map((t) => ({ t, x: x(t), y: y(t) })).filter((p): p is { t: Trade; x: number; y: number } => isNum(p.x) && isNum(p.y));
  const enough = raw.length >= 3;
  // 坐标范围对齐到刻度：不然第一个刻度从范围的起点数，是 89%、69% 这样的怪数
  const aligned = ([lo, hi]: [number, number]): [number, number] => {
    const step = niceStep(hi - lo);
    return [Math.floor(lo / step) * step, Math.ceil(hi / step) * step];
  };
  const [x0, x1] = enough ? aligned(range(raw.map((p) => p.x), 0.04, zero.x)) : [0, 1];
  const [y0, y1] = enough ? aligned(range(raw.map((p) => p.y), 0.06, zero.y)) : [0, 1];
  const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
  const points: Point[] = raw.map((p) => ({ ...p, cx: clamp(p.x, x0, x1), cy: clamp(p.y, y0, y1), clipped: p.x < x0 || p.x > x1 || p.y < y0 || p.y > y1 }))
    .sort((a, b) => a.x - b.x);
  const clipped = points.filter((p) => p.clipped).length;
  const signature = JSON.stringify([x0, x1, y0, y1, points.map((p) => [p.cx, p.cy, p.t.id])]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const lines: object[] = [{ xAxis: 0 }, { yAxis: 0 }];
    const guide = { lineStyle: { color: c.text2, type: "dashed" } };
    if (isNum(guides.x)) lines.push({ xAxis: guides.x, ...guide });
    if (isNum(guides.y)) lines.push({ yAxis: guides.y, ...guide });
    const from = Math.max(x0, y0), to = Math.min(x1, y1);
    if (guides.diagonal && to > from) lines.push([{ coord: [from, from], ...guide }, { coord: [to, to] }]);
    return {
      ...baseOption(c),
      grid: { left: 10, right: 6, top: 10, bottom: 2, containLabel: true },
      xAxis: { type: "value", min: x0, max: x1, interval: niceStep(x1 - x0), axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { ...axisText(c), showMinLabel: false, showMaxLabel: false, formatter: (v: number) => trimZeros(xTick(v)) }, splitLine: { lineStyle: { color: c.grid } } },
      yAxis: { type: "value", position: "right", min: y0, max: y1, interval: niceStep(y1 - y0),
        axisLabel: { ...axisText(c), showMinLabel: false, showMaxLabel: false, formatter: (v: number) => trimZeros(yTick(v)) }, splitLine: { lineStyle: { color: c.grid } } },
      series: [{
        type: "scatter", symbolSize: 8, data: points.map((p) => {
          const color = (p.t.pnl ?? 0) > 0 ? c.up : (p.t.pnl ?? 0) < 0 ? c.down : c.muted;
          return { value: [p.cx, p.cy], itemStyle: p.clipped ? { color: "transparent", borderColor: color, borderWidth: 1.5 } : { color, opacity: 0.8 } };
        }),
        emphasis: { scale: 1.5, itemStyle: { borderColor: c.text, borderWidth: 1.5 } },
        markLine: { silent: true, symbol: "none", label: { show: false }, data: lines, lineStyle: { color: c.axis, type: "solid", width: 1 } },
      }],
    };
  }, [signature, guides.x, guides.y, guides.diagonal]);
  if (!enough) return <p className="muted">数据太少，画不出来</p>;
  const on = active == null ? null : points[active];
  return (
    <div className="timechart">
      <Readout>
        {on ? <>{describe(on.t)}{on.clipped ? <span className="muted">超出坐标范围，画在边上</span> : null}</>
          : <span className="muted">{`${points.length} 笔，把鼠标放在点上看是哪一笔` + (clipped ? `；空心的 ${clipped} 个点超出坐标范围，压在边上` : "")}</span>}
      </Readout>
      <EChart build={build} height={260} label={label} onItem={setActive} onItemClick={onPick ? (i) => onPick(points[i].t) : undefined} />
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
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const top = Math.max(...bins.map((b) => b.n), 1), step = Math.max(1, niceStep(top));
    // 横轴刻度标在分档的边界上，一定标出 0
    const zeroEdge = Math.round(-start / width), every = Math.max(1, Math.ceil(count / 12));
    const edges = Array.from({ length: count + 1 }, (_, e) => e).filter((e) => !((e - zeroEdge) % every)).map((e) => (e === zeroEdge ? 0 : start + e * width));
    return {
      ...baseOption(c),
      grid: { left: 10, right: 6, top: 10, bottom: 2, containLabel: true },
      tooltip: { trigger: "axis", showContent: false, axisPointer: { type: "line", lineStyle: { opacity: 0 }, label: { show: false } } },
      xAxis: { type: "value", min: start, max: start + count * width, axisLine: { lineStyle: { color: c.grid } }, axisTick: { show: false }, splitLine: { show: false },
        axisLabel: { ...axisText(c), customValues: edges, formatter: (v: number) => trimZeros(tick(v)) } },
      yAxis: { type: "value", position: "right", min: 0, interval: step, axisLabel: { ...axisText(c), formatter: (v: number) => num(v, 0) }, splitLine: { lineStyle: { color: c.grid } } },
      series: [{ type: "bar", barWidth: "85%", data: bins.map((b) => {
        const mid = (b.low + b.high) / 2;
        return { value: [mid, b.n], itemStyle: { color: mid > 0 ? c.up : c.down, borderRadius: [3, 3, 0, 0] } };
      }) }],
    };
  }, [JSON.stringify(data)]);
  const pick = useCallback((v: number | null) => setActive(v == null ? null : Math.min(count - 1, Math.max(0, Math.floor((v - start) / width)))), [count, start, width]);
  return (
    <div className="timechart">
      <Readout>
        {active == null ? <span className="muted">{`${total} 笔，把鼠标放在柱子上看`}</span>
          : <><b>{name(active)}</b><span>{`${bins[active].n} 笔（${rate(total ? (100 * bins[active].n) / total : null)}）`}</span></>}
      </Readout>
      <EChart build={build} height={200} label={label} onCursor={pick} />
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
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const values = series.flatMap((s) => s.values);
    let lo = Math.min(0, ...values), hi = Math.max(0, ...values);
    const pad = (hi - lo) * 0.08 || 1;
    // 范围对齐到刻度：不然第一个刻度从范围的起点数，是 0.04、2.04 这样的怪数
    const step = niceStep(hi - lo + 2 * pad);
    lo = Math.floor((lo - pad) / step) * step;
    hi = Math.ceil((hi + pad) / step) * step;
    return {
      ...baseOption(c),
      grid: { left: 10, right: 6, top: 10, bottom: 2, containLabel: true },
      tooltip: { trigger: "axis", showContent: false, axisPointer: { type: "line", label: { show: false }, lineStyle: { color: c.axis, type: "dashed" } } },
      xAxis: { type: "value", min: 1, max: Math.max(length, 2), interval: niceStep(length), axisLine: { lineStyle: { color: c.grid } }, axisTick: { show: false }, splitLine: { show: false },
        axisLabel: { ...axisText(c), formatter: (v: number) => num(v, 0) } },
      yAxis: { type: "value", position: "right", min: lo, max: hi, interval: step, axisLabel: { ...axisText(c), showMinLabel: false, showMaxLabel: false, formatter: (v: number) => trimZeros(moneyTick(v)) },
        splitLine: { lineStyle: { color: c.grid } } },
      series: series.map((s, k) => {
        const color = c.v(s.color) || c.accent;
        return {
          type: "line", z: series.length - k, symbol: "none", lineStyle: { width: 2, color }, itemStyle: { color },
          data: s.values.map((v, i) => (i === s.values.length - 1 ? { value: [i + 1, v], symbol: "circle", symbolSize: 8 } : { value: [i + 1, v] })),
          ...(k === 0 ? { markLine: { silent: true, symbol: "none", label: { show: false }, data: [{ yAxis: 0 }], lineStyle: { color: c.axis, type: "solid", width: 1 } } } : {}),
        };
      }),
    };
  }, [JSON.stringify(series.map((s) => [s.name, s.color, s.values])), length]);
  const pick = useCallback((v: number | null) => setActive(v == null ? null : Math.max(0, Math.round(v) - 1)), []);
  const key = (s: (typeof series)[number], text: string) => (
    <span key={s.name} className="key" style={{ "--key": `var(${s.color})` } as React.CSSProperties}>{`${s.name} `}<span className="num">{text}</span></span>
  );
  return (
    <div className="timechart">
      <Readout>
        {active == null
          ? <><b>合计</b>{series.map((s) => key(s, s.values.length ? `${format(s.values[s.values.length - 1])}（${s.values.length} 笔）` : "—"))}</>
          : <><b>{xLabel.replace("N", String(active + 1))}</b>{series.map((s) => key(s, isNum(s.values[active]) ? format(s.values[active]) : "—"))}</>}
      </Readout>
      <EChart build={build} height={220} label={label} onCursor={pick} />
    </div>
  );
}
