// 各张表的对话框。加、改都用这里的字段，存的时候带版本，同一条在别处改过了不覆盖
import { ReactNode } from 'react'
import { api, Row, save, Summary, remove } from './api'
import { ACCOUNT_KIND, FREQ, LOAN_METHOD, METHOD, money, REGION, todayBJ } from './fmt'
import { ConfirmDialog, Field, FormDialog } from './ui'

type Open = (el: ReactNode | null) => void

const opts = (o: Record<string, string>): [string, string][] => Object.entries(o)

export function accountOptions(s: Summary, withOutside = false): [string | number, string][] {
  const list: [string | number, string][] = s.accounts
    .filter((a: Row) => !a.closed)
    .map((a: Row) => [a.id, a.name + (a.last4 ? ` ·${a.last4}` : '')])
  return withOutside ? [['', '外面'], ...list] : list
}

export const accountFields: Field[] = [
  { key: 'name', label: '名称', required: true, placeholder: '招行、汇丰港币、富途、嘉信……' },
  { key: 'region', label: '地区', type: 'select', options: opts(REGION), required: true },
  { key: 'kind', label: '类型', type: 'select', options: opts(ACCOUNT_KIND), required: true },
  { key: 'method', label: '记法', type: 'select', options: opts(METHOD), required: true,
    hint: '按持仓：填代码和股数，价格每天自动取；按余额：一个月填一次' },
  { key: 'last4', label: '账号后四位', hint: '可以不填，只用来区分同一家的两个账户；不存完整账号' },
  { key: 'closed_on', label: '关掉的日期', type: 'date', hint: '关掉的不再算，历史还在' },
  { key: 'note', label: '备注', type: 'note' },
]

export function loanFields(s: Summary): Field[] {
  return [
    { key: 'name', label: '名称', required: true, placeholder: '车贷、消费贷……' },
    { key: 'currency', label: '币种', type: 'currency', required: true },
    { key: 'principal', label: '借款金额', type: 'money', required: true },
    { key: 'annual_rate_pct', label: '年利率（%）', type: 'money', required: true, placeholder: '3.6' },
    { key: 'months', label: '期数（月）', type: 'int', required: true },
    { key: 'first_due', label: '第一期还款日', type: 'date', required: true, hint: '之后每月同一天，那个月没有这一天的按月底' },
    { key: 'method', label: '还款方式', type: 'select', options: opts(LOAN_METHOD), required: true },
    { key: 'contract_payment', label: '合同月供', type: 'money', hint: '可以不填；填了按它算，和代码算的差几分钱时以合同为准',
      show: (v) => v.method === 'annuity' },
    { key: 'account_id', label: '扣款账户', type: 'select', numeric: true, options: accountOptions(s) },
    { key: 'settled_on', label: '结清日', type: 'date', hint: '银行那边已经结清的填上' },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

export function moveFields(s: Summary): Field[] {
  const acc = accountOptions(s, true)
  return [
    { key: 'on_date', label: '日期', type: 'date', required: true, hint: '汇出或换汇那天' },
    { key: 'arrived_on', label: '到账日期', type: 'date', hint: '跨境汇款填到账那天；空着就是还在路上' },
    { key: 'from_account', label: '从', type: 'select', numeric: true, options: acc, required: false },
    { key: 'to_account', label: '到', type: 'select', numeric: true, options: acc, required: false },
    { key: 'from_currency', label: '付出币种', type: 'currency', required: true },
    { key: 'to_currency', label: '到账币种', type: 'currency', required: true },
    { key: 'from_amount', label: '付出金额', type: 'money', required: true },
    { key: 'to_amount', label: '到账金额', type: 'money', required: true, hint: '中途扣掉的直接少写，差额自己算出来' },
    { key: 'fees', label: '另外付的费用', type: 'fees' },
    { key: 'is_opening', label: '期初（以前换过的外币，记一条大概的：付了多少人民币、现在有多少外币）', type: 'check', full: true },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

export function balanceFields(method: string): Field[] {
  return [
    { key: 'currency', label: '币种', type: 'currency', required: true },
    { key: 'on_date', label: '日期', type: 'date', required: true },
    { key: 'amount', label: method === 'holdings' ? '现金' : '余额', type: 'money', required: true },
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
    { key: 'amount', label: '每期多少', type: 'money', required: true },
    { key: 'currency', label: '币种', type: 'currency', required: true },
    { key: 'freq', label: '频率', type: 'select', options: opts(FREQ), required: true },
    { key: 'day', label: '哪天', type: 'int', required: true, hint: '每月几号（1–31）；每周、每两周写星期几（1 是周一）' },
    { key: 'start_on', label: '开始', type: 'date', required: true },
    { key: 'end_on', label: '结束', type: 'date' },
    { key: 'paused_on', label: '暂停（从哪天起）', type: 'date', hint: '恢复时清掉' },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

export function foreignIncomeFields(s: Summary): Field[] {
  const foreign = s.accounts.filter((a: Row) => a.region !== 'cn').map((a: Row) => [a.id, a.name] as [number, string])
  return [
    { key: 'account_id', label: '境外账户', type: 'select', numeric: true, options: foreign, required: true },
    { key: 'year', label: '年份', type: 'int', required: true },
    { key: 'currency', label: '币种', type: 'currency', required: true },
    { key: 'realized', label: '已实现收益', type: 'money', hint: '亏了填负数' },
    { key: 'dividends', label: '股息', type: 'money', hint: '存款利息也填这里，个税里是同一类' },
    { key: 'tax_withheld', label: '境外已经扣的税', type: 'money' },
    { key: 'source', label: '来源', full: true, placeholder: '手填，或者哪个文件第几页' },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

// 加或改一条
export function edit(open: Open, reload: () => Promise<void>, title: string, table: string, fields: Field[],
  row: Row | null, fixed?: Row, initial?: Row) {
  open(
    <FormDialog title={title} fields={fields} initial={row ?? initial} fixed={fixed}
      onSubmit={(d) => save(table, row, d)} onDone={reload} onClose={() => open(null)}
      extra={row && (
        <button type="button" className="btn danger small" onClick={() => del(open, reload, table, row)}>删掉这一条</button>
      )} />,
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
        { key: 'amount', label: '金额', type: 'money', required: true, hint: '全部算本金，当期利息照计划另付' },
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
