// 「贷款」「账户」页签的图：以后每个月要还多少（按贷款叠起来）、每个账户值多少赚了多少
import { useState } from 'react'
import { KIND_COLOR, niceTicks, useWidth } from './charts'
import { ACCOUNT_KIND, cls, compact, money, pct, signed } from './fmt'

export type Stack = { key: string; label: string; color: string }

// 按月（或按年）叠起来的柱子，只往上叠。clip：有几根特别高（先息后本到期那个月连本金一起还）的，纵轴按平常的月份画，
// 那几根截在最上面、断开一道缝，头上写多少，不然平常每个月的柱子矮得看不见
export function StackBars(props: {
  keys: string[]
  names: string[]
  series: Stack[]
  values: Record<string, number[]>
  currency: string
  totalLabel: string
  label: string
  clip?: boolean
}) {
  const { keys, names, series, values, currency } = props
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const H = 260
  const m = { l: 56, r: 12, t: 20, b: 28 }
  const iw = width - m.l - m.r
  const ih = H - m.t - m.b
  if (!keys.length) return <div ref={ref} className="muted">还没有数</div>
  const v = (k: string, i: number) => values[k]?.[i] ?? 0
  const totals = keys.map((_, i) => series.reduce((a, s) => a + v(s.key, i), 0))
  const sorted = totals.filter((x) => x > 0).sort((a, b) => a - b)
  const usual = sorted[Math.floor(sorted.length * 0.75)] ?? 0
  const cap = props.clip && usual > 0 && sorted[sorted.length - 1] > usual * 4 ? usual * 2.5 : Infinity
  const ticks = niceTicks(0, Math.max(1, Math.min(cap, Math.max(...totals))), 4)
  const top = ticks[ticks.length - 1]
  const y = (val: number) => m.t + ih - (Math.min(val, top) / top) * ih
  const slot = iw / keys.length
  const bw = Math.max(2, Math.min(24, slot * 0.6))
  const cx = (i: number) => m.l + slot * (i + 0.5)
  const every = Math.max(1, Math.ceil(keys.length / Math.max(2, Math.floor(iw / 56))))
  const hp = hover
  return (
    <div className="chart" ref={ref}>
      <div className="legend">
        {series.map((s) => <span className="key" key={s.key}><span className="sq" style={{ background: s.color, marginRight: 0 }} />{s.label}</span>)}
      </div>
      <svg width={width} height={H} role="img" aria-label={props.label}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} stroke={t === 0 ? 'var(--line-strong)' : 'var(--grid)'} strokeWidth={1} />
            <text x={m.l - 8} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--text-3)">{compact(t)}</text>
          </g>
        ))}
        {keys.map((k, i) => (i % every === 0) && (
          <text key={k} x={cx(i)} y={H - 8} textAnchor="middle" fontSize={11} fill="var(--text-3)">{names[i]}</text>
        ))}
        {hp !== null && <rect x={cx(hp) - slot / 2} y={m.t} width={slot} height={ih} fill="var(--surface-2)" />}
        {keys.map((k, i) => {
          let at = 0
          const cut = totals[i] > top
          return (
            <g key={k}>
              {series.map((s) => {
                const x = v(s.key, i)
                if (x <= 0 || at >= top) { at += Math.max(0, x); return null }
                const from = at
                at += x
                return <rect key={s.key} x={cx(i) - bw / 2} y={y(at)} width={bw} height={Math.max(1, y(from) - y(at))}
                  rx={2} fill={s.color} stroke="var(--surface)" strokeWidth={1} />
              })}
              {cut && (
                <>
                  {/* 截断：靠上一道斜的底色缝，头上写这个月一共多少 */}
                  <line x1={cx(i) - bw / 2 - 2} x2={cx(i) + bw / 2 + 2} y1={y(top) + 12} y2={y(top) + 7} stroke="var(--surface)" strokeWidth={3} />
                  <text x={cx(i)} y={y(top) - 6} textAnchor="middle" fontSize={11} fontWeight={600} fill="var(--text)">{compact(totals[i])}</text>
                </>
              )}
            </g>
          )
        })}
        {keys.map((k, i) => (
          <rect key={k} x={cx(i) - slot / 2} y={m.t} width={slot} height={ih} fill="transparent"
            onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
        ))}
      </svg>
      {hp !== null && (
        <div className="tip" style={{ left: Math.max(0, Math.min(cx(hp) + 14, width - 200)), top: 30 }}>
          <div style={{ marginBottom: 4, fontWeight: 600 }}>{keys[hp]}</div>
          {series.filter((s) => v(s.key, hp)).map((s) => (
            <div className="row" key={s.key}>
              <span><span className="sq" style={{ width: 8, height: 8, background: s.color }} />{s.label}</span>
              <span>{money(v(s.key, hp), currency, 0)}</span>
            </div>
          ))}
          <div className="row" style={{ marginTop: 4, fontWeight: 600 }}><span>{props.totalLabel}</span><span>{money(totals[hp], currency, 0)}</span></div>
        </div>
      )}
    </div>
  )
}

// 一个账户折本位币的现值、投入、收益：外币按换汇的平均成本折（账户表里那样），没有平均成本的按现在的汇率；银行只看余额
export function accountWorth(a: any, base: string) {
  let value = 0
  let invested = 0
  for (const r of a.rows) {
    value += r.value_base
    if (a.kind === 'bank') continue
    if (r.in_base) invested += r.in_base.invested
    else if (r.currency === base) invested += r.invested
    else if (r.value) invested += r.invested * (r.value_base / r.value)
  }
  return { value, invested: a.kind === 'bank' ? value : invested }
}

// 每个账户一根横条，按现值从大到小：投入还在的那段是账户类型的蓝，赚的接一段绿，亏掉的那段红色斜线
export function AccountBars({ accounts, base }: { accounts: any[]; base: string }) {
  const list = accounts.filter((a) => !a.closed).map((a) => ({ a, ...accountWorth(a, base) }))
    .filter((x) => x.value > 0.5 || x.invested > 0.5).sort((x, y) => y.value - x.value)
  if (!list.length) return <div className="muted">还没有账户</div>
  const max = Math.max(...list.map((x) => Math.max(x.value, x.invested)))
  const w = (x: number) => `${(Math.max(0, x) / max) * 100}%`
  return (
    <div className="hbars">
      {list.map(({ a, value, invested }) => {
        const gain = value - invested
        const show = a.kind !== 'bank' && Math.abs(gain) >= 0.5
        return (
          <div key={a.id} className="hbar">
            <span className="name" title={`${a.name}（${ACCOUNT_KIND[a.kind]}）`}>{a.name}</span>
            <span className="track" title={show ? `投入 ${money(invested, base, 0)}，现值 ${money(value, base, 0)}` : `${money(value, base, 0)}`}>
              <span style={{ width: w(Math.min(value, invested)), background: KIND_COLOR[a.kind] }} />
              {show && gain > 0 && <span style={{ width: w(gain), background: 'var(--up-2)' }} />}
              {show && gain < 0 && <span className="lost" style={{ width: w(-gain) }} />}
            </span>
            <span className="val">{money(value, base, 0)}
              {show && <span className={cls(gain)}> {signed(gain, base, 0)}{invested > 0 && <span className="muted">（{pct((gain / invested) * 100)}）</span>}</span>}
            </span>
          </div>
        )
      })}
    </div>
  )
}
