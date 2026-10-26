import { useState } from 'react'
import type { PageProps } from '../App'
import { RateChart } from '../charts'
import { byCurrency, curName, md, rate, ratePairs } from '../fmt'

// 图上画多久：天数，空的是全部
const SPANS: [string, number | null][] = [['3 个月', 92], ['半年', 183], ['1 年', 366], ['全部', null]]
// 最近一个价超过几天才写是哪天的（周末、假日用上一个交易日的，不算旧）
const STALE_DAYS = 4

// 方案第 9 节：最上面是本位币和别的货币现在的汇率（以前写在标题下面，10-25 挪到这里）；
// 下面每种货币每天的汇率（一张小图加表），都从 Yahoo 取
export default function Rates({ s }: PageProps) {
  const currencies = Object.keys(s.rate_history).sort(byCurrency)
  const [cur, setCur] = useState(currencies[0] ?? 'USD')
  const [span, setSpan] = useState<number | null>(183)
  const [all, setAll] = useState(false)
  const hist: any[] = s.rate_history[cur] ?? []
  const rows = [...hist].reverse()
  const shown = all ? rows : rows.slice(0, 60)
  const name = curName(cur)
  const old = (d: string | null) => d !== null && (Date.parse(s.today) - Date.parse(d)) / 86400000 > STALE_DAYS
  // 手里这种外币换汇的平均成本（「流水」的外币成本）；本位币是人民币时才和图上「合多少人民币」对得上
  const pool = s.base === 'CNY' ? s.fx_pools.find((p: any) => p.currency === cur && p.qty > 0 && p.avg_cost) : null
  const mark = pool ? { value: pool.avg_cost, label: `你的平均成本 ${rate(pool.avg_cost)}` } : undefined
  if (!currencies.length) return <div className="card muted">还没用到外币。记了外币的账户、贷款或流水以后，从那天起每天自动取</div>
  return (
    <>
      <div className="tiles">
        {ratePairs(s).map((p) => (
          <div className="tile" key={p.from + p.to}>
            <div className="label">1 {curName(p.from)}</div>
            <div className="value">{rate(p.rate)} <small>{curName(p.to)}</small></div>
            {old(p.date) && <div className="note">{md(p.date)} 的，之后没取到</div>}
          </div>
        ))}
      </div>
      <div className="card">
        <h2 style={{ flexWrap: 'wrap' }}>
          <span className="seg">{currencies.map((c) => <button key={c} className={c === cur ? 'on' : ''} aria-pressed={c === cur} onClick={() => setCur(c)}>{curName(c)}</button>)}</span>
          <span className="seg">{SPANS.map(([label, d]) => <button key={label} className={d === span ? 'on' : ''} aria-pressed={d === span} onClick={() => setSpan(d)}>{label}</button>)}</span>
        </h2>
        <div className="legend">1 {name}合多少人民币，每天的收盘价，从 Yahoo 取{mark && `；虚线是你换汇的平均成本，汇率在虚线上面，手里的${name}按现在的汇率算是赚的`}</div>
        <RateChart key={`${cur}-${span}`} points={hist} label={`1 ${name}`} span={span} mark={mark} />
        <table style={{ marginTop: 12 }}>
          <thead><tr><th>日期</th><th className="num">1 {name}合人民币</th></tr></thead>
          <tbody>
            {shown.map((r) => <tr key={r.date}><td>{r.date}</td><td className="num">{rate(r.cny)}</td></tr>)}
          </tbody>
        </table>
        {!all && rows.length > 60 && <button className="btn small" style={{ marginTop: 8 }} onClick={() => setAll(true)}>全部 {rows.length} 天</button>}
        <div className="hint" style={{ marginTop: 8 }}>
          {'从 2025-01-01 起每天的都存着。服务开着时每小时从 Yahoo 取一次，缺哪几天从日线补；取不到时用最近的一个，写明是哪天的。'}
          本位币切成美元、港币时，美元和港币之间用这里两种对人民币的汇率相除（1 美元合多少港币 = 美元 ÷ 港币），不另外取
        </div>
      </div>
    </>
  )
}
