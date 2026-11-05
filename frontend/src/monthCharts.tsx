// 「每月」页签的图：每个月一根柱，几块叠起来；往上的从 0 往上叠，往下的从 0 往下叠，有净变化的每个月再画一道短横线
import { useState } from 'react'
import { niceTicks, tipAt, useWidth } from './charts'
import { compact, money, num } from './fmt'

// down：这一块是负数（往下）时用的颜色，不填和往上一样
export type BarSeries = { key: string; label: string; color: string; down?: string }
// 图例分几行写（比如「涨」一行、「跌」一行），不填就一块一个
export type LegendRow = { label: string; items: { color: string; label: string }[] }

export function MonthBars(props: {
  months: string[]
  series: BarSeries[]
  values: Record<string, number[]>
  legendRows?: LegendRow[]
  net?: number[]
  netLabel?: string
  totalLabel?: string
  // 没有净变化的图，柱子头上写合计
  showTotals?: boolean
  currency: string
  partialLast?: boolean
  label: string
  // 净的那条线不是涨跌（累计图上是净资产）：头上不写加号、不分红绿
  netPlain?: boolean
  // 点一个月：挑中的那个月底下铺一层底色
  picked?: number | null
  onPick?: (i: number) => void
}) {
  const { months, series, values, net, currency } = props
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const H = net ? 280 : props.showTotals ? 270 : 260
  const m = { l: 56, r: 12, t: 12, b: 28 }
  // 柱子头上写数（净变化或合计）：最上、最下的刻度外面留一点地方放数字；合计都在上面，只留上面
  const padTop = net || props.showTotals ? 18 : 0
  const padBottom = net ? 18 : 0
  const iw = width - m.l - m.r
  const ih = H - m.t - m.b
  if (!months.length) return <div ref={ref} className="muted">还没有数</div>
  const v = (k: string, i: number) => values[k]?.[i] ?? 0
  const ups = months.map((_, i) => series.reduce((a, s) => a + Math.max(0, v(s.key, i)), 0))
  const downs = months.map((_, i) => series.reduce((a, s) => a + Math.min(0, v(s.key, i)), 0))
  const ticks = niceTicks(Math.min(0, ...downs, ...(net ?? [])), Math.max(1, ...ups, ...(net ?? [])), 5)
  const y0 = ticks[0]
  const y1 = ticks[ticks.length - 1]
  const y = (val: number) => m.t + ih - padBottom - ((val - y0) / (y1 - y0)) * (ih - padTop - padBottom)
  const slot = iw / months.length
  const bw = Math.max(4, Math.min(24, slot * 0.6))
  const cx = (i: number) => m.l + slot * (i + 0.5)
  const every = Math.max(1, Math.ceil(months.length / Math.max(2, Math.floor(iw / 56))))
  const last = months.length - 1
  const name = (i: number) => (props.partialLast && i === last ? '本月' : months[i].slice(2))
  // 放不下每个月都写月份时隔着写，最近一个月总写
  const axisLabeled = (i: number) => (i % every === 0 || i === last) && (Math.abs(cx(i) - cx(last)) > 30 || i === last)
  const fill = (s: BarSeries, x: number) => (x < 0 && s.down ? s.down : s.color)

  // 柱子头上写数：有净变化的写净变化（涨的在往上那摞的上面，跌的在往下那摞的下面，红绿和表里一样），
  // 要写合计的（showTotals）在往上那摞的上面写合计（灰字，合计不是涨跌）。写得下才写：
  // 不压左右两个月的柱子和横线、不压已经写了的数、不出图；从最近一个月往前排，最近一个月总先占位
  type Box = [number, number, number, number] // 左、右、上、下
  const hits = (a: Box, b: Box) => a[0] < b[1] && b[0] < a[1] && a[2] < b[3] && b[2] < a[3]
  const shown = net ?? (props.showTotals ? months.map((_, i) => ups[i] + downs[i]) : null)
  const tick = (j: number) => (net ? net[j] : ups[j])
  const column = (j: number): Box => [cx(j) - bw / 2 - 5, cx(j) + bw / 2 + 5, Math.min(y(ups[j]), y(tick(j))) - 2, Math.max(y(downs[j]), y(tick(j))) + 2]
  const netLabels: { i: number; text: string; y: number }[] = []
  if (shown) {
    const taken: Box[] = []
    for (let i = last; i >= 0; i--) {
      const n = shown[i]
      // 合计只写在有月份的那几个月上，和横轴对齐（净变化大的月份哪个月都要写）
      if (!n || (!net && !axisLabeled(i))) continue
      const text = (net && n > 0 && !props.netPlain ? '+' : '') + (Math.abs(n) >= 1e4 ? compact(n) : num(Math.round(n), 0))
      const w = [...text].reduce((a, c) => a + (c > '\u2000' ? 11 : 6.5), 0)
      const ly = n > 0 ? y(ups[i]) - 8 : y(downs[i]) + 15
      const box: Box = [cx(i) - w / 2, cx(i) + w / 2, ly - 11, ly + 3]
      const near = [i - 1, i + 1].filter((j) => j >= 0 && j <= last).map(column)
      // 数和数之间至少隔 6px，挨着写读不清
      const spaced: Box = [box[0] - 6, box[1] + 6, box[2], box[3]]
      if (box[0] < m.l - 4 || box[1] > width - 2 || near.some((b) => hits(box, b)) || taken.some((b) => hits(spaced, b))) continue
      taken.push(box)
      netLabels.push({ i, text, y: ly })
    }
  }
  const sq = (color: string, size = 10) => <span style={{ width: size, height: size, borderRadius: 2, background: color, display: 'inline-block' }} />
  const netKey = net && <span className="key"><span className="swatch" style={{ background: 'var(--text)' }} />{props.netLabel ?? '净变化'}</span>
  const rows = props.legendRows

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
        rx={2} fill={fill(s, x)} stroke="var(--surface)" strokeWidth={1} />
    })
  })
  const hp = hover
  return (
    <div className="chart" ref={ref}>
      {rows ? rows.map((r, j) => (
        <div className="legend" key={r.label} style={j < rows.length - 1 ? { marginBottom: 4 } : undefined}>
          <span className="key" style={{ color: 'var(--text)' }}>{r.label}</span>
          {r.items.map((it) => <span className="key" key={it.label}>{sq(it.color)}{it.label}</span>)}
          {j === rows.length - 1 && netKey}
        </div>
      )) : (
        <div className="legend">
          {series.map((s) => <span className="key" key={s.key}>{sq(s.color)}{s.label}</span>)}
          {netKey}
        </div>
      )}
      <svg width={width} height={H} role="img" aria-label={props.label}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} stroke={t === 0 ? 'var(--line-strong)' : 'var(--grid)'} strokeWidth={1} />
            <text x={m.l - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--text-3)">{compact(t)}</text>
          </g>
        ))}
        {months.map((mo, i) => axisLabeled(i) && (
          <text key={mo} x={cx(i)} y={H - 8} textAnchor="middle" fontSize={11} fill={i === last ? 'var(--text-2)' : 'var(--text-3)'}>{name(i)}</text>
        ))}
        {props.picked != null && props.picked >= 0 && <rect x={cx(props.picked) - slot / 2} y={m.t} width={slot} height={ih} fill="var(--surface-2)" />}
        {hp !== null && hp !== props.picked && <rect x={cx(hp) - slot / 2} y={m.t} width={slot} height={ih} fill="var(--surface-2)" />}
        {bars}
        {/* 净变化是每个月各算各的，不连成线（连起来像是月和月之间也在变）；横线比柱子宽一点，底下垫一圈底色，压在柱子上也看得清。
            数的红绿和表里的数一样 */}
        {net && net.map((n, i) => (
          <g key={i}>
            <line x1={cx(i) - bw / 2 - 5} x2={cx(i) + bw / 2 + 5} y1={y(n)} y2={y(n)} stroke="var(--surface)" strokeWidth={6} strokeLinecap="round" />
            <line x1={cx(i) - bw / 2 - 5} x2={cx(i) + bw / 2 + 5} y1={y(n)} y2={y(n)} stroke="var(--text)" strokeWidth={2.5} strokeLinecap="round" />
          </g>
        ))}
        {netLabels.map((l) => (
          <text key={l.i} x={cx(l.i)} y={l.y} textAnchor="middle" fontSize={11} fontWeight={net ? 600 : 400}
            fill={!net || props.netPlain ? 'var(--text-2)' : net[l.i] > 0 ? 'var(--good)' : 'var(--bad)'}>{l.text}</text>
        ))}
        {months.map((mo, i) => (
          <rect key={mo} x={cx(i) - slot / 2} y={m.t} width={slot} height={ih} fill="transparent"
            style={props.onPick ? { cursor: 'pointer' } : undefined} onClick={() => props.onPick?.(i)}
            onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
        ))}
      </svg>
      {hp !== null && (
        <div className="tip" style={tipAt(cx(hp), width, 30)}>
          <div style={{ marginBottom: 4, fontWeight: 600 }}>{months[hp]}{props.partialLast && hp === last ? '（到今天）' : ''}</div>
          {series.filter((s) => v(s.key, hp)).map((s) => (
            <div className="row" key={s.key}>
              <span><span style={{ width: 8, height: 8, borderRadius: 2, background: fill(s, v(s.key, hp)), display: 'inline-block', marginRight: 6 }} />{s.label}</span>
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

// 两条线比谁走得高（都从 1 起）：投资页的合起来和基准。一根轴，线 2px，指到哪个月写两边多少。
// area：第一条线和 1 那根线之间铺一层底色（回撤图：水面以下）
export function IndexLines(props: { points: { month: string; values: (number | null)[] }[]; series: { label: string; color: string }[]; label: string; area?: boolean }) {
  const { points, series } = props
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const H = 240
  const m = { l: 48, r: 14, t: 10, b: 26 }
  if (points.length < 2) return <div ref={ref} className="muted">还不够画图</div>
  const all = points.flatMap((p) => p.values).filter((v): v is number => v !== null)
  const ticks = niceTicks(Math.min(1, ...all), Math.max(1, ...all), 4)
  const y0 = ticks[0]
  const y1 = ticks[ticks.length - 1]
  const x = (i: number) => m.l + ((width - m.l - m.r) * i) / (points.length - 1)
  const y = (v: number) => m.t + (H - m.t - m.b) * (1 - (v - y0) / (y1 - y0 || 1))
  const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor((width - m.l - m.r) / 64))))
  const line = (k: number) => points.map((p, i) => (p.values[k] === null ? null : `${x(i)},${y(p.values[k] as number)}`)).filter(Boolean).join(' ')
  const pct = (v: number) => (Math.abs(v - 1) < 1e-9 ? '0%' : `${v > 1 ? '+' : ''}${((v - 1) * 100).toFixed(1)}%`)
  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const i = Math.round(((e.clientX - box.left) / box.width) * (points.length - 1))
    setHover(Math.max(0, Math.min(points.length - 1, i)))
  }
  return (
    <div className="chart" ref={ref}>
      <div className="legend">{series.map((s) => <span className="key" key={s.label}><span className="swatch" style={{ background: s.color }} />{s.label}</span>)}</div>
      <svg width={width} height={H} role="img" aria-label={props.label}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} stroke={t === 1 ? 'var(--line-strong)' : 'var(--grid)'} strokeWidth={1} />
            <text x={m.l - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--text-3)">{pct(t)}</text>
          </g>
        ))}
        {/* 隔着写月份，最后一个月总写；前一个离它太近就不写，不然叠在一起 */}
        {points.map((p, i) => ((i % every === 0 && x(points.length - 1) - x(i) > 44) || i === points.length - 1) && (
          <text key={p.month} x={x(i)} y={H - 8} textAnchor="middle" fontSize={11} fill="var(--text-3)">{p.month.slice(2)}</text>
        ))}
        {props.area && <polygon points={`${x(0)},${y(1)} ${line(0)} ${x(points.length - 1)},${y(1)}`} fill="var(--down-soft)" opacity={0.28} />}
        {series.map((s, k) => <polyline key={s.label} points={line(k)} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />)}
        {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={m.t} y2={H - m.b} stroke="var(--line-strong)" strokeWidth={1} />}
        {hover !== null && series.map((s, k) => points[hover].values[k] !== null && (
          <circle key={s.label} cx={x(hover)} cy={y(points[hover].values[k] as number)} r={4} fill={s.color} stroke="var(--surface)" strokeWidth={2} />
        ))}
        <rect x={m.l} y={m.t} width={Math.max(0, width - m.l - m.r)} height={H - m.t - m.b} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      {hover !== null && (
        <div className="tip" style={tipAt(x(hover), width, 30)}>
          <div style={{ marginBottom: 4, fontWeight: 600 }}>{points[hover].month}</div>
          {series.map((s, k) => points[hover].values[k] !== null && (
            <div className="row" key={s.label}><span>{s.label}</span><span>{pct(points[hover].values[k] as number)}</span></div>
          ))}
        </div>
      )}
    </div>
  )
}

