import { useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { RateChart } from '../charts'
import { byCurrency, num, todayBJ } from '../fmt'
import { ConfirmDialog, FormDialog, Tag } from '../ui'

// 方案第 9 节：每种货币每天的汇率（一张小图加表），手填过的标出来，能改
export default function Rates({ s, reload, open }: PageProps) {
  const currencies = Object.keys(s.rate_history).sort(byCurrency)
  const [cur, setCur] = useState(currencies[0] ?? 'USD')
  const [all, setAll] = useState(false)
  const hist: any[] = s.rate_history[cur] ?? []
  const rows = [...hist].reverse()
  const shown = all ? rows : rows.slice(0, 60)
  const setRate = (date?: string, cny?: number) => open(
    <FormDialog title={`手填 ${cur} 的汇率`} submitLabel="存" initial={{ date: date ?? todayBJ(), cny: cny ?? '' }}
      fields={[
        { key: 'date', label: '日期', type: 'date', required: true },
        { key: 'cny', label: `1 ${cur} 合多少人民币`, type: 'money', required: true, hint: '比如按银行的现汇买入价，或者报个税用的 12-31 中间价；手填的不再被 Yahoo 覆盖' },
      ]}
      onSubmit={(d) => api('PUT', `/api/rates/${cur}/${d.date}`, { cny: d.cny })} onDone={reload} onClose={() => open(null)} />,
  )
  const clear = (date: string) => open(
    <ConfirmDialog title="去掉手填" text={`去掉 ${date} 手填的 ${cur} 汇率？下次刷新时 Yahoo 补回来。`}
      onOk={() => api('DELETE', `/api/rates/${cur}/${date}`)} onDone={reload} onClose={() => open(null)} />,
  )
  if (!currencies.length) return <div className="card muted">还没用到外币。记了外币的账户、贷款或流水以后，从那天起每天自动取</div>
  return (
    <div className="card">
      <h2>
        <span className="seg">{currencies.map((c) => <button key={c} className={c === cur ? 'on' : ''} onClick={() => setCur(c)}>{c}</button>)}</span>
        <span className="tools"><button className="btn" onClick={() => setRate()}>手填一天</button></span>
      </h2>
      <div className="legend"><span>1 {cur} 合多少人民币，每天收盘（Yahoo {cur}CNY=X）</span>
        <span className="key"><svg width="10" height="10"><circle cx="5" cy="5" r="4" fill="var(--series-2)" /></svg>手填</span></div>
      <RateChart points={hist} currency={cur} />
      <table style={{ marginTop: 12 }}>
        <thead><tr><th>日期</th><th className="num">1 {cur}</th><th>来源</th><th /></tr></thead>
        <tbody>
          {shown.map((r) => (
            <tr key={r.date}>
              <td>{r.date}</td><td className="num">{num(r.cny, 6)}</td>
              <td>{r.source === 'manual' ? <Tag kind="warn">手填</Tag> : 'Yahoo'}</td>
              <td className="num">
                <button className="btn small" onClick={() => setRate(r.date, r.cny)}>改</button>
                {r.source === 'manual' && <> <button className="btn small" onClick={() => clear(r.date)}>去掉手填</button></>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {!all && rows.length > 60 && <button className="btn small" style={{ marginTop: 8 }} onClick={() => setAll(true)}>全部 {rows.length} 天</button>}
      <div className="hint" style={{ marginTop: 8 }}>缺哪几天打开页面时从 Yahoo 的日线补；取不到时用最近的一个，写明是哪天的</div>
    </div>
  )
}
