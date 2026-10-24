import { useEffect, useRef, useState } from 'react'
import { compact, num, yuan } from './fmt'

function useWidth(): [React.RefObject<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null)
  const [w, setW] = useState(800)
  useEffect(() => {
    if (!ref.current) return
    const ro = new ResizeObserver(([e]) => setW(Math.max(280, Math.floor(e.contentRect.width))))
    ro.observe(ref.current)
    return () => ro.disconnect()
  }, [])
  return [ref, w]
}

function niceTicks(lo: number, hi: number, count = 5): number[] {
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

const SERIES = [
  { key: 'assets', label: '资产', color: 'var(--series-1)' },
  { key: 'debt', label: '负债', color: 'var(--series-2)' },
  { key: 'net', label: '净资产', color: 'var(--series-3)' },
] as const

type TrendPoint = { month: string; assets: number; debt: number; net: number; kind: 'past' | 'now' | 'future' }

// 走势：每月一个点，过去实线、以后虚线（以后的资产按现在的数不动）
export function TrendChart({ points }: { points: TrendPoint[] }) {
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const H = 280
  const m = { l: 52, r: 16, t: 12, b: 28 }
  const iw = width - m.l - m.r
  const ih = H - m.t - m.b
  if (!points.length) return <div ref={ref} className="muted">还没有数</div>
  const vals = points.flatMap((p) => [p.assets, p.debt, p.net])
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
        <span className="muted">实线是过去，虚线是以后（资产按现在的数不动，不假设收益）</span>
      </div>
      <svg width={width} height={H} role="img" aria-label="负债、资产、净资产的走势">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} stroke="var(--grid)" strokeWidth={t === 0 ? 1.5 : 1} />
            <text x={m.l - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--text-3)">{compact(t)}</text>
          </g>
        ))}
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
        <div className="tip" style={{ left: Math.min(x(hover) + 12, width - 170), top: 40 }}>
          <div style={{ marginBottom: 4, fontWeight: 600 }}>{hp.month}{hp.kind === 'future' ? '（按计划）' : hp.kind === 'now' ? '（现在）' : ''}</div>
          {SERIES.map((s) => (
            <div className="row" key={s.key}>
              <span><span className="swatch" style={{ background: s.color, display: 'inline-block', width: 10, height: 2, marginRight: 6, verticalAlign: 'middle' }} />{s.label}</span>
              <span>{yuan((hp as any)[s.key])}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

type RatePoint = { date: string; cny: number; source: string }

// 一种货币每天的汇率：手填过的点画出来
export function RateChart({ points, currency }: { points: RatePoint[]; currency: string }) {
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const H = 200
  const m = { l: 56, r: 16, t: 10, b: 26 }
  const iw = width - m.l - m.r
  const ih = H - m.t - m.b
  if (points.length < 2) return <div ref={ref} className="muted">还不够画图（{points.length} 天）</div>
  const ts = points.map((p) => Date.parse(p.date))
  const t0 = ts[0]
  const t1 = ts[ts.length - 1]
  const lo = Math.min(...points.map((p) => p.cny))
  const hi = Math.max(...points.map((p) => p.cny))
  const pad = (hi - lo) * 0.1 || hi * 0.01
  const ticks = niceTicks(lo - pad, hi + pad, 4)
  const y0 = ticks[0]
  const y1 = ticks[ticks.length - 1]
  const x = (t: number) => m.l + ((t - t0) / (t1 - t0 || 1)) * iw
  const y = (v: number) => m.t + ih - ((v - y0) / (y1 - y0)) * ih
  const d = points.map((p, i) => `${i ? 'L' : 'M'}${x(ts[i]).toFixed(1)},${y(p.cny).toFixed(1)}`).join('')
  const labels = niceDates(t0, t1, Math.max(2, Math.floor(iw / 90)))
  const step = (ticks[1] - ticks[0])
  const digits = step < 0.001 ? 5 : step < 0.01 ? 4 : step < 0.1 ? 3 : 2

  function onMove(e: React.MouseEvent<SVGRectElement>) {
    const box = (e.target as SVGRectElement).getBoundingClientRect()
    const t = t0 + ((e.clientX - box.left) / box.width) * (t1 - t0)
    let best = 0
    ts.forEach((v, i) => { if (Math.abs(v - t) < Math.abs(ts[best] - t)) best = i })
    setHover(best)
  }
  const hp = hover !== null ? points[hover] : null
  return (
    <div className="chart" ref={ref}>
      <svg width={width} height={H} role="img" aria-label={`1 ${currency} 合多少人民币`}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} stroke="var(--grid)" />
            <text x={m.l - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--text-3)">{t.toFixed(digits)}</text>
          </g>
        ))}
        {labels.map((t) => (
          <text key={t} x={x(t)} y={H - 6} textAnchor="middle" fontSize={11} fill="var(--text-3)">{new Date(t).toISOString().slice(0, 7)}</text>
        ))}
        <path d={d} fill="none" stroke="var(--series-1)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {points.map((p, i) => p.source === 'manual' && (
          <circle key={p.date} cx={x(ts[i])} cy={y(p.cny)} r={4} fill="var(--series-2)" stroke="var(--surface)" strokeWidth={2} />
        ))}
        {hp && hover !== null && (
          <g>
            <line x1={x(ts[hover])} x2={x(ts[hover])} y1={m.t} y2={m.t + ih} stroke="var(--text-3)" />
            <circle cx={x(ts[hover])} cy={y(hp.cny)} r={4} fill="var(--series-1)" stroke="var(--surface)" strokeWidth={2} />
          </g>
        )}
        <rect x={m.l} y={m.t} width={iw} height={ih} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      {hp && hover !== null && (
        <div className="tip" style={{ left: Math.min(x(ts[hover]) + 12, width - 170), top: 20 }}>
          <div style={{ fontWeight: 600 }}>{hp.date}</div>
          <div className="row"><span>1 {currency}</span><span>¥{num(hp.cny, 6)}</span></div>
          <div className="row"><span>来源</span><span>{hp.source === 'manual' ? '手填' : 'Yahoo'}</span></div>
        </div>
      )}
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
