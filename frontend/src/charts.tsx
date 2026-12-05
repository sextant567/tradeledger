import { useCallback, useEffect, useRef, useState } from 'react'
import { alpha, axisText, baseOption, type ChartColors, EChart, tipBox, tipHtml, vertical } from './echart'
import { cls, money, rate, signed } from './fmt'
import { Tag } from './ui'

// 资产按什么分都用海军蓝一家（styles.css 的 --asset-1..5，越要紧的越显眼），同一个东西在哪张图上都是同一个颜色：
// 地区按离家远近、类型按钱好不好拿出来（银行最显眼），币种跟着它的地区走（人民币和内地一个颜色）；其他的用灰。
// --asset-3 是 10-29 加期货时插在券商和基金中间的一档，只有期货用，地区、币种还是原来那四个颜色
export const REGION_COLOR: Record<string, string> = { cn: 'var(--asset-1)', hk: 'var(--asset-2)', us: 'var(--asset-4)', sg: 'var(--asset-5)', other: 'var(--text-2)' }
export const KIND_COLOR: Record<string, string> = { bank: 'var(--asset-1)', broker: 'var(--asset-2)', futures: 'var(--asset-3)', fund: 'var(--asset-4)', wealth: 'var(--asset-5)', other: 'var(--text-2)' }
export const CURRENCY_COLOR: Record<string, string> = { CNY: 'var(--asset-1)', HKD: 'var(--asset-2)', USD: 'var(--asset-4)', SGD: 'var(--asset-5)' }
export const KIND_ORDER = ['bank', 'broker', 'futures', 'fund', 'wealth', 'other']
// 资产类别（第 22 节）：现金最显眼，往后越不好拿出来越淡；期权少见，用账户那一组的琥珀色分开；未知用灰
export const CLASS_COLOR: Record<string, string> = { cash: 'var(--asset-1)', stock: 'var(--asset-2)', futures: 'var(--asset-3)', fund: 'var(--asset-4)', wealth: 'var(--asset-5)', option: 'var(--series-4)', other: 'var(--text-3)' }
export const PLACE_COLOR: Record<string, string> = { ...REGION_COLOR, unknown: 'var(--text-3)' }
// 贷款用红色一家，按贷款页的先后一笔一个深浅，第 6 笔起用灰
export const debtColor = (i: number) => (i < 5 ? `var(--debt-${i + 1})` : 'var(--text-3)')

// 图按外面那个框的宽画。框换了（数还没到时是「还不够画图」，到了换成图）就改量新的，不然宽度卡在 800，窄窗口横着撑出去
export function useWidth(): [React.RefCallback<HTMLDivElement>, number] {
  const [w, setW] = useState(800)
  const ro = useRef<ResizeObserver | null>(null)
  const ref = useCallback((el: HTMLDivElement | null) => {
    ro.current?.disconnect()
    ro.current = null
    if (!el) return
    setW(Math.max(280, Math.floor(el.clientWidth))) // 挂上时当场量一次：在画出来以前改好，第一帧就是真的宽度，不先按 800 画一帧再跳
    ro.current = new ResizeObserver(([e]) => setW(Math.max(280, Math.floor(e.contentRect.width))))
    ro.current.observe(el)
  }, [])
  return [ref, w]
}

export function niceTicks(lo: number, hi: number, count = 5): number[] {
  if (lo === hi) {
    hi = lo + 1
  }
  const raw = (hi - lo) / count
  const mag = Math.pow(10, Math.floor(Math.log10(raw)))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw
  const out: number[] = []
  for (let v = Math.floor(lo / step) * step; v <= hi + step * 0.001; v += step) out.push(Number(v.toFixed(10)))
  if (out[out.length - 1] < hi) out.push(out[out.length - 1] + step)
  return out
}

export type Share = { key: string; label: string; value: number; color: string }

