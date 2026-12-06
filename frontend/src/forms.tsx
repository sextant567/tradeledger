// 各张表的对话框。加、改都用这里的字段，存的时候带版本，同一条在别处改过了不覆盖
import { Fragment, ReactNode, useState } from 'react'
import { api, Row, save, Summary, remove } from './api'
import { ACCOUNT_KIND, cls, FREQ, INTEREST_BASIS, LOAN_METHOD, md, money, rate, REGION, REGION_CURRENCY, signed, todayBJ, units, weekdayOf } from './fmt'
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
    // 名称空着、或者还是上一个机构的叫法时换成新的；自己改过的名称不动
    fill: (i, v) => ({
      ...(!v.name || v.name === institution(v.institution)?.short ? { name: i.short } : {}),
      region: i.region, kind: i.kind,
    }) },
  { key: 'name', label: '名称', required: true, placeholder: '招行、汇丰港币、富途……' },
  { key: 'region', label: '地区', type: 'select', options: opts(REGION), required: true },
  { key: 'kind', label: '类型', type: 'select', options: opts(ACCOUNT_KIND), required: true },
  { key: 'last4', label: '账号后四位' },
  { key: 'tags', label: '标签', type: 'tags' },
  { key: 'opened_on', label: '开户日期', type: 'date' },
  { key: 'closed_on', label: '销户日期', type: 'date' },
  { key: 'note', label: '备注', type: 'note' },
]

export function loanFields(s: Summary): Field[] {
  return [
    { key: 'name', label: '名称', required: true, placeholder: '车贷、消费贷……' },
    { key: 'principal', label: '借款金额', type: 'money', required: true, unit: { key: 'currency', label: '币种', type: 'currency', required: true } },
    { key: 'annual_rate_pct', label: '年利率（%）', type: 'money', required: true, placeholder: '3.6' },
    { key: 'months', label: '期数（月）', type: 'int', required: true },
    { key: 'method', label: '还款方式', type: 'select', options: opts(LOAN_METHOD), required: true },
    { key: 'disbursed_on', label: '放款日', type: 'date' },
    { key: 'first_due', label: '第一期还款日', type: 'date', required: true },
    { key: 'matures_on', label: '到期日', type: 'date' },
    { key: 'interest_basis', label: '计息方式', type: 'cards', required: true, options: opts(INTEREST_BASIS),
      notes: { monthly: '剩余本金 × 年利率 ÷ 12', daily: '剩余本金 × 年利率 ÷ 360 × 天数' } },
    { key: 'contract_payment', label: '合同月供', type: 'money', show: (v) => v.method === 'annuity' },
    { key: 'account_id', label: '扣款账户', type: 'select', numeric: true, options: accountOptions(s) },
    { key: 'settled_on', label: '结清日', type: 'date' },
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
      unit: { key: 'to_currency', label: '到账币种', type: 'currency', required: true } },
    { key: 'on_date', label: '日期', type: 'date', required: true },
    { key: 'arrived_on', label: '到账日期', type: 'date', hint: '不填为在途', show: remit },
    { key: 'fees', label: '另付费用', type: 'fees' },
    { key: 'income_name', label: '收入类别', suggest: incomeNames(s), placeholder: '工资、奖金……',
      show: (v) => !v.from_account && !v.is_opening },
    { key: 'is_opening', label: '期初（记账前换的外币）', type: 'check', full: true },
    { key: 'note', label: '备注', type: 'note' },
  ]
}

// what：填的叫现金还是余额（有股票的券商这类账户填的是现金，接口给的 cash_word）
export function balanceFields(what: string): Field[] {
  return [
    { key: 'on_date', label: '日期', type: 'date', required: true },
    { key: 'amount', label: what, type: 'money', required: true,
      unit: { key: 'currency', label: '币种', type: 'currency', required: true } },
    { key: 'is_opening', label: '期初', type: 'check' },
    { key: 'opening_invested', label: '期初投入', type: 'money', show: (v) => v.is_opening, placeholder: '不填按余额' },
  ]
}

