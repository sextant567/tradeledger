// 各张表的对话框。加、改都用这里的字段，存的时候带版本，同一条在别处改过了不覆盖
import { ReactNode } from 'react'
import { api, Row, save, Summary, remove } from './api'
import { ACCOUNT_KIND, FREQ, INTEREST_BASIS, LOAN_METHOD, METHOD, money, REGION, todayBJ } from './fmt'
import { ConfirmDialog, Field, FormDialog, institution, Vals } from './ui'

type Open = (el: ReactNode | null) => void

const opts = (o: Record<string, string>): [string, string][] => Object.entries(o)

export function accountOptions(s: Summary, withOutside = false): [string | number, string][] {
  const list: [string | number, string][] = s.accounts
    .filter((a: Row) => !a.closed)
    .map((a: Row) => [a.id, a.name + (a.last4 ? ` ·${a.last4}` : '')])
  return withOutside ? [['', '外面'], ...list] : list
}

export const accountFields: Field[] = [
  { key: 'institution', label: '机构', type: 'institution', full: true,
    hint: '挑一个，名称、地区、类型、记法跟着填上（都还能改）；清单里没有的不挑，自己填',
    // 名称空着、或者还是上一个机构的叫法时换成新的；自己改过的名称不动
    fill: (i, v) => ({
      ...(!v.name || v.name === institution(v.institution)?.short ? { name: i.short } : {}),
      region: i.region, kind: i.kind, method: i.method,
    }) },
  { key: 'name', label: '名称', required: true, placeholder: '招行、汇丰港币、富途……' },
  { key: 'region', label: '地区', type: 'select', options: opts(REGION), required: true },
  { key: 'kind', label: '类型', type: 'select', options: opts(ACCOUNT_KIND), required: true },
  { key: 'last4', label: '账号后四位', hint: '可以不填，只用来区分同一家的两个账户；不存完整账号' },
  // 自动同步的那条建库就有，这里只挑这两种（改它用 editSync，没有这一项）
  { key: 'method', label: '记法', type: 'cards', required: true, options: opts(METHOD).filter(([k]) => k !== 'polaris'),
    notes: { holdings: '填代码和股数，价格每天自动取；股票、场内 ETF', balance: '一个月填一次余额；存款、理财、场外基金、保险' } },
  { key: 'closed_on', label: '关掉的日期', type: 'date', hint: '关掉的不再算，历史还在' },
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
    { key: 'account_id', label: '扣款账户', type: 'select', numeric: true, options: accountOptions(s) },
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
    { key: 'to_amount', label: '到账', type: 'money', required: true, hint: '中途扣掉的直接少写，差额自己算出来',
      unit: { key: 'to_currency', label: '到账币种', type: 'currency', required: true } },
    { key: 'on_date', label: '日期', type: 'date', required: true, hint: '汇出或换汇那天' },
    { key: 'arrived_on', label: '到账日期', type: 'date', hint: '空着就是还在路上', show: remit },
    { key: 'fees', label: '另外付的费用', type: 'fees' },
    { key: 'income_name', label: '收入名目', suggest: incomeNames(s), placeholder: '工资、奖金……',
      hint: '外面进来的是收入，每月对账按名目分开写；空着算「其他存入」', show: (v) => !v.from_account && !v.is_opening },
    { key: 'is_opening', label: '期初（以前换过的外币，记一条大概的：付了多少人民币、现在有多少外币）', type: 'check', full: true },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

export function balanceFields(method: string): Field[] {
  return [
    { key: 'on_date', label: '日期', type: 'date', required: true },
    { key: 'amount', label: method === 'holdings' ? '现金' : '余额', type: 'money', required: true,
      unit: { key: 'currency', label: '币种', type: 'currency', required: true } },
    { key: 'is_opening', label: '期初（第一次记）', type: 'check' },
    { key: 'opening_invested', label: '期初投入', type: 'money', show: (v) => v.is_opening,
      hint: '大概投进去多少；不填就当等于现在的余额（以前赚的不算）' },
  ]
}

export function dcaFields(s: Summary): Field[] {
  return [
    { key: 'name', label: '买什么', required: true },
    { key: 'symbol', label: '代码', hint: '有代码的写代码' },
    { key: 'account_id', label: '定投账户', type: 'select', numeric: true, options: accountOptions(s), required: true },
    { key: 'from_account', label: '从哪扣', type: 'select', numeric: true, options: accountOptions(s, true) },
    { key: 'amount', label: '每期多少', type: 'money', required: true, unit: { key: 'currency', label: '币种', type: 'currency', required: true } },
    { key: 'freq', label: '频率', type: 'select', options: opts(FREQ), required: true },
    { key: 'day', label: '哪天', type: 'int', required: true, hint: '每月几号（1–31）；每周、每两周写星期几（1 是周一）' },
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

// 自动同步（读 Polaris）的那条：记法定了、删不了；换了账户在这里改名称、机构、地区、类型，以前的数还算在这条上
export function editSync(open: Open, reload: () => Promise<void>, a: Row) {
  open(
    <FormDialog title="改自动同步的账户" initial={a} fixed={{ method: 'polaris' }}
      fields={accountFields.filter((f) => f.key !== 'method')
        .map((f) => (f.key === 'institution' ? { ...f, hint: 'Polaris 记的换了账户就挑新的，名称、地区、类型跟着填上' } : f))}
      onSubmit={(d) => save('accounts', a, d)} onDone={reload} onClose={() => open(null)} />,
  )
}

export function del(open: Open, reload: () => Promise<void>, table: string, row: Row) {
  open(
    <ConfirmDialog title="删掉" okLabel="删" text="删了以后在「修改记录」里还能放回去。"
      onOk={() => remove(table, row)} onDone={reload} onClose={() => open(null)} />,
  )
}

// 「已还」：按计划的金额和日期记一条；填了就按填的
export function payDialog(open: Open, reload: () => Promise<void>, loan: Row, p: Row) {
  open(
    <FormDialog title={`${loan.name} 第 ${p.period} 期`} submitLabel="记下"
      initial={{ paid_on: p.due, amount: p.payment }}
      fields={[
        { key: 'paid_on', label: '实际还款日', type: 'date', required: true },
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
  const initial = row ?? { on_date: onDate ?? todayBJ(), income_name: last?.income_name ?? '工资',
    to_account: last?.to_account, to_currency: last?.to_currency ?? 'CNY' }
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
