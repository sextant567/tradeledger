// 横轴是日期的折线和柱状图：交易日志的净值对比基准、累计净盈亏、回撤、离前高的距离、每日净盈亏。和 K 线（kline.ts）用同一个
// 图表库。从老页面的 timechart.js 搬过来（老页面 2026-10-22 删了，只剩这一份）。
// 和 kline.ts 一样直接操作 DOM，React 只负责挂上和拆掉（components/journal/time-chart.tsx）。
// 画布不认 var()：颜色从 CSS 变量读出来再交给图表，主题或涨跌色切换时重新读一遍套上。

import {
  BaselineSeries,
  createChart,
  CrosshairMode,
  type CustomData,
  type CustomSeriesOptions,
  customSeriesDefaultOptions,
  type CustomSeriesWhitespaceData,
  type IChartApi,
  type ICustomSeriesPaneRenderer,
  type ICustomSeriesPaneView,
  type ISeriesApi,
  LineSeries,
  LineStyle,
  type PaneRendererCustomData,
  type PriceToCoordinateConverter,
  type SeriesType,
  type Time,
  TickMarkType,
} from "lightweight-charts";
import { el, steadyHeight } from "./dom";
import { alpha, dateParts, klineTheme } from "./kline";
import { compact, isNum } from "./numbers";

const WEEKDAYS = "日一二三四五六";

/** 一条线或一组柱子：values 和 days 逐个对齐，空值不画 */
export type TimeSeries = {
  name: string;
  values: (number | null | undefined)[];
  color?: string;     // CSS 变量名（"--accent"）
  dashed?: boolean;   // 虚线、不标末端数值
  area?: boolean;     // 线和 0 之间铺一层渐变，离 0 越远越浓
  pnl?: boolean;      // 面积是盈亏：0 上面铺涨色、下面铺跌色（线还是 color）
  columns?: boolean;  // 画成柱子，正数涨色、负数跌色（不看 color）
  // 柱子拆成两截（每日盈亏）：values 是向上的一截（赚的，涨色），split 是向下的一截（亏的，跌色），marks 在柱子上画一道
  // 短横线（净额）
  split?: (number | null | undefined)[];
  marks?: (number | null | undefined)[];
};

export type TimeChartOptions = {
  days: string[];                         // 升序、不重复的日期
  series: TimeSeries[];
  label: string;
  legend: (i: number) => (Node | null | undefined | false)[];  // 图例兼读数，默认最新一天，十字线或方向键移到哪天显示哪天
  tick?: (v: number, step: number) => string;                   // 价格轴刻度和末端数值，step 是相邻两个刻度的差
  zero?: boolean;                         // 纵轴一定包含 0
  onOpen?: ((i: number) => void) | null;  // 点击某一天或按回车
  height?: number;                        // 图的高度（不含图例）
};

type Column = CustomData<Time> & { value?: number; low?: number; mark?: number };
type ColumnOptions = CustomSeriesOptions & { upColor: string; downColor: string; hoverColor: string; markColor: string; active: string | null };
type Target = Parameters<ICustomSeriesPaneRenderer["draw"]>[0];

