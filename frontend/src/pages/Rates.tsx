import { useState } from 'react'
import type { PageProps } from '../App'
import { RateChart } from '../charts'
import { BASES, curName, md, rate } from '../fmt'

// 图上画多久：天数，空的是全部
const SPANS: [string, number | null][] = [['3 个月', 92], ['半年', 183], ['1 年', 366], ['全部', null]]
// 最近一个价超过几天才写是哪天的（周末、假日用上一个交易日的，不算旧）
const STALE_DAYS = 4

type Pair = { currency: string; quote: string }
type Series = Pair & { points: { date: string; rate: number }[] }
const pairKey = (p: Pair) => p.currency + p.quote
// 按钮上的名字：对人民币的照银行牌价的习惯只写货币（美元、港币），别的写「美元兑港币」
const pairLabel = (p: Pair) => (p.quote === 'CNY' ? curName(p.currency) : `${curName(p.currency)}兑${curName(p.quote)}`)

// 方案第 9 节：最上面是常用的三个汇率（人民币、美元、港币两两之间），再是本位币和别的货币之间（10-25 从标题下面挪到这里）；
// 下面每一对每天的汇率（一张小图加表），都直接从 Yahoo 取
export default function Rates({ s }: PageProps) {
  const series: Series[] = s.rate_history
  const [key, setKey] = useState(series[0] ? pairKey(series[0]) : '')
  const [span, setSpan] = useState<number | null>(183)
  const [all, setAll] = useState(false)
  const cur = series.find((p) => pairKey(p) === key) ?? series[0]
  if (!cur) return <div className="card muted">还没取到汇率。服务开着时每小时从 Yahoo 取一次</div>
  const rows = [...cur.points].reverse()
  const shown = all ? rows : rows.slice(0, 60)
  const name = curName(cur.currency)
  const unit = curName(cur.quote)
  const others = series.some((p) => !BASES.includes(p.currency))
  const old = (d: string | null) => d !== null && (Date.parse(s.today) - Date.parse(d)) / 86400000 > STALE_DAYS
  // 手里这种外币换汇的平均成本（「流水」的外币成本，按本位币算）：图上是「合多少本位币」的才对得上
  const pool = cur.quote === s.base ? s.fx_pools.find((p: any) => p.currency === cur.currency && p.qty > 0 && p.avg_cost) : null
  const mark = pool ? { value: pool.avg_cost, label: `你的平均成本 ${rate(pool.avg_cost)}` } : undefined
  return (
    <>
      <div className="tiles">
        {s.rates_now.map((p: any) => (
          <div className="tile" key={pairKey(p)}>
            <div className="label">1 {curName(p.currency)}</div>
            <div className="value">{rate(p.rate)} <small>{curName(p.quote)}</small></div>
            {old(p.date) && <div className="note">{md(p.date)} 的，之后没取到</div>}
          </div>
        ))}
      </div>
      <div className="card">
        <h2 style={{ flexWrap: 'wrap' }}>
          <span className="seg">{series.map((p) => <button key={pairKey(p)} className={p === cur ? 'on' : ''} aria-pressed={p === cur} onClick={() => setKey(pairKey(p))}>{pairLabel(p)}</button>)}</span>
          <span className="seg">{SPANS.map(([label, d]) => <button key={label} className={d === span ? 'on' : ''} aria-pressed={d === span} onClick={() => setSpan(d)}>{label}</button>)}</span>
        </h2>
        <div className="legend">1 {name}合多少{unit}，每天的收盘价，从 Yahoo 取{mark && `；虚线是你换汇的平均成本，汇率在虚线上面，手里的${name}按现在的汇率算是赚的`}</div>
        <RateChart key={`${key}-${span}`} points={cur.points} label={`1 ${name}`} unit={unit} span={span} mark={mark} />
        <table style={{ marginTop: 12 }}>
          <thead><tr><th>日期</th><th className="num">1 {name}合{unit}</th></tr></thead>
          <tbody>
            {shown.map((r) => <tr key={r.date}><td>{r.date}</td><td className="num">{rate(r.rate)}</td></tr>)}
          </tbody>
        </table>
        {!all && rows.length > 60 && <button className="btn small" style={{ marginTop: 8 }} onClick={() => setAll(true)}>全部 {rows.length} 天</button>}
        <div className="hint" style={{ marginTop: 8 }}>
          {'从 2025-01-01 起每天的都存着。服务开着时每小时从 Yahoo 取一次，缺哪几天从日线补；取不到时用最近的一个，写明是哪天的。'}
          {'人民币、美元、港币两两之间都是直接取的汇率，不是自己算的'}
          {others && '；别的货币只取对人民币的，和美元、港币之间是用对人民币的相除算的'}
        </div>
      </div>
    </>
  )
}
