import { useEffect, useRef } from "react";
import { el } from "./lib/dom";
import { direction, signed } from "./lib/numbers";
import { timeChart, type TimeChartOptions, type TimeSeries } from "./lib/timechart";
import { dayLabel, moneyTick, pctTick, pnlNode } from "./bits";

/** 横轴是日期的图（lib/timechart.ts）：options 变了就拆掉重画 */
export function TimeChart({ options }: { options: TimeChartOptions }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!box.current) return;
    const { node, destroy } = timeChart(options);
    box.current.replaceChildren(node);
    return () => {
      destroy();
      node.remove();
    };
  }, [options]);
  return <div ref={box} />;
}

// 下面几个和老页面的同名函数一样，给出 TimeChart 的 options（调用的地方用 useMemo 包着，数据不变就不重画）

/** 一条线，线和 0 之间铺一层渐变（累计净盈亏、回撤、离前高的距离），pnl 的 0 上面绿、下面红；纵轴一定包含 0。describe(i) 是第 i 个点的图例。
 * 同一天有几个点（以后的滚动统计按平仓日排）只画当天最后一个 */
export function lineChart(points: [string, number][], { color = "--accent", label, describe, tick = moneyTick, pnl = false }: {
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

/** 每个交易日一根柱子，赚的向上、亏的向下；悬停看当天数字，点击或回车跳到每日复盘。pct（隐私模式）按占开仓时净值画 */
export function dailyBars(days: { day: string; pnl: number; nav?: number | null; count: number; wins: number; losses: number }[],
  onOpen: (day: string) => void, pct = false): TimeChartOptions {
  return {
    days: days.map((d) => d.day), series: [{ name: "每天平仓的净盈亏", columns: true, values: days.map((d) => (pct ? d.nav : d.pnl)) }],
    label: "每天平仓的净盈亏柱状图", tick: pct ? pctTick : moneyTick, height: 200, onOpen: (i) => onOpen(days[i].day),
    legend: (i) => [el("b", {}, dayLabel(days[i].day)),
      pct ? el("span", { class: `num ${direction(days[i].nav, 2)}` }, signed(days[i].nav, 2)) : pnlNode(days[i].pnl),
      el("span", {}, `${days[i].count} 笔 · 盈利 ${days[i].wins} / 亏损 ${days[i].losses}`)],
  };
}
