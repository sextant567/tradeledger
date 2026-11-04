// 日 K 线：TradingView Lightweight Charts™。从老页面的 kline.js 搬过来（老页面 2026-10-22 删了，只剩这一份）。
// 图表是画布，状态多、交互多，这里照旧直接操作 DOM，React 只负责挂上和拆掉
// （components/report/kline-chart.tsx）。
// 画布不认 var()：颜色全部从 CSS 变量读出来再交给图表，主题或涨跌色切换时重新读一遍套上。

import {
  type AutoscaleInfo,
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  createTextWatermark,
  CrosshairMode,
  HistogramSeries,
  type IChartApi,
  type IPriceLine,
  type IPrimitivePaneRenderer,
  type IPrimitivePaneView,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type ISeriesPrimitive,
  type ITextWatermarkPluginApi,
  LineSeries,
  LineStyle,
  type SeriesAttachedParameter,
  type SeriesMarker,
  type SeriesType,
  type Time,
  TickMarkType,
} from "lightweight-charts";
import { deltaNode, el, steadyHeight } from "./dom";
import { compact, isNum, num } from "./numbers";

/** [日期, 开, 高, 低, 收, 量] */
export type Bar = [string, number, number, number, number, number];
/** 页面 K 线的数据（web.chart_data）：最近约一年的日线和逐根对齐的指标 */
export type ChartData = {
  bars: Bar[];
  ma20?: (number | null)[];
  ma50?: (number | null)[];
  ma200?: (number | null)[];
  rsi14?: (number | null)[];
  macd?: (number | null)[];
  macd_signal?: (number | null)[];
  macd_hist?: (number | null)[];
};
export type PriceLevel = { price: number; title: string; tone: "buy" | "sell" | "warn" | "text2"; style: "solid" | "dotted" | "dashed" };

export type KlineOptions = {
  symbol: string;
  chart: ChartData | null | undefined;
  levels?: { price: number; kind: "支撑" | "阻力" }[];        // AI 的支撑阻力
  earnings?: string[];                                     // 过去的财报日
  fills?: [string, string, number, number][];              // 你的成交：[日期, side, 股数, 价格]
  upcoming?: { date: string; expiry?: string; movePct?: number } | null;  // 下次财报和期权定价的波动
  stop?: number | null;                                    // 2ATR 止损位
  vwaps?: { since: string; label: string }[];
  range52w?: { high: number; low: number; label?: string } | null;  // label 默认「52 周」，上市不满一年的是「上市以来」
  lines?: PriceLevel[];                                    // 入场、出场、止损这类价位线，图层按钮叫 linesLabel
  linesLabel?: string;
  // 交易日志的单笔交易另外用：持仓期间的阴影、买卖点画在成交价上、图例里的成交文字
  shade?: { from: string; to: string } | null;
  fillsAtPrice?: boolean;
  describeFill?: ((side: string, quantity: number, price: number) => string) | null;
  ranges?: [string, number][] | null;                      // null 时不要时间范围按钮，整段显示
  range?: number;
  lastPrice?: boolean;                                     // false 时不标最新收盘价
  height?: number;                                         // K 线那一格的高度
  note?: string | null;                                    // 图下方多加的一句说明
  indicators?: boolean;                                    // false 时 RSI 一开始不显示（下单前检查里图小，只留成交量）
  partial?: string | null;                                 // 最后一根还没收盘（appendBar 接上的）：图例里的说明，例如「盘中 12:23」
};

/** 还没收盘的一根：bar 接在日线后面（appendBar），label 是图例里写的什么时候的价，例如「盘中 12:23」 */
export type TodayBar = { bar: Bar; label: string };

/** 日线后面接上还没收盘的一根（今天盘中，开高低是到现在的、收是现价、量是到现在的）：日线里还没有这一天时才接，
 *  均线、RSI、MACD 补空值（只算到上一个收盘）；日线里已经有这一天时原样返回 */
export function appendBar(chart: ChartData, bar: Bar): ChartData {
  const last = chart.bars.at(-1);
  if (!last || bar[0] <= last[0]) return chart;
  const pad = (values?: (number | null)[]) => (values ? [...values, null] : values);
  return {
    ...chart, bars: [...chart.bars, bar], ma20: pad(chart.ma20), ma50: pad(chart.ma50), ma200: pad(chart.ma200),
    rsi14: pad(chart.rsi14), macd: pad(chart.macd), macd_signal: pad(chart.macd_signal), macd_hist: pad(chart.macd_hist),
  };
}

const KLINE_RANGES: [string, number][] = [["1 月", 21], ["3 月", 63], ["6 月", 126], ["1 年", 252]];
const PRICE_HEIGHT = 340; // K 线那一格（含时间轴）的高度，子图在它下面往下加
const PANES = { volume: { height: 72, title: "成交量 · 20 日均量" }, rsi: { height: 96, title: "RSI(14)" }, macd: { height: 96, title: "MACD(12, 26, 9)" } };
type PaneKey = keyof typeof PANES;
const WEEKDAYS = "日一二三四五六";

export type Theme = Record<"surface" | "text" | "text2" | "muted" | "grid" | "axis" | "up" | "down" | "upText" | "downText" | "accent" | "ma20" | "ma50" | "ma200" | "vwap" | "signal" | "buy" | "sell" | "warn" | "font", string>;
type Point = { time: string; value?: number; color?: string };

/** klineChart 的返回：图表的节点；拆掉它（释放画布、停掉主题监听）；换掉还没收盘的最后一根（同一天的才换） */
export type KlineHandle = { node: HTMLElement; destroy: () => void; update: (bar: Bar, partial?: string | null) => void };

