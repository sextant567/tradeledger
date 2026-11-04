import { useCallback, useEffect, useRef, useState } from 'react'
import { compact, money, rate } from './fmt'

// 资产按什么分都用靛紫一家（styles.css 的 --asset-1..5，越要紧的越显眼），同一个东西在哪张图上都是同一个颜色：
// 地区按离家远近、类型按钱好不好拿出来（银行最显眼），币种跟着它的地区走（人民币和内地一个颜色）；其他的用灰。
// --asset-3 是 10-29 加期货时插在券商和基金中间的一档，只有期货用，地区、币种还是原来那四个颜色
export const REGION_COLOR: Record<string, string> = { cn: 'var(--asset-1)', hk: 'var(--asset-2)', us: 'var(--asset-4)', sg: 'var(--asset-5)', other: 'var(--text-2)' }
export const KIND_COLOR: Record<string, string> = { bank: 'var(--asset-1)', broker: 'var(--asset-2)', futures: 'var(--asset-3)', fund: 'var(--asset-4)', wealth: 'var(--asset-5)', other: 'var(--text-2)' }
export const CURRENCY_COLOR: Record<string, string> = { CNY: 'var(--asset-1)', HKD: 'var(--asset-2)', USD: 'var(--asset-4)', SGD: 'var(--asset-5)' }
export const KIND_ORDER = ['bank', 'broker', 'futures', 'fund', 'wealth', 'other']
// 资产类别（第 22 节）：现金最显眼，往后越不好拿出来越淡；期权少见，用账户那一组的琥珀色分开；未知用灰
export const CLASS_COLOR: Record<string, string> = { cash: 'var(--asset-1)', stock: 'var(--asset-2)', futures: 'var(--asset-3)', fund: 'var(--asset-4)', wealth: 'var(--asset-5)', option: 'var(--acct-2)', other: 'var(--text-3)' }
export const PLACE_COLOR: Record<string, string> = { ...REGION_COLOR, unknown: 'var(--text-3)' }
// 贷款用红色一家，按贷款页的先后一笔一个深浅，第 6 笔起用灰
export const debtColor = (i: number) => (i < 5 ? `var(--debt-${i + 1})` : 'var(--text-3)')

// 提示框放在指的地方旁边，右边放不下放左边，不盖住正在看的柱子和线
export const tipAt = (x: number, width: number, top: number, gap = 14): React.CSSProperties =>
  x + gap + 200 > width ? { right: Math.max(0, width - x + gap), top } : { left: x + gap, top }