/** 返回图表的节点和拆掉它的函数 */
export function timeChart({ days, series, label, legend, tick = (v) => compact(v), zero = false, onOpen = null, height = 220 }: TimeChartOptions):
  { node: HTMLElement; destroy: () => void } {
  const readout = el("div", { class: "chart-legend", "aria-live": "polite" });
  const hint = `左右方向键逐日查看${onOpen ? "，回车打开当天" : ""}；拖动平移，双指捏合或按住 Ctrl / ⌘ 滚动缩放，双击复位`;
  const holder = el("div", { class: "timechart-canvas", tabindex: 0, role: "img", "aria-label": `${label}。${hint}`, style: `height:${height}px` });
  const box = el("div", { class: "timechart" }, readout, holder);
  const last = days.length - 1;
  const show = (i: number) => readout.replaceChildren(...legend(i).filter((n): n is Node => !!n));
  show(last);
  steadyHeight(readout, () => days.map((_, i) => legend(i).filter((n): n is Node => !!n)));

  let api: IChartApi | null = null;
  let cursor: number | null = null;
  let step = 0;
  let themeObserver: MutationObserver | null = null;
  let marked: string | null = null;
  const drawn: [TimeSeries, ISeriesApi<SeriesType>][] = [];  // 和 series 同序
  const darkQuery = matchMedia("(prefers-color-scheme: dark)");
  // 和 kline.ts 一样：挂进页面、量得到宽度之后再建
  const sizeObserver = new ResizeObserver(() => {
    if (!api && holder.clientWidth) build();
  });
  sizeObserver.observe(holder);

  function destroy() {
    sizeObserver.disconnect();
    themeObserver?.disconnect();
    darkQuery.removeEventListener("change", applyTheme);
    api?.remove();
    api = null;
  }

  function build() {
    const value = (v: number) => (Math.abs(v) < step / 1e6 ? 0 : v);  // 0 附近的刻度别写成 -0.00001
    const columnsOnly = series.every((s) => s.columns);
    const chart = createChart(holder, {
      autoSize: true,
      layout: { attributionLogo: false, fontSize: 12 },
      grid: { vertLines: { visible: false } },
      rightPriceScale: { borderVisible: false, entireTextOnly: true, scaleMargins: { top: 0.1, bottom: 0.08 } },
      timeScale: {
        borderVisible: false, fixLeftEdge: true, fixRightEdge: true, lockVisibleTimeRangeOnResize: true, minBarSpacing: 0.05,
        tickMarkFormatter: (time: Time, type: TickMarkType) => {
          const [y, m, d] = dateParts(time);
          // 日子和网站别处一样写 10-05；月、年的刻度写 10月、2026年
          return type === TickMarkType.Year ? `${y}年` : type === TickMarkType.Month ? `${m}月` : `${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
        },
      },
      localization: {
        locale: "zh-CN",
        tickmarksPriceFormatter: (prices: number[]) => {
          step = prices.length > 1 ? Math.abs(prices[1] - prices[0]) : step;
          return prices.map((p) => tick(value(p), step));
        },
        priceFormatter: (p: number) => tick(value(p), step),
        timeFormatter: (time: Time) => {
          const iso = dateParts(time).join("-").replace(/-(\d)\b/g, "-0$1");
          return `${iso} 周${WEEKDAYS[new Date(`${iso}T12:00:00Z`).getUTCDay()]}`;
        },
      },
      // 只要竖线找日期，数值看图例；柱状图不画竖线，改成给那一天垫一条浅色底
      crosshair: {
        mode: CrosshairMode.Normal, horzLine: { visible: false, labelVisible: false },
        vertLine: { visible: !columnsOnly, width: 1, style: LineStyle.Solid },
      },
      handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: { time: true, price: false }, axisDoubleClickReset: true },
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    });
    api = chart;
    // 纵轴一定包含 0：累计盈亏、回撤这类图要看得出离 0 多远
    const autoscale = zero ? (original: () => { priceRange: { minValue: number; maxValue: number } | null } | null) => {
      const info = original();
      if (!info?.priceRange) return info;
      return { ...info, priceRange: { minValue: Math.min(0, info.priceRange.minValue), maxValue: Math.max(0, info.priceRange.maxValue) } };
    } : undefined;
    // 后面的系列先加，第一条压在最上面
    for (const s of [...series].reverse()) {
      const common = { priceLineVisible: false, lastValueVisible: !s.dashed && !s.columns, autoscaleInfoProvider: autoscale };
      const line = {
        ...common, lineWidth: 2 as const, lineStyle: s.dashed ? LineStyle.Dashed : LineStyle.Solid,
        crosshairMarkerVisible: !s.dashed, crosshairMarkerRadius: 4, crosshairMarkerBorderWidth: 2,
      };
      const handle: ISeriesApi<SeriesType> = s.columns ? chart.addCustomSeries(new Columns(), common)
        // 不开 relativeGradient：曲线碰不到 0 时，它会把 0 和最低点之间涂成实心的一块
        : s.area ? chart.addSeries(BaselineSeries, { ...line, baseValue: { type: "price", price: 0 } })
        : chart.addSeries(LineSeries, line);
      handle.setData(days.map((time, i) => {
        const v = s.values[i], low = s.split?.[i], mark = s.marks?.[i];
        if (!isNum(v) && !isNum(low)) return { time };
        return { time, ...(isNum(v) ? { value: v } : {}), ...(isNum(low) ? { low } : {}), ...(isNum(mark) ? { mark } : {}) };
      }));
      drawn.unshift([s, handle]);
    }
    chart.timeScale().fitContent();

    chart.subscribeCrosshairMove((param) => {
      if (param.logical == null || !param.point) {
        cursor = null;
        mark(null);
        show(last);
        return;
      }
      const i = Math.min(last, Math.max(0, Math.round(param.logical)));
      mark(i);
      show(i);
    });
    if (onOpen) chart.subscribeClick((param) => {
      if (param.logical != null && param.point) onOpen(Math.min(last, Math.max(0, Math.round(param.logical))));
    });
    chart.subscribeDblClick(() => chart.timeScale().fitContent());
    // 普通滚轮留给页面上下滚动；双指捏合（浏览器当成按住 Ctrl 的滚轮）、按住 Ctrl / ⌘、横向滑动才交给图表
    holder.addEventListener("wheel", (e) => {
      if (!e.ctrlKey && !e.metaKey && Math.abs(e.deltaX) <= Math.abs(e.deltaY)) e.stopPropagation();
    }, { capture: true });
    holder.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && onOpen) {
        onOpen(cursor ?? last);
        return;
      }
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      cursor = Math.min(last, Math.max(0, (cursor ?? last) + (e.key === "ArrowLeft" ? -1 : 1)));
      const [s, handle] = drawn.find(([d]) => isNum(d.values[cursor!])) || drawn[0];
      const v = s.values[cursor];
      chart.setCrosshairPosition(isNum(v) ? v : 0, days[cursor], handle);
      mark(cursor);
      show(cursor);
    });
    holder.addEventListener("blur", () => {
      cursor = null;
      api?.clearCrosshairPosition();
      mark(null);
      show(last);
    });

    applyTheme();
    themeObserver = new MutationObserver(applyTheme);
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-colors"] });
    darkQuery.addEventListener("change", applyTheme);
  }

  // 柱状图给十字线所在的那一天垫底色。改序列选项会同步再触发一次十字线回调，日期没变就不改，不然会无限递归
  function mark(i: number | null) {
    const day = i == null ? null : days[i];
    if (day === marked) return;
    marked = day;
    for (const [s, handle] of drawn) if (s.columns) handle.applyOptions({ active: day } as never);
  }

  function applyTheme() {
    if (!api || !holder.isConnected) return;
    const css = getComputedStyle(box), t = klineTheme(box);
    api.applyOptions({
      layout: { background: { color: t.surface }, textColor: t.muted, fontFamily: t.font },
      grid: { horzLines: { color: t.grid } },
      crosshair: { vertLine: { color: t.axis, labelBackgroundColor: t.text2 } },
    });
    for (const [s, handle] of drawn) {
      if (s.columns) {
        handle.applyOptions({ upColor: t.up, downColor: t.down, hoverColor: css.getPropertyValue("--hover").trim(), markColor: t.text2 } as never);
        continue;
      }
      const color = css.getPropertyValue(s.color || "--accent").trim();
      const options: Record<string, string> = { color, crosshairMarkerBorderColor: t.surface, crosshairMarkerBackgroundColor: color };
      if (s.area) {
        const above = s.pnl ? t.up : color, below = s.pnl ? t.down : color, strong = s.pnl ? 0.45 : 0.2;
        Object.assign(options, {
          topLineColor: color, bottomLineColor: color, topFillColor1: alpha(above, strong), topFillColor2: alpha(above, 0.02),
          bottomFillColor1: alpha(below, 0.02), bottomFillColor2: alpha(below, strong),
        });
      }
      handle.applyOptions(options as never);
    }
  }

  return { node: box, destroy };
}

// 每日净盈亏的柱子（自定义序列）：最宽 24px，相邻留 2px 空隙（挤的时候缝跟着缩，柱子别太细）；远离 0 轴的一端 4px 圆角，0 轴那端是直角。
// 净额的短横线在一格不到 6px 时不画：柱子太细，横线只是一串黑点，看不出是哪根柱子的净额，缩放开或指上去看读数。
// active 是十字线所在的日期，那一格先垫一条浅色底
class Columns implements ICustomSeriesPaneView<Time, Column, ColumnOptions>, ICustomSeriesPaneRenderer {
  private data: PaneRendererCustomData<Time, Column> | null = null;
  private options: ColumnOptions | null = null;
  renderer() {
    return this;
  }
  update(data: PaneRendererCustomData<Time, Column>, options: ColumnOptions) {
    this.data = data;
    this.options = options;
  }
  priceValueBuilder(row: Column) {
    return [row.low ?? 0, 0, row.value ?? 0];  // 自动缩放时把 0 轴也算进来
  }
  isWhitespace(row: Column | CustomSeriesWhitespaceData<Time>): row is CustomSeriesWhitespaceData<Time> {
    return !isNum((row as Column).value) && !isNum((row as Column).low);
  }
  defaultOptions(): ColumnOptions {
    return {
      ...customSeriesDefaultOptions, upColor: "#089981", downColor: "#f23645", hoverColor: "rgba(11, 11, 11, 0.04)", markColor: "#0b0b0b",
      active: null,
    };
  }
  draw(target: Target, priceToCoordinate: PriceToCoordinateConverter) {
    const { bars, barSpacing, visibleRange } = this.data || {};
    const o = this.options;
    const zero = priceToCoordinate(0);
    if (!bars || !visibleRange || zero == null || !o || barSpacing == null) return;
    target.useBitmapCoordinateSpace(({ context: ctx, horizontalPixelRatio: hr, verticalPixelRatio: vr, bitmapSize }) => {
      const width = Math.max(1, Math.round(Math.min(24, barSpacing - Math.min(2, barSpacing / 4)) * hr)), base = Math.round(zero * vr);
      const visible = bars.slice(visibleRange.from, visibleRange.to);
      // bar.time 是序号，日期在原始数据里
      const hovered = visible.find((bar) => bar.originalData.time === o.active);
      if (hovered) {
        ctx.fillStyle = o.hoverColor;
        ctx.fillRect(Math.round((hovered.x - barSpacing / 2) * hr), 0, Math.round(barSpacing * hr), bitmapSize.height);
      }
      for (const bar of visible) {
        const { value, low, mark } = bar.originalData;
        const left = Math.round(bar.x * hr - width / 2), right = left + width;
        // 拆成两截的柱子（有 low）：向上的一截按涨色、向下的一截按跌色；普通柱子按正负上色
        const parts: [number, string][] = isNum(low)
          ? [...(isNum(value) ? [[value, o.upColor] as [number, string]] : []), [low, o.downColor]]
          : isNum(value) ? [[value, value > 0 ? o.upColor : o.downColor]] : [];
        for (const [v, color] of parts) {
          const y = priceToCoordinate(v);
          if (y == null) continue;
          const top = Math.round(y * vr);
          const height = Math.abs(top - base);
          if (height < 1) continue;
          const r = Math.min(4 * hr, width / 2, height), s = top < base ? 1 : -1;
          ctx.beginPath();
          ctx.moveTo(left, base);
          ctx.lineTo(left, top + s * r);
          ctx.quadraticCurveTo(left, top, left + r, top);
          ctx.lineTo(right - r, top);
          ctx.quadraticCurveTo(right, top, right, top + s * r);
          ctx.lineTo(right, base);
          ctx.closePath();
          ctx.fillStyle = color;
          ctx.fill();
        }
        if (isNum(mark) && barSpacing >= 6) {  // 净额：比柱子两边各宽出一点的一道横线
          const y = priceToCoordinate(mark);
          if (y == null) continue;
          const thick = Math.max(1, Math.round(2 * vr)), extra = Math.round(Math.min(3, barSpacing / 4) * hr);
          ctx.fillStyle = o.markColor;
          ctx.fillRect(left - extra, Math.round(y * vr) - Math.floor(thick / 2), width + 2 * extra, thick);
        }
      }
    });
  }
}