/**
 * 没有成交量（每根只有开高低收）就不画成交量子图，没有均线数据就不画均线。
 * 返回图表的节点、拆掉它的函数，和跟着报价换最后一根的 update（不重画，拖动、缩放、图层开关都不动）。
 */
export function klineChart({ symbol, chart, levels = [], earnings = [], fills = [], upcoming = null, stop = null, vwaps = [], range52w = null,
  lines: tradeLines = [], linesLabel = "交易价位", shade = null, fillsAtPrice = false, describeFill = null, ranges = KLINE_RANGES, range = 126,
  lastPrice = true, height = PRICE_HEIGHT, note = null, indicators = true, partial = null }: KlineOptions): KlineHandle {
  const box = el("div", { class: "kline" });
  const rangeLabel = range52w?.label || "52 周";
  if (!chart?.bars?.length) {
    box.append(el("p", { class: "muted" }, "没有行情数据"));
    return { node: box, destroy: () => {}, update: () => {} };
  }

  // 拷一份：update 换最后一根时不改调用方（react-query 缓存）里的数据
  const bars = [...chart.bars], last = bars.length - 1, close = bars[last][4];
  const times = bars.map((b) => b[0]);
  const indexOf = new Map(times.map((t, i) => [t, i]));
  // 逐根对齐的数值数组转成序列数据；空值变成只有时间的空白点
  const lineData = (values: (number | null)[], extra?: (value: number) => Partial<Point>): Point[] =>
    values.map((value, i) => (isNum(value) ? { time: times[i], value, ...extra?.(value) } : { time: times[i] }));
  // 财报日落在休市日或盘后公布时，标在之后的第一根 K 线上
  const earningsIndex = new Set(earnings.map((d) => times.findIndex((t) => t >= d)).filter((i) => i > 0));
  // 你的成交：图例里同一天同方向的合在一起；买卖点不画在成交价上时，同一天同方向也只画一个标记
  const fillText = describeFill || ((side: string, quantity: number, price: number) => `${side === "buy" ? "买入" : "卖出"} ${num(quantity, quantity % 1 ? 4 : 0)} 股 @ ${num(price)}`);
  const trades = new Map<string, { day: string; side: string; lines: string[] }>();
  for (const [day, side, quantity, price] of fills) {
    const key = `${day}|${side}`;
    if (!trades.has(key)) trades.set(key, { day, side, lines: [] });
    trades.get(key)!.lines.push(fillText(side, quantity, price));
  }
  const shadeRange = shade ? [times.findIndex((t) => t >= shade.from), times.findLastIndex((t) => t <= shade.to)] as [number, number] : null;
  // 下次财报在一年 K 线之后：时间轴往右补上工作日（不扣节假日），到期权到期日再多留几天
  const future: string[] = [];
  const event = upcoming?.date && upcoming.date > times[last] ? upcoming : null;
  if (event) {
    const end = [event.date, event.expiry].filter(Boolean).sort().pop()!;
    const day = new Date(`${times[last]}T12:00:00Z`);
    for (let extra = 3; future.length < 80 && extra > 0;) {
      day.setUTCDate(day.getUTCDate() + 1);
      if (day.getUTCDay() % 6 === 0) continue;
      const iso = day.toISOString().slice(0, 10);
      future.push(iso);
      if (iso >= end) extra -= 1;
    }
  }
  const eventIndex = event ? last + 1 + future.findIndex((t) => t >= event.date) : null;
  // 最后一根还没收盘时，按成交量算的线（锚定 VWAP、20 日均量）和均线一样只算到上一个收盘
  const unfinished = !!partial;
  const closedOnly = (values: (number | null)[]) => (unfinished ? [...values.slice(0, -1), null] : values);
  const vwapSeries = vwaps.filter((v) => v?.since && v.since >= times[0])
    .map((v) => ({ ...v, values: closedOnly(anchoredVwap(bars, v.since)), series: null as ISeriesApi<"Line"> | null }));
  const hasRsi = (chart.rsi14 || []).some(isNum), hasMacd = (chart.macd_hist || []).some(isNum), hasVolume = bars.some((b) => b[5] > 0);
  const maPeriods = ([20, 50, 200] as const).filter((n) => (chart[`ma${n}`] || []).some(isNum));
  if (!ranges) range = bars.length;

  const layers = {
    levels: { label: "AI 价位", on: true, show: levels.length > 0 },
    trade: { label: linesLabel, on: true, show: tradeLines.length > 0 },
    event: { label: "财报区间", on: true, show: !!event && isNum(event.movePct) },
    fills: { label: "你的成交", on: true, show: trades.size > 0 },
    stop: { label: "止损位", on: false, show: isNum(stop) },
    vwap: { label: "锚定 VWAP", on: false, show: vwapSeries.length > 0 },
    high52: { label: `${rangeLabel}高低`, on: false, show: isNum(range52w?.high) },
    volume: { label: "成交量", on: true, show: hasVolume },
    rsi: { label: "RSI", on: hasRsi && indicators, show: hasRsi },
    macd: { label: "MACD", on: false, show: hasMacd },
  };
  type Layer = keyof typeof layers;
  const on = (key: Layer) => layers[key].show && layers[key].on;
  const maVisible: Record<number, boolean> = { 20: true, 50: true, 200: true };

  const layerGroup = el("div", { class: "kline-layers", role: "group", "aria-label": "图层" },
    Object.entries(layers).filter(([, l]) => l.show).map(([key, l]) =>
      el("button", { type: "button", class: "chip", "data-key": key, "aria-pressed": String(l.on) }, l.label)));
  const rangeGroup = ranges ? el("div", { class: "seg", role: "group", "aria-label": "时间范围" },
    ranges.map(([label, n]) => el("button", { type: "button", "data-n": n, "aria-pressed": String(n === range) }, label))) : null;
  const legend = el("div", { class: "kline-legend", "aria-live": "polite" });
  const holder = el("div", { class: "kline-canvas", tabindex: 0, role: "img",
    "aria-label": `${symbol} 最近 ${bars.length} 个交易日的日 K 线。拖动平移，双指捏合或按住 Ctrl / ⌘ 滚动缩放，双击复位，左右方向键逐日查看` });
  const notes: string[] = [];
  if (earningsIndex.size) notes.push("竖虚线是财报日");
  if (layers.event.show && event) notes.push(`右侧阴影是期权定价的财报波动区间（${event.expiry || event.date} 到期 ±${num(event.movePct, 1)}%）`);
  if (unfinished) notes.push("最后一根还没收盘：成交量是到这时的，均线、RSI、MACD 只算到上一个收盘");
  if (note) notes.push(note);
  box.append(el("div", { class: "chart-bar" }, el("h4", { style: "margin:0" }, "日 K 线"), layerGroup, rangeGroup), legend, holder);
  if (notes.length) box.append(el("div", { class: "chart-note" }, notes.join(" · ")));

  let api: IChartApi | null = null, theme: Theme | null = null, cursor: number | null = null;
  const s: { candles?: ISeriesApi<"Candlestick">; ma20?: ISeriesApi<"Line">; ma50?: ISeriesApi<"Line">; ma200?: ISeriesApi<"Line"> } = {};
  const sub: Partial<Record<PaneKey, { series: ISeriesApi<SeriesType>[]; title: ITextWatermarkPluginApi<Time> }>> = {};
  const priceLines: Record<"levels" | "trade" | "stop" | "high52", IPriceLine[]> = { levels: [], trade: [], stop: [], high52: [] };
  let markers: ISeriesMarkersPluginApi<Time> | null = null, band: ChartBackdrop | null = null;

  let themeObserver: MutationObserver | null = null;
  const darkQuery = matchMedia("(prefers-color-scheme: dark)");
  // 图表要等挂进页面、量得到宽度之后再建：颜色要从继承下来的 CSS 变量读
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
    theme = klineTheme(box);
    const chartApi = createChart(holder, {
      autoSize: true,
      layout: { attributionLogo: false, fontSize: 12 },
      grid: { vertLines: { visible: false } },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.06 } },
      timeScale: {
        borderVisible: false, rightOffset: 4, minBarSpacing: 1.5, lockVisibleTimeRangeOnResize: true,
        tickMarkFormatter: (time: Time, type: TickMarkType) => {
          const [y, m, d] = dateParts(time);
          // 日子和网站别处一样写 10-05；月、年的刻度写 10月、2026年
          return type === TickMarkType.Year ? `${y}年` : type === TickMarkType.Month ? `${m}月` : `${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
        },
      },
      localization: {
        locale: "zh-CN",
        // 刻度是整数就不带小数；成交量那一格的刻度用 K / M / B
        tickmarksPriceFormatter: (prices: number[]) => {
          const whole = prices.every((p) => Math.abs(p - Math.round(p)) < 1e-9);
          return prices.map((p) => (Math.abs(p) >= 1e5 ? compact(p) : num(p, whole ? 0 : 2)));
        },
        timeFormatter: (time: Time) => {
          const iso = dateParts(time).join("-").replace(/-(\d)\b/g, "-0$1");
          return `${iso} 周${WEEKDAYS[new Date(`${iso}T12:00:00Z`).getUTCDay()]}`;
        },
      },
      crosshair: { mode: CrosshairMode.Normal },
      handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: { time: true, price: true }, axisDoubleClickReset: true },
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    });
    api = chartApi;

    const candles = chartApi.addSeries(CandlestickSeries, {
      borderVisible: false, priceLineStyle: LineStyle.Dotted, lastValueVisible: lastPrice, priceLineVisible: lastPrice,
      autoscaleInfoProvider: (original: () => AutoscaleInfo | null) => widen(original()),
    });
    s.candles = candles;
    candles.setData([...bars.map(([time, open, high, low, c]) => ({ time, open, high, low, close: c })), ...future.map((time) => ({ time }))]);

    for (const n of [...maPeriods].reverse()) {
      const line = chartApi.addSeries(LineSeries, { lineWidth: 2, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
      line.setData(lineData(chart![`ma${n}`] || []));
      s[`ma${n}`] = line;
    }
    vwapSeries.forEach((v, i) => {
      v.series = chartApi.addSeries(LineSeries, { lineWidth: 1, lineStyle: i ? LineStyle.Dashed : LineStyle.Solid, title: v.label,
        priceLineVisible: false, crosshairMarkerVisible: false, visible: false });
      v.series.setData(lineData(v.values));
    });

    for (const l of levels) priceLines.levels.push(candles.createPriceLine({ price: l.price, title: l.kind, lineWidth: 1, lineStyle: LineStyle.Dashed }));
    const styles = { solid: LineStyle.Solid, dotted: LineStyle.Dotted, dashed: LineStyle.Dashed };
    for (const l of tradeLines) priceLines.trade.push(candles.createPriceLine({ price: l.price, title: l.title, lineWidth: 1, lineStyle: styles[l.style] ?? LineStyle.Dashed }));
    if (isNum(stop)) priceLines.stop.push(candles.createPriceLine({ price: stop, title: "2ATR 止损", lineWidth: 1, lineStyle: LineStyle.Dotted }));
    if (range52w && isNum(range52w.high)) {
      priceLines.high52.push(candles.createPriceLine({ price: range52w.high, title: `${rangeLabel}高`, lineWidth: 1, lineStyle: LineStyle.LargeDashed }));
      priceLines.high52.push(candles.createPriceLine({ price: range52w.low, title: `${rangeLabel}低`, lineWidth: 1, lineStyle: LineStyle.LargeDashed }));
    }
    markers = createSeriesMarkers(candles, []);
    band = new ChartBackdrop({
      past: [...earningsIndex].map((i) => times[i]),
      upcoming: event ? { from: times[last], date: event.date, end: event.expiry || event.date, close, movePct: event.movePct, index: eventIndex! } : null,
      shade: shadeRange && shadeRange[0] >= 0 && shadeRange[1] >= shadeRange[0] ? shadeRange : null,
      fills: fillsAtPrice ? fills.filter(([day]) => indexOf.has(day)).map(([day, side, , price]) => ({ day, side, price })) : [],
    });
    candles.attachPrimitive(band);

    chartApi.subscribeCrosshairMove((param) => {
      if (param.logical == null || !param.point) {
        cursor = null;
        updateLegend(last);
        return;
      }
      updateLegend(Math.round(param.logical));
    });
    chartApi.subscribeDblClick(() => setRange(range));
    // 普通滚轮留给页面上下滚动；双指捏合（浏览器当成按住 Ctrl 的滚轮）、按住 Ctrl / ⌘、横向滑动才交给图表
    holder.addEventListener("wheel", (e) => {
      if (!e.ctrlKey && !e.metaKey && Math.abs(e.deltaX) <= Math.abs(e.deltaY)) e.stopPropagation();
    }, { capture: true });
    holder.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      cursor = Math.min(last, Math.max(0, (cursor ?? last) + (e.key === "ArrowLeft" ? -1 : 1)));
      api?.setCrosshairPosition(bars[cursor][4], times[cursor], candles);
      updateLegend(cursor);
    });
    holder.addEventListener("blur", () => {
      cursor = null;
      api?.clearCrosshairPosition();
      updateLegend(last);
    });

    applyLayers();
    setRange(range);
    updateLegend(last);
    themeObserver = new MutationObserver(applyTheme);
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-colors"] });
    darkQuery.addEventListener("change", applyTheme);
  }

  // 自动缩放时把开着的价位也纳入：AI 价位只纳入离 K 线不远的（太远会把 K 线压扁，文字里仍有），止损和 52 周高低打开了就一定显示
  function widen(info: AutoscaleInfo | null): AutoscaleInfo | null {
    if (!info?.priceRange) return info;
    let { minValue: lo, maxValue: hi } = info.priceRange;
    const span = hi - lo;
    const near = on("levels") ? levels.map((l) => l.price).filter((p) => p >= lo - span * 0.15 && p <= hi + span * 0.15) : [];
    const pinned = [...near, ...(on("trade") ? tradeLines.map((l) => l.price) : []), ...(on("stop") && isNum(stop) ? [stop] : []),
      ...(on("high52") && range52w ? [range52w.high, range52w.low] : [])];
    for (const p of pinned) {
      lo = Math.min(lo, p);
      hi = Math.max(hi, p);
    }
    return { ...info, priceRange: { minValue: lo, maxValue: hi } };
  }

  function setRange(n: number) {
    range = n;
    for (const b of rangeGroup?.children || []) b.setAttribute("aria-pressed", String(Number((b as HTMLElement).dataset.n) === n));
    // 下次财报在这个范围的长度以内才把右边的未来日期一起露出来；右边至少留出约一成宽度，放价位标签，不压住最新的 K 线
    const showFuture = event && (layers.event.show ? layers.event.on : true) && eventIndex! - last <= n;
    const right = Math.max(showFuture ? future.length : 0, Math.ceil(n * 0.12), 4);
    api!.timeScale().setVisibleLogicalRange({ from: last - n + 0.5, to: last + right + 0.5 });
  }

  function applyTheme() {
    if (!api || !s.candles || !band) return;
    theme = klineTheme(box);
    const t = theme;
    api.applyOptions({
      layout: { background: { type: ColorType.Solid, color: t.surface }, textColor: t.muted, fontFamily: t.font,
        panes: { separatorColor: t.grid, separatorHoverColor: alpha(t.text, 0.08) } },
      grid: { horzLines: { color: t.grid } },
      crosshair: { vertLine: { color: t.axis, labelBackgroundColor: t.text2 }, horzLine: { color: t.axis, labelBackgroundColor: t.text2 } },
    });
    s.candles.applyOptions({ upColor: t.up, downColor: t.down, wickUpColor: t.up, wickDownColor: t.down, priceLineColor: t.text2 });
    for (const n of maPeriods) s[`ma${n}`]!.applyOptions({ color: t[`ma${n}`] });
    for (const v of vwapSeries) v.series!.applyOptions({ color: t.vwap });
    // 价位标签用淡色底、同色系的深色字：实心的红绿块比 K 线本身还显眼
    levels.forEach((l, i) => {
      const up = l.kind === "支撑", color = up ? t.up : t.down;
      priceLines.levels[i].applyOptions({ color: alpha(color, 0.7), axisLabelColor: mix(color, t.surface, 0.16), axisLabelTextColor: up ? t.upText : t.downText });
    });
    for (const line of [...priceLines.stop, ...priceLines.high52]) {
      line.applyOptions({ color: t.text2, axisLabelColor: mix(t.text2, t.surface, 0.14), axisLabelTextColor: t.text });
    }
    tradeLines.forEach((l, i) => {
      const color = t[l.tone] || t.text2;
      priceLines.trade[i].applyOptions({ color, axisLabelColor: mix(color, t.surface, 0.2), axisLabelTextColor: t.text });
    });
    if (sub.volume) {
      const [volumes, average] = sub.volume.series;
      volumes.setData(bars.map(([time, open, , , c, volume]) => ({ time, value: volume, color: alpha(c >= open ? t.up : t.down, 0.4) })));
      average.applyOptions({ color: t.text2 });
    }
    if (sub.rsi) {
      const [line] = sub.rsi.series;
      line.applyOptions({ color: t.text2 });
      for (const level of line.priceLines()) level.applyOptions({ color: t.axis });
    }
    if (sub.macd) {
      const [hist, line, signal] = sub.macd.series;
      hist.setData(lineData(chart!.macd_hist || [], (v) => ({ color: alpha(v >= 0 ? t.up : t.down, 0.45) })));
      line.applyOptions({ color: t.text2 });
      signal.applyOptions({ color: t.signal });
    }
    for (const [key, p] of Object.entries(sub)) p.title.applyOptions({ lines: [{ text: PANES[key as PaneKey].title, color: t.muted, fontSize: 12 }] });
    band.setTheme(t);
    setMarkers();
  }

  function setMarkers() {
    const t = theme!, list: SeriesMarker<Time>[] = [];
    // 买卖点用蓝、橙，不用涨跌的红绿，和 K 线分得开；画在成交价上的由 ChartBackdrop 画（要描白边）
    if (on("fills") && !fillsAtPrice) {
      for (const { day, side } of trades.values()) {
        if (!indexOf.has(day)) continue;
        const buy = side === "buy";
        list.push({ time: day, position: buy ? "belowBar" : "aboveBar", shape: buy ? "arrowUp" : "arrowDown", color: buy ? t.buy : t.sell, text: buy ? "买" : "卖" });
      }
    }
    markers!.setMarkers(list.sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0)));
  }

  function applyLayers() {
    const chartApi = api!;
    levels.forEach((l, i) => priceLines.levels[i].applyOptions({ lineVisible: on("levels"), axisLabelVisible: on("levels"), title: on("levels") ? l.kind : "" }));
    tradeLines.forEach((l, i) => priceLines.trade[i].applyOptions({ lineVisible: on("trade"), axisLabelVisible: on("trade"), title: on("trade") ? l.title : "" }));
    for (const line of priceLines.stop) line.applyOptions({ lineVisible: on("stop"), axisLabelVisible: on("stop"), title: on("stop") ? "2ATR 止损" : "" });
    priceLines.high52.forEach((line, i) => line.applyOptions({ lineVisible: on("high52"), axisLabelVisible: on("high52"), title: on("high52") ? [`${rangeLabel}高`, `${rangeLabel}低`][i] : "" }));
    for (const v of vwapSeries) v.series!.applyOptions({ visible: on("vwap") });
    band!.setBandVisible(on("event"));
    band!.setFillsVisible(on("fills"));
    for (const key of Object.keys(PANES) as PaneKey[]) togglePane(key, on(key));
    // 每个子图固定高度，K 线那一格高度不变，开关子图时整张图跟着变高变矮
    holder.style.height = `${height + (Object.keys(sub) as PaneKey[]).reduce((h, key) => h + PANES[key].height, 0)}px`;
    // 各格按比例分高度：比例就用想要的像素高度，K 线那一格扣掉时间轴
    chartApi.panes()[0].setStretchFactor(height - 28);
    for (const [key, p] of Object.entries(sub)) p.series[0].getPane().setStretchFactor(PANES[key as PaneKey].height);
    applyTheme();
  }

  // 成交量、RSI、MACD 各占一个子图，按这个顺序排在 K 线下面；关掉就把那一格整个移除
  function togglePane(key: PaneKey, show: boolean) {
    const chartApi = api!;
    if (!show) {
      if (sub[key]) {
        chartApi.removePane(sub[key].series[0].getPane().paneIndex());
        delete sub[key];
      }
      return;
    }
    if (sub[key]) return;
    const pane = chartApi.panes().length;
    const quiet = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
    let series: ISeriesApi<SeriesType>[];
    if (key === "volume") {
      const volumes = chartApi.addSeries(HistogramSeries, { ...quiet, priceFormat: { type: "volume" } }, pane);
      const average = chartApi.addSeries(LineSeries, { ...quiet, lineWidth: 1, priceFormat: { type: "volume" } }, pane);
      average.setData(lineData(closedOnly(movingAverage(bars.map((b) => b[5]), 20))));
      series = [volumes, average];
    } else if (key === "rsi") {
      const line = chartApi.addSeries(LineSeries, { ...quiet, lineWidth: 1, lastValueVisible: true, priceFormat: { type: "price", precision: 1, minMove: 0.1 },
        autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) }, pane);
      line.setData(lineData(chart!.rsi14 || []));
      for (const price of [70, 30]) line.createPriceLine({ price, lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: false });
      series = [line];
    } else {
      const hist = chartApi.addSeries(HistogramSeries, quiet, pane);
      const line = chartApi.addSeries(LineSeries, { ...quiet, lineWidth: 1 }, pane);
      const signal = chartApi.addSeries(LineSeries, { ...quiet, lineWidth: 1 }, pane);
      line.setData(lineData(chart!.macd || []));
      signal.setData(lineData(chart!.macd_signal || []));
      series = [hist, line, signal];
    }
    sub[key] = { series, title: createTextWatermark(chartApi.panes()[pane], { horzAlign: "left", vertAlign: "top", lines: [] }) };
    let index = 1;
    for (const k of Object.keys(PANES) as PaneKey[]) if (sub[k]) sub[k].series[0].getPane().moveTo(index++);
  }

  // 图例兼读数：默认最新一天，十字线或方向键移到哪天显示哪天；移到右边的未来日期时显示下次财报。
  // 当天的成交单独占第二行，不跟开高低收挤在一行（放得下就在第一行、放不下折到第二行，换一天就上下跳）；
  // 整个图例的高度按所有日子里最高的留（steadyHeight），有成交、没成交的日子图都不动
  const updateLegend = (index: number) => legend.replaceChildren(...legendContent(index).filter((n): n is HTMLElement => !!n));
  const steady = steadyHeight(legend, () => Array.from({ length: bars.length + future.length }, (_, i) => legendContent(i)));

  function legendContent(index: number): (HTMLElement | null)[] {
    if (index > last && event) {
      const day = future[index - last - 1];
      return [el("div", { class: "chart-legend" }, el("b", {}, day || ""), el("span", {}, `下次财报 ${event.date}`,
        isNum(event.movePct) ? ` · 期权定价 ±${num(event.movePct, 1)}%（${num(close * (1 - event.movePct / 100))} – ${num(close * (1 + event.movePct / 100))}）` : ""))];
    }
    index = Math.min(last, Math.max(0, index));
    const [date, open, high, low, c, volume] = bars[index];
    const previous = index > 0 ? bars[index - 1][4] : null;
    const item = (text: string) => el("span", {}, text); // 每一项单独包一层：flex 布局里相邻的纯文本会被合并成一项
    const key = (n: 20 | 50 | 200) => el("button", { type: "button", class: "key", style: `--key:var(--ma${n})`, "aria-pressed": String(maVisible[n]),
      title: `点击${maVisible[n] ? "隐藏" : "显示"} MA${n}`, onclick: () => toggleMa(n) }, `MA${n} ${num(chart![`ma${n}`]?.[index])}`);
    const extra: HTMLElement[] = [];
    if (sub.rsi) extra.push(item(`RSI ${num(chart!.rsi14?.[index], 1)}`));
    if (sub.macd) extra.push(item(`MACD ${num(chart!.macd?.[index])} / ${num(chart!.macd_signal?.[index])} / ${num(chart!.macd_hist?.[index])}`));
    // 财报反应日字数固定，留在第一行末尾；成交的笔数和文字长短不一，放第二行
    const filled = ["buy", "sell"].flatMap((side) => trades.get(`${date}|${side}`)?.lines || []);
    const current = unfinished && index === last; // 还没收盘的这根：收写成「现」，后面跟上是什么时候的价
    return [el("div", { class: "chart-legend" },
      el("b", {}, date), item(`开 ${num(open)}`), item(`高 ${num(high)}`), item(`低 ${num(low)}`), item(`${current ? "现" : "收"} ${num(c)}`),
      previous ? deltaNode((c / previous - 1) * 100, 2) : null, hasVolume ? item(`量 ${compact(volume)}`) : null,
      ...maPeriods.map(key), ...extra, earningsIndex.has(index) ? el("span", { class: "kline-note" }, "财报反应日") : null,
      current ? el("span", { class: "kline-note" }, partial) : null),
    filled.length ? el("div", { class: "kline-note" }, filled.join(" · ")) : null];
  }

  // 还没收盘的最后一根跟着报价换：K 线、成交量那一根和图例，别的不动；不是同一天的不换（换了一天要重画）
  function update(bar: Bar, label: string | null = partial) {
    if (!unfinished || bar[0] !== bars[last][0]) return;
    bars[last] = bar;
    partial = label;
    if (api && s.candles && theme) {
      // 后面可能还有下次财报前补上的空白日期，它就不是序列的最后一个点了：按改历史数据换（historicalUpdate）
      s.candles.update({ time: bar[0], open: bar[1], high: bar[2], low: bar[3], close: bar[4] }, true);
      sub.volume?.series[0].update({ time: bar[0], value: bar[5], color: alpha(bar[4] >= bar[1] ? theme.up : theme.down, 0.4) }, true);
    }
    updateLegend(cursor ?? last);
  }

  function toggleMa(n: 20 | 50 | 200) {
    maVisible[n] = !maVisible[n];
    s[`ma${n}`]?.applyOptions({ visible: maVisible[n] });
    updateLegend(cursor ?? last);
  }

  layerGroup.addEventListener("click", (e) => {
    const button = (e.target as Element).closest("button");
    if (!button || !api) return;
    const name = button.dataset.key as Layer;
    const layer = layers[name];
    layer.on = !layer.on;
    button.setAttribute("aria-pressed", String(layer.on));
    applyLayers();
    if (name === "event") setRange(range);
    if (name === "rsi" || name === "macd") steady(); // 图例多了或少了一项
    updateLegend(cursor ?? last);
  });
  rangeGroup?.addEventListener("click", (e) => {
    const button = (e.target as Element).closest("button");
    if (button && api) setRange(Number(button.dataset.n));
  });
  return { node: box, destroy, update };
}

type Target = Parameters<IPrimitivePaneRenderer["draw"]>[0];
type Upcoming = { from: string; date: string; end: string; close: number; movePct?: number; index: number };

// 画在 K 线底下的一层：持仓期间的阴影（交易日志）；过去的财报日各一条浅色竖虚线；下次财报一条深一点的竖线，有期权定价的话
// 再从最新收盘向右展开到财报日的 ±预期波动，财报日到期权到期日之间保持这个宽度。
// 另有一层画在 K 线上面：画在成交价上的买卖点
class ChartBackdrop implements ISeriesPrimitive<Time> {
  past: string[];
  upcoming: Upcoming | null;
  shade: [number, number] | null;
  fills: { day: string; side: string; price: number }[];
  bandVisible = true;
  fillsVisible = true;
  theme: Theme | null = null;
  chart: SeriesAttachedParameter<Time>["chart"] | null = null;
  series: SeriesAttachedParameter<Time>["series"] | null = null;
  requestUpdate: (() => void) | null = null;
  view: IPrimitivePaneView;
  topView: IPrimitivePaneView;

  constructor({ past, upcoming, shade, fills = [] }: Pick<ChartBackdrop, "past" | "upcoming" | "shade"> & { fills?: ChartBackdrop["fills"] }) {
    this.past = past;
    this.upcoming = upcoming;
    this.shade = shade;
    this.fills = fills;
    this.view = { zOrder: () => "bottom", renderer: () => ({ draw: (target) => this.draw(target) }) };
    this.topView = { zOrder: () => "top", renderer: () => ({ draw: (target) => this.drawFills(target) }) };
  }
  attached({ chart, series, requestUpdate }: SeriesAttachedParameter<Time>) {
    this.chart = chart;
    this.series = series;
    this.requestUpdate = requestUpdate;
  }
  detached() {
    this.chart = null;
  }
  setTheme(theme: Theme) {
    this.theme = theme;
    this.requestUpdate?.();
  }
  setBandVisible(visible: boolean) {
    this.bandVisible = visible;
    this.requestUpdate?.();
  }
  setFillsVisible(visible: boolean) {
    this.fillsVisible = visible;
    this.requestUpdate?.();
  }
  paneViews() {
    return this.fills.length ? [this.view, this.topView] : [this.view];
  }
  hasBand(): this is { upcoming: Upcoming & { movePct: number } } {
    return this.bandVisible && isNum(this.upcoming?.movePct);
  }
  bounds(): [number, number] {
    const u = this.upcoming!, m = u.movePct! / 100;
    return [u.close * (1 - m), u.close * (1 + m)];
  }
  autoscaleInfo(from: number, to: number): AutoscaleInfo | null {
    if (!this.hasBand() || this.upcoming!.index < from || this.upcoming!.index > to + 1) return null;
    const [lo, hi] = this.bounds();
    return { priceRange: { minValue: lo, maxValue: hi } };
  }
  draw(target: Target) {
    const t = this.theme, ts = this.chart?.timeScale();
    if (!t || !ts) return;
    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      ctx.save();
      ctx.font = `11px ${t.font}`;
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      if (this.shade) {
        // logicalToCoordinate 只认整数下标（传 29.5 会得到 0），半根 K 线的宽度用相邻两根的间距算
        const [a, b] = this.shade;
        const xa = ts.logicalToCoordinate(a as never), xb = ts.logicalToCoordinate(b as never), next = ts.logicalToCoordinate((a + 1) as never);
        const half = xa != null && next != null ? (next - xa) / 2 : 0;
        if (xa != null && xb != null) {
          const x0 = xa - half, x1 = xb + half;
          ctx.fillStyle = alpha(t.accent, 0.08);
          ctx.fillRect(x0, 0, x1 - x0, mediaSize.height);
          ctx.fillStyle = t.muted;
          ctx.textAlign = "left";
          ctx.textBaseline = "top";
          halo(ctx, t, "持仓", Math.max(x0, 0) + 4, 4);
        }
      }
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      const vertical = (x: number, color: string) => {
        ctx.strokeStyle = color;
        ctx.beginPath();
        ctx.moveTo(Math.round(x) + 0.5, 0);
        ctx.lineTo(Math.round(x) + 0.5, mediaSize.height);
        ctx.stroke();
      };
      for (const day of this.past) {
        const x = ts.timeToCoordinate(day);
        if (x == null || x < 0 || x > mediaSize.width) continue;
        vertical(x, t.axis);
        ctx.fillStyle = t.muted;
        halo(ctx, t, "财报", x, mediaSize.height - 4);
      }
      if (this.hasBand()) this.drawBand(ctx, ts, t, mediaSize, vertical);
      else if (this.upcoming && !isNum(this.upcoming.movePct)) {
        const x = ts.timeToCoordinate(this.upcoming.date);
        if (x != null) {
          vertical(x, t.text2);
          ctx.fillStyle = t.text2;
          halo(ctx, t, `财报 ${this.upcoming.date.slice(5)}`, x, mediaSize.height - 4);
        }
      }
      ctx.restore();
    });
  }
  // 三角形的尖指着成交价：买入尖朝上、画在价格下面，卖出相反；描一圈背景色，压在 K 线上也看得清
  drawFills(target: Target) {
    const t = this.theme, ts = this.chart?.timeScale(), series = this.series;
    if (!t || !ts || !series || !this.fillsVisible) return;
    target.useMediaCoordinateSpace(({ context: ctx }) => {
      ctx.save();
      ctx.lineWidth = 2;
      ctx.lineJoin = "round";
      ctx.strokeStyle = t.surface;
      for (const f of this.fills) {
        const x = ts.timeToCoordinate(f.day), y = series.priceToCoordinate(f.price);
        if (x == null || y == null) continue;
        const dir = f.side === "buy" ? 1 : -1;
        ctx.beginPath();
        ctx.moveTo(x, y);
        ctx.lineTo(x - 5, y + dir * 9);
        ctx.lineTo(x + 5, y + dir * 9);
        ctx.closePath();
        ctx.stroke();
        ctx.fillStyle = f.side === "buy" ? t.buy : t.sell;
        ctx.fill();
      }
      ctx.restore();
    });
  }
  drawBand(ctx: CanvasRenderingContext2D, ts: ReturnType<IChartApi["timeScale"]>, t: Theme, mediaSize: { height: number },
    vertical: (x: number, color: string) => void) {
    const u = this.upcoming!, [lo, hi] = this.bounds(), series = this.series!;
    const x0 = ts.timeToCoordinate(u.from), x1 = ts.timeToCoordinate(u.date), x2 = ts.timeToCoordinate(u.end);
    const yc = series.priceToCoordinate(u.close), yHi = series.priceToCoordinate(hi), yLo = series.priceToCoordinate(lo);
    if (x0 == null || x1 == null || x2 == null || yc == null || yHi == null || yLo == null) return;
    const right = Math.max(x2, x1 + 6);
    ctx.beginPath();
    ctx.moveTo(x0, yc);
    ctx.lineTo(x1, yHi);
    ctx.lineTo(right, yHi);
    ctx.lineTo(right, yLo);
    ctx.lineTo(x1, yLo);
    ctx.closePath();
    ctx.fillStyle = alpha(t.accent, 0.1);
    ctx.fill();
    ctx.setLineDash([4, 3]);
    ctx.strokeStyle = alpha(t.accent, 0.7);
    ctx.beginPath();
    ctx.moveTo(x0, yc);
    ctx.lineTo(x1, yHi);
    ctx.lineTo(right, yHi);
    ctx.moveTo(x0, yc);
    ctx.lineTo(x1, yLo);
    ctx.lineTo(right, yLo);
    ctx.stroke();
    vertical(x1, t.text2);
    ctx.setLineDash([]);
    ctx.fillStyle = t.text2;
    halo(ctx, t, `财报 ${u.date.slice(5)}`, x1, mediaSize.height - 4);
    // ±波动的文字放在财报竖线左边、区间里面：右边贴着价格轴，是支撑 / 阻力标签的位置
    const m = num(u.movePct, 1);
    ctx.textAlign = "right";
    halo(ctx, t, `+${m}%  ${num(hi)}`, x1 - 5, yHi - 3);
    ctx.textBaseline = "top";
    halo(ctx, t, `−${m}%  ${num(lo)}`, x1 - 5, yLo + 3);
  }
}

// 文字描一圈背景色，压在 K 线或网格上也看得清；不超出画布左右两边
function halo(ctx: CanvasRenderingContext2D, theme: Theme, text: string, x: number, y: number) {
  ctx.save();
  const half = ctx.measureText(text).width / 2, width = ctx.canvas.clientWidth || Infinity;
  if (ctx.textAlign === "center") x = Math.min(Math.max(x, half + 2), width - half - 2);
  ctx.lineWidth = 3;
  ctx.lineJoin = "round";
  ctx.setLineDash([]);
  ctx.strokeStyle = theme.surface;
  ctx.strokeText(text, x, y);
  ctx.fillText(text, x, y);
  ctx.restore();
}

export function klineTheme(node: HTMLElement): Theme {
  const css = getComputedStyle(node);
  const v = (name: string) => css.getPropertyValue(name).trim();
  return {
    surface: v("--surface"), text: v("--text"), text2: v("--text-2"), muted: v("--muted"), grid: v("--grid"), axis: v("--axis"),
    up: v("--up"), down: v("--down"), upText: v("--up-text"), downText: v("--down-text"), accent: v("--accent"), ma20: v("--ma20"), ma50: v("--ma50"), ma200: v("--ma200"),
    vwap: v("--vwap"), signal: v("--signal"), buy: v("--accent"), sell: v("--bench"), warn: v("--warn"), font: css.fontFamily,
  };
}

/** 两个 #rrggbb 按比例混成一个不透明的颜色：amount 是 color 占的比例（价位标签的淡色底） */
export function mix(color: string, base: string, amount: number): string {
  const parse = (c: string) => {
    const m = /^#([0-9a-f]{6})$/i.exec(c);
    return m ? [16, 8, 0].map((shift) => (parseInt(m[1], 16) >> shift) & 255) : null;
  };
  const a = parse(color), b = parse(base);
  if (!a || !b) return color;
  return `#${a.map((x, i) => Math.round(x * amount + b[i] * (1 - amount)).toString(16).padStart(2, "0")).join("")}`;
}

export function alpha(color: string, a: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(color);
  if (!m) return color;
  const n = parseInt(m[1], 16);
  return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}

// 字符串日期、BusinessDay 对象、时间戳都转成 [年, 月, 日]
export function dateParts(time: Time): number[] {
  if (typeof time === "string") return time.split("-").map(Number);
  if (typeof time === "object") return [time.year, time.month, time.day];
  const d = new Date(time * 1000);
  return [d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()];
}

function movingAverage(values: number[], n: number): (number | null)[] {
  let sum = 0;
  return values.map((v, i) => {
    sum += v;
    if (i >= n) sum -= values[i - n];
    return i >= n - 1 ? sum / n : null;
  });
}

// 和 indicators.anchored_vwap 同一口径：从锚定那天起，典型价 (高 + 低 + 收) / 3 按成交量加权
function anchoredVwap(bars: Bar[], since: string): (number | null)[] {
  let amount = 0, volume = 0;
  return bars.map(([day, , high, low, c, v]) => {
    if (day < since) return null;
    amount += ((high + low + c) / 3) * v;
    volume += v;
    return volume ? amount / volume : null;
  });
}