// 图按外面那个框的宽画。框换了（数还没到时是「还不够画图」，到了换成图）就改量新的，不然宽度卡在 800，窄窗口横着撑出去
export function useWidth(): [React.RefCallback<HTMLDivElement>, number] {
  const [w, setW] = useState(800)
  const ro = useRef<ResizeObserver | null>(null)
  const ref = useCallback((el: HTMLDivElement | null) => {
    ro.current?.disconnect()
    ro.current = null
    if (!el) return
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
  if (!total) return <div className="muted">还没有资产</div>
  const pctOf = (v: number) => (v / total) * 100
  return (
    <div>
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
  { key: 'assets', label: '资产', color: 'var(--asset-2)' },
  { key: 'debt', label: '负债', color: 'var(--down-2)' },
  { key: 'net', label: '净资产', color: 'var(--text)' },
] as const

type TrendPoint = { month: string; assets: number; debt: number; net: number; kind: 'past' | 'now' | 'future' }

// 走势：每月一个点，过去实线、以后虚线（以后的资产按现在的数不动）；没给以后的点就画到现在为止
export function TrendChart({ points, currency }: { points: TrendPoint[]; currency: string }) {
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const H = 280
  const m = { l: 52, r: 16, t: 12, b: 28 }
  const iw = width - m.l - m.r
  const ih = H - m.t - m.b
  const vals = points.flatMap((p) => [p.assets, p.debt, p.net])
  // 还什么都没记（只有今天一个点、全是 0）：不画一张刻度是 0、0、1、1 的空图
  if (vals.every((v) => v === 0)) return <div ref={ref} className="muted">还没有数</div>
  const ticks = niceTicks(Math.min(0, ...vals), Math.max(...vals, 1))
  const y0 = ticks[0]
  const y1 = ticks[ticks.length - 1]
  const x = (i: number) => m.l + (points.length === 1 ? iw / 2 : (i / (points.length - 1)) * iw)
  const y = (v: number) => m.t + ih - ((v - y0) / (y1 - y0)) * ih
  const nowIdx = Math.max(0, points.findIndex((p) => p.kind === 'now'))
  const path = (key: string, from: number, to: number) =>
    points.slice(from, to + 1).map((p, j) => `${j ? 'L' : 'M'}${x(from + j).toFixed(1)},${y((p as any)[key]).toFixed(1)}`).join('')
  const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(iw / 70))))

  function onMove(e: React.MouseEvent<SVGRectElement>) {
    const box = (e.target as SVGRectElement).getBoundingClientRect()
    const px = e.clientX - box.left
    const i = Math.round((px / box.width) * (points.length - 1))
    setHover(Math.max(0, Math.min(points.length - 1, i)))
  }

  const hp = hover !== null ? points[hover] : null
  return (
    <div className="chart" ref={ref}>
      <div className="legend">
        {SERIES.map((s) => (
          <span className="key" key={s.key}><span className="swatch" style={{ background: s.color }} />{s.label}</span>
        ))}
      </div>
      <svg width={width} height={H} role="img" aria-label="负债、资产、净资产的走势">
        <defs>
          <linearGradient id="trend-wash" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="var(--asset-2)" stopOpacity="0.16" />
            <stop offset="1" stopColor="var(--asset-2)" stopOpacity="0" />
          </linearGradient>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} stroke={t === 0 ? 'var(--line-strong)' : 'var(--grid)'} />
            <text x={m.l - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--text-3)">{compact(t)}</text>
          </g>
        ))}
        {/* 资产那条线底下一层很淡的底色，到 0 线为止 */}
        {nowIdx > 0 && <path d={`${path('assets', 0, nowIdx)}L${x(nowIdx).toFixed(1)},${y(0).toFixed(1)}L${x(0).toFixed(1)},${y(0).toFixed(1)}Z`} fill="url(#trend-wash)" />}
        {points.map((p, i) => (i === nowIdx || (i % every === 0 && Math.abs(x(i) - x(nowIdx)) > 36)) && (
          <text key={p.month} x={x(i)} y={H - 8} textAnchor="middle" fontSize={11} fill={i === nowIdx ? 'var(--text-2)' : 'var(--text-3)'}>
            {i === nowIdx ? '现在' : p.month.slice(2)}
          </text>
        ))}
        <line x1={x(nowIdx)} x2={x(nowIdx)} y1={m.t} y2={m.t + ih} stroke="var(--line)" />
        {SERIES.map((s) => (
          <g key={s.key} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round">
            {nowIdx > 0 && <path d={path(s.key, 0, nowIdx)} />}
            {nowIdx < points.length - 1 && <path d={path(s.key, nowIdx, points.length - 1)} strokeDasharray="6 5" />}
            {points.length === 1 && <circle cx={x(0)} cy={y((points[0] as any)[s.key])} r={4} fill={s.color} stroke="var(--surface)" strokeWidth={2} />}
          </g>
        ))}
        {hp && hover !== null && (
          <g>
            <line x1={x(hover)} x2={x(hover)} y1={m.t} y2={m.t + ih} stroke="var(--text-3)" strokeWidth={1} />
            {SERIES.map((s) => (
              <circle key={s.key} cx={x(hover)} cy={y((hp as any)[s.key])} r={4} fill={s.color} stroke="var(--surface)" strokeWidth={2} />
            ))}
          </g>
        )}
        <rect x={m.l} y={m.t} width={iw} height={ih} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      {hp && hover !== null && (
        <div className="tip" style={tipAt(x(hover), width, 40)}>
          <div style={{ marginBottom: 4, fontWeight: 600 }}>{hp.month}{hp.kind === 'future' ? '（按计划）' : hp.kind === 'now' ? '（现在）' : ''}</div>
          {SERIES.map((s) => (
            <div className="row" key={s.key}>
              <span><span className="swatch" style={{ background: s.color, display: 'inline-block', width: 10, height: 2, marginRight: 6, verticalAlign: 'middle' }} />{s.label}</span>
              <span>{money((hp as any)[s.key], currency, 0)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

type RatePoint = { date: string; rate: number }

const DAY = 86400e3

// 一对货币每天的汇率（label 是「1 美元」，unit 是合多少的那种）：只画最近 span 天（空的是全部），按住左右拖、
// 或者触控板左右滑看别的时候，纵轴跟着看得见的那段。mark：再画一道横的虚线（换汇的平均成本），纵轴放得下它
export function RateChart({ points, label, unit, span, mark }: { points: RatePoint[]; label: string; unit: string; span: number | null; mark?: { value: number; label: string } }) {
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const [end, setEnd] = useState<number | null>(null) // 最右边是哪天，空的是最近一天
  const svg = useRef<SVGSVGElement>(null)
  const drag = useRef<{ x: number; end: number } | null>(null)
  const H = 200
  const m = { l: 56, r: 16, t: 10, b: 26 }
  const iw = width - m.l - m.r
  const ih = H - m.t - m.b
  const all = points.map((p) => Date.parse(p.date))
  const first = all[0]
  const last = all[all.length - 1]
  const len = span ? Math.min(span * DAY, last - first) : last - first
  const msPerPx = len / iw
  const clampEnd = (t: number) => Math.min(last, Math.max(first + len, t))
  // 触控板左右滑：只拦横着的，竖着的照样滚页面
  useEffect(() => {
    const el = svg.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      if (Math.abs(e.deltaX) <= Math.abs(e.deltaY)) return
      e.preventDefault()
      setHover(null)
      setEnd((prev) => clampEnd((prev ?? last) + e.deltaX * msPerPx))
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  })
  if (points.length < 2) return <div ref={ref} className="muted">还不够画图（{points.length} 天）</div>
  const t1 = clampEnd(end ?? last)
  const t0 = t1 - len
  const a = all.findIndex((t) => t >= t0)
  let b = a
  while (b + 1 < all.length && all[b + 1] <= t1) b++
  const shown = points.slice(a, b + 1)
  const ts = all.slice(a, b + 1)
  const pannable = len < last - first
  const lo = Math.min(...shown.map((p) => p.rate), mark?.value ?? Infinity)
  const hi = Math.max(...shown.map((p) => p.rate), mark?.value ?? -Infinity)
  const pad = (hi - lo) * 0.1 || hi * 0.01
  const ticks = niceTicks(lo - pad, hi + pad, 4)
  const y0 = ticks[0]
  const y1 = ticks[ticks.length - 1]
  const x = (t: number) => m.l + ((t - t0) / (len || 1)) * iw
  const y = (v: number) => m.t + ih - ((v - y0) / (y1 - y0)) * ih
  const d = shown.map((p, i) => `${i ? 'L' : 'M'}${x(ts[i]).toFixed(1)},${y(p.rate).toFixed(1)}`).join('')
  const labels = niceDates(t0, t1, Math.max(2, Math.floor(iw / 90)))
  const step = (ticks[1] - ticks[0])
  const digits = step < 0.001 ? 5 : step < 0.01 ? 4 : step < 0.1 ? 3 : 2
  const ymd = (t: number) => new Date(t).toISOString().slice(0, 10)

  function onDown(e: React.PointerEvent<SVGRectElement>) {
    if (!pannable) return
    e.currentTarget.setPointerCapture(e.pointerId)
    drag.current = { x: e.clientX, end: t1 }
    setHover(null)
  }
  function onMove(e: React.PointerEvent<SVGRectElement>) {
    if (drag.current) {
      setEnd(clampEnd(drag.current.end - (e.clientX - drag.current.x) * msPerPx))
      return
    }
    const box = e.currentTarget.getBoundingClientRect()
    const t = t0 + ((e.clientX - box.left) / box.width) * len
    let best = 0
    ts.forEach((v, i) => { if (Math.abs(v - t) < Math.abs(ts[best] - t)) best = i })
    setHover(best)
  }
  const hp = hover !== null ? shown[hover] : null
  return (
    <div className="chart" ref={ref}>
      <svg ref={svg} width={width} height={H} role="img" aria-label={`${label}合多少${unit}`}>
        <defs>
          <linearGradient id="rate-wash" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="var(--accent)" stopOpacity="0.16" />
            <stop offset="1" stopColor="var(--accent)" stopOpacity="0" />
          </linearGradient>
          <clipPath id="rate-plot"><rect x={m.l} y={m.t} width={iw} height={ih} /></clipPath>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} stroke="var(--grid)" />
            <text x={m.l - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--text-3)">{t.toFixed(digits)}</text>
          </g>
        ))}
        {labels.map((t) => (
          <text key={t} x={x(t)} y={H - 6} textAnchor="middle" fontSize={11} fill="var(--text-3)">{ymd(t).slice(0, 7)}</text>
        ))}
        {mark && (
          <g>
            <line x1={m.l} x2={width - m.r} y1={y(mark.value)} y2={y(mark.value)} stroke="var(--text-2)" strokeWidth={1.5} strokeDasharray="5 4" />
            <text x={width - m.r} y={y(mark.value) - 6} textAnchor="end" fontSize={11} fill="var(--text-2)" stroke="var(--surface)" strokeWidth={3} paintOrder="stroke">{mark.label}</text>
          </g>
        )}
        <path d={`${d}L${x(ts[ts.length - 1]).toFixed(1)},${m.t + ih}L${x(ts[0]).toFixed(1)},${m.t + ih}Z`} fill="url(#rate-wash)" clipPath="url(#rate-plot)" />
        <path d={d} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {hp && hover !== null && (
          <g>
            <line x1={x(ts[hover])} x2={x(ts[hover])} y1={m.t} y2={m.t + ih} stroke="var(--text-3)" />
            <circle cx={x(ts[hover])} cy={y(hp.rate)} r={4} fill="var(--accent)" stroke="var(--surface)" strokeWidth={2} />
          </g>
        )}
        <rect x={m.l} y={m.t} width={iw} height={ih} fill="transparent" style={{ cursor: pannable ? 'grab' : undefined, touchAction: 'pan-y' }}
          onPointerDown={onDown} onPointerMove={onMove} onPointerUp={() => { drag.current = null }} onPointerCancel={() => { drag.current = null }} onPointerLeave={() => setHover(null)} />
      </svg>
      {hp && hover !== null && (
        <div className="tip" style={tipAt(x(ts[hover]), width, 20)}>
          <div style={{ fontWeight: 600 }}>{hp.date}</div>
          <div className="row"><span>{label}</span><span>{rate(hp.rate)} {unit}</span></div>
        </div>
      )}
      <div className="hint" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, minHeight: 28 }}>
        <span>{ymd(t0)} 到 {ymd(t1)}{pannable ? '，按住图左右拖看别的时候' : ''}</span>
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