// 占比：一根横条按金额切开（各块之间留 2px 缝），下面一项一行写金额和占百分之几；是 0 的不写，负数的（卖出的期权）只写金额，不画
export function ShareBar({ items, currency }: { items: Share[]; currency: string }) {
  const shown = items.filter((x) => x.value > 0.5)
  const negative = items.filter((x) => x.value < -0.5)
  const total = shown.reduce((a, x) => a + x.value, 0)
  if (!total) return <div className="muted">暂无资产</div>
  const pctOf = (v: number) => (v / total) * 100
  return (
    <div className="share-wrap">
      <div className="sharebar" role="img" aria-label={shown.map((x) => `${x.label} ${pctOf(x.value).toFixed(0)}%`).join('，')}>
        {shown.map((x) => <span key={x.key} style={{ flexGrow: x.value, background: x.color }} title={`${x.label} ${pctOf(x.value).toFixed(1)}%`} />)}
      </div>
      <table className="share-rows">
        <tbody>
          {shown.map((x) => (
            <tr key={x.key}>
              <td><span className="sq" style={{ background: x.color }} />{x.label}</td>
              <td className="num">{money(x.value, currency, 0)}</td>
              <td className="num muted">{pctOf(x.value) < 0.1 ? '<0.1' : pctOf(x.value).toFixed(1)}%</td>
            </tr>
          ))}
          {negative.map((x) => (
            <tr key={x.key}>
              <td><span className="sq" style={{ background: x.color }} />{x.label}</td>
              <td className="num">{money(x.value, currency, 0)}</td>
              <td className="num muted">—</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const SERIES = [
  { key: 'assets', label: '资产合计' },
  { key: 'debt', label: '负债合计' },
  { key: 'net', label: '净资产' },
] as const

type TrendPoint = { month: string; assets: number; debt: number; net: number; kind: 'past' | 'now' | 'future' }

// 刻度的字：过万的写几万、过亿的写几亿，小数位跟着刻度的间隔走（间隔 5 千写 57.5万），不出两个一样的字
function tickLabel(ticks: number[]): (v: number) => string {
  const top = Math.max(...ticks.map(Math.abs))
  const [unit, name] = top >= 1e8 ? [1e8, '亿'] : top >= 1e4 ? [1e4, '万'] : [1, '']
  const step = String(Number(((ticks[1] - ticks[0]) / unit).toFixed(6)))
  const digits = step.includes('.') ? step.split('.')[1].length : 0
  return (v) => (v === 0 ? '0' : (v / unit).toFixed(digits) + name)
}

// 走势：只画净资产一条线（12-05 晚上改的：以前资产、负债、净资产三条，纵轴从 0 起，净资产一年动几万看着是平的），
// 纵轴贴着净资产的高低；资产合计、负债合计写在提示框里。每月一个点，过去实线、以后虚线；没给以后的点就画到现在为止。
// 没有「今日」那个点（「每月」挑了往年）：全是实线，最后一个点写月份，不画「现在」那道竖线
export function TrendChart({ points, currency }: { points: TrendPoint[]; currency: string }) {
  const [ref, width] = useWidth()
  const vals = points.flatMap((p) => [p.assets, p.debt, p.net])
  const signature = JSON.stringify([points, currency, width])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const m = { l: 56, r: 16, t: 12, b: 28 }
    const nets = points.map((p) => p.net)
    const lo = Math.min(...nets)
    const hi = Math.max(...nets)
    const pad = (hi - lo) * 0.15 || Math.abs(hi) * 0.02 || 1
    const ticks = niceTicks(lo - pad, hi + pad, 4)
    const last = points.length - 1
    const hasNow = points.some((p) => p.kind === 'now')
    const nowIdx = hasNow ? points.findIndex((p) => p.kind === 'now') : last
    const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor((width - m.l - m.r) / 70))))
    const color = c.text
    const base = { type: 'line', name: '净资产', showSymbol: points.length === 1, symbol: 'circle', symbolSize: 9, lineStyle: { color, width: 2 },
      itemStyle: { color, borderColor: c.surface, borderWidth: 2 }, emphasis: { scale: false } }
    const crossesZero = ticks[0] < 0 && ticks[ticks.length - 1] > 0
    const lines = [
      { ...base, data: nets.map((v, i) => (i <= nowIdx ? v : null)),
        // 线底下一层很淡的底色，到图的底边为止；跨过 0 的画一道 0 线，「现在」画一道竖线
        ...(nowIdx > 0 ? { areaStyle: { origin: 'start', color: vertical([[0, alpha(color, 0.10)], [1, alpha(color, 0)]]) } } : {}),
        markLine: { silent: true, symbol: 'none', label: { show: false }, data: [
          ...(crossesZero ? [{ yAxis: 0, lineStyle: { color: c.v('--line-strong'), type: 'solid', width: 1 } }] : []),
          ...(hasNow ? [{ xAxis: nowIdx, lineStyle: { color: c.v('--line'), type: 'solid', width: 1 } }] : []),
        ] } },
      ...(nowIdx < last ? [{ ...base, data: nets.map((v, i) => (i >= nowIdx ? v : null)), lineStyle: { color, width: 2, type: [6, 5] } }] : []),
    ]
    return {
      ...baseOption(c),
      grid: { left: m.l, right: m.r, top: m.t, bottom: m.b },
      tooltip: {
        ...tipBox(c), trigger: 'axis', axisPointer: { type: 'line', lineStyle: { color: c.muted, type: 'solid' } },
        formatter: (ps: { dataIndex: number }[]) => {
          const p = points[ps[0].dataIndex]
          return tipHtml(`${p.month}${p.kind === 'future' ? '（按计划）' : p.kind === 'now' ? '（今日）' : ''}`,
            SERIES.map((s) => ({ name: s.label, value: money(p[s.key], currency, 0), bold: s.key === 'net' })))
        },
      },
      xAxis: { type: 'category', data: points.map((p) => p.month), boundaryGap: points.length === 1, axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { ...axisText(c), interval: (i: number) => i === nowIdx || (i % every === 0 && Math.abs(i - nowIdx) * ((width - m.l - m.r) / Math.max(1, last)) > 36),
          formatter: (month: string, i: number) => (hasNow && i === nowIdx ? '今日' : month.slice(2)) } },
      yAxis: { type: 'value', min: ticks[0], max: ticks[ticks.length - 1], interval: ticks[1] - ticks[0],
        axisLabel: { ...axisText(c), formatter: tickLabel(ticks) }, splitLine: { lineStyle: { color: c.grid } } },
      series: lines,
    }
  }, [signature])
  // 还什么都没记（只有今天一个点、全是 0）：不画一张刻度是 0、0、1、1 的空图
  if (vals.every((v) => v === 0)) return <div ref={ref} className="muted">还没有数</div>
  // 只有一条线，不要图例；高度是以前图例加图的高度，旁边的卡片和没取到时的灰块不用跟着改
  return (
    <div className="chart" ref={ref}>
      <EChart build={build} height={308} label="净资产走势" />
    </div>
  )
}

