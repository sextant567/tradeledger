// 横轴不是日期的图：直方图（分析·风险的每笔盈亏分布，分档由后端算好）。
// 用 ECharts 画（../echart.tsx）；图上方是图例兼读数，把鼠标放在柱子上看那一档。

import { type ReactNode, useCallback, useState } from "react";
import { axisText, baseOption, type ChartColors, EChart, niceStep } from "../echart";
import { num, rate } from "./lib/numbers";
import { trimZeros } from "./bits";
import type { Histogram as HistogramData } from "./types";

function Readout({ children }: { children: ReactNode }) {
  return <div className="chart-legend" aria-live="polite">{children}</div>;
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
        {active == null ? <span className="muted">{`${total} 笔`}</span>
          : <><b>{name(active)}</b><span>{`${bins[active].n} 笔（${rate(total ? (100 * bins[active].n) / total : null)}）`}</span></>}
      </Readout>
      <EChart build={build} height={200} label={label} onCursor={pick} />
    </div>
  );
}
