// 「每月」页签的图：每个月一根柱，几块叠起来；往上的从 0 往上叠，往下的从 0 往下叠，有净变化的再画一条线
import { useState } from 'react'
import { niceTicks, useWidth } from './charts'
import { compact, money } from './fmt'

export type BarSeries = { key: string; label: string; color: string }

export function MonthBars(props: {
  months: string[]
  series: BarSeries[]
  values: Record<string, number[]>
  net?: number[]
  netLabel?: string
  totalLabel?: string
  currency: string
  partialLast?: boolean
  label: string
}) {
  const { months, series, values, net, currency } = props
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const H = 260
  const m = { l: 56, r: 12, t: 12, b: 28 }
  const iw = width - m.l - m.r
  const ih = H - m.t - m.b
  if (!months.length) return <div ref={ref} className="muted">还没有数</div>
  const v = (k: string, i: number) => values[k]?.[i] ?? 0
  const ups = months.map((_, i) => series.reduce((a, s) => a + Math.max(0, v(s.key, i)), 0))
  const downs = months.map((_, i) => series.reduce((a, s) => a + Math.min(0, v(s.key, i)), 0))
  const ticks = niceTicks(Math.min(0, ...downs, ...(net ?? [])), Math.max(1, ...ups, ...(net ?? [])), 5)
  const y0 = ticks[0]
  const y1 = ticks[ticks.length - 1]
  const y = (val: number) => m.t + ih - ((val - y0) / (y1 - y0)) * ih
  const slot = iw / months.length
  const bw = Math.max(4, Math.min(24, slot * 0.6))
  const cx = (i: number) => m.l + slot * (i + 0.5)
  const every = Math.max(1, Math.ceil(months.length / Math.max(2, Math.floor(iw / 56))))
  const last = months.length - 1
  const name = (i: number) => (props.partialLast && i === last ? '本月' : months[i].slice(2))

  const bars = months.map((_, i) => {
    let up = 0
    let down = 0
    return series.map((s) => {
      const x = v(s.key, i)
      if (!x) return null
      const from = x > 0 ? up : down
      const to = from + x
      if (x > 0) up = to
      else down = to
      const top = y(Math.max(from, to))
      // 叠在一起的几块之间留 1px 底色的缝
      return <rect key={s.key} x={cx(i) - bw / 2} y={top} width={bw} height={Math.max(1, Math.abs(y(from) - y(to)))}
        fill={s.color} stroke="var(--surface)" strokeWidth={1} />
    })
  })
  const hp = hover
  return (
    <div className="chart" ref={ref}>
      <div className="legend">
        {series.map((s) => (
          <span className="key" key={s.key}><span style={{ width: 10, height: 10, borderRadius: 2, background: s.color, display: 'inline-block' }} />{s.label}</span>
        ))}
        {net && <span className="key"><span className="swatch" style={{ background: 'var(--text)' }} />{props.netLabel ?? '净变化'}</span>}
      </div>
      <svg width={width} height={H} role="img" aria-label={props.label}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} stroke={t === 0 ? 'var(--text-3)' : 'var(--grid)'} strokeWidth={1} />
            <text x={m.l - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--text-3)">{compact(t)}</text>
          </g>
        ))}
        {months.map((mo, i) => (i % every === 0 || i === last) && (Math.abs(cx(i) - cx(last)) > 30 || i === last) && (
          <text key={mo} x={cx(i)} y={H - 8} textAnchor="middle" fontSize={11} fill={i === last ? 'var(--text-2)' : 'var(--text-3)'}>{name(i)}</text>
        ))}
        {hp !== null && <rect x={cx(hp) - slot / 2} y={m.t} width={slot} height={ih} fill="var(--surface-2)" />}
        {bars}
        {net && (
          <g>
            <path d={net.map((n, i) => `${i ? 'L' : 'M'}${cx(i).toFixed(1)},${y(n).toFixed(1)}`).join('')}
              fill="none" stroke="var(--text)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            {net.map((n, i) => <circle key={i} cx={cx(i)} cy={y(n)} r={4} fill="var(--text)" stroke="var(--surface)" strokeWidth={2} />)}
          </g>
        )}
        {months.map((mo, i) => (
          <rect key={mo} x={cx(i) - slot / 2} y={m.t} width={slot} height={ih} fill="transparent"
            onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
        ))}
      </svg>
      {hp !== null && (
        <div className="tip" style={{ left: Math.max(0, Math.min(cx(hp) + 14, width - 200)), top: 30 }}>
          <div style={{ marginBottom: 4, fontWeight: 600 }}>{months[hp]}{props.partialLast && hp === last ? '（到今天）' : ''}</div>
          {series.filter((s) => v(s.key, hp)).map((s) => (
            <div className="row" key={s.key}>
              <span><span style={{ width: 8, height: 8, borderRadius: 2, background: s.color, display: 'inline-block', marginRight: 6 }} />{s.label}</span>
              <span>{money(v(s.key, hp), currency, 0)}</span>
            </div>
          ))}
          {net ? (
            <div className="row" style={{ marginTop: 4, fontWeight: 600 }}><span>{props.netLabel ?? '净变化'}</span><span>{money(net[hp], currency, 0)}</span></div>
          ) : (
            <div className="row" style={{ marginTop: 4, fontWeight: 600 }}><span>{props.totalLabel ?? '合计'}</span><span>{money(ups[hp] + downs[hp], currency, 0)}</span></div>
          )}
        </div>
      )}
    </div>
  )
}
