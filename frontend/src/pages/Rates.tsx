import { useState } from 'react'
import type { PageProps } from '../App'
import { RateChart } from '../charts'
import { curName, md, rate } from '../fmt'

// 图上画多久：天数，空的是全部
const SPANS: [string, number | null][] = [['3 个月', 92], ['半年', 183], ['1 年', 366], ['全部', null]]
// 最近一个价超过几天才写是哪天的（周末、假日用上一个交易日的，不算旧）
const STALE_DAYS = 4

type Series = { currency: string; quote: string; points: { date: string; rate: number; source: string }[] }

// 方案第 9 节：只有两个汇率，1 美元、1 港币合多少人民币，都从中国外汇交易中心取（10-28 定的）。
// 最上面是现在的（10-25 从标题下面挪到这里），下面每一个每天的（一张小图加表）
export default function Rates({ s }: PageProps) {
  const series: Series[] = s.rate_history
  const [key, setKey] = useState(series[0]?.currency ?? '')
  const [span, setSpan] = useState<number | null>(183)
  const [all, setAll] = useState(false)
  const cur = series.find((p) => p.currency === key) ?? series[0]
  if (!cur) return <div className="card muted">还没取到汇率。服务开着时每小时从中国外汇交易中心取一次</div>
  const rows = [...cur.points].reverse()
  const shown = all ? rows : rows.slice(0, 60)
  const name = curName(cur.currency)
  const old = (d: string | null) => d !== null && (Date.parse(s.today) - Date.parse(d)) / 86400000 > STALE_DAYS
  // 从外汇交易中心取的是从哪天起；那以前存的是从 Yahoo 取的每天收盘价，留着没动
  const since = cur.points.find((p) => p.source === 'cfets')?.date
  const before = cur.points.some((p) => p.source !== 'cfets')
  // 手里这种外币换汇的平均成本（「流水」的外币成本，按本位币算）：本位币是人民币时才和图上「合多少人民币」对得上
  const pool = s.base === 'CNY' ? s.fx_pools.find((p: any) => p.currency === cur.currency && p.qty > 0 && p.avg_cost) : null
  const mark = pool ? { value: pool.avg_cost, label: `你的平均成本 ${rate(pool.avg_cost)}` } : undefined
  return (
    <>
      <div className="tiles">
        {s.rates_now.map((p: any) => (
          <div className="tile" key={p.currency}>
            <div className="label">1 {curName(p.currency)}</div>
            <div className="value">{rate(p.rate)} <small>{curName(p.quote)}</small></div>
            {old(p.date) && <div className="note">{md(p.date)} 的，之后没取到</div>}
          </div>
        ))}
      </div>
      <div className="card">
        <h2 style={{ flexWrap: 'wrap' }}>
          <span className="seg">{series.map((p) => <button key={p.currency} className={p === cur ? 'on' : ''} aria-pressed={p === cur} onClick={() => setKey(p.currency)}>{curName(p.currency)}</button>)}</span>
          <span className="seg">{SPANS.map(([label, d]) => <button key={label} className={d === span ? 'on' : ''} aria-pressed={d === span} onClick={() => setSpan(d)}>{label}</button>)}</span>
        </h2>
        <div className="legend">1 {name}合多少人民币{mark && `；虚线是你换汇的平均成本，汇率在虚线上面，手里的${name}按现在的汇率算是赚的`}</div>
        <RateChart key={`${cur.currency}-${span}`} points={cur.points} label={`1 ${name}`} unit="人民币" span={span} mark={mark} />
        <table style={{ marginTop: 12 }}>
          <thead><tr><th>日期</th><th className="num">1 {name}合人民币</th></tr></thead>
          <tbody>
            {shown.map((r) => <tr key={r.date}><td>{r.date}</td><td className="num">{rate(r.rate)}</td></tr>)}
          </tbody>
        </table>
        {!all && rows.length > 60 && <button className="btn small" style={{ marginTop: 8 }} onClick={() => setAll(true)}>全部 {rows.length} 天</button>}
        <div className="hint" style={{ marginTop: 8 }}>
          {'服务开着时每小时从中国外汇交易中心取一次，用它现在的买价和卖价的中间，一天存那天最后取到的；没取到的日子用之前最近的一个，写明是哪天的。'}
          {before && `${since ? `${since} 以前的` : '这些'}是从 Yahoo 取的每天收盘价，留着没动。`}
          本位币切成美元、港币时，美元和港币之间用这两个相除（1 美元合多少港币 = 美元 ÷ 港币），不另外取
        </div>
      </div>
      {(s.rates_market ?? []).length > 0 && (
        <div className="card">
          <h2>外汇交易中心报的全部汇率</h2>
          <div className="legend">写法和外汇交易中心一样：前面那种 1 个（日元是 100 个）合多少后面那种，用买价和卖价的中间。每小时取一次、每天存着，记了这些货币的账户和流水就按它折</div>
          <div className="rate-grid">
            {s.rates_market.map((p: any) => (
              <div key={p.currency + p.quote}>
                <span>{p.unit > 1 && p.unit}{curName(p.currency)}/{curName(p.quote)}</span>
                <span className="num">{rate(p.rate * p.unit)}{old(p.date) && <small className="muted"> {md(p.date)} 的</small>}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </>
  )
}
