import { useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { RateChart } from '../charts'
import { curName, md, pct, rate } from '../fmt'
import { Info, Loading } from '../ui'

// 图上画多久：天数，空的是全部
const SPANS: [string, number | null][] = [['3 个月', 92], ['半年', 183], ['1 年', 366], ['全部', null]]
// 最近一个价超过几天才写是哪天的（周末、假日用上一个交易日的，不算旧）
const STALE_DAYS = 4

type Point = { date: string; rate: number; source: string }
type Series = { currency: string; quote: string; points: Point[] }

// 方案第 9、12 节：汇率都从中国外汇交易中心取（10-28 定的）。从上到下：美元、港币现在的（10-25 从标题下面挪到这里）；
// 这两个的走势图，图下面一行写这段时间的最高、最低、涨跌，每天的数点开才列、在固定高的框里滚（10-28 改的：以前图下面
// 直接列 60 天，要翻很久才到下面的全表）；外汇交易中心报的全部；汇率从哪来写在图上面的 ⓘ 里。
// 「刷新」马上取一次汇率和持仓的价格，后台本来每小时取；这次没取全当场写出来，不然点了和没点看着一样
export default function Rates({ s, reload }: PageProps) {
  // 每天的汇率另取（12-05 从整页的数里拆出来的：只有这个页签用）；刷新完 s 变了跟着再取
  const [series, setSeries] = useState<Series[] | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => { api<Series[]>('GET', '/api/rates').then((x) => { setSeries(x); setErr(null) }, (e) => setErr(e.message)) }, [s])
  const [key, setKey] = useState('')
  const [span, setSpan] = useState<number | null>(183)
  const [days, setDays] = useState(false)
  const [fetching, setFetching] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)
  const fetchNow = async () => {
    setFetching(true)
    setFailed(null)
    try {
      const r = await api<{ market: { errors: string[] } }>('POST', '/api/refresh?force=true')
      if (r.market.errors.length) setFailed(`这次没取全，用的是上次的：${r.market.errors.join('；')}`)
    } catch (e: any) {
      setFailed(e.message)
    }
    setFetching(false)
    await reload()
  }
  const refreshBtn = <button className="btn small" onClick={fetchNow} disabled={fetching}>{fetching ? '取数中…' : '刷新'}</button>
  const failure = failed && <div className="error" style={{ marginBottom: 'var(--gap)' }}>{failed}</div>
  if (!series) return err ? <div className="error">{err}</div> : <Loading page />
  const cur = series.find((p) => p.currency === key) ?? series[0]
  if (!cur) {
    return (
      <>
        {failure}
        <div className="card tools"><span className="muted">还没取到汇率。服务开着时每小时从中国外汇交易中心取一次</span>{refreshBtn}</div>
      </>
    )
  }
  const name = curName(cur.currency)
  const old = (d: string | null) => d !== null && (Date.parse(s.today) - Date.parse(d)) / 86400000 > STALE_DAYS
  // 图上一打开画的那一段（最近一天往前 span 天）：最高、最低、头尾涨跌，每天的数也列这一段
  const tail = cur.points[cur.points.length - 1]
  const from = span ? new Date(Date.parse(tail.date) - span * 86400000).toISOString().slice(0, 10) : ''
  const shown = cur.points.filter((p) => p.date >= from)
  const hi = shown.reduce((a, p) => (p.rate > a.rate ? p : a))
  const lo = shown.reduce((a, p) => (p.rate < a.rate ? p : a))
  const head = shown[0]
  const change = (tail.rate / head.rate - 1) * 100
  const when = span ? `${SPANS.find(([, d]) => d === span)![0]}里` : `${head.date} 以来`
  const day = (d: string) => (span ? md(d) : d)
  // 手里这种外币换汇的平均成本（「流水」的外币成本，按本位币算）：本位币是人民币时才和图上「合多少人民币」对得上
  const pool = s.base === 'CNY' ? s.fx_pools.find((p: any) => p.currency === cur.currency && p.qty > 0 && p.avg_cost) : null
  const mark = pool ? { value: pool.avg_cost, label: `你的平均成本 ${rate(pool.avg_cost)}` } : undefined
  return (
    <>
      {failure}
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
        <h2>
          <span className="tools">
            <span className="seg">{series.map((p) => <button key={p.currency} className={p === cur ? 'on' : ''} aria-pressed={p === cur} onClick={() => setKey(p.currency)}>{curName(p.currency)}</button>)}</span>
            <span className="seg">{SPANS.map(([label, d]) => <button key={label} className={d === span ? 'on' : ''} aria-pressed={d === span} onClick={() => setSpan(d)}>{label}</button>)}</span>
          </span>
          {refreshBtn}
        </h2>
        <div className="legend">
          <span>1 {name}合多少人民币</span>
          {mark && <Info>虚线是你换汇的平均成本</Info>}
        </div>
        <RateChart key={`${cur.currency}-${span}`} points={cur.points} label={`1 ${name}`} unit="人民币" span={span} mark={mark} />
        <div className="rate-stats">
          <span className="nw"><span className="muted">最高</span> {rate(hi.rate)} <span className="muted">{day(hi.date)}</span></span>
          <span className="nw"><span className="muted">最低</span> {rate(lo.rate)} <span className="muted">{day(lo.date)}</span></span>
          <span>
            <span className="nw">{when}{name}{Math.abs(change) < 0.05 ? '差不多没变' : `${change > 0 ? '涨' : '跌'}了 ${pct(Math.abs(change))}`}</span>
            <span className="nw muted">（{rate(head.rate)} → {rate(tail.rate)}）</span>
          </span>
          <button className="btn small" aria-expanded={days} onClick={() => setDays(!days)}>{days ? '收起每天的数' : `每天的数（${shown.length} 天）`}</button>
        </div>
        {days && (
          <div className="day-list">
            <table>
              <thead><tr><th>日期</th><th className="num">1 {name}合人民币</th></tr></thead>
              <tbody>
                {[...shown].reverse().map((r) => <tr key={r.date}><td className="date">{r.date}</td><td className="num">{rate(r.rate)}</td></tr>)}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {(s.rates_market ?? []).length > 0 && (
        <div className="card">
          <h2><span className="t">外汇交易中心报的全部汇率</span></h2>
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
