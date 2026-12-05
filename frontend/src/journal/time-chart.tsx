import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { el, steadyHeight } from "./lib/dom";
import { alpha, axisText, baseOption, type ChartColors, EChart, niceStep, vertical } from "../echart";
import { compact, direction, isNum, num as fixed, signed } from "./lib/numbers";
import { dayLabel, fmtR, moneyTick, pctTick, pnlNode, trimZeros } from "./bits";

/** 一条线或一组柱子：values 和 days 逐个对齐，空值不画 */
export type TimeSeries = {
  name: string;
  values: (number | null | undefined)[];
  color?: string;     // CSS 变量名（"--cat-1"）；主色不进图（docs/ui.md 第 6 节）
  dashed?: boolean;   // 虚线、不标末端数值
  area?: boolean;     // 线和 0 之间铺一层渐变，离 0 越远越浓
  pnl?: boolean;      // 面积是盈亏：0 上面铺涨色、下面铺跌色（线还是 color）
  columns?: boolean;  // 画成柱子，正数涨色、负数跌色（不看 color）
  // 柱子拆成两截（每日盈亏）：values 是向上的一截（赚的，涨色），split 是向下的一截（亏的，跌色）；marks 是短横线（净额）
  split?: (number | null | undefined)[];
  marks?: (number | null | undefined)[];
};

export type TimeChartOptions = {
  days: string[];                         // 升序、不重复的日期
  series: TimeSeries[];
  label: string;
  legend: (i: number) => (Node | null | undefined | false)[];  // 图例兼读数，默认最新一天，十字线或方向键移到哪写哪天
  tick?: (v: number, step: number) => string;                   // 纵轴刻度和末端数值，step 是相邻两个刻度的差
  zero?: boolean;                         // 纵轴一定包含 0
  onOpen?: ((i: number) => void) | null;  // 点击某一天或按回车
  height?: number;                        // 图的高度（不含图例）
};

const num = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);

/** 横轴：够长的标每个月第一个交易日（一月写年），短的标日期 */
function dayAxis(days: string[], bars: boolean, c: ChartColors) {
  const short = days.length <= 45;
  const first = new Set(days.filter((d, i) => i === 0 || d.slice(0, 7) !== days[i - 1].slice(0, 7)));
  return {
    type: "category", data: days, boundaryGap: bars,
    axisLine: { lineStyle: { color: c.grid } }, axisTick: { show: false },
    axisLabel: {
      ...axisText(c), hideOverlap: true,
      interval: short ? "auto" : (_: number, day: string) => first.has(day),
      formatter: (day: string) => (short ? day.slice(5) : day.slice(5, 7) === "01" ? `${day.slice(0, 4)}年` : `${Number(day.slice(5, 7))}月`),
    },
  };
}

