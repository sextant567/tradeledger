// 各张表的对话框。加、改都用这里的字段，存的时候带版本，同一条在别处改过了不覆盖
import { ReactNode, useState } from 'react'
import { api, Row, save, Summary, remove } from './api'
import { ACCOUNT_KIND, FREQ, INTEREST_BASIS, LOAN_METHOD, md, money, REGION, REGION_CURRENCY, todayBJ, weekdayOf } from './fmt'
import { ConfirmDialog, Dialog, Field, FormDialog, institution, Tag, Vals } from './ui'

type Open = (el: ReactNode | null) => void

const opts = (o: Record<string, string>): [string, string][] => Object.entries(o)

// 常用的排前面（第 28 节）
export function accountOptions(s: Summary, withOutside = false): [string | number, string][] {
  const frequent = (a: Row) => (a.tags?.includes('frequent') ? 0 : 1)
  const list: [string | number, string][] = s.accounts
    .filter((a: Row) => !a.closed)
    .sort((x: Row, y: Row) => frequent(x) - frequent(y))
    .map((a: Row) => [a.id, a.name + (a.last4 ? ` ·${a.last4}` : '')])
  return withOutside ? [['', '外面'], ...list] : list
}

// 记法不用挑了（10-28）：任何账户都能填余额、记股票，银行里买的股票也一样记
export const accountFields: Field[] = [
  { key: 'institution', label: '机构', type: 'institution', full: true,
    hint: '挑一个，名称、地区、类型跟着填上（都还能改）；清单里没有的不挑，自己填',
    // 名称空着、或者还是上一个机构的叫法时换成新的；自己改过的名称不动
    fill: (i, v) => ({
      ...(!v.name || v.name === institution(v.institution)?.short ? { name: i.short } : {}),
      region: i.region, kind: i.kind,
    }) },
  { key: 'name', label: '名称', required: true, placeholder: '招行、汇丰港币、富途……' },
  { key: 'region', label: '地区', type: 'select', options: opts(REGION), required: true },
  { key: 'kind', label: '类型', type: 'select', options: opts(ACCOUNT_KIND), required: true,
    hint: '按机构定：香港的银行里也买股票的，还是银行' },
  { key: 'last4', label: '账号后四位', hint: '可以不填，只用来区分同一家的两个账户；不存完整账号' },
  { key: 'purpose', label: '用途', type: 'select', options: [['dca', '长期定投'], ['active', '主动交易']], hint: '「投资」页里分开比定投和主动；空着的按有没有定投计划定' },
  { key: 'tags', label: '标签', type: 'tags', hint: '常用和归档只能挑一个；扣还款、扣定投看贷款和定投的扣款账户，自动标' },
  { key: 'opened_on', label: '开户日期', type: 'date', hint: '可以不填：开始记账以前就有的账户填了，赚亏的年化从这天算' },
  { key: 'closed_on', label: '销户日期', type: 'date', hint: '那天以后不算进资产，账户表里照样写销户那天的数' },
  { key: 'note', label: '备注', type: 'note' },
]