// 改的时候每个交易日扣的和按月、按周扣的不能互相改（接口也拦）：频率只给同一类的
export function dcaFields(s: Summary, row?: Row | null): Field[] {
  const daily = row?.freq === 'daily'
  const later = daily ? '下个交易日起生效' : undefined
  return [
    { key: 'name', label: '标的', required: true },
    { key: 'symbol', label: '代码' },
    { key: 'account_id', label: '定投账户', type: 'select', numeric: true, options: accountOptions(s), required: true },
    { key: 'from_account', label: '扣款账户', type: 'select', numeric: true, options: accountOptions(s, true) },
    { key: 'amount', label: '每期金额', type: 'money', required: true, unit: { key: 'currency', label: '币种', type: 'currency', required: true },
      hint: later },
    { key: 'freq', label: '频率', type: 'select', options: opts(FREQ).filter(([k]) => !row || (k === 'daily') === daily), required: true },
    { key: 'day', label: '扣款日', type: 'int', required: true, hint: '每月填几号，每周填星期几（1 为周一）',
      show: (v) => v.freq !== 'daily' },
    { key: 'skip_us_holidays', label: '美股休市日不扣款', type: 'check', full: true,
      show: (v) => v.freq === 'daily' },
    { key: 'start_on', label: '开始日期', type: 'date', required: true },
    { key: 'end_on', label: '结束日期', type: 'date' },
    { key: 'paused_on', label: '暂停日期', type: 'date' },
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
      fields={accountFields.filter((f) => f.key !== 'method')}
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
          hint: early ? `应还日 ${md(p.due)}` : undefined },
        { key: 'amount', label: '实际金额', type: 'money', required: true, hint: `计划 ${money(p.payment, loan.currency)}` },
        { key: 'principal', label: '其中本金', type: 'money' },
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
        { key: 'amount', label: '金额', type: 'money', required: true },
        { key: 'principal', label: '其中本金', type: 'money' },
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
export function dcaDaysDialog(open: Open, reload: () => Promise<Summary | undefined>, plan: Row, thisMonth = false) {
  open(<DcaDays plan={plan} reload={reload} thisMonth={thisMonth} close={() => open(null)} />)
}

// 买场外基金的计划一天一行写单位净值、确认份额、确认日，叫扣款明细；别的叫未扣款日
export const dcaDaysLabel = (plan: Row) => (plan.fund ? '扣款明细' : '未扣款日')

function DcaDays({ plan, reload, thisMonth, close }: { plan: Row; reload: () => Promise<Summary | undefined>; thisMonth: boolean; close: () => void }) {
  const [days, setDays] = useState<Row[]>(plan.days)
  const [f, setFund] = useState<Row | null>(plan.fund ?? null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [showLater, setShowLater] = useState(false)
  const [toggled, setToggled] = useState<string[]>([])
  const today = todayBJ()
  const shown = thisMonth ? days.filter((d) => d.date.startsWith(today.slice(0, 7))) : days
  const months = [...new Set(shown.map((d) => d.date.slice(0, 7)))].sort().reverse()
  // 标了没扣的照常列出来，只折还没到、也没标的
  const later = (d: Row) => d.date > today && d.status !== 'skipped'
  const toggleLater = () => setShowLater(!showLater)
  const laterRow = (folded: Row[], cols: number, sub = false) => (
    <tr className={'click' + (sub ? ' sub' : '') + (showLater ? ' open' : '')} onClick={toggleLater} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && toggleLater()}>
      <td colSpan={cols}><span className="chev" />未到期 {folded.length} 天 <span className="muted nw">{md(folded[folded.length - 1].date)}{folded.length > 1 && ` 至 ${md(folded[0].date)}`}</span></td>
    </tr>
  )
  const button = (d: Row) => d.status !== 'suspended' && (
    <button className="btn small" disabled={busy} onClick={() => toggle(d)}>{d.status === 'skipped' ? '标为已扣款' : '标为未扣款'}</button>)
  const state = (d: Row) => d.status === 'skipped' ? <Tag solo>未扣款</Tag>
    : d.status === 'suspended' ? <Tag solo>暂停申购</Tag>
    : d.status !== 'done' ? <span className="muted">{d.date > today ? '未到期' : '未入账'}</span>
    : !f ? `已扣款 ${money(d.amount, plan.currency)}`
    : d.confirmed ? '已确认' : <Tag solo>确认中</Tag>

  async function toggle(d: Row) {
    const skipped = d.status !== 'skipped'
    setBusy(true)
    setErr(null)
    try {
      await api('POST', `/api/dca_plans/${plan.id}/skip`, { due: d.date, skipped })
      setDays((ds) => ds.map((x) => (x.date === d.date ? { ...x, status: skipped ? 'skipped' : x.date <= today ? 'done' : 'later' } : x)))
      // 基金的份额、净值、确认日跟着这一天变，用重算后的换掉
      const fresh = (await reload())?.dca_plans.find((x: Row) => x.id === plan.id)
      if (fresh && plan.fund) {
        setDays(fresh.days)
        setFund(fresh.fund)
      }
    } catch (x: any) {
      setErr(x.message)
    } finally {
      setBusy(false)
    }
  }

  // 买场外基金的：从计划开始列起，一张表，每月一行加起来的，本月、上月点开，更早的点了才看每天
  const fundTable = () => {
    const line = (d: Row) => (
      <tr key={d.date} className="sub">
        <td className="date nw">{md(d.date)} {weekdayOf(d.date)}</td>
        <td className="num">{d.status === 'done' ? money(d.amount, plan.currency) : ''}</td>
        <td className="num">{d.nav == null ? '' : <>{rate(d.nav)}{d.nav_date !== d.date && <div className="hint">{md(d.nav_date)}</div>}</>}</td>
        <td className="num">{d.shares == null ? '' : units(d.shares)}</td>
        <td className="date nw">{d.status === 'done' ? md(d.confirm_on) : ''}</td>
        <td className="nw">{state(d)}</td>
        <td className="num">{button(d)}</td>
      </tr>
    )
    return (
      <div className="scroll" style={{ marginTop: 12 }}><table className="mini">
        <thead><tr><th>扣款日</th><th className="num">金额</th><th className="num">单位净值</th><th className="num">确认份额</th><th>确认日</th><th>状态</th><th /></tr></thead>
        <tbody>{months.map((mo, i) => {
          const ds = shown.filter((d) => d.date.startsWith(mo)).reverse()
          const done = ds.filter((d) => d.status === 'done')
          const folded = ds.filter(later)
          const isOpen = (i < 2) !== toggled.includes(mo)
          const flip = () => setToggled(toggled.includes(mo) ? toggled.filter((x) => x !== mo) : [...toggled, mo])
          return (
            <Fragment key={mo}>
              <tr className={'click' + (isOpen ? ' open' : '')} onClick={flip} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && flip()}>
                <td className="nw"><span className="chev" />{Number(mo.slice(5))} 月</td>
                <td className="num">{money(done.reduce((x, d) => x + d.amount, 0), plan.currency)}</td>
                <td />
                <td className="num">{units(done.reduce((x, d) => x + (d.shares ?? 0), 0))}</td>
                <td />
                <td className="nw">已扣款 {done.length} 天</td>
                <td />
              </tr>
              {isOpen && <>
                {folded.length > 0 && laterRow(folded, 7, true)}
                {showLater && folded.map(line)}
                {ds.filter((d) => !later(d)).map(line)}
              </>}
            </Fragment>
          )
        })}</tbody>
      </table></div>
    )
  }

  const line = (d: Row, sub = false) => (
    <tr key={d.date} className={sub ? 'sub' : undefined}>
      <td>{md(d.date)} {weekdayOf(d.date)}</td>
      <td>{state(d)}</td>
      <td className="num">{button(d)}</td>
    </tr>
  )

  return (
    <Dialog title={`${plan.name}：${dcaDaysLabel(plan)}`} wide={!!f} onClose={close}>
      <div className="hint">
        {`每个交易日自动入账 ${money(Number(plan.amount), plan.currency)}，没扣成的点「标为未扣款」`}
      </div>
      {f && (
        <dl className="kv" style={{ marginTop: 12 }}>
          <dt>基金</dt><dd>{f.name ?? plan.name} <span className="muted">{f.code}</span></dd>
          <dt>单位净值</dt><dd className="num">{f.nav == null ? '—' : <>{rate(f.nav)} <span className="muted">{md(f.nav_date)}</span></>}</dd>
          <dt>已确认份额</dt><dd className="num">{units(f.confirmed_shares)} <span className="muted">{f.confirmed_count} 笔</span></dd>
          <dt>确认中</dt><dd className="num">{f.waiting_count} 笔 {money(f.waiting_amount, plan.currency)}</dd>
          <dt>平均成本</dt><dd className="num">{rate(f.avg_cost)}</dd>
          <dt>浮动盈亏</dt><dd className={'num ' + cls(f.gain)}>{f.gain == null ? '—' : signed(f.gain, plan.currency)}</dd>
        </dl>
      )}
      {f && months.length > 0 && fundTable()}
      {!f && months.map((mo) => {
        const ds = shown.filter((d) => d.date.startsWith(mo)).reverse()
        const folded = ds.filter(later)
        return (
          <section key={mo} style={{ marginTop: 12 }}>
            <h4>{Number(mo.slice(5))} 月</h4>
            <table className="mini">
              <tbody>
                {folded.length > 0 && laterRow(folded, 3)}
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