function timeOption({ days, series, tick = (v) => compact(v), zero = false }: TimeChartOptions, c: ChartColors) {
  const values = series.flatMap((s) => [...s.values, ...(s.split ?? []), ...(s.marks ?? [])]).filter(num);
  let lo = Math.min(...values, ...(zero ? [0] : [])), hi = Math.max(...values, ...(zero ? [0] : []));
  if (!values.length) [lo, hi] = [0, 1];
  if (hi === lo) hi = lo + 1;
  const step = niceStep(hi - lo);
  const bottom = Math.floor(lo / step) * step, top = Math.ceil(hi / step) * step;
  const bars = series.some((s) => s.columns);
  const out: object[] = [];
  for (const s of series) {
    const color = c.v(s.color ?? "--cat-1") || c.text;
    if (s.columns && s.split) {  // 每日盈亏：向上一截、向下一截，叠在同一根上，净额是一条短横线
      out.push({ type: "bar", name: s.name, stack: "day", data: s.values, barMaxWidth: 14, itemStyle: { color: c.up, borderRadius: [2, 2, 0, 0] } });
      out.push({ type: "bar", name: `${s.name}（亏损）`, stack: "day", data: s.split, barMaxWidth: 14, itemStyle: { color: c.down, borderRadius: [0, 0, 2, 2] } });
      if (s.marks) out.push({ type: "scatter", data: s.marks, symbol: "rect", symbolSize: days.length > 120 ? [3, 1.5] : [10, 2], itemStyle: { color: c.text2 }, silent: true, z: 5 });
    } else if (s.columns) {
      out.push({ type: "bar", name: s.name, data: s.values, barMaxWidth: 14,
        itemStyle: { color: (p: { value: number }) => (p.value >= 0 ? c.up : c.down), borderRadius: 2 } });
    } else {
      const own = s.values.filter(num);
      const high = Math.max(0, ...own), low = Math.min(0, ...own);
      const at = high - low > 0 ? high / (high - low) : 1;  // 0 在面积里的位置
      const last = own[own.length - 1];
      const fill = s.pnl
        ? vertical([[0, alpha(c.up, 0.4)], [at, alpha(c.up, 0.04)], [at, alpha(c.down, 0.04)], [1, alpha(c.down, 0.4)]])
        : low < 0 && high <= 0 ? vertical([[0, alpha(color, 0.04)], [1, alpha(color, 0.3)]]) : vertical([[0, alpha(color, 0.28)], [1, alpha(color, 0.02)]]);
      out.push({
        type: "line", name: s.name, data: s.values, showSymbol: false, connectNulls: true, symbol: "none",
        lineStyle: { width: s.dashed ? 1.5 : 2, type: s.dashed ? "dashed" : "solid", color: s.dashed ? c.text2 : color },
        itemStyle: { color },
        ...(s.area ? { areaStyle: { color: fill } } : {}),
        ...(!s.dashed && num(last) ? {
          endLabel: { show: true, formatter: () => tick(last, step), color: c.v("--accent-ink") || "#fff", backgroundColor: color, padding: [2, 5],
            borderRadius: 3, fontSize: 11 },
          labelLayout: { moveOverlap: "shiftY" },
        } : {}),
      });
    }
  }
  // 0 那条线画深一点
  if (lo < 0 && hi > 0 && out.length) {
    (out[0] as Record<string, unknown>).markLine = { silent: true, symbol: "none", label: { show: false }, data: [{ yAxis: 0 }], lineStyle: { color: c.axis, type: "solid", width: 1 } };
  }
  return {
    ...baseOption(c),
    // 右边留出末端数值的位置：它从线的末端往右画，比纵轴的刻度宽
    grid: { left: 6, right: series.some((s) => !s.columns && !s.dashed) ? 20 : 6, top: 12, bottom: 2, containLabel: true },
    tooltip: { trigger: "axis", showContent: false, axisPointer: { type: bars ? "shadow" : "line", label: { show: false }, lineStyle: { color: c.axis, type: "dashed" },
      shadowStyle: { color: alpha(c.accent, 0.06) } } },
    xAxis: dayAxis(days, bars, c),
    yAxis: { type: "value", position: "right", min: bottom, max: top, interval: step, axisLabel: { ...axisText(c), formatter: (v: number) => tick(v, step) },
      splitLine: { lineStyle: { color: c.grid } } },
    // 拖动平移，按住 Ctrl 滚轮缩放；手机上留给页面滚动
    dataZoom: window.innerWidth >= 768 ? [{ type: "inside", zoomOnMouseWheel: "ctrl", moveOnMouseWheel: false, moveOnMouseMove: true, filterMode: "none" }] : [],
    series: out,
  };
}