export function loanFields(s: Summary): Field[] {
  return [
    { key: 'name', label: '名称', required: true, placeholder: '车贷、消费贷……' },
    { key: 'principal', label: '借款金额', type: 'money', required: true, unit: { key: 'currency', label: '币种', type: 'currency', required: true } },
    { key: 'annual_rate_pct', label: '年利率（%）', type: 'money', required: true, placeholder: '3.6' },
    { key: 'months', label: '期数（月）', type: 'int', required: true },
    { key: 'method', label: '还款方式', type: 'select', options: opts(LOAN_METHOD), required: true },
    { key: 'disbursed_on', label: '放款日', type: 'date', hint: '可以不填；离第一期不是正好一个月的，第一期利息按实际天数算' },
    { key: 'first_due', label: '第一期还款日', type: 'date', required: true, hint: '之后每月同一天，那个月没有这一天的按月底' },
    { key: 'matures_on', label: '到期日', type: 'date', hint: '可以不填；最后一期不在每月那一天的填合同上的到期日，最后一期按实际天数算利息' },
    { key: 'interest_basis', label: '计息', type: 'cards', required: true, options: opts(INTEREST_BASIS),
      notes: { monthly: '剩余本金 × 年利率 ÷ 12', daily: '剩余本金 × 年利率 ÷ 360 × 天数' },
      hint: '看银行的还款计划：31 天的月比 30 天的月利息多，就是按天' },
    { key: 'contract_payment', label: '合同月供', type: 'money', hint: '可以不填；填了按它算，和代码算的差几分钱时以合同为准',
      show: (v) => v.method === 'annuity' },
    { key: 'account_id', label: '扣款账户', type: 'select', numeric: true, options: accountOptions(s),
      hint: '借的钱放款那天进这里，还款从这里扣；不填的，借的钱当成进了没记的账户' },
    { key: 'settled_on', label: '结清日', type: 'date', hint: '银行那边已经结清的填上' },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

// 从哪到哪定了是什么（换汇、转账、跨境汇款……），放最前面；日期默认今天，放后面。
// 只有跨了地区的（跨境汇款）会在路上，才问到账日期
export function moveFields(s: Summary): Field[] {
  const acc = accountOptions(s, true)
  const region: Record<string, string> = Object.fromEntries(s.accounts.map((a: Row) => [a.id, a.region]))
  const remit = (v: Vals) => !!v.from_account && !!v.to_account && region[v.from_account] !== region[v.to_account]
  return [
    { key: 'from_account', label: '从', type: 'select', numeric: true, options: acc, required: false },
    { key: 'to_account', label: '到', type: 'select', numeric: true, options: acc, required: false },
    { key: 'from_amount', label: '付出', type: 'money', required: true,
      unit: { key: 'from_currency', label: '付出币种', type: 'currency', required: true } },
    { key: 'to_amount', label: '到账', type: 'money', required: true,
      hint: '中途扣掉的直接少写，差额自己算出来；到了以后收款行才扣的写全额，扣的写进费用',
      unit: { key: 'to_currency', label: '到账币种', type: 'currency', required: true } },
    { key: 'on_date', label: '日期', type: 'date', required: true, hint: '汇出或换汇那天' },
    { key: 'arrived_on', label: '到账日期', type: 'date', hint: '空着就是还在路上', show: remit },
    { key: 'fees', label: '另外付的费用', type: 'fees', hint: '收款行的从到账的账户扣，别的从付出的账户扣' },
    { key: 'income_name', label: '收入名目', suggest: incomeNames(s), placeholder: '工资、奖金……',
      hint: '有名目的算收入，每月对账按名目分开写；空着的是其他进来的，不算收入', show: (v) => !v.from_account && !v.is_opening },
    { key: 'is_opening', label: '期初（以前换过的外币，记一条大概的：付了多少人民币、现在有多少外币）', type: 'check', full: true },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

// what：填的叫现金还是余额（有股票的券商这类账户填的是现金，接口给的 cash_word）
export function balanceFields(what: string): Field[] {
  return [
    { key: 'on_date', label: '日期', type: 'date', required: true },
    { key: 'amount', label: what, type: 'money', required: true,
      unit: { key: 'currency', label: '币种', type: 'currency', required: true } },
    { key: 'is_opening', label: '期初（第一次记）', type: 'check',
      hint: '以前的流水没记全才勾；照对账单从开户记全了的不勾，填的数只用来对一下' },
    { key: 'opening_invested', label: '期初投入', type: 'money', show: (v) => v.is_opening,
      hint: '大概投进去多少；不填就当等于现在的余额（以前赚的不算）' },
  ]
}

// 改的时候每个交易日扣的和按月、按周扣的不能互相改（接口也拦）：频率只给同一类的
export function dcaFields(s: Summary, row?: Row | null): Field[] {
  const daily = row?.freq === 'daily'
  const later = daily ? '改了从下一个交易日起按新的记，已经记了的不变' : undefined
  return [
    { key: 'name', label: '买什么', required: true },
    { key: 'symbol', label: '代码', hint: '有代码的写代码' },
    { key: 'account_id', label: '定投账户', type: 'select', numeric: true, options: accountOptions(s), required: true },
    { key: 'from_account', label: '从哪扣', type: 'select', numeric: true, options: accountOptions(s, true), hint: later },
    { key: 'amount', label: '每期多少', type: 'money', required: true, unit: { key: 'currency', label: '币种', type: 'currency', required: true },
      hint: later && `${later}；某一天不一样在流水里改那一条` },
    { key: 'freq', label: '频率', type: 'select', options: opts(FREQ).filter(([k]) => !row || (k === 'daily') === daily), required: true,
      hint: row ? '每个交易日扣的和按月、按周扣的不能互相改，要换就结束这个再加一个'
        : '每个交易日：内地交易所开盘的日子扣，周末、放假不扣；到了日子自动记流水，不用点「已扣」' },
    { key: 'day', label: '哪天', type: 'int', required: true, hint: '每月几号（1–31）；每周、每两周写星期几（1 是周一）',
      show: (v) => v.freq !== 'daily' },
    { key: 'skip_us_holidays', label: '美股休市那天也不扣（投美股的基金，美国放假那天一般暂停申购）', type: 'check', full: true,
      show: (v) => v.freq === 'daily' },
    { key: 'start_on', label: '开始', type: 'date', required: true },
    { key: 'end_on', label: '结束', type: 'date' },
    { key: 'paused_on', label: '暂停（从哪天起）', type: 'date', hint: '恢复时清掉' },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

// 加或改一条
export function edit(open: Open, reload: () => Promise<void>, title: string, table: string, fields: Field[],
  row: Row | null, fixed?: Row, initial?: Row) {
  open(
    <FormDialog title={title} fields={fields} initial={row ?? initial} fixed={fixed}
      onSubmit={(d) => save(table, row, d)} onDone={reload} onClose={() => open(null)}
      side={row && (
        <button type="button" className="btn danger" onClick={() => del(open, reload, table, row)}>删掉这一条</button>
      )} />,
  )
}

// 净值从交易日志算的那条：记法定了、删不了；换了账户在这里改名称、机构、地区、类型，以前的数还算在这条上
export function editSync(open: Open, reload: () => Promise<void>, a: Row) {
  open(
    <FormDialog title="改账户" initial={a} fixed={{ method: 'journal' }}
      fields={accountFields.filter((f) => f.key !== 'method')
        .map((f) => (f.key === 'institution' ? { ...f, hint: '换了账户就挑新的，名称、地区、类型跟着填上' } : f))}
      onSubmit={(d) => save('accounts', a, d)} onDone={reload} onClose={() => open(null)} />,
  )
}

export function del(open: Open, reload: () => Promise<void>, table: string, row: Row) {
  open(
    <ConfirmDialog title="删掉" okLabel="删" text="删了以后在「修改记录」里还能放回去。"
      onOk={() => remove(table, row)} onDone={reload} onClose={() => open(null)} />,
  )
}

// 「已还」：按计划的金额和日期记一条；填了就按填的。还没到应还日就还了的日期默认今天，要记真正还的那天
export function payDialog(open: Open, reload: () => Promise<void>, loan: Row, p: Row) {
  const today = todayBJ()
  const early = p.due > today
  open(
    <FormDialog title={`${loan.name} 第 ${p.period} 期`} submitLabel="记下"
      initial={{ paid_on: early ? today : p.due, amount: p.payment }}
      fields={[
        { key: 'paid_on', label: '实际还款日', type: 'date', required: true,
          hint: early ? `还没到应还日 ${md(p.due)}，填真正还的那天；要到那天才扣的，等扣了再记` : undefined },
        { key: 'amount', label: '实际金额', type: 'money', required: true,
          hint: `计划 ${money(p.payment, loan.currency)}。少还的先抵利息；多还的算提前还本` },
        { key: 'principal', label: '其中本金', type: 'money',
          hint: '银行写了这一期还了多少本金就填上：本金照填的算，剩下的都是利息，利息差几块（提前还、贴息）不算少还多还' },
        { key: 'recalc', label: '多还的之后怎么算', type: 'select', options: [['shorten', '缩短期限（默认）'], ['reduce', '减少月供']] },
        { key: 'note', label: '备注', type: 'note' },
      ]}
      onSubmit={(d) => api('POST', `/api/loans/${loan.id ?? loan.loan_id}/confirm`, { ...d, period: p.period })}
      onDone={reload} onClose={() => open(null)} />,
  )
}

export function prepayDialog(open: Open, reload: () => Promise<void>, loan: Row) {
  open(
    <FormDialog title={`${loan.name}：提前还款`} submitLabel="记下" initial={{ paid_on: todayBJ(), recalc: 'shorten' }}
      fields={[
        { key: 'paid_on', label: '日期', type: 'date', required: true },
        { key: 'amount', label: '金额', type: 'money', required: true, hint: '扣了多少；下面没填本金的，全部算本金' },
        { key: 'principal', label: '其中本金', type: 'money', hint: '连利息一起付的，填其中本金多少，剩下的算利息' },
        { key: 'recalc', label: '之后怎么算', type: 'select', required: true,
          options: [['shorten', '缩短期限：月供不变，还清为止'], ['reduce', '减少月供：剩下的期数不变']] },
        { key: 'note', label: '备注', type: 'note' },
      ]}
      fixed={{ loan_id: loan.id, kind: 'prepay', period: null }}
      onSubmit={(d) => api('POST', '/api/loan_payments', d)} onDone={reload} onClose={() => open(null)} />,
  )
}

export async function quickPay(loanId: number, period: number, reload: () => Promise<void>) {
  await api('POST', `/api/loans/${loanId}/confirm`, { period })
  await reload()
}

export async function quickDca(planId: number, due: string, reload: () => Promise<void>) {
  await api('POST', `/api/dca_plans/${planId}/confirm`, { due })
  await reload()
}

// 每个交易日扣的定投：上个月和这个月每天扣了没有，没扣成的那天点「没扣」（流水删掉、以后不再记），点错了点「扣了」。
// 总览「这个月」里点开的只看这个月；还没到的日子折成一行，知道哪天要暂停的点开先标
export function dcaDaysDialog(open: Open, reload: () => Promise<void>, plan: Row, thisMonth = false) {
  open(<DcaDays plan={plan} reload={reload} thisMonth={thisMonth} close={() => open(null)} />)
}

function DcaDays({ plan, reload, thisMonth, close }: { plan: Row; reload: () => Promise<void>; thisMonth: boolean; close: () => void }) {
  const [days, setDays] = useState<Row[]>(plan.days)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [showLater, setShowLater] = useState(false)
  const today = todayBJ()
  const shown = thisMonth ? days.filter((d) => d.date.startsWith(today.slice(0, 7))) : days
  const months = [...new Set(shown.map((d) => d.date.slice(0, 7)))].sort().reverse()
  // 标了没扣的照常列出来，只折还没到、也没标的
  const later = (d: Row) => d.date > today && d.status !== 'skipped'
  const toggleLater = () => setShowLater(!showLater)

  const line = (d: Row, sub = false) => (
    <tr key={d.date} className={sub ? 'sub' : undefined}>
      <td>{md(d.date)} {weekdayOf(d.date)}</td>
      <td>{d.status === 'done' ? `扣了 ${money(d.amount, plan.currency)}`
        : d.status === 'skipped' ? <Tag kind="warn" solo>没扣</Tag>
        : <span className="muted">{d.date > today ? '还没到' : '还没记上'}</span>}</td>
      <td className="num"><button className="btn small" disabled={busy} onClick={() => toggle(d)}>{d.status === 'skipped' ? '扣了' : '没扣'}</button></td>
    </tr>
  )

  async function toggle(d: Row) {
    const skipped = d.status !== 'skipped'
    setBusy(true)
    setErr(null)
    try {
      await api('POST', `/api/dca_plans/${plan.id}/skip`, { due: d.date, skipped })
      setDays((ds) => ds.map((x) => (x.date === d.date ? { ...x, status: skipped ? 'skipped' : x.date <= today ? 'done' : 'later' } : x)))
      await reload()
    } catch (x: any) {
      setErr(x.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title={`${plan.name}：哪天没扣`} onClose={close}>
      <div className="hint">
        {`每个交易日自动记一笔 ${money(Number(plan.amount), plan.currency)}。卡里钱不够、基金暂停申购或者限购没扣成的那天点「没扣」，那天的流水删掉、以后不再记；点错了再点「扣了」。`}
        {'和基金 App 定投记录里的期数对一下，就知道有没有没扣成的。'}
      </div>
      {months.map((mo) => {
        const ds = shown.filter((d) => d.date.startsWith(mo)).reverse()
        const folded = ds.filter(later)
        return (
          <section key={mo} style={{ marginTop: 12 }}>
            <h4>{Number(mo.slice(5))} 月</h4>
            <table className="mini">
              <tbody>
                {folded.length > 0 && (
                  <tr className={'click' + (showLater ? ' open' : '')} onClick={toggleLater} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && toggleLater()}>
                    <td colSpan={3}><span className="chev" />还没到的 {folded.length} 天 <span className="muted nw">{md(folded[folded.length - 1].date)}{folded.length > 1 && ` 至 ${md(folded[0].date)}`}</span></td>
                  </tr>
                )}
                {showLater && folded.map((d) => line(d, true))}
                {ds.filter((d) => !later(d)).map((d) => line(d))}
              </tbody>
            </table>
          </section>
        )
      })}
      {months.length === 0 && <div className="muted" style={{ marginTop: 12 }}>这个月没有要扣的日子</div>}
      {err && <div className="error">{err}</div>}
      <div className="actions"><button type="button" className="btn primary" onClick={close}>好了</button></div>
    </Dialog>
  )
}

// 工资这类收入：到一次记一次税后到手的，存成一条从外面进来的流水，名目写工资、奖金……
export function incomeNames(s: Summary): string[] {
  const seen = new Set<string>()
  for (const m of s.moves) if (m.kind === 'deposit' && m.income_name) seen.add(m.income_name)
  return [...seen]
}

export function incomeDialog(open: Open, reload: () => Promise<void>, s: Summary, row: Row | null, onDate?: string) {
  // 新记的名目用记得最多的那个（一般是工资），账户、币种照它上一笔填，只用填金额
  const named: Row[] = s.moves.filter((m: Row) => m.kind === 'deposit' && m.income_name)
  const count = (n: string) => named.filter((m) => m.income_name === n).length
  const last = named.reduce((best: Row | undefined, m) => (!best || count(m.income_name) > count(best.income_name) ? m : best), undefined)
  // 打了「工资卡」的账户先给（第 28 节）
  const salary = s.accounts.find((a: Row) => !a.closed && a.tags?.includes('salary'))
  const initial = row ?? { on_date: onDate ?? todayBJ(), income_name: last?.income_name ?? '工资',
    to_account: salary?.id ?? last?.to_account,
    to_currency: (salary && last?.to_account !== salary.id ? REGION_CURRENCY[salary.region] : last?.to_currency) ?? 'CNY' }
  open(
    <FormDialog title={row ? '改一笔收入' : '记一笔收入'} initial={initial}
      fields={[
        { key: 'income_name', label: '名目', required: true, suggest: incomeNames(s), placeholder: '工资、奖金、房租收入……' },
        { key: 'on_date', label: '到账日期', type: 'date', required: true },
        { key: 'to_account', label: '进哪个账户', type: 'select', numeric: true, options: accountOptions(s), required: true },
        { key: 'to_amount', label: '到手多少', type: 'money', required: true, hint: '税后，到账户里的数',
          unit: { key: 'to_currency', label: '币种', type: 'currency', required: true } },
        { key: 'note', label: '备注', type: 'note' },
      ]}
      onSubmit={(d) => save('moves', row, { ...d, from_account: null, from_currency: d.to_currency, from_amount: d.to_amount,
        arrived_on: null, fees: [], is_opening: false, dca_plan_id: null, dca_due: null })}
      onDone={reload} onClose={() => open(null)}
      side={row && <button type="button" className="btn danger" onClick={() => del(open, reload, 'moves', row)}>删掉这一笔</button>} />,
  )
}