// 瀑布：从毛收益一步步减到净收益，再加上拆不开的到投资涨跌。合计的柱子从 0 起，别的柱子接着上一步
export function Waterfall(props: { steps: { label: string; value: number; total?: boolean }[]; currency: string; label: string }) {
  const { currency } = props
  const steps = props.steps.filter((s) => s.total || s.value !== 0)
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const H = 240
  const m = { l: 56, r: 10, t: 22, b: 40 }
  if (!steps.length) return <div ref={ref} className="muted">还没有数</div>
  let run = 0
  const bars = steps.map((s) => {
    const from = s.total ? 0 : run
    const to = s.total ? s.value : run + s.value
    run = to
    return { ...s, from, to }
  })
  const ticks = niceTicks(Math.min(0, ...bars.flatMap((b) => [b.from, b.to])), Math.max(1, ...bars.flatMap((b) => [b.from, b.to])), 4)
  const y0 = ticks[0]
  const y1 = ticks[ticks.length - 1]
  const y = (v: number) => m.t + (H - m.t - m.b) * (1 - (v - y0) / (y1 - y0 || 1))
  const slot = (width - m.l - m.r) / bars.length
  const bw = Math.max(8, Math.min(36, slot * 0.55))
  const cx = (i: number) => m.l + slot * (i + 0.5)
  const fill = (b: (typeof bars)[number]) => (b.total ? 'var(--asset-2)' : b.value >= 0 ? 'var(--up-2)' : 'var(--down-2)')
  // 窄的时候放不下每一根的字：图上只写合计那几根，每一步列在图下面（手机上也没有提示框）
  const narrow = slot < 52
  return (
    <div className="chart" ref={ref}>
      <svg width={width} height={H} role="img" aria-label={props.label}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} stroke={t === 0 ? 'var(--line-strong)' : 'var(--grid)'} strokeWidth={1} />
            <text x={m.l - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--text-3)">{compact(t)}</text>
          </g>
        ))}
        {bars.map((b, i) => (
          <g key={b.label}>
            {i < bars.length - 1 && <line x1={cx(i) + bw / 2} x2={cx(i + 1) - bw / 2} y1={y(b.to)} y2={y(b.to)} stroke="var(--line-strong)" strokeWidth={1} />}
            <rect x={cx(i) - bw / 2} y={Math.min(y(b.from), y(b.to))} width={bw} height={Math.max(1, Math.abs(y(b.from) - y(b.to)))} rx={3} fill={fill(b)} />
            {(!narrow || b.total) && <text x={cx(i)} y={Math.min(y(b.from), y(b.to)) - 6} textAnchor="middle" fontSize={11} fill="var(--text-2)">{compact(b.value)}</text>}
            {(!narrow || b.total) && <text x={cx(i)} y={H - 22} textAnchor="middle" fontSize={11} fill="var(--text-3)">{b.label}</text>}
            <rect x={cx(i) - slot / 2} y={m.t} width={slot} height={H - m.t - m.b} fill="transparent" onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
          </g>
        ))}
      </svg>
      {hover !== null && (
        <div className="tip" style={tipAt(cx(hover), width, 30)}>
          <div className="row"><span>{bars[hover].label}</span><span>{money(bars[hover].value, currency, 0)}</span></div>
        </div>
      )}
      {narrow && (
        <table>
          <tbody>
            {bars.map((b) => (
              <tr key={b.label} className={b.total ? 'total' : undefined}><td>{b.label}</td><td className="num">{money(b.value, currency, 0)}</td></tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
