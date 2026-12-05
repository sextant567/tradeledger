import { useState } from 'react'
import type { PageProps } from '../App'
import { api, useData } from '../api'
import { RateChart } from '../charts'
import { curName, md, pct, rate } from '../fmt'
import { Wait } from '../busy'
import { asOf, Info, PageHead, Pick } from '../ui'

// 图上画多久：天数，空的是全部
const SPANS: [string, number | null][] = [['3 个月', 92], ['半年', 183], ['1 年', 366], ['全部', null]]
// 最近一个价超过几天才写是哪天的（周末、假日用上一个交易日的，不算旧）
const STALE_DAYS = 4
// 走势那张卡片还没取到时空出来的高（加上卡片下面的间距），取到了下面「全部汇率」不往下跳
const TREND_H = 411

type Point = { date: string; rate: number; source: string }
type Series = { currency: string; quote: string; unit: number; points: Point[] }

// 方案第 9、12 节：汇率都从中国外汇交易中心取（10-28 定的）。从上到下：常用的几种现在的（12-05 从美元、港币两种加到八种，
// 日元按 100 日元）；它们的走势图（八种放不下分段按钮，币种在下拉里挑），图下面一行写这段时间的最高、最低、涨跌，每天的数
// 点开才列、在固定高的框里滚（10-28 改的：以前图下面直接列 60 天，要翻很久才到下面的全表）；外汇交易中心报的全部。
// 「刷新」马上取一次汇率和持仓的价格，后台本来每小时取；这次没取全当场写出来，不然点了和没点看着一样
export default function Rates({ s, reload }: PageProps) {
  // 每天的汇率另取（12-05 从整页的数里拆出来的：只有这个页签用）；记在 useData 里，换页签回来不用再等，刷新完 s 变了跟着再取
  const { data: series, err } = useData<Series[]>('/api/rates', s)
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
      if (r.market.errors.length) setFailed(`未取全：${r.market.errors.join('；')}`)
    } catch (e: any) {
      setFailed(e.message)
    }
    setFetching(false)
    await reload()
  }
  const refreshBtn = <button className="btn" onClick={fetchNow} disabled={fetching}>{fetching ? '加载中…' : '刷新'}</button>
  // 页头和出错的那一行：每种情况都画（还没取到走势、没有汇率、有走势）
  const failure = <>
    <PageHead title="汇率" sub={asOf(s)}>{refreshBtn}</PageHead>
    {failed && <div className="error" style={{ marginBottom: 'var(--gap)' }}>{failed}</div>}
  </>
  const old = (d: string | null) => d !== null && (Date.parse(s.today) - Date.parse(d)) / 86400000 > STALE_DAYS
  // 现在的汇率、外汇交易中心的全部都在整页的数里，不用等走势
  const nowTiles = (
    <div className="tiles">
      {s.rates_now.map((p: any) => (
        <div className="tile" key={p.currency}>
          <div className="label">{p.unit > 1 && `${p.unit} `}{curName(p.currency)}</div>
          <div className="value">{rate(p.rate * p.unit)} <small>{curName(p.quote)}</small></div>
          {old(p.date) && <div className="note">截至 {md(p.date)}</div>}
        </div>
      ))}
    </div>
  )
  const market = (s.rates_market ?? []).length > 0 && (
    <div className="card">
      <h2><span className="t">外汇交易中心全部汇率</span></h2>
      <div className="rate-grid">
        {s.rates_market.map((p: any) => (
          <div key={p.currency + p.quote}>
            <span>{p.unit > 1 && p.unit}{curName(p.currency)}/{curName(p.quote)}</span>
            <span className="num">{rate(p.rate * p.unit)}{old(p.date) && <small className="muted"> 截至 {md(p.date)}</small>}</span>
          </div>
        ))}
      </div>
    </div>
  )
  if (!series) return <>{failure}{nowTiles}{err ? <div className="error">{err}</div> : <Wait h={TREND_H} />}{market}</>
  const cur = series.find((p) => p.currency === key) ?? series[0]
  if (!cur) {
    return (
      <>
        {failure}
        <div className="card muted">暂无数据</div>
      </>
    )
  }
  const name = `${cur.unit} ${curName(cur.currency)}`
  // 日元按 100 日元画、列（库里存 1 日元的）
  const points = cur.unit > 1 ? cur.points.map((p) => ({ ...p, rate: p.rate * cur.unit })) : cur.points
  // 图上一打开画的那一段（最近一天往前 span 天）：最高、最低、头尾涨跌，每天的数也列这一段
  const tail = points[points.length - 1]
  const from = span ? new Date(Date.parse(tail.date) - span * 86400000).toISOString().slice(0, 10) : ''
  const shown = points.filter((p) => p.date >= from)
  const hi = shown.reduce((a, p) => (p.rate > a.rate ? p : a))
  const lo = shown.reduce((a, p) => (p.rate < a.rate ? p : a))
  const head = shown[0]
  const change = (tail.rate / head.rate - 1) * 100
  const day = (d: string) => (span ? md(d) : d)
  // 手里这种外币换汇的平均成本（「流水」的外币成本，按本位币算）：本位币是人民币时才和图上「合多少人民币」对得上
  const pool = s.base === 'CNY' ? s.fx_pools.find((p: any) => p.currency === cur.currency && p.qty > 0 && p.avg_cost) : null
  const mark = pool ? { value: pool.avg_cost * cur.unit, label: `平均成本 ${rate(pool.avg_cost * cur.unit)}` } : undefined
  return (
    <>
      {failure}
      {nowTiles}
      <div className="card">
        {/* 3 个月、半年、1 年是图的缩放，留在图的卡片里，不算页面的期间（docs/ui.md 第 8.2 节） */}
        <h2>
          <span className="t">走势</span>
          <span className="tools">
            <Pick size="xs" className="cur-pick" required label="币种" value={cur.currency} options={series.map((p): [string, string] => [p.currency, curName(p.currency)])} onChange={setKey} />
            <span className="seg">{SPANS.map(([label, d]) => <button key={label} className={d === span ? 'on' : ''} aria-pressed={d === span} onClick={() => setSpan(d)}>{label}</button>)}</span>
          </span>
        </h2>
        <div className="legend">
          <span>{name}折人民币</span>
          {mark && <Info>虚线为换汇的平均成本</Info>}
        </div>
        <RateChart key={`${cur.currency}-${span}`} points={points} label={name} unit="人民币" span={span} mark={mark} />
        <div className="rate-stats">
          <span className="nw"><span className="muted">最高</span> {rate(hi.rate)} <span className="muted">{day(hi.date)}</span></span>
          <span className="nw"><span className="muted">最低</span> {rate(lo.rate)} <span className="muted">{day(lo.date)}</span></span>
          <span className="nw"><span className="muted">区间涨跌</span> {change >= 0 ? '+' : ''}{pct(change)} <span className="muted">{rate(head.rate)} → {rate(tail.rate)}</span></span>
          <button className="btn small" aria-expanded={days} onClick={() => setDays(!days)}>{days ? '收起' : `每日数据（${shown.length} 天）`}</button>
        </div>
        {days && (
          <div className="day-list">
            <table>
              <thead><tr><th>日期</th><th className="num">{name}折人民币</th></tr></thead>
              <tbody>
                {[...shown].reverse().map((r) => <tr key={r.date}><td className="date">{r.date}</td><td className="num">{rate(r.rate)}</td></tr>)}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {market}
    </>
  )
}
