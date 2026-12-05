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
  return withOutside ? [['', '外部'], ...list] : list
}

// 记法不用挑了（10-28）：任何账户都能填余额、记股票，银行里买的股票也一样记
export const accountFields: Field[] = [
  { key: 'institution', label: '机构', type: 'institution', full: true,
    hint: '选择后自动填入名称、地区、类型（可修改）；清单中没有的直接填写名称',
    // 名称空着、或者还是上一个机构的叫法时换成新的；自己改过的名称不动
    fill: (i, v) => ({
      ...(!v.name || v.name === institution(v.institution)?.short ? { name: i.short } : {}),
      region: i.region, kind: i.kind,
    }) },
  { key: 'name', label: '名称', required: true, placeholder: '招行、汇丰港币、富途……' },
  { key: 'region', label: '地区', type: 'select', options: opts(REGION), required: true },
  { key: 'kind', label: '类型', type: 'select', options: opts(ACCOUNT_KIND), required: true,
    hint: '按机构定：在香港的银行买股票的仍选银行' },
  { key: 'last4', label: '账号后四位', hint: '选填，用于区分同一机构的多个账户；不存完整账号' },
  { key: 'purpose', label: '用途', type: 'select', options: [['dca', '长期定投'], ['active', '主动交易']], hint: '「投资」页分开比较长期定投和主动交易；不填按有无定投计划判断' },
  { key: 'tags', label: '标签', type: 'tags', hint: '常用、归档只能选一个；扣还款、扣定投按贷款和定投的扣款账户自动标记' },
  { key: 'opened_on', label: '开户日期', type: 'date', hint: '选填：记账前已开户的填写，年化收益率从这天起算' },
  { key: 'closed_on', label: '销户日期', type: 'date', hint: '此后不计入资产；账户表显示销户日的数' },
  { key: 'note', label: '备注', type: 'note' },
]

