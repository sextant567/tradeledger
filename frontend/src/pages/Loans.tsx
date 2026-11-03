import { Fragment, useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { StackBars } from '../assetCharts'
import { debtColor } from '../charts'
import { del, edit, loanFields, payDialog, prepayDialog, quickPay } from '../forms'
import { curName, inBase, INTEREST_BASIS, LOAN_METHOD, md, money } from '../fmt'
import { ConfirmDialog, Tag } from '../ui'

const nextMonth = (k: string) => {
  const [y, m] = k.split('-').map(Number)
  return m === 12 ? `${y + 1}-01` : `${y}-${String(m + 1).padStart(2, '0')}`
}

// 以后每个月要还多少、每月底还剩多少本金：按还款计划，一笔贷款一种红；外币的按现在的汇率折本位币。
// 超过 5 年的按年画，不然柱子细得看不见
function LoanPlan({ s, active }: { s: any; active: any[] }) {
  const [show, setShow] = useState<'pay' | 'left'>('pay')
  const thisMonth = s.today.slice(0, 7)
  const future = (l: any) => l.schedule.filter((p: any) => p.due.slice(0, 7) >= thisMonth)
  const lastMonth = active.flatMap(future).map((p: any) => p.due.slice(0, 7)).sort().pop() ?? thisMonth
  const months: string[] = []
  for (let k = thisMonth; k <= lastMonth; k = nextMonth(k)) months.push(k)
  const byYear = months.length > 60
  const keys = byYear ? [...new Set(months.map((k) => k.slice(0, 4)))] : months
  const keyOf = (due: string) => (byYear ? due.slice(0, 4) : due.slice(0, 7))
  const endOf = (k: string) => (byYear ? `${k}-12-31` : `${k}-31`)
  const pay: Record<string, number[]> = {}
  const left: Record<string, number[]> = {}
  for (const l of active) {
    const f = l.remaining_base / l.remaining
    const ps = future(l)
    pay[l.id] = keys.map(() => 0)
    for (const p of ps) pay[l.id][keys.indexOf(keyOf(p.due))] += p.payment * f
    left[l.id] = keys.map((k) => {
      const done = ps.filter((p: any) => p.due <= endOf(k))
      return (done.length ? done[done.length - 1].remaining : l.remaining) * f
    })
  }
  const series = active.map((l, i) => ({ key: String(l.id), label: l.name, color: debtColor(i) }))
  const names = keys.map((k, i) => (byYear ? k : i === 0 ? '本月' : k.slice(2)))
  const unit = byYear ? '年' : '月'
  const foreign = active.some((l) => l.currency !== s.base)
  return (
    <div className="card">
      <h2>{show === 'pay' ? `以后每个${unit}要还多少` : `每${unit}底还剩多少本金`}
        <span className="tools">
          <span className="seg" role="group" aria-label="看什么">
            <button className={show === 'pay' ? 'on' : ''} aria-pressed={show === 'pay'} onClick={() => setShow('pay')}>要还多少</button>
            <button className={show === 'left' ? 'on' : ''} aria-pressed={show === 'left'} onClick={() => setShow('left')}>还剩多少</button>
          </span>
        </span>
      </h2>
      <StackBars keys={keys} names={names} series={series} values={show === 'pay' ? pay : left} currency={s.base}
        totalLabel={show === 'pay' ? `这个${unit}一共还` : '还剩合计'} clip={show === 'pay'}
        label={show === 'pay' ? `以后每个${unit}各笔贷款要还多少` : `每${unit}底各笔贷款还剩多少本金`} />
      <div className="hint">
        {show === 'pay' ? '按还款计划算，先息后本到期那个月连本金一起还，特别高的那根截断了、头上写着一共多少' : '按计划每期按时还，每个月底还剩多少本金'}
        {foreign ? `；外币贷款按现在的汇率折${curName(s.base)}` : ''}
      </div>
    </div>
  )
}

// 方案第 6 节：一笔一行，点开是还款计划和还款记录，在这里记提前还款。
// 币种看剩余本金前面的符号；有和本位币不一样的贷款才多一列折本位币。还清了的排最后
export default function Loans({ s, reload, open }: PageProps) {
  const [openId, setOpenId] = useState<number | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const acc = Object.fromEntries(s.accounts.map((a: any) => [a.id, a.name]))
  const B = inBase(s)
  const list = [...s.loans].sort((x: any, y: any) => Number(x.settled) - Number(y.settled))
  const foreign = s.loans.some((l: any) => l.currency !== s.base)
  const total = s.loans.reduce((a: number, l: any) => a + l.remaining_base, 0)
  const active = list.filter((l: any) => !l.settled && l.remaining > 0)
  return (
    <div className="stack">
      {active.length > 0 && <LoanPlan s={s} active={active} />}
      <div className="card">
        <h2>贷款
          <span className="tools"><button className="btn primary" onClick={() => edit(open, reload, '加一笔贷款', 'loans', loanFields(s), null, undefined, { currency: 'CNY', method: 'annuity', interest_basis: 'monthly' })}>加一笔贷款</button></span>
        </h2>
        {err && <div className="error">{err}</div>}
        {s.loans.length === 0 && <div className="muted">还没有贷款</div>}
        {s.loans.length > 0 && (
          <div className="scroll">
            <table>
              <thead>
                <tr><th>名称</th><th className="num">剩余本金</th>{foreign && <th className="num">折{curName(s.base)}</th>}<th className="num">年利率</th>
                  <th>方式</th><th className="num">下一期要还</th><th className="num">已还 / 共几期</th><th>哪个月还清</th></tr>
              </thead>
              <tbody>
                {list.map((l: any) => {
                  // 差在哪几期：没确认的、少还的分开写（多还的算提前还本，不用标）
                  const late = l.behind.filter((b: any) => !b.confirmed).length
                  const short = l.behind.filter((b: any) => b.confirmed && b.short > 0).length
                  return (
                    <Fragment key={l.id}>
                      <tr className={'click' + (openId === l.id ? ' open' : '') + (l.settled ? ' dim' : '')} onClick={() => setOpenId(openId === l.id ? null : l.id)}>
                        <td><span className="chev" />{l.name}{l.settled && <Tag kind="good">已还清</Tag>}
                          {!l.settled && late > 0 && <Tag kind="red">{late} 期没确认</Tag>}
                          {!l.settled && short > 0 && <Tag kind="warn">{short} 期少还</Tag>}</td>
                        <td className="num">{money(l.remaining, l.currency)}</td>
                        {foreign && <td className="num">{B(l.remaining_base)}</td>}
                        <td className="num">{Number(l.annual_rate_pct)}%</td>
                        <td>{LOAN_METHOD[l.method]}</td>
                        <td className="num">{l.next && !l.settled ? <><span className="muted">{md(l.next.due)}</span> {money(l.next.payment, l.currency)}</> : '—'}</td>
                        <td className="num">{l.confirmed_count} / {l.total_periods}</td>
                        <td>{l.payoff_due ? l.payoff_due.slice(0, 7) : '—'}</td>
                      </tr>
                      {openId === l.id && (
                        <tr className="detail"><td colSpan={foreign ? 8 : 7}><LoanDetail l={l} acc={acc} reload={reload} open={open} s={s} setErr={setErr} /></td></tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
              {s.loans.length > 1 && (
                <tfoot>
                  <tr className="total"><td>合计</td>
                    {foreign ? <><td /><td className="num">{B(total)}</td></> : <td className="num">{money(total, s.base)}</td>}
                    <td colSpan={5} /></tr>
                </tfoot>
              )}
            </table>
          </div>
        )}
      </div>
    </div>
  )
}

function LoanDetail({ l, acc, reload, open, s, setErr }: any) {
  const [y, m] = s.today.split('-').map(Number)
  const lastMonthEnd = new Date(Date.UTC(y, m - 1, 0)).toISOString().slice(0, 10)
  const late = l.schedule.filter((p: any) => !p.confirmed && p.due <= lastMonthEnd)
  const act = (f: () => Promise<void>) => f().catch((e: any) => setErr(e.message))
  return (
    <div>
      <div className="tools" style={{ marginBottom: 10 }}>
        <button className="btn" onClick={() => prepayDialog(open, reload, l)}>记提前还款</button>
        {late.length > 0 && (
          <button className="btn" onClick={() => open(
            <ConfirmDialog title="到上个月都按计划还了" okLabel="确认"
              text={`把第 ${late[0].period}–${late[late.length - 1].period} 期（${late.length} 期）都按计划的金额和日期记成已还？`}
              onOk={() => api('POST', `/api/loans/${l.id}/confirm-through`, { until: lastMonthEnd })} onDone={reload} onClose={() => open(null)} />,
          )}>到上个月都按计划还了</button>
        )}
        {/* 计息空着的是加这一项以前的贷款，按月 */}
        <button className="btn" onClick={() => edit(open, reload, `改 ${l.name}`, 'loans', loanFields(s), { ...l, interest_basis: l.interest_basis || 'monthly' })}>改这笔贷款</button>
        {/* 一项一项不折断，窄的时候在两项之间换行 */}
        <span className="muted">
          {[`借 ${money(Number(l.principal), l.currency)}`, l.disbursed_on && `${l.disbursed_on} 放款`, `${l.months} 期`,
            `第一期 ${l.first_due}`, l.matures_on && `${l.matures_on} 到期`, INTEREST_BASIS[l.interest_basis || 'monthly'],
            l.account_id && `从${acc[l.account_id]}扣`, l.contract_payment && `合同月供 ${money(Number(l.contract_payment), l.currency)}`,
            `利息合计 ${money(l.interest_total, l.currency)}`]
            .filter(Boolean).map((t, i) => <Fragment key={i}>{i > 0 && ' · '}<span className="nw">{t}</span></Fragment>)}
        </span>
      </div>
      {Math.abs(l.planned_remaining - l.remaining) > 0.005 && (
        <div className="hint" style={{ marginBottom: 8 }}>
          要是每期都按时还，现在该剩 {money(l.planned_remaining, l.currency)}；差在第 {l.behind.map((b: any) => b.period).join('、')} 期
        </div>
      )}
      {l.prepays.length > 0 && (
        <table style={{ marginBottom: 12 }}>
          <thead><tr><th>提前还款</th><th className="num">金额</th><th>之后怎么算</th><th className="num">之后剩</th><th /></tr></thead>
          <tbody>
            {l.prepays.map((p: any) => (
              <tr key={p.id}>
                <td>{p.paid_on}（第 {p.after_period} 期之后）</td>
                <td className="num">
                  {money(p.amount, l.currency)}
                  {p.interest > 0 && <span className="muted nw">（含利息 {money(p.interest, l.currency)}）</span>}
                </td>
                <td>{p.recalc === 'reduce' ? '减少月供' : '缩短期限'}</td>
                <td className="num">{money(p.remaining, l.currency)}</td>
                <td className="num"><button className="btn small" onClick={() => del(open, reload, 'loan_payments', p)}>删</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="scroll">
        <table>
          <thead><tr><th>期</th><th>应还日</th><th className="num">月供</th><th className="num">利息</th><th className="num">本金</th><th className="num">剩余</th><th>确认了没有</th><th /></tr></thead>
          <tbody>
            {l.schedule.map((p: any) => (
              <tr key={p.period} className={p.confirmed ? '' : p.due < s.today ? '' : 'dim'}>
                <td>{p.period}</td>
                <td>{p.due}</td>
                <td className="num">{money(p.payment, l.currency)}</td>
                <td className="num">{money(p.interest, l.currency)}</td>
                <td className="num">{money(p.principal, l.currency)}</td>
                <td className="num">{money(p.remaining, l.currency)}</td>
                <td>
                  {p.confirmed ? <>已还 {money(p.paid, l.currency)} <span className="muted">{md(p.paid_on)}</span></> :
                    p.due < s.today ? <Tag kind="red" solo>过了还没确认</Tag> : <span className="muted">—</span>}
                  {p.short > 0 && <Tag kind="warn">少还 {money(p.short, l.currency)}</Tag>}
                  {p.extra > 0 && <Tag>多还 {money(p.extra, l.currency)}，算提前还本</Tag>}
                </td>
                {/* 到期了没确认的「已还」是蓝的，一直在；还没到期的（点了问真正哪天还的）、确认过的「删」指到那一行才出来 */}
                <td className={'num' + (!p.confirmed && p.due <= s.today ? '' : ' on-hover')}>
                  {p.confirmed ? (
                    <button className="btn small" onClick={() => del(open, reload, 'loan_payments', { id: p.payment_id, version: p.payment_version })}>删</button>
                  ) : p.due <= s.today ? (
                    <>
                      <button className="btn small primary" onClick={() => act(() => quickPay(l.id, p.period, reload))}>已还</button>{' '}
                      <button className="btn small" onClick={() => payDialog(open, reload, l, p)}>金额不一样</button>
                    </>
                  ) : (
                    <button className="btn small" onClick={() => payDialog(open, reload, l, p)}>已还</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="hint" style={{ marginTop: 8 }}>
        {l.interest_basis === 'daily'
          ? '利息按天算：剩余本金 × 年利率 ÷ 360 × 这一期的天数，算到分。'
          : '利息按月利率算到分，最后一期把尾差一起还掉。' + (l.disbursed_on || l.matures_on ? '第一期从放款日起、最后一期到到期日不是正好一个月的，按实际天数算。' : '')}
        {'和银行的计划对不上时，在「改这笔贷款」里看看放款日、到期日和计息填对了没有。'}
      </div>
    </div>
  )
}
