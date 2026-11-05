// 交易页除 K 线以外的图都走这里（ECharts，按需引入）。这一层定字体、网格、颜色的读法；页面只给数据和图的类型。
// 颜色从 CSS 变量读（图画在 canvas 上，var() 用不了），右上角换深浅色时重画。

import { useEffect, useRef } from "react";
import { BarChart, LineChart, RadarChart, ScatterChart } from "echarts/charts";
import { AxisPointerComponent, DataZoomInsideComponent, GridComponent, MarkLineComponent, RadarComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([BarChart, LineChart, RadarChart, ScatterChart, AxisPointerComponent, DataZoomInsideComponent, GridComponent, MarkLineComponent, RadarComponent, TooltipComponent, CanvasRenderer]);

export type ChartColors = {
  v: (name: string) => string;   // 任意一个 CSS 变量的值，比如 c.v("--accent")
  text: string; text2: string; muted: string; grid: string; axis: string; surface: string; accent: string; bench: string;
  up: string; down: string; font: string;
};

function readColors(node: HTMLElement): ChartColors {
  const css = getComputedStyle(node);
  const v = (name: string) => css.getPropertyValue(name).trim();
  return {
    v, text: v("--text"), text2: v("--text-2"), muted: v("--muted"), grid: v("--grid"), axis: v("--axis"), surface: v("--surface"),
    accent: v("--accent"), bench: v("--bench"), up: v("--up-soft"), down: v("--down-soft"), font: css.fontFamily,
  };
}

/** #rrggbb 加透明度 */
export function alpha(color: string, a: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(color);
  if (!m) return color;
  const n = parseInt(m[1], 16);
  return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}

/** 竖直的渐变，stops 是 [位置 0–1, 颜色] */
export function vertical(stops: [number, string][]) {
  return new echarts.graphic.LinearGradient(0, 0, 0, 1, stops.map(([offset, color]) => ({ offset, color })));
}

/** 刻度间隔：约分成 4 段，取 1、2、5、10 乘 10 的整数次方 */
export function niceStep(span: number): number {
  const raw = span / 4, magnitude = 10 ** Math.floor(Math.log10(raw || 1)), ratio = raw / magnitude;
  return (ratio < 1.5 ? 1 : ratio < 3 ? 2 : ratio < 7 ? 5 : 10) * magnitude;
}

/** 所有图都有的：字体、不要动画 */
export const baseOption = (c: ChartColors) => ({
  animation: false,
  textStyle: { fontFamily: c.font, color: c.text2 },
});

export const axisText = (c: ChartColors) => ({ color: c.muted, fontSize: 12 });

type Handlers = {
  onCursor?: (value: number | null) => void;                 // 横轴的十字线挪到哪（类目轴是第几个，数值轴是那个值），移开是 null
  onItem?: (index: number | null) => void;                   // 鼠标放在第几个点上，移开是 null
  onPick?: (value: number) => void;                          // 点了图上哪里（类目轴是第几个）
  onItemClick?: (index: number) => void;                     // 点了第几个点
};

/** 一张图。build 拿到当前的颜色返回 ECharts 的配置；build 或者深浅色变了就重画。 */
export function EChart({ build, height, label, onCursor, onItem, onPick, onItemClick, keyboard }: Handlers & {
  build: (c: ChartColors) => object;
  height: number;
  label: string;
  keyboard?: { count: number; onKey?: (index: number) => void; onEnter?: (index: number) => void };  // 方向键逐个看、回车打开
}) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const handlers = useRef<Handlers>({});
  handlers.current = { onCursor, onItem, onPick, onItemClick };
  const buildRef = useRef(build);
  buildRef.current = build;

  useEffect(() => {
    const node = box.current;
    if (!node) return;
    const instance = echarts.init(node, undefined, { renderer: "canvas" });
    chart.current = instance;
    instance.on("updateAxisPointer", (event: unknown) => {
      const info = (event as { axesInfo?: { value: number }[] }).axesInfo?.[0];
      handlers.current.onCursor?.(info ? info.value : null);
    });
    instance.on("mouseover", (event: unknown) => {
      const e = event as { dataIndex?: number };
      if (typeof e.dataIndex === "number") handlers.current.onItem?.(e.dataIndex);
    });
    instance.on("mouseout", () => handlers.current.onItem?.(null));
    instance.on("click", (event: unknown) => {
      const e = event as { dataIndex?: number };
      if (typeof e.dataIndex === "number") handlers.current.onItemClick?.(e.dataIndex);
    });
    const zr = instance.getZr();
    zr.on("globalout", () => {
      handlers.current.onCursor?.(null);
      handlers.current.onItem?.(null);
    });
    zr.on("click", (e: { offsetX: number; offsetY: number }) => {
      if (!handlers.current.onPick || !instance.containPixel("grid", [e.offsetX, e.offsetY])) return;
      const at = instance.convertFromPixel("grid", [e.offsetX, e.offsetY]) as number[];
      handlers.current.onPick(at[0]);
    });
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(node);
    // 深浅色在 <html data-theme> 上：一变就按新颜色重画
    const paint = () => instance.setOption(buildRef.current(readColors(node)) as echarts.EChartsCoreOption, { notMerge: true });
    const theme = new MutationObserver(paint);
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => {
      theme.disconnect();
      resize.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    if (chart.current && box.current) chart.current.setOption(build(readColors(box.current)) as echarts.EChartsCoreOption, { notMerge: true });
  }, [build]);

  const cursor = useRef<number | null>(null);
  const onKeyDown = keyboard ? (e: React.KeyboardEvent) => {
    const last = keyboard.count - 1;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      const next = Math.max(0, Math.min(last, (cursor.current ?? last) + (e.key === "ArrowLeft" ? -1 : 1)));
      cursor.current = next;
      chart.current?.dispatchAction({ type: "showTip", seriesIndex: 0, dataIndex: next });
      keyboard.onKey?.(next);
    } else if (e.key === "Enter" && keyboard.onEnter) {
      keyboard.onEnter(cursor.current ?? last);
    }
  } : undefined;

  return <div ref={box} className="echart" role="img" aria-label={label} tabIndex={keyboard ? 0 : undefined} onKeyDown={onKeyDown}
    style={{ height }} />;
}