export function loanFields(s: Summary): Field[] {
  return [
    { key: 'name', label: '名称', required: true, placeholder: '车贷、消费贷……' },
    { key: 'principal', label: '借款金额', type: 'money', required: true, unit: { key: 'currency', label: '币种', type: 'currency', required: true } },
    { key: 'annual_rate_pct', label: '年利率（%）', type: 'money', required: true, placeholder: '3.6' },
    { key: 'months', label: '期数（月）', type: 'int', required: true },
    { key: 'method', label: '还款方式', type: 'select', options: opts(LOAN_METHOD), required: true },
    { key: 'disbursed_on', label: '放款日', type: 'date', hint: '选填；距第一期还款日不足或超过一个月的，第一期利息按实际天数计' },
    { key: 'first_due', label: '第一期还款日', type: 'date', required: true, hint: '之后每月同日；当月没有这一天的按月末' },
    { key: 'matures_on', label: '到期日', type: 'date', hint: '选填；最后一期不在每月还款日的，填合同到期日，最后一期利息按实际天数计' },
    { key: 'interest_basis', label: '计息方式', type: 'cards', required: true, options: opts(INTEREST_BASIS),
      notes: { monthly: '剩余本金 × 年利率 ÷ 12', daily: '剩余本金 × 年利率 ÷ 360 × 天数' },
      hint: '对照银行的还款计划：31 天的月份利息比 30 天的多，即按天计息' },
    { key: 'contract_payment', label: '合同月供', type: 'money', hint: '选填；与计算结果差几分钱时以合同为准',
      show: (v) => v.method === 'annuity' },
    { key: 'account_id', label: '扣款账户', type: 'select', numeric: true, options: accountOptions(s),
      hint: '放款当日入账、还款从此账户扣；不填的，放款视为进入未记录的账户' },
    { key: 'settled_on', label: '结清日', type: 'date', hint: '银行已结清的填写' },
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
    { key: 'from_account', label: '转出方', type: 'select', numeric: true, options: acc, required: false },
    { key: 'to_account', label: '转入方', type: 'select', numeric: true, options: acc, required: false },
    { key: 'from_amount', label: '付出', type: 'money', required: true,
      unit: { key: 'from_currency', label: '付出币种', type: 'currency', required: true } },
    { key: 'to_amount', label: '到账', type: 'money', required: true,
      hint: '填实际到账金额，中途扣费按差额计算；收款行入账后另扣的，填全额，扣费记入另付费用',
      unit: { key: 'to_currency', label: '到账币种', type: 'currency', required: true } },
    { key: 'on_date', label: '日期', type: 'date', required: true, hint: '汇出或换汇日' },
    { key: 'arrived_on', label: '到账日期', type: 'date', hint: '不填为在途', show: remit },
    { key: 'fees', label: '另付费用', type: 'fees', hint: '收款行费用从转入方扣，其余从转出方扣' },
    { key: 'income_name', label: '收入类别', suggest: incomeNames(s), placeholder: '工资、奖金……',
      hint: '填了计入收入，按类别分列；不填计入其他流入', show: (v) => !v.from_account && !v.is_opening },
    { key: 'is_opening', label: '期初（记账前换的外币：填大致付出的人民币和现有外币）', type: 'check', full: true },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

// what：填的叫现金还是余额（有股票的券商这类账户填的是现金，接口给的 cash_word）
export function balanceFields(what: string): Field[] {
  return [
    { key: 'on_date', label: '日期', type: 'date', required: true },
    { key: 'amount', label: what, type: 'money', required: true,
      unit: { key: 'currency', label: '币种', type: 'currency', required: true } },
    { key: 'is_opening', label: '期初（首次记账）', type: 'check',
      hint: '此前流水未记全时勾选；从开户起按对账单记全的不勾，余额仅用于核对' },
    { key: 'opening_invested', label: '期初投入', type: 'money', show: (v) => v.is_opening,
      hint: '不填按当日余额计，此前盈亏不计' },
  ]
}

// 改的时候每个交易日扣的和按月、按周扣的不能互相改（接口也拦）：频率只给同一类的
export function dcaFields(s: Summary, row?: Row | null): Field[] {
  const daily = row?.freq === 'daily'
  const later = daily ? '修改从下一个交易日起生效，已入账的不变' : undefined
  return [
    { key: 'name', label: '标的', required: true },
    { key: 'symbol', label: '代码' },
    { key: 'account_id', label: '定投账户', type: 'select', numeric: true, options: accountOptions(s), required: true },
    { key: 'from_account', label: '扣款账户', type: 'select', numeric: true, options: accountOptions(s, true), hint: later },
    { key: 'amount', label: '每期金额', type: 'money', required: true, unit: { key: 'currency', label: '币种', type: 'currency', required: true },
      hint: later && `${later}；单日金额不同的，在流水中编辑那一条` },
    { key: 'freq', label: '频率', type: 'select', options: opts(FREQ).filter(([k]) => !row || (k === 'daily') === daily), required: true,
      hint: row ? '每个交易日扣款与按月、按周扣款不能互换；需要换的，结束本计划后新增一个'
        : '每个交易日：A 股交易日扣款，自动入账，无需点「确认扣款」' },
    { key: 'day', label: '扣款日', type: 'int', required: true, hint: '每月：几号（1–31）；每周、每两周：星期几（1 为周一）',
      show: (v) => v.freq !== 'daily' },
    { key: 'skip_us_holidays', label: '美股休市日不扣款（投资美股的基金在美股休市日通常暂停申购）', type: 'check', full: true,
      show: (v) => v.freq === 'daily' },
    { key: 'start_on', label: '开始日期', type: 'date', required: true },
    { key: 'end_on', label: '结束日期', type: 'date' },
    { key: 'paused_on', label: '暂停日期', type: 'date', hint: '恢复时清除' },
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
        <button type="button" className="btn danger" onClick={() => del(open, reload, table, row)}>删除</button>
      )} />,
  )
}

// 净值从交易日志算的那条：记法定了、删不了；换了账户在这里改名称、机构、地区、类型，以前的数还算在这条上
export function editSync(open: Open, reload: () => Promise<void>, a: Row) {
  open(
    <FormDialog title="编辑账户" initial={a} fixed={{ method: 'journal' }}
      fields={accountFields.filter((f) => f.key !== 'method')
        .map((f) => (f.key === 'institution' ? { ...f, hint: '换了账户就选新的机构，名称、地区、类型自动填入' } : f))}
      onSubmit={(d) => save('accounts', a, d)} onDone={reload} onClose={() => open(null)} />,
  )
}

export function del(open: Open, reload: () => Promise<void>, table: string, row: Row) {
  open(
    <ConfirmDialog title="删除" okLabel="删除" text="删除后可在「修改记录」中还原。"
      onOk={() => remove(table, row)} onDone={reload} onClose={() => open(null)} />,
  )
}

