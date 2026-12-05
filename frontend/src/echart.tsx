// 全站除 K 线以外的图都走这里（ECharts，按需引入）。这一层定字体、网格、颜色的读法、提示框的样子；页面只给数据和图的类型。
// 颜色从 CSS 变量读（图画在 canvas 上，var() 用不了），换深浅色时重画。

import { useEffect, useRef } from "react";
import { BarChart, CustomChart, LineChart, RadarChart, ScatterChart, TreemapChart } from "echarts/charts";
import { AxisPointerComponent, DataZoomInsideComponent, GridComponent, MarkLineComponent, RadarComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([BarChart, CustomChart, LineChart, RadarChart, ScatterChart, TreemapChart, AxisPointerComponent, DataZoomInsideComponent, GridComponent, MarkLineComponent, RadarComponent, TooltipComponent, CanvasRenderer]);

export type ChartColors = {
  v: (name: string) => string;   // 任意一个 CSS 变量的值，比如 c.v("--accent")
  css: (color: string) => string; // 页面上写的颜色（"var(--asset-2)"）换成真正的值
  text: string; text2: string; muted: string; grid: string; axis: string; surface: string; accent: string; bench: string;
  up: string; down: string; font: string;
};

function readColors(node: HTMLElement): ChartColors {
  const css = getComputedStyle(node);
  const v = (name: string) => css.getPropertyValue(name).trim();
  return {
    v, css: (color) => color.replace(/^var\((--[\w-]+)\)$/, (_, name: string) => v(name)),
    text: v("--text"), text2: v("--text-2"), muted: v("--text-3"), grid: v("--grid"), axis: v("--line-strong"), surface: v("--surface"),
    accent: v("--accent"), bench: v("--series-2"), up: v("--up-soft"), down: v("--down-soft"), font: css.fontFamily,
  };
}

/** #rrggbb 加透明度 */
export function alpha(color: string, a: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(color);
  if (!m) return color;
  const n = parseInt(m[1], 16);
  return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}

/** 两个 #rrggbb 按比例混：a 占 share */
export function blend(a: string, b: string, share: number): string {
  const parts = (x: string) => [1, 3, 5].map((i) => parseInt(x.slice(i, i + 2), 16));
  if (!/^#[0-9a-f]{6}$/i.test(a) || !/^#[0-9a-f]{6}$/i.test(b)) return a;
  const [x, y] = [parts(a), parts(b)];
  return `#${x.map((v, i) => Math.round(v * share + y[i] * (1 - share)).toString(16).padStart(2, "0")).join("")}`;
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

/** 提示框的样子：和全站的弹层一样 */
export const tipBox = (c: ChartColors) => ({
  confine: true, padding: [10, 12], backgroundColor: c.v("--pop"), borderColor: c.v("--line"), borderWidth: 1, textStyle: { color: c.text, fontSize: 12 },
  extraCssText: "border-radius: 8px; box-shadow: 0 6px 20px rgba(20, 16, 60, 0.12); min-width: 170px;",
});

const esc = (text: unknown) => String(text).replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[ch]!);

/** 提示框里的内容：标题一行，下面一项一行（名字靠左、数靠右），bold 的是合计。名字是账户、贷款的名称，要转义 */
// heads：两列数的时候（比如「这个月」「累计」）每行写 value 和 value2，头上一行写列名，各列右对齐
export function tipHtml(title: string, rows: { name: string; value: string; value2?: string; color?: string; bold?: boolean }[], heads?: [string, string]): string {
  const sq = (r: (typeof rows)[number]) => r.color ? `<span style="display:inline-block;width:8px;height:8px;margin-right:6px;border-radius:2px;background:${r.color}"></span>` : "";
  const head = title ? `<div style="margin-bottom:4px;font-weight:600">${esc(title)}</div>` : "";
  if (heads) {
    const cell = (text: string, style = "") => `<span style="text-align:right;${style}">${esc(text)}</span>`;
    const top = `<span></span>${cell(heads[0], "opacity:.7")}${cell(heads[1], "opacity:.7")}`;
    const line = (r: (typeof rows)[number]) => {
      const b = r.bold ? "margin-top:4px;font-weight:600" : "";
      return `<span style="${b}">${sq(r)}${esc(r.name)}</span>${cell(r.value, b)}${cell(r.value2 ?? "", b)}`;
    };
    return `${head}<div style="display:grid;grid-template-columns:auto auto auto;column-gap:16px;font-variant-numeric:tabular-nums">${top}${rows.map(line).join("")}</div>`;
  }
  const line = (r: (typeof rows)[number]) => `<div style="display:flex;justify-content:space-between;gap:16px;font-variant-numeric:tabular-nums;${r.bold ? "margin-top:4px;font-weight:600" : ""}">`
    + `<span>${sq(r)}${esc(r.name)}</span><span>${esc(r.value)}</span></div>`;
  return `${head}${rows.map(line).join("")}`;
}

type Handlers = {
  onCursor?: (value: number | null) => void;                 // 横轴的十字线挪到哪（类目轴是第几个，数值轴是那个值），移开是 null
  onItem?: (index: number | null) => void;                   // 鼠标放在第几个点上，移开是 null
  onPick?: (value: number) => void;                          // 点了图上哪里（类目轴是第几个）
  onItemClick?: (index: number) => void;                     // 点了第几个点
  onSize?: (height: number) => void;                         // 图的真实高度：和旁边的卡片等高时比 height 写的高
};

/** 一张图。build 拿到当前的颜色返回 ECharts 的配置；build 或者深浅色变了就重画。height 是它自己的高度，放在竖排的卡片里、卡片比它高时往下撑满（styles.css 的 .echart） */
export function EChart({ build, height, label, onCursor, onItem, onPick, onItemClick, onSize, keyboard }: Handlers & {
  build: (c: ChartColors) => object;
  height: number;
  label: string;
  keyboard?: { count: number; onKey?: (index: number) => void; onEnter?: (index: number) => void };  // 方向键逐个看、回车打开
}) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const handlers = useRef<Handlers>({});
  handlers.current = { onCursor, onItem, onPick, onItemClick, onSize };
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
    zr.on("mousemove", (e: { offsetX: number; offsetY: number }) => {  // 能点的图，指到图里是手形
      if (handlers.current.onPick && instance.containPixel("grid", [e.offsetX, e.offsetY])) zr.setCursorStyle("pointer");
    });
    zr.on("click", (e: { offsetX: number; offsetY: number }) => {
      if (!handlers.current.onPick || !instance.containPixel("grid", [e.offsetX, e.offsetY])) return;
      const at = instance.convertFromPixel("grid", [e.offsetX, e.offsetY]) as number[];
      handlers.current.onPick(at[0]);
    });
    const resize = new ResizeObserver(() => {
      instance.resize();
      handlers.current.onSize?.(node.clientHeight);
    });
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
