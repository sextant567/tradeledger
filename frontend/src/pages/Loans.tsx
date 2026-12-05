import { Fragment, useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { StackBars } from '../assetCharts'
import { debtColor } from '../charts'
import { del, edit, loanFields, payDialog, prepayDialog, quickPay } from '../forms'
import { curName, inBase, INTEREST_BASIS, LOAN_METHOD, md, money, pct } from '../fmt'
import { asOf, ConfirmDialog, PageHead, Tag } from '../ui'

const nextMonth = (k: string) => {
  const [y, m] = k.split('-').map(Number)
  return m === 12 ? `${y + 1}-01` : `${y}-${String(m + 1).padStart(2, '0')}`
}

// 以后每个月要还多少、每月底还剩多少本金：按还款计划，一笔贷款一档石板灰；外币的按现在的汇率折本位币。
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
  const title = show === 'pay' ? (byYear ? '未来每年还款额' : '未来月供') : `${unit}末剩余本金`
  return (
    <div className="card">
      <h2>
        <span className="t">{title}</span>
        <span className="tools">
          <span className="seg" role="group" aria-label="指标">
            <button className={show === 'pay' ? 'on' : ''} aria-pressed={show === 'pay'} onClick={() => setShow('pay')}>{byYear ? '还款额' : '月供'}</button>
            <button className={show === 'left' ? 'on' : ''} aria-pressed={show === 'left'} onClick={() => setShow('left')}>剩余本金</button>
          </span>
        </span>
      </h2>
      <StackBars keys={keys} names={names} series={series} values={show === 'pay' ? pay : left} currency={s.base}
        totalLabel={show === 'pay' ? `当${unit}还款合计` : '剩余本金合计'} clip={show === 'pay'}
        label={show === 'pay' ? `各笔贷款未来每${unit}还款额` : `各笔贷款${unit}末剩余本金`} />
    </div>
  )
}