type RatePoint = { date: string; rate: number }

const DAY = 86400e3

// 一对货币每天的汇率（label 是「1 美元」，unit 是合多少的那种）：只画最近 span 天（空的是全部），按住左右拖、
// 或者触控板左右滑看别的时候，纵轴跟着看得见的那段。mark：再画一道横的虚线（换汇的平均成本），纵轴放得下它
export function RateChart({ points, label, unit, span, mark }: { points: RatePoint[]; label: string; unit: string; span: number | null; mark?: { value: number; label: string } }) {
  const [ref, width] = useWidth()
  const [end, setEnd] = useState<number | null>(null) // 最右边是哪天，空的是最近一天
  const plot = useRef<HTMLDivElement>(null)
  const drag = useRef<{ x: number; end: number } | null>(null)
  const m = { l: 56, r: 16, t: 10, b: 26 }
  const iw = width - m.l - m.r
  const all = points.map((p) => Date.parse(p.date))
  const first = all[0]
  const last = all[all.length - 1]
  const len = span ? Math.min(span * DAY, last - first) : last - first
  const msPerPx = len / iw
  const clampEnd = (t: number) => Math.min(last, Math.max(first + len, t))
  // 触控板左右滑：只拦横着的，竖着的照样滚页面
  useEffect(() => {
    const el = plot.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      if (Math.abs(e.deltaX) <= Math.abs(e.deltaY)) return
      e.preventDefault()
      setEnd((prev) => clampEnd((prev ?? last) + e.deltaX * msPerPx))
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  })
  const t1 = points.length >= 2 ? clampEnd(end ?? last) : 0
  const t0 = t1 - len
  const pannable = len < last - first
  const signature = JSON.stringify([points.length, points[0]?.date, points[points.length - 1]?.rate, t0, t1, mark, unit, label, width])
  const ymd = (t: number) => new Date(t).toISOString().slice(0, 10)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const a = all.findIndex((t) => t >= t0)
    let b = a
    while (b + 1 < all.length && all[b + 1] <= t1) b++
    const shown = points.slice(a, b + 1)
    const lo = Math.min(...shown.map((p) => p.rate), mark?.value ?? Infinity)
    const hi = Math.max(...shown.map((p) => p.rate), mark?.value ?? -Infinity)
    const pad = (hi - lo) * 0.1 || hi * 0.01
    const ticks = niceTicks(lo - pad, hi + pad, 4)
    const step = ticks[1] - ticks[0]
    const digits = step < 0.001 ? 5 : step < 0.01 ? 4 : step < 0.1 ? 3 : 2
    const color = c.accent
    return {
      ...baseOption(c),
      grid: { left: m.l, right: m.r, top: m.t, bottom: m.b },
      tooltip: {
        ...tipBox(c), trigger: 'axis', axisPointer: { type: 'line', lineStyle: { color: c.muted, type: 'solid' } },
        formatter: (ps: { value: [number, number] }[]) => tipHtml(ymd(ps[0].value[0]), [{ name: label, value: `${rate(ps[0].value[1])} ${unit}` }]),
      },
      xAxis: { type: 'time', min: t0, max: t1, axisLine: { show: false }, axisTick: { show: false }, splitLine: { show: false },
        axisLabel: { ...axisText(c), customValues: niceDates(t0, t1, Math.max(2, Math.floor(iw / 90))), formatter: (t: number) => ymd(t).slice(0, 7) } },
      yAxis: { type: 'value', min: ticks[0], max: ticks[ticks.length - 1], interval: step,
        axisLabel: { ...axisText(c), formatter: (v: number) => v.toFixed(digits) }, splitLine: { lineStyle: { color: c.grid } } },
      series: [{
        type: 'line', data: points.map((p, i) => [all[i], p.rate]), showSymbol: false, symbol: 'circle', symbolSize: 9, lineStyle: { color, width: 2 },
        itemStyle: { color, borderColor: c.surface, borderWidth: 2 }, areaStyle: { origin: 'start', color: vertical([[0, alpha(color, 0.16)], [1, alpha(color, 0)]]) },
        ...(mark ? { markLine: { silent: true, symbol: 'none', data: [{ yAxis: mark.value }], lineStyle: { color: c.text2, width: 1.5, type: [5, 4] },
          label: { formatter: mark.label, position: 'insideEndTop', color: c.text2, fontSize: 11, textBorderColor: c.surface, textBorderWidth: 3 } } } : {}),
      }],
    }
  }, [signature])
  if (points.length < 2) return <div ref={ref} className="muted">还不够画图（{points.length} 天）</div>
  return (
    <div className="chart" ref={ref}>
      <div ref={plot} style={{ cursor: pannable ? 'grab' : undefined, touchAction: 'pan-y' }}
        onPointerDown={(e) => {
          if (!pannable) return
          e.currentTarget.setPointerCapture(e.pointerId)
          drag.current = { x: e.clientX, end: t1 }
        }}
        onPointerMove={(e) => { if (drag.current) setEnd(clampEnd(drag.current.end - (e.clientX - drag.current.x) * msPerPx)) }}
        onPointerUp={() => { drag.current = null }} onPointerCancel={() => { drag.current = null }}>
        <EChart build={build} height={200} label={`${label}合多少${unit}`} />
      </div>
      <div className="hint" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, minHeight: 28 }}>
        <span>{ymd(t0)} 到 {ymd(t1)}</span>
        {t1 < last && <button className="btn small" onClick={() => setEnd(null)}>回到最近</button>}
      </div>
    </div>
  )
}

