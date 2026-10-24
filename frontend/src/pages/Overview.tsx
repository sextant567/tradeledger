import { useState } from 'react'
import type { PageProps } from '../App'
import { TrendChart } from '../charts'
import { payDialog, quickDca, quickPay } from '../forms'
import { cls, md, money, pct, signed, yuan } from '../fmt'
import { Tag } from '../ui'

const ICON: Record<string, string> = { red: '!', warn: '!', info: 'i' }

// 方案第 10 节：最上面一排、提醒、这个月、按币种和地区、走势
export default function Overview({ s, reload, open }: PageProps) {
  const t = s.top
  const [showFuture, setShowFuture] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const act = (f: () => Promise<void>) => f().catch((e) => setErr(e.message))
  const loanById = Object.fromEntries(s.loans.map((l: any) => [l.id, l]))

  return (
    <div>
      {s.alerts.length > 0 && (
        <ul className="alerts">
          {s.alerts.map((a: any, i: number) => (
            <li key={i} className={a.level}><span className="icon" aria-label={a.level}>{ICON[a.level]}</span><span>{a.text}</span></li>
          ))}
        </ul>
      )}

      <div className="tiles">
        <div className="tile hero">
          <div className="label">净资产</div>
          <div className="value">{yuan(t.net_worth)}</div>
          <div className="note">资产 − 负债，全部折人民币</div>
        </div>
        <div className="tile"><div className="label">负债合计</div><div className="value">{yuan(t.debt)}</div></div>
        <div className="tile">
          <div className="label">资产合计</div><div className="value">{yuan(t.assets)}</div>
          {t.in_transit > 0 && <div className="note">含在途 {yuan(t.in_transit)}</div>}
        </div>
        <div className="tile">
          <div className="label">这个月应还 / 已还</div>
          <div className="value">{yuan(t.month_due)}</div>
          <div className="note">已还 {yuan(t.month_paid)}</div>
        </div>
        <div className="tile">
          <div className="label">今年的汇兑盈亏</div>
          <div className={'value ' + cls(t.fx_realized_year)}>{signed(t.fx_realized_year, 'CNY', 0)}</div>
          <div className="note">已实现；还没换回的 {signed(t.fx_unrealized, 'CNY', 0)}</div>
        </div>
      </div>

      {err && <div className="error" style={{ marginBottom: 16 }}>{err}</div>}

      <div className="card">
        <h2>这个月</h2>
        {s.this_month.loans.length === 0 && s.this_month.dca.length === 0 && <div className="muted">这个月没有要还的款、要扣的定投</div>}
        {(s.this_month.loans.length > 0 || s.this_month.dca.length > 0) && (
          <div className="scroll">
            <table>
              <thead><tr><th>哪笔</th><th>应还 / 应扣日</th><th className="num">金额</th><th>确认了没有</th><th /></tr></thead>
              <tbody>
                {s.this_month.loans.map((r: any) => (
                  <tr key={`l${r.loan_id}-${r.period}`}>
                    <td>{r.name} <span className="muted">第 {r.period} 期</span></td>
                    <td>{r.due}{r.overdue && <Tag kind="red">过了还没确认</Tag>}</td>
                    <td className="num">{money(r.payment, r.currency)}</td>
                    <td>{r.confirmed ? <>已还 {money(r.paid, r.currency)}{r.short > 0 && <Tag kind="warn">少还 {money(r.short, r.currency)}</Tag>}</> : <span className="muted">没确认</span>}</td>
                    <td className="num">{!r.confirmed && (
                      <>
                        <button className="btn small primary" onClick={() => act(() => quickPay(r.loan_id, r.period, reload))}>已还</button>{' '}
                        <button className="btn small" onClick={() => payDialog(open, reload, loanById[r.loan_id], r)}>金额不一样</button>
                      </>
                    )}</td>
                  </tr>
                ))}
                {s.this_month.dca.map((r: any) => (
                  <tr key={`d${r.plan_id}-${r.due}`}>
                    <td>定投 {r.name}</td>
                    <td>{r.due}{r.overdue && <Tag kind="red">过了还没确认</Tag>}</td>
                    <td className="num">{money(r.amount, r.currency)}</td>
                    <td>{r.confirmed ? '已扣' : <span className="muted">没确认</span>}</td>
                    <td className="num">{!r.confirmed && <button className="btn small primary" onClick={() => act(() => quickDca(r.plan_id, r.due, reload))}>已扣</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
          <h2>按币种</h2>
          <div className="scroll">
            <table>
              <thead><tr><th>币种</th><th className="num">资产</th><th className="num">负债</th><th className="num">净额（折人民币）</th><th className="num">占资产</th><th className="num">汇率变 1%</th></tr></thead>
              <tbody>
                {s.by_currency.map((c: any) => (
                  <tr key={c.currency}>
                    <td>{c.currency}</td>
                    <td className="num">{money(c.assets, c.currency, 0)}</td>
                    <td className="num">{c.liabilities ? money(c.liabilities, c.currency, 0) : '—'}</td>
                    <td className="num">{yuan(c.net_cny)}</td>
                    <td className="num">{pct(c.pct_of_assets)}</td>
                    <td className="num">{c.per_1pct === null ? '—' : yuan(c.per_1pct)}</td>
                  </tr>
                ))}
                {s.usd_hkd && (
                  <tr>
                    <td>美元 + 港币<span className="muted">（折人民币）</span></td><td className="num">{yuan(s.usd_hkd.assets_cny)}</td><td className="num">{s.usd_hkd.liabilities_cny ? yuan(s.usd_hkd.liabilities_cny) : '—'}</td>
                    <td className="num">{yuan(s.usd_hkd.net_cny)}</td><td /><td className="num">{yuan(s.usd_hkd.per_1pct)}</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          {s.usd_hkd && (
            <div className="hint" style={{ marginTop: 8 }}>
              港币和美元挂钩，算汇率风险时合在一起看：美元、港币对人民币一起跌 5%，净资产少约 {yuan(s.usd_hkd.per_5pct)}。
            </div>
          )}
        </div>

      <div className="grid2">
        <div className="card">
          <h2>按地区</h2>
          <table>
            <tbody>
              {s.by_region.map((r: any) => (
                <tr key={r.region}><td>{r.name}</td><td className="num">{yuan(r.assets_cny)}</td><td className="num">{pct(r.pct)}</td></tr>
              ))}
              {s.schwab_share !== null && <tr><td>嘉信占资产合计</td><td /><td className="num">{pct(s.schwab_share)}</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="card">
          <h2>每月固定出去多少</h2>
          <table>
            <tbody>
              <tr><td>月供</td><td className="num">{yuan(s.monthly_out.loans)}</td></tr>
              <tr><td>定投</td><td className="num">{yuan(s.monthly_out.dca)}</td></tr>
              <tr><td><b>合计</b></td><td className="num"><b>{yuan(s.monthly_out.total)}</b></td></tr>
              <tr><td>现金够付几个月</td><td className="num">{s.cash.months === null ? '—' : s.cash.months.toFixed(1) + ' 个月'}</td></tr>
            </tbody>
          </table>
          <div className="hint">先息后本只算利息；到期那笔本金在提醒里单独写。现金 = 银行账户的余额 + 券商账户里的现金（{yuan(s.cash.cny)}）</div>
        </div>
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <h2>走势
          <span className="tools"><button className="btn small" onClick={() => setShowFuture((x) => !x)}>{showFuture ? '收起' : '以后每个月'}</button></span>
        </h2>
        <TrendChart points={s.trend} />
        {showFuture && (
          <div className="scroll" style={{ marginTop: 12 }}>
            <table>
              <thead><tr><th>月份</th><th className="num">月供</th><th className="num">定投</th><th className="num">合计</th><th className="num">月底的负债</th></tr></thead>
              <tbody>
                {s.future.map((r: any) => (
                  <tr key={r.month}>
                    <td>{r.month}</td><td className="num">{yuan(r.loan_payments)}</td><td className="num">{yuan(r.dca)}</td>
                    <td className="num">{yuan(r.loan_payments + r.dca)}</td><td className="num">{yuan(r.debt_end)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h2>今年的费用</h2>
        <table>
          <tbody>
            {Object.entries(s.fees_year.by_kind).map(([k, v]: any) => <tr key={k}><td>{k}</td><td className="num">{yuan(v)}</td></tr>)}
            <tr><td>中途扣掉的</td><td className="num">{yuan(s.fees_year.deducted_cny)}</td></tr>
            <tr><td>点差</td><td className="num">{yuan(s.fees_year.spread_cny)}</td></tr>
            <tr><td><b>一共</b></td><td className="num"><b>{yuan(s.fees_year.total_cny)}</b>{s.fees_year.pct !== null && <span className="muted">（占汇出金额 {pct(s.fees_year.pct, 2)}）</span>}</td></tr>
          </tbody>
        </table>
      </div>
      <div className="hint">折人民币用的汇率是哪天的：{Object.entries(s.rates_now).map(([c, v]: any) => v && `${c} ${md(v.date)}`).filter(Boolean).join('，') || '还没有'}</div>
    </div>
  )
}