// 方案第 6 节，docs/ui.md 第 8.3 节：指标行（负债合计、本月应还、平均年利率、年利息，12-05 从总览的负债卡挪来），
// 下面先是表、再是未来月供的图。一笔一行，点开是还款计划和还款记录，在这里记提前还款。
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
  const t = s.top
  return (
    <div className="stack">
      <PageHead title="贷款" sub={asOf(s)}>
        <button className="btn primary" onClick={() => edit(open, reload, '新增贷款', 'loans', loanFields(s), null, undefined, { currency: 'CNY', method: 'annuity', interest_basis: 'monthly' })}>新增贷款</button>
      </PageHead>
      <div className="tiles">
        {/* 四张并列，不放大（12-05）；年利息换成剩余利息：年利息是负债合计 × 平均年利率，乘得出来 */}
        <div className="tile"><div className="label">负债合计</div><div className="value">{B(t.debt)}</div>
          {t.debt > 0 && t.assets > 0 && <div className="note">资产负债率 {pct((t.debt / t.assets) * 100)}</div>}</div>
        <div className="tile"><div className="label">本月应还</div><div className="value">{B(t.month_due)}</div>
          {t.month_due > 0 && <div className="note">已还 {B(t.month_paid)}</div>}</div>
        <div className="tile"><div className="label">平均年利率</div><div className="value">{pct(t.debt_rate, 2)}</div></div>
        <div className="tile"><div className="label">剩余利息</div><div className="value">{t.debt > 0 ? B(t.debt_interest_left) : '—'}</div>
          {t.debt_payoff && <div className="note">最晚结清 {t.debt_payoff.slice(0, 7)}</div>}</div>
      </div>
      <div className="card">
        <h2><span className="t">贷款</span></h2>
        {err && <div className="error">{err}</div>}
        {s.loans.length === 0 && <div className="muted">暂无贷款</div>}
        {s.loans.length > 0 && (
          <div className="scroll">
            <table>
              <thead>
                <tr><th>名称</th><th className="num">剩余本金</th>{foreign && <th className="num">折{curName(s.base)}</th>}<th className="num">年利率</th>
                  <th>还款方式</th><th>下期还款日</th><th className="num">下期应还</th><th className="num">已还期数</th><th>结清月份</th></tr>
              </thead>
              <tbody>
                {list.map((l: any) => {
                  // 差在哪几期：没确认的、少还的分开写（多还的算提前还本，不用标）。没确认的写待确认、不上色：账本只知道没确认，不知道没还（docs/ui.md 第 13 节）
                  const late = l.behind.filter((b: any) => !b.confirmed).length
                  const short = l.behind.filter((b: any) => b.confirmed && b.short > 0).length
                  return (
                    <Fragment key={l.id}>
                      <tr className={'click' + (openId === l.id ? ' open' : '') + (l.settled ? ' dim' : '')} onClick={() => setOpenId(openId === l.id ? null : l.id)}>
                        <td><span className="chev" />{l.name}{l.settled && <Tag kind="done">已结清</Tag>}
                          {!l.settled && late > 0 && <Tag>待确认 {late} 期</Tag>}
                          {!l.settled && short > 0 && <Tag kind="warn">部分还款 {short} 期</Tag>}</td>
                        <td className="num">{money(l.remaining, l.currency)}</td>
                        {foreign && <td className="num">{l.currency === s.base ? '' : B(l.remaining_base)}</td>}
                        <td className="num">{pct(Number(l.annual_rate_pct), 2)}</td>
                        <td>{LOAN_METHOD[l.method]}</td>
                        <td className="date">{l.next && !l.settled ? l.next.due : ''}</td>
                        <td className="num">{l.next && !l.settled ? money(l.next.payment, l.currency) : ''}</td>
                        <td className="num">{l.confirmed_count} / {l.total_periods}</td>
                        <td className="date">{l.payoff_due ? l.payoff_due.slice(0, 7) : '—'}</td>
                      </tr>
                      {openId === l.id && (
                        <tr className="detail"><td colSpan={foreign ? 9 : 8}><LoanDetail l={l} acc={acc} reload={reload} open={open} s={s} setErr={setErr} /></td></tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
              {s.loans.length > 1 && (
                <tfoot>
                  <tr className="total"><td>合计</td>
                    {foreign ? <><td /><td className="num">{B(total)}</td></> : <td className="num">{money(total, s.base)}</td>}
                    <td colSpan={6} /></tr>
                </tfoot>
              )}
            </table>
          </div>
        )}
      </div>
      {active.length > 0 && <LoanPlan s={s} active={active} />}
    </div>
  )
}

function LoanDetail({ l, acc, reload, open, s, setErr }: any) {
  const [y, m] = s.today.split('-').map(Number)
  const lastMonthEnd = new Date(Date.UTC(y, m - 1, 0)).toISOString().slice(0, 10)
  const late = l.schedule.filter((p: any) => !p.confirmed && p.due <= lastMonthEnd)
  const act = (f: () => Promise<void>) => f().catch((e: any) => setErr(e.message))
  return (
    <div className="detail-body">
      <div className="tools">
        <button className="btn" onClick={() => prepayDialog(open, reload, l)}>提前还款</button>
        {late.length > 0 && (
          <button className="btn" onClick={() => open(
            <ConfirmDialog title="批量确认至上月" okLabel="确认"
              text={`第 ${late[0].period}–${late[late.length - 1].period} 期按计划确认为已还？`}
              onOk={() => api('POST', `/api/loans/${l.id}/confirm-through`, { until: lastMonthEnd })} onDone={reload} onClose={() => open(null)} />,
          )}>批量确认至上月</button>
        )}
        {/* 计息空着的是加这一项以前的贷款，按月 */}
        <button className="btn" onClick={() => edit(open, reload, `编辑贷款：${l.name}`, 'loans', loanFields(s), { ...l, interest_basis: l.interest_basis || 'monthly' })}>编辑贷款</button>
      </div>
      <div className="hint">
        {/* 一项一项不折断，窄的时候在两项之间换行 */}
        {[`贷款金额 ${money(Number(l.principal), l.currency)}`, l.disbursed_on && `${l.disbursed_on} 放款`, `${l.months} 期`,
          `首期还款日 ${l.first_due}`, l.matures_on && `${l.matures_on} 到期`, INTEREST_BASIS[l.interest_basis || 'monthly'],
          l.account_id && `扣款账户 ${acc[l.account_id]}`, l.contract_payment && `合同月供 ${money(Number(l.contract_payment), l.currency)}`,
          `利息合计 ${money(l.interest_total, l.currency)}`]
          .filter(Boolean).map((t, i) => <Fragment key={i}>{i > 0 && ' · '}<span className="nw">{t}</span></Fragment>)}
        {Math.abs(l.planned_remaining - l.remaining) > 0.005 && (
          <div>按计划应剩本金 {money(l.planned_remaining, l.currency)}；差异在第 {l.behind.map((b: any) => b.period).join('、')} 期</div>
        )}
      </div>
      {l.prepays.length > 0 && (
        <div className="scroll"><table>
          <thead><tr><th>提前还款</th><th className="num">金额</th><th>调整方式</th><th className="num">剩余本金</th><th /></tr></thead>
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
                <td className="num"><button className="btn small" onClick={() => del(open, reload, 'loan_payments', p)}>删除</button></td>
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
      <div className="scroll">
        <table>
          <thead><tr><th>期</th><th>应还日</th><th className="num">月供</th><th className="num">利息</th><th className="num">本金</th><th className="num">剩余本金</th><th>状态</th><th /></tr></thead>
          <tbody>
            {l.schedule.map((p: any) => (
              <tr key={p.period} className={p.confirmed ? '' : p.due < s.today ? '' : 'dim'}>
                <td>{p.period}</td>
                <td className="date">{p.due}</td>
                <td className="num">{money(p.payment, l.currency)}</td>
                <td className="num">{money(p.interest, l.currency)}</td>
                <td className="num">{money(p.principal, l.currency)}</td>
                <td className="num">{money(p.remaining, l.currency)}</td>
                <td>
                  {p.confirmed ? <>已还 {money(p.paid, l.currency)} <span className="muted">{md(p.paid_on)}</span></> :
                    p.due < s.today ? <Tag solo>待确认</Tag> : <span className="muted">—</span>}
                  {p.short > 0 && <Tag kind="warn">部分还款，未还 {money(p.short, l.currency)}</Tag>}
                  {p.extra > 0 && <Tag>超额还款 {money(p.extra, l.currency)}</Tag>}
                </td>
                {/* 到期了没确认的「已还」是蓝的，一直在；还没到期的（点了问真正哪天还的）、确认过的「删」指到那一行才出来 */}
                <td className={'num' + (!p.confirmed && p.due <= s.today ? '' : ' on-hover')}>
                  {p.confirmed ? (
                    <button className="btn small" onClick={() => del(open, reload, 'loan_payments', { id: p.payment_id, version: p.payment_version })}>删除</button>
                  ) : p.due <= s.today ? (
                    <>
                      <button className="btn small primary" onClick={() => act(() => quickPay(l.id, p.period, reload))}>确认还款</button>{' '}
                      <button className="btn small" onClick={() => payDialog(open, reload, l, p)}>按实际金额</button>
                    </>
                  ) : (
                    <button className="btn small" onClick={() => payDialog(open, reload, l, p)}>确认还款</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