// 「已还」：按计划的金额和日期记一条；填了就按填的。还没到应还日就还了的日期默认今天，要记真正还的那天
export function payDialog(open: Open, reload: () => Promise<void>, loan: Row, p: Row) {
  const today = todayBJ()
  const early = p.due > today
  open(
    <FormDialog title={`${loan.name} 第 ${p.period} 期`} submitLabel="保存"
      initial={{ paid_on: early ? today : p.due, amount: p.payment }}
      fields={[
        { key: 'paid_on', label: '实际还款日', type: 'date', required: true,
          hint: early ? `未到应还日 ${md(p.due)}，填实际还款日；到期才扣款的，扣款后再记` : undefined },
        { key: 'amount', label: '实际金额', type: 'money', required: true,
          hint: `计划 ${money(p.payment, loan.currency)}。部分还款先抵利息；超额部分计为提前还本` },
        { key: 'principal', label: '其中本金', type: 'money',
          hint: '银行列明本期本金的填写：本金按填写的计，其余为利息；利息差几元（提前还款、贴息）不算部分还款或超额还款' },
        { key: 'recalc', label: '超额还款后', type: 'select', options: [['shorten', '缩短期限（默认）'], ['reduce', '减少月供']] },
        { key: 'note', label: '备注', type: 'note' },
      ]}
      onSubmit={(d) => api('POST', `/api/loans/${loan.id ?? loan.loan_id}/confirm`, { ...d, period: p.period })}
      onDone={reload} onClose={() => open(null)} />,
  )
}

export function prepayDialog(open: Open, reload: () => Promise<void>, loan: Row) {
  open(
    <FormDialog title={`${loan.name}：提前还款`} submitLabel="保存" initial={{ paid_on: todayBJ(), recalc: 'shorten' }}
      fields={[
        { key: 'paid_on', label: '日期', type: 'date', required: true },
        { key: 'amount', label: '金额', type: 'money', required: true, hint: '扣款金额；未填本金的全部计为本金' },
        { key: 'principal', label: '其中本金', type: 'money', hint: '含利息的填其中本金，其余计为利息' },
        { key: 'recalc', label: '提前还款后', type: 'select', required: true,
          options: [['shorten', '缩短期限：月供不变'], ['reduce', '减少月供：剩余期数不变']] },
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
      <td>{d.status === 'done' ? `已扣款 ${money(d.amount, plan.currency)}`
        : d.status === 'skipped' ? <Tag kind="warn" solo>未扣款</Tag>
        : <span className="muted">{d.date > today ? '未到期' : '未入账'}</span>}</td>
      <td className="num"><button className="btn small" disabled={busy} onClick={() => toggle(d)}>{d.status === 'skipped' ? '标为已扣款' : '标为未扣款'}</button></td>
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
    <Dialog title={`${plan.name}：未扣款日`} onClose={close}>
      <div className="hint">
        {`每个交易日自动入账 ${money(Number(plan.amount), plan.currency)}。余额不足、基金暂停申购或限购未扣成的，点「标为未扣款」，删除当日流水且不再入账；点错的再点「标为已扣款」。`}
        {'可对照基金 App 定投记录的期数核对。'}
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
                    <td colSpan={3}><span className="chev" />未到期 {folded.length} 天 <span className="muted nw">{md(folded[folded.length - 1].date)}{folded.length > 1 && ` 至 ${md(folded[0].date)}`}</span></td>
                  </tr>
                )}
                {showLater && folded.map((d) => line(d, true))}
                {ds.filter((d) => !later(d)).map((d) => line(d))}
              </tbody>
            </table>
          </section>
        )
      })}
      {months.length === 0 && <div className="muted" style={{ marginTop: 12 }}>本月无扣款日</div>}
      {err && <div className="error">{err}</div>}
      <div className="actions"><button type="button" className="btn primary" onClick={close}>完成</button></div>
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
    <FormDialog title={row ? '编辑收入' : '记录收入'} initial={initial}
      fields={[
        { key: 'income_name', label: '收入类别', required: true, suggest: incomeNames(s), placeholder: '工资、奖金、房租收入……' },
        { key: 'on_date', label: '到账日期', type: 'date', required: true },
        { key: 'to_account', label: '入账账户', type: 'select', numeric: true, options: accountOptions(s), required: true },
        { key: 'to_amount', label: '金额', type: 'money', required: true, hint: '税后到账金额',
          unit: { key: 'to_currency', label: '币种', type: 'currency', required: true } },
        { key: 'note', label: '备注', type: 'note' },
      ]}
      onSubmit={(d) => save('moves', row, { ...d, from_account: null, from_currency: d.to_currency, from_amount: d.to_amount,
        arrived_on: null, fees: [], is_opening: false, dca_plan_id: null, dca_due: null })}
      onDone={reload} onClose={() => open(null)}
      side={row && <button type="button" className="btn danger" onClick={() => del(open, reload, 'moves', row)}>删除</button>} />,
  )
}