function niceDates(t0: number, t1: number, n: number): number[] {
  const months = Math.max(1, Math.round((t1 - t0) / (30.4 * 86400e3)))
  const every = Math.max(1, Math.ceil(months / n))
  const out: number[] = []
  const d = new Date(t0)
  d.setUTCDate(1)
  d.setUTCMonth(d.getUTCMonth() + 1)
  while (d.getTime() <= t1) {
    out.push(d.getTime())
    d.setUTCMonth(d.getUTCMonth() + every)
  }
  return out
}

// 赚亏排名（账户页的各账户赚亏）：一个一行，都从同一根 0 线出发，往右赚、往左亏；数写在最右边，红绿和表里的数一样。
// tag：名字后面的标签（归档、中转、销户）；sub：数下面再写一行小字（开了多久、年化）
export type GainRow = { key: string; label: string; tag?: string; value: number; sub?: React.ReactNode }

export function GainBars(props: { rows: GainRow[]; total: number; totalLabel: string; totalSub?: React.ReactNode; currency: string; label: string }) {
  const { rows, total, totalLabel, currency } = props
  const up = Math.max(0, ...rows.map((r) => r.value))
  const down = Math.max(0, ...rows.map((r) => -r.value))
  const span = up + down || 1
  const zero = (down / span) * 100
  return (
    <div className="hbars gain-bars" role="img" aria-label={props.label} style={{ '--rows': rows.length } as React.CSSProperties}>
      {rows.map((r) => {
        const w = (Math.abs(r.value) / span) * 100
        return (
          <div className="hbar" key={r.key}>
            <span className="name" title={r.label}>{r.label}{r.tag && <Tag>{r.tag}</Tag>}</span>
            <span className="track" style={{ '--zero': `${zero}%` } as React.CSSProperties}>
              <span className={r.value >= 0 ? 'up' : 'down'} style={{ left: `${r.value >= 0 ? zero : zero - w}%`, width: `${w}%` }} />
            </span>
            <span className={'val ' + cls(r.value)}>{signed(r.value, currency, 0)}{r.sub && <div className="hint">{r.sub}</div>}</span>
          </div>
        )
      })}
      <div className="hbar total">
        <span className="name">{totalLabel}</span>
        <span className={'val ' + cls(total)}>{signed(total, currency, 0)}{props.totalSub && <div className="hint">{props.totalSub}</div>}</span>
      </div>
    </div>
  )
}