/** 横轴是日期的图：上面一行是图例兼读数（默认最新一天，十字线移到哪写哪天） */
export function TimeChart({ options }: { options: TimeChartOptions }) {
  const { days, legend, label, onOpen = null, height = 220 } = options;
  const readout = useRef<HTMLDivElement>(null);
  const [cursor, setCursor] = useState<number | null>(null);
  const last = days.length - 1;
  const show = cursor != null && cursor >= 0 && cursor <= last ? cursor : last;
  useLayoutEffect(() => {
    if (readout.current && last >= 0) readout.current.replaceChildren(...legend(show).filter((n): n is Node => !!n));
  }, [legend, show, last]);
  // 读数换行时图不跟着跳：按最高的那天留高度
  useEffect(() => {
    if (!readout.current || last < 0) return;
    return steadyHeight(readout.current, () => days.map((_, i) => legend(i).filter((n): n is Node => !!n)));
  }, [days, legend, last]);
  const build = useCallback((c: ChartColors) => timeOption(options, c), [options]);
  const keyboard = useMemo(() => ({ count: days.length, onKey: setCursor, onEnter: onOpen ?? undefined }), [days.length, onOpen]);
  return (
    <div className="timechart">
      <div ref={readout} className="chart-legend" aria-live="polite" />
      <EChart build={build} height={height} label={label} onCursor={setCursor} keyboard={keyboard} onPick={onOpen ? (i) => onOpen(Math.round(i)) : undefined} />
    </div>
  );
}

// 下面几个和老页面的同名函数一样，给出 TimeChart 的 options（调用的地方用 useMemo 包着，数据不变就不重画）

/** 一条线，线和 0 之间铺一层渐变（累计净盈亏、回撤、离前高的距离），pnl 的 0 上面绿、下面红；纵轴一定包含 0。describe(i) 是第 i 个点的图例。
 * 同一天有几个点（以后的滚动统计按平仓日排）只画当天最后一个 */
export function lineChart(points: [string, number][], { color = "--cat-1", label, describe, tick = moneyTick, pnl = false }: {
  color?: string; label: string; describe: (i: number) => (Node | null)[]; tick?: TimeChartOptions["tick"]; pnl?: boolean;
}): TimeChartOptions {
  const keep = points.map((_, i) => i).filter((i) => i === points.length - 1 || points[i + 1][0] !== points[i][0]);
  return {
    days: keep.map((i) => points[i][0]), series: [{ name: label, color, area: true, pnl, values: keep.map((i) => points[i][1]) }],
    label, tick, zero: true, legend: (i) => describe(keep[i]),
  };
}

/** 几条线共用一个纵轴（同一个单位），第一条压在最上面；图上方是图例兼读数 */
export function multiLine(days: string[], series: TimeSeries[], { label, format, tick = moneyTick, extra }: {
  label: string; format: (x: unknown) => string; tick?: TimeChartOptions["tick"]; extra?: (i: number) => (Node | string)[];
}): TimeChartOptions {
  return {
    days, series, label, tick, height: 240,
    legend: (i) => [
      el("b", {}, dayLabel(days[i])),
      ...series.map((s) => el("span", { class: `key${s.dashed ? " dashed" : ""}`, style: `--key:var(${s.color})` }, `${s.name} `,
        el("span", { class: "num" }, format(s.values[i])))),
      extra ? el("span", {}, extra(i)) : null,
    ],
  };
}

/** 每个交易日一根柱子，赚的向上、亏的向下；悬停看当天数字，点击或回车跳到日记那天。unit 是美元、占开仓时净值（隐私模式也用它）、R */
export function dailyBars(days: { day: string; pnl: number; nav?: number | null; r?: number | null; count: number; wins: number; losses: number }[],
  onOpen: (day: string) => void, unit: "pnl" | "nav" | "r" = "pnl"): TimeChartOptions {
  const value = (d: (typeof days)[number]) => (unit === "pnl" ? d.pnl : unit === "nav" ? d.nav : d.r);
  return {
    days: days.map((d) => d.day), series: [{ name: "每日平仓净盈亏", columns: true, values: days.map(value) }],
    label: "每日平仓净盈亏柱状图", tick: unit === "pnl" ? moneyTick : unit === "nav" ? pctTick : (v) => `${trimZeros(fixed(v, 2))}R`, height: 200, onOpen: (i) => onOpen(days[i].day),
    legend: (i) => [el("b", {}, dayLabel(days[i].day)),
      unit === "pnl" ? pnlNode(days[i].pnl) : el("span", { class: `num ${direction(value(days[i]), 2)}` }, unit === "nav" ? signed(days[i].nav, 2) : fmtR(days[i].r)),
      el("span", {}, `${days[i].count} 笔 · 盈利 ${days[i].wins} / 亏损 ${days[i].losses}`)],
  };
}
