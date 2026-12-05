import { Fragment, useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api, save } from '../api'
import { AccountBars } from '../assetCharts'
import { GainBars } from '../investCharts'
import { KIND_COLOR, KIND_ORDER } from '../charts'
import { accountFields, balanceFields, dcaDaysDialog, dcaFields, del, edit, editSync, moveFields } from '../forms'
import { ACCOUNT_KIND, cls, curName, type Fold, foldDaily, FREQ, inBase, md, money, moveKind, normSymbol, num, pct, rate, REGION, REGION_CURRENCY, signed, span, symbolCurrency, todayBJ, WEEKDAY, weekdayOf, whenBJ } from '../fmt'
import { Autocomplete, Checkbox, Textarea, TextInput } from '@mantine/core'
import { CurrencySelect, DateInput, Dialog, FormDialog, Info, Institution, Names, Pick, Tag, useInstitutions } from '../ui'

// 收在最下面一行里的：自己收起来的（不常用的、只是中转的）和关掉的
const tucked = (a: any) => a.closed || !!a.tucked

// 地址上的 #a3：打开 3 号账户（从总览的提醒点过来、刷新页面都还开着）
const hashId = () => {
  const m = /^#a(\d+)$/.exec(window.location.hash)
  return m ? Number(m[1]) : null
}

const clean = (x: string) => x.replace(/,/g, '').trim()

// 各账户赚亏（12-05 加的）：每个投资账户从开户起赚亏多少，收起来的、销户的也算，以前的盈亏在这里看，不进净资产。
// 上面一排合计，下面按赚亏排的条；每个账户投进去、拿回来、现在值的表点「明细」才出来（下面的图和账户表已经各列一遍账户）
function Gains({ g, base }: { g: any; base: string }) {
  const t = g.total
  const [detail, setDetail] = useState(false)
  const m = (v: number) => money(v, base, 0)
  const note = (r: any) => (r.closed ? '销户的' : r.tucked ? '收起来的' : undefined)
  const fxNote = (r: any) => Math.round(r.fx_gain) !== 0 && Math.round(r.investment_gain) !== 0
  return (
    <>
      <div className="tiles">
        <div className="tile"><div className="label">一共投进去<Info>期初投入加上转进来的，转出去的不减；外币按换汇的平均成本折。账户之间转的钱两边都算</Info></div>
          <div className="value">{m(t.put_in)}</div><div className="note">拿回来 {m(t.taken_out)}</div></div>
        <div className="tile"><div className="label">现在值<Info>投资账户的现值，加上银行里的股票；银行的现金不算</Info></div><div className="value">{m(t.value)}</div></div>
        <div className="tile"><div className="label">赚亏<Info>现在值 + 拿回来 − 投进去</Info></div>
          <div className={'value ' + cls(t.gain)}>{signed(t.gain, base, 0)}</div><div className="note">收益率 {pct(t.gain_pct)}</div></div>
        <div className="tile"><div className="label">投资赚的<Info>外币账户赚的拆成两块：投资赚的按现在的汇率折，汇率赚的是投入按现在的汇率和换汇时的平均成本差多少</Info></div>
          <div className={'value ' + cls(t.investment_gain)}>{signed(t.investment_gain, base, 0)}</div>
          <div className="note">汇率 <span className={cls(t.fx_gain)}>{signed(t.fx_gain, base, 0)}</span></div></div>
        <div className="tile"><div className="label">赚的 {t.won} 个</div>
          <div className={'value ' + cls(t.won_sum)}>{signed(t.won_sum, base, 0)}</div>
          <div className="note">亏的 {t.lost} 个 <span className={cls(t.lost_sum)}>{signed(t.lost_sum, base, 0)}</span></div></div>
      </div>
      <div className="card">
        <h2><span className="t">各账户赚亏<Info>{`从开户起算，折${curName(base)}：赚亏 = 现在值 + 拿回来 − 投进去，和账户表里的收益一样；收益率按投进去的算，钱转走了也不会变成 −100%。收起来的、销户的也算（销户的算到销户那天），不进净资产。开始记账以前的盈亏：还在的账户第一次填余额时，期初投入填当初投进去多少；已经没了的，记一个现值 0、期初投入是当初投进去多少的账户，再收起来。银行只算里面的股票。投资页从开始记账起算，和这里不一样`}</Info></span>
          <span className="tools"><button className="btn small" aria-expanded={detail} onClick={() => setDetail((x) => !x)}>{detail ? '收起明细' : '明细'}</button></span></h2>
        {/* 图在上、表在下：并排时表放不下，要横着拖 */}
        <GainBars rows={g.rows.map((r: any) => ({ key: String(r.account_id), label: r.name, note: note(r), value: r.gain }))} total={t.gain} totalLabel="合计" currency={base}
          label="各账户从开户起的赚亏，往右是赚，往左是亏" />
        {detail && <div className="scroll" style={{ marginTop: 'var(--gap)' }}>
            <table>
              <thead><tr><th>账户</th><th className="num">投进去</th><th className="num">拿回来</th><th className="num">现在值</th><th className="num">赚亏</th><th className="num">收益率</th></tr></thead>
              <tbody>
                {g.rows.map((r: any) => (
                  <tr key={r.account_id}>
                    <td>{r.name}{note(r) && <span className="muted">（{note(r)}）</span>}</td>
                    <td className="num">{m(r.put_in)}</td><td className="num">{m(r.taken_out)}</td><td className="num">{m(r.value)}</td>
                    <td className={'num ' + cls(r.gain)}>{signed(r.gain, base, 0)}{fxNote(r) && <div className="hint"><span className="nw">其中汇率 {signed(r.fx_gain, base, 0)}</span></div>}</td>
                    <td className={'num ' + cls(r.gain)}>{pct(r.gain_pct)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="total"><td>合计</td><td className="num">{m(t.put_in)}</td><td className="num">{m(t.taken_out)}</td><td className="num">{m(t.value)}</td>
                  <td className={'num ' + cls(t.gain)}>{signed(t.gain, base, 0)}</td><td className={'num ' + cls(t.gain)}>{pct(t.gain_pct)}</td></tr>
              </tfoot>
            </table>
        </div>}
      </div>
    </>
  )
}

// 表里写哪几种货币：银行账户是 0 的不写（换汇、汇出去以后剩下的 0），别的账户投入还在的照写；
// 每种都是 0 的（没关掉）留一种，和别的账户一样写成 0：有地区本地货币的写它，没有写第一种
function shownRows(a: any): any[] {
  const rows = a.rows.filter((r: any) => r.value !== 0 || r.cash_negative || (a.kind !== 'bank' && r.invested !== 0))
  if (rows.length || a.closed || !a.rows.length) return rows
  return [a.rows.find((r: any) => r.currency === REGION_CURRENCY[a.region]) ?? a.rows[0]]
}

// 填余额先给的币种：这个账户已有的，没有就用机构常用的，再没有按地区
function currenciesFor(a: any, inst: Institution | null): string[] {
  const have = a.rows.filter((r: any) => r.cash !== null && r.cash !== undefined).map((r: any) => r.currency)
  const out = [...new Set<string>([...have, ...(inst?.currencies ?? [])])]
  return out.length ? out : [REGION_CURRENCY[a.region] ?? 'CNY']
}

// 能买卖股票的：有过持仓、买卖的，券商，和内地以外的银行（香港的银行里也能买股票；内地的银行不行，不放这几个按钮）
const canTrade = (a: any) => a.method !== 'polaris' && (a.has_holdings || a.kind === 'broker' || (a.kind === 'bank' && a.region !== 'cn'))

// 方案第 5 节：一个账户一行；点开填余额、记买卖、改持仓、看流水和定投计划；最后一列折本位币（右上角切换）
export default function Accounts(props: PageProps) {
  const { s, reload, open } = props
  const B = inBase(s)
  const insts = useInstitutions()
  const instOf = (a: any) => insts.find((i) => i.id === a.institution) ?? null
  const [openId, setOpenId] = useState<number | null>(hashId)
  const [showBack, setShowBack] = useState(false)
  // 加了、改了定投计划先让服务器取一下：每个交易日扣的要放假安排和上证指数（要取的没变就用上次的，不重取）
  const reloadPlans = async () => {
    await api('POST', '/api/refresh').catch(() => undefined)
    await reload()
  }

  function show(id: number | null) {
    setOpenId(id)
    window.history.replaceState(null, '', window.location.pathname + (id ? `#a${id}` : ''))
  }
  useEffect(() => {
    // 地址上的 #new：打开就是加账户（交易页的引导点过来的）
    if (window.location.hash === '#new') {
      window.history.replaceState(null, '', window.location.pathname)
      addAccount()
    }
    if (openId) document.getElementById(`a${openId}`)?.scrollIntoView({ block: 'start' })
    const onHash = () => setOpenId(hashId())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  // 加完接着填：券商先填持仓再填现金，别的填期初余额（银行里的股票以后在「改持仓」「买了」里记）
  function addAccount() {
    let created: any = null
    const close = () => open(null)
    open(
      <FormDialog title="加一个账户" fields={accountFields.filter((f) => f.key !== 'closed_on' && f.key !== 'tucked')}
        initial={{ region: 'cn', kind: 'bank' }}
        onSubmit={async (d) => { created = await save('accounts', null, d) }}
        onClose={close}
        onDone={() => reload().then(() => {
          if (!created) return
          show(created.id)
          const broker = created.kind === 'broker'
          const a = { ...created, rows: [], balances: [], positions: [], trades: [], has_holdings: false, cash_word: broker ? '现金' : '余额' }
          const fill = () => open(<BalancesDialog a={a} inst={instOf(a)} reload={reload} close={close} />)
          if (broker) open(<PositionsDialog a={a} reload={reload} close={close} next={fill} />)
          else fill()
        })} />,
    )
  }

  // 先后：按地区（美国、香港、内地、新加坡、其他）；地区里同类挨着，券商、期货、基金、理财在前，银行在后；同类里折本位币大的在上，
  // 整数一样的（多是 0）按加的先后。收起来的、关掉的收进最下面一行（关掉的在最后），点开才列出来；打开的是收起来的那个也列出来
  const regionRank = (a: any) => ['us', 'hk', 'cn', 'sg', 'other'].indexOf(a.region)
  const kindRank = (a: any) => ['broker', 'futures', 'fund', 'wealth', 'other', 'bank'].indexOf(a.kind)
  const list = [...s.accounts].sort((x: any, y: any) => Number(x.closed) - Number(y.closed) || Number(tucked(x)) - Number(tucked(y))
    || regionRank(x) - regionRank(y) || kindRank(x) - kindRank(y)
    || Math.round(y.value_base) - Math.round(x.value_base) || x.id - y.id)
  const front = list.filter((a: any) => !tucked(a))
  const back = list.filter(tucked)
  const backOpen = showBack || back.some((a: any) => a.id === openId)
  const toggleBack = () => {
    if (backOpen && back.some((a: any) => a.id === openId)) show(null)
    setShowBack(!backOpen)
  }
  const nTucked = back.filter((a: any) => !a.closed).length
  const nClosed = back.length - nTucked
  const backLabel = [nTucked && `收起来的 ${nTucked} 个`, nClosed && `关掉的 ${nClosed} 个`].filter(Boolean).join('，')
  const kinds = KIND_ORDER.filter((k) => s.accounts.some((a: any) => !tucked(a) && a.kind === k && a.value_base > 0))
  // 一个账户：每种货币一行，点开是 AccountDetail
  function accountRows(a: any) {
    const rows = shownRows(a)
    const n = Math.max(rows.length, 1)
    const inst = instOf(a)
    const isOpen = openId === a.id
    const toggle = () => show(isOpen ? null : a.id)
    const rowProps = {
      className: 'click' + (isOpen ? ' open' : '') + (a.closed ? ' dim' : ''), onClick: toggle,
    }
    const head = (
      <>
        <td rowSpan={n} className={'acct' + (a.name.length > 10 ? ' long' : '')}><span className="chev" />{a.name}{a.last4 && <span className="muted nw"> ·{a.last4}</span>}{a.closed && <Tag>关掉了</Tag>}</td>
        <td rowSpan={n}>{REGION[a.region]}{a.region === 'other' && inst?.place ? ` · ${inst.place}` : ''}</td>
        <td rowSpan={n}>{ACCOUNT_KIND[a.kind]}</td>
      </>
    )
    const updated = (
      <td rowSpan={n}>{a.updated_on ? md(a.updated_on) : '—'}</td>
    )
    return (
      <Fragment key={a.id}>
        {rows.length === 0 ? (
          <tr id={`a${a.id}`} {...rowProps} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && toggle()}>
            {head}<td colSpan={5} className="muted">{emptyText(a)}</td>{updated}
          </tr>
        ) : rows.map((r: any, i: number) => (
          <tr key={r.currency} {...rowProps} {...(i === 0 ? { id: `a${a.id}`, tabIndex: 0, onKeyDown: (e: React.KeyboardEvent) => e.key === 'Enter' && toggle() } : {})}>
            {i === 0 && head}
            <td>{curName(r.currency)}</td>
            <td className="num">{money(r.value, r.currency)}
              {/* 两次填余额之间跟着流水变（方案第 5 节）；其中多少是流水算的不在列表里写，点开账户写成算式（10-26 定的） */}
              {r.cash_negative && <Tag kind="warn">算成负数，填一下{a.cash_word}</Tag>}
            </td>
            {/* 银行账户是钱进进出出的地方，投入、收益没有意义；里面有股票的，收益写持仓那一块赚了多少 */}
            <td className="num">{a.kind === 'bank' ? <span className="muted">—</span> : money(r.invested, r.currency)}</td>
            <td className={'num ' + cls(a.kind === 'bank' ? r.holdings?.gain : r.gain)}>
              {a.kind !== 'bank' ? <>{signed(r.gain, r.currency)}{r.invested > 0 && <span className="muted">（{pct(r.gain_pct)}）</span>}</>
                : r.holdings?.gain != null ? <><span className="muted">持仓 </span>{signed(r.holdings.gain, r.currency)}<span className="muted">（{pct(r.holdings.gain_pct)}）</span></>
                  : <span className="muted">—</span>}
            </td>
            <td className="num">{B(r.value_base)}
              {/* 外币的投入按平均成本折本位币，收益拆成投资和汇率两块（方案第 5 节） */}
              {r.in_base && (
                <div className="hint" title={`平均成本 1 ${curName(r.currency)} = ${rate(r.in_base.avg_cost)} ${curName(s.base)}，现在 ${rate(r.in_base.rate)}`}>
                  <div className="pairs"><span>投入 {B(r.in_base.invested)}</span><span>收益 <span className={cls(r.in_base.gain)}>{signed(r.in_base.gain, s.base, 0)}</span></span></div>
                  <div className="pairs"><span>投资 <span className={cls(r.in_base.investment_gain)}>{signed(r.in_base.investment_gain, s.base, 0)}</span></span><span>汇率 <span className={cls(r.in_base.fx_gain)}>{signed(r.in_base.fx_gain, s.base, 0)}</span></span></div>
                </div>
              )}
            </td>
            {i === 0 && updated}
          </tr>
        ))}
        {isOpen && <tr className="detail"><td colSpan={9}><AccountDetail a={a} inst={inst} onTucked={() => show(null)} {...props} /></td></tr>}
      </Fragment>
    )
  }

  return (
    <div className="stack">
      {s.gains.rows.length > 0 && <Gains g={s.gains} base={s.base} />}
      {s.accounts.length > 0 && (
        <div className="card">
          <h2><span className="t">各账户值多少、赚了多少<Info>折{curName(s.base)}，从大到小排；条的长短是投入和现值里大的那个。银行只看余额，不算收益；外币的投入按换汇的平均成本折，没换过汇的按现在的汇率。收起来的账户不画</Info></span></h2>
          <div className="legend">
            {kinds.map((k) => <span className="key" key={k}><span className="sq" style={{ background: KIND_COLOR[k], marginRight: 0 }} />{ACCOUNT_KIND[k]}</span>)}
            <span className="key"><span className="sq" style={{ background: 'var(--up-2)', marginRight: 0 }} />赚的</span>
            <span className="key"><span className="sq lost" style={{ marginRight: 0 }} />亏掉的</span>
          </div>
          <AccountBars accounts={s.accounts} base={s.base} />
        </div>
      )}
      <div className="card">
        <h2>账户
          <span className="tools"><button className="btn primary" onClick={addAccount}>加一个账户</button></span>
        </h2>
        {s.accounts.length === 0 && <div className="muted">还没有账户</div>}
        {s.accounts.length > 0 && (
          <div className="scroll">
            <table>
              <thead><tr><th>名称</th><th>地区</th><th>类型</th><th>币种</th><th className="num">现值</th><th className="num">投入</th><th className="num">收益</th><th className="num">折{curName(s.base)}</th><th>上次更新<Info>填余额、改持仓、记的流水和买卖里最晚的一天；按交易日志算的写日志算到哪天</Info></th></tr></thead>
              <tbody>
                {front.map(accountRows)}
                {back.length > 0 && (
                  <tr className={'click fold' + (backOpen ? ' open' : '')} onClick={toggleBack} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && toggleBack()}>
                    <td colSpan={7} className="wrap"><span className="chev" /><span className="nw">{backLabel}</span>{!backOpen && <span className="muted">：<Names items={back.map((a: any) => a.name)} /></span>}</td>
                    <td className="num">{B(back.reduce((t: number, a: any) => t + a.value_base, 0))}</td><td />
                  </tr>
                )}
                {backOpen && back.map(accountRows)}
              </tbody>
              <tfoot>
                {s.top.in_transit > 0 && (
                  <tr><td colSpan={7}>在途<span className="muted">（汇出了还没到账的，按汇出的金额算）</span></td><td className="num">{B(s.top.in_transit)}</td><td /></tr>
                )}
                <tr className="total"><td colSpan={7}>合计</td><td className="num">{B(s.top.assets)}</td><td /></tr>
              </tfoot>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h2>定投计划
          <span className="tools"><button className="btn" disabled={!s.accounts.length} onClick={() => edit(open, reloadPlans, '加一个定投计划', 'dca_plans', dcaFields(s), null, undefined, { currency: 'CNY', freq: 'monthly', start_on: todayBJ() })}>加一个定投计划</button></span>
        </h2>
        {s.dca_plans.length === 0 ? <div className="muted">还没有定投计划</div> : (
          <div className="scroll"><table>
            <thead><tr><th>买什么</th><th>账户</th><th>频率</th><th className="num">每期</th><th className="num">折每月</th><th>下次</th><th>已扣几期</th><th /></tr></thead>
            <tbody>
              {s.dca_plans.map((p: any) => (
                <tr key={p.id} className={p.active ? '' : 'dim'}>
                  <td>{p.name}{!p.active && <Tag>{p.paused_on ? '暂停了' : '结束了'}</Tag>}</td>
                  <td>{s.accounts.find((a: any) => a.id === p.account_id)?.name}</td>
                  <td>{p.freq === 'daily'
                    ? <>{FREQ.daily}{p.skip_us_holidays ? <span className="muted">，美股休市不扣</span> : null}</>
                    : `${FREQ[p.freq]} ${p.freq === 'monthly' ? `${p.day} 号` : WEEKDAY[p.day]}`}</td>
                  <td className="num">{money(Number(p.amount), p.currency)}</td>
                  <td className="num">{p.freq === 'monthly' ? money(p.monthly_amount, p.currency) : `约 ${money(p.monthly_amount, p.currency, 0)}`}</td>
                  <td className="date">{p.next_due ? md(p.next_due) : '—'}</td>
                  <td>{p.freq === 'daily' ? `${p.done_count} 天` : p.done_count}</td>
                  <td className="num">
                    {p.freq === 'daily' && <><button className="btn small" onClick={() => dcaDaysDialog(open, reload, p)}>没扣的日子</button>{' '}</>}
                    <button className="btn small" onClick={() => edit(open, reloadPlans, `改 ${p.name}`, 'dca_plans', dcaFields(s, p), p)}>改</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </div>
    </div>
  )
}

function emptyText(a: any): string {
  if (a.closed) return `关掉了（${a.closed_on}）`
  if (a.method === 'polaris') return '还没有交易日志的数'
  return a.kind === 'broker' ? '还没填持仓和现金，点开填' : '还没填余额，点开填'
}

const FLOW_STATUS: Record<string, (e: any) => React.ReactNode> = {
  counted: () => '算进了',
  in_fill: (e) => <span className="muted">在 {md(e.since)} 填的数里</span>,
  transit: () => <Tag kind="warn">在途，到账以后算</Tag>,
  later: () => <span className="muted">还没到那天</span>,
  polaris: () => <span className="muted">看交易日志的入金</span>,
  pending: () => <span className="muted">券商记录还没到，先算进现值</span>,
}

// 贷款进出这个账户的：借的钱放款那天进来，确认过的还款出去
const LOAN_FLOW: Record<string, string> = { disburse: '放款', scheduled: '还款', prepay: '提前还款' }

const FIRST = 12

function AccountDetail({ a, inst, s, reload, open, go, onTucked }: PageProps & { a: any; inst: Institution | null; onTucked: () => void }) {
  const [allMoves, setAllMoves] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [allBals, setAllBals] = useState(false)
  const [allTrades, setAllTrades] = useState(false)
  const [unfold, setUnfold] = useState<Record<string, boolean>>({})
  const what = a.cash_word ?? '余额'
  const close = () => open(null)
  const acc: Record<number, string> = Object.fromEntries(s.accounts.map((x: any) => [x.id, x.name]))
  const moveById: Record<number, any> = Object.fromEntries(s.moves.map((m: any) => [m.id, m]))
  const loanById: Record<number, any> = Object.fromEntries(s.loans.map((l: any) => [l.id, l]))

  // 一条流水一行，这个账户在这条里进出的几笔（转出、另外付的费用、转进）放一起；放款、确认过的还款一笔一行；
  // 期初的流水只用来算外币成本，也列出来
  type Row = { key: string; on_date: string; id: number; m?: any; ev: any[] }
  const groups = new Map<string, Row>()
  for (const e of a.flow_events) {
    const key = e.role !== 'loan' ? `m${e.move_id}` : e.payment_id ? `p${e.payment_id}` : `l${e.loan_id}`
    const g = groups.get(key) ?? { key, on_date: e.on_date, id: e.move_id ?? e.payment_id ?? 0, m: e.move_id ? moveById[e.move_id] : undefined, ev: [] }
    groups.set(key, { ...g, ev: [...g.ev, e] })
  }
  for (const m of s.moves) {
    if (m.is_opening && (m.from_account === a.id || m.to_account === a.id)) groups.set(`m${m.id}`, { key: `m${m.id}`, on_date: m.on_date, id: m.id, m, ev: [] })
  }
  const moves = [...groups.values()].sort((x, y) => y.on_date.localeCompare(x.on_date) || y.id - x.id)
  const other = (m: any) => m.from_account === a.id && m.to_account === a.id ? '同一个账户里换'
    : m.from_account === a.id ? `转到${m.to_account ? acc[m.to_account] : '外面'}` : `从${m.from_account ? acc[m.from_account] : '外面'}来`

  const plans = s.dca_plans.filter((p: any) => p.active && (p.account_id === a.id || p.from_account === a.id))
  const loans = s.loans.filter((l: any) => l.account_id === a.id && !l.settled && l.remaining > 0)
  const cur = currenciesFor(a, inst)[0]
  const bals = allBals ? a.balances : a.balances.slice(0, FIRST)
  // 每个交易日扣的定投一天一条，同一个月的折成一行，点开看每天
  const folded = foldDaily(moves, (g) => g.m, (g) => g.key, s.dca_plans)
  const shownMoves = allMoves ? folded : folded.slice(0, FIRST)
  const cashRows = a.rows.filter((r: any) => r.cash !== null && r.cash !== undefined && r.cash !== 0)
  const trades = allTrades ? a.trades : a.trades.slice(0, FIRST)
  const tradeDialog = (side: string, row?: any) => open(<TradeDialog a={a} side={side} row={row} reload={reload} close={close} open={open} />)
  // 收起来、放回来：改账户里的那个勾，一下改好；收起来的这一行收进最下面，点开的跟着合上
  async function tuck() {
    try {
      const row = Object.fromEntries(['method', ...accountFields.map((f) => f.key)].map((k) => [k, a[k]]))
      await save('accounts', a, { ...row, tucked: !a.tucked })
      if (!a.tucked) onTucked()
      await reload()
    } catch (x: any) {
      setErr(x.message)
    }
  }
  // 没股票的账户，现值拆成算式：哪天填的 + 之后的流水；一种货币没填过的全是流水算的；没流水的就是填的那个数
  const valueRows = shownRows(a)
  const fromJournal = s.polaris?.source === 'journal'
  const unmatched = s.transfers.open_moves.some((x: any) => x.account_id === a.id)
  const lastFill = (c: string) => a.balances.filter((b: any) => b.currency === c).map((b: any) => b.on_date as string).sort().pop()
  const valueSum = (r: any) => {
    const head = <span className="nw">{valueRows.length > 1 ? `${curName(r.currency)}：` : ''}现值 {money(r.value, r.currency)}</span>
    if (r.flow === 0) {
      const d = lastFill(r.currency)
      return <>{head}{d && <>，<span className="nw">就是 {md(d)} 填的</span></>}</>
    }
    if (!r.flow_since) return <>{head}，<span className="nw">都是按流水算的</span>（还没填过{curName(r.currency)}{what}）</>
    return <>{head} = <span className="nw">{md(r.flow_since)} 填的 {money(r.value - r.flow, r.currency)}</span> + <span className="nw">之后的流水 {signed(r.flow, r.currency)}</span></>
  }

  return (
    <div className="detail-body">
      <div className="tools">
        {a.method !== 'polaris' && (
          <button className="btn primary" onClick={() => open(<BalancesDialog a={a} inst={inst} reload={reload} close={close} />)}>填{what}</button>
        )}
        {canTrade(a) && !a.closed && (
          <>
            <button className="btn" onClick={() => tradeDialog('buy')}>买了</button>
            {a.positions.length > 0 && <button className="btn" onClick={() => tradeDialog('sell')}>卖了</button>}
            <button className="btn" onClick={() => open(<PositionsDialog a={a} reload={reload} close={close} />)}>改持仓</button>
          </>
        )}
        {!a.closed && (
          <button className="btn" onClick={() => edit(open, reload, `记一笔：从 ${a.name}`, 'moves', moveFields(s), null, undefined,
            { on_date: todayBJ(), from_account: a.id, from_currency: cur, to_currency: cur, fees: [] })}>记一笔流水</button>
        )}
        <button className="btn" onClick={() => a.method === 'polaris' ? editSync(open, reload, a)
          : edit(open, reload, `改 ${a.name}`, 'accounts', accountFields, a)}>改账户</button>
        {!a.closed && <button className="btn" onClick={tuck}>{a.tucked ? '放回来' : '收起来'}</button>}
      </div>
      {err && <div className="error">{err}</div>}
      {(inst || a.note) && <div className="muted">{inst && `${inst.name} · ${inst.en}`}{inst && a.note && ' · '}{a.note}</div>}

      {/* 净值从交易日志算的那条建库就有，删不了、记法改不了；换了账户点「改账户」换名称和机构（以前单独一张卡片，10-25 挪到这里）。还没有日志算的数就不写 */}
      {a.method === 'polaris' && (fromJournal || unmatched || Number(a.pending) !== 0) && (
        <div className="muted">
          {fromJournal && <>{whenBJ(s.polaris.fetched_at, s.today)} 从交易日志算的：截至美股 {md(s.polaris.day)} {weekdayOf(s.polaris.day)}收盘，净值 {money(Number(s.polaris.equity), 'USD')}，累计入金 {money(Number(s.polaris.deposits), 'USD')}。</>}
          {Number(a.pending) !== 0 && <>另有 {money(Number(a.pending), 'USD')} 的转账券商记录还没到，先算进现值和投入，导入以后换成券商的数。</>}
          {unmatched && <Tag kind="warn">有流水没对上入金，到「流水」里看</Tag>}
        </div>
      )}

      {a.method !== 'polaris' && !a.has_holdings && valueRows.length > 0 && (
        <section>
          <h4>现值怎么来的</h4>
          {valueRows.map((r: any) => <div key={r.currency}>{valueSum(r)}</div>)}
        </section>
      )}

      {/* 有股票的（银行里的也一样）：现值 = 持仓的市值 + 现金；每只写成本和赚了多少（方案第 5 节「股票」） */}
      {a.has_holdings && (
        <section>
          <h4>现值怎么来的<Info>成本 = 买的时候一共付了多少（含佣金、印花税这些），卖了按比例减掉；改持仓没填平均成本的按那天的收盘价算（以前赚的不算）</Info></h4>
          {a.positions.length === 0 && cashRows.length === 0 ? <div className="muted">股票都卖了，{what}也是 0</div> : (
            <div className="scroll"><table className="mini">
              <thead><tr><th>持仓</th><th className="num">股数</th><th className="num">价格</th><th className="num">市值</th><th className="num">成本</th><th className="num">赚了</th></tr></thead>
              <tbody>
                {a.positions.map((p: any) => (
                  <tr key={p.symbol}><td>{p.symbol}</td><td className="num">{num(p.quantity, 4)}</td>
                    <td className="num">{p.price === null ? <Tag kind="warn">取不到</Tag> : <>{money(p.price, p.currency, 3)}<div className="hint">{md(p.price_date)} 收盘</div></>}</td>
                    <td className="num">{p.value === null ? '—' : money(p.value, p.currency)}</td>
                    <td className="num">{p.cost === null ? <span className="muted">—</span> : <>{money(p.cost, p.currency)}<div className="hint"><span className="nw">每股 {money(p.avg_cost, p.currency, 3)}</span></div></>}</td>
                    <td className={'num ' + cls(p.gain)}>{p.gain === null ? <span className="muted">—</span> : <>{signed(p.gain, p.currency)}{p.gain_pct !== null && <div className="hint">{pct(p.gain_pct)}</div>}</>}</td></tr>
                ))}
                {cashRows.map((r: any) => (
                  <tr key={'c' + r.currency}><td colSpan={3}>{curName(r.currency)}{what}
                    {r.flow !== 0 && <div className="hint">{r.flow_since ? `${md(r.flow_since)} 填的 + 之后的流水和买卖 ` : '都是按流水和买卖算的 '}<span className="nw">{signed(r.flow, r.currency)}</span></div>}</td>
                    <td className="num">{money(r.cash, r.currency)}</td><td colSpan={2} /></tr>
                ))}
                {shownRows(a).map((r: any) => (
                  <tr key={'t' + r.currency} className="total"><td colSpan={3}>{curName(r.currency)}合计</td><td className="num">{money(r.value, r.currency)}</td><td colSpan={2} /></tr>
                ))}
              </tbody>
            </table></div>
          )}
        </section>
      )}

      {a.trades.length > 0 && (
        <section>
          <h4>买卖<Info>买的钱从{what}里减、卖的加进去，和流水一样；落袋 = 卖了到手的 − 卖掉那几股的成本</Info></h4>
          <div className="scroll"><table className="mini">
            <thead><tr><th>日期</th><th>是什么</th><th className="num">这个账户</th><th className="num">落袋</th><th>算进{what}了没有</th><th /></tr></thead>
            <tbody>{trades.map((t: any) => {
              const cash = t.side === 'buy' ? -Number(t.amount) : Number(t.amount)
              return (
                <tr key={t.id}><td className="date">{t.on_date}</td>
                  <td>{t.side === 'buy' ? '买' : '卖'} <span className="nw">{t.symbol}</span> <span className="nw">{num(Number(t.quantity), 4)} 股</span></td>
                  <td className={'num ' + cls(cash)}>{signed(cash, t.currency)}</td>
                  <td className={'num ' + cls(t.realized)}>{t.realized == null ? '' : signed(t.realized, t.currency)}</td>
                  <td>{t.status ? FLOW_STATUS[t.status](t) : ''}</td>
                  <td className="num"><button className="btn small" onClick={() => tradeDialog(t.side, t)}>改</button></td></tr>
              )
            })}</tbody>
          </table></div>
          {a.trades.length > FIRST && <button className="btn link" onClick={() => setAllTrades(!allTrades)}>{allTrades ? '收起' : `全部 ${a.trades.length} 条`}</button>}
        </section>
      )}

      {a.balances.length > 0 && (
        <section>
          <h4>{what}记录<Info>按流水算的 = 上次填的 + 之间的流水{a.has_holdings ? '和买卖' : ''}；差的是利息、收益、工资、花销这些没记流水的，也可能是漏记了一笔流水</Info></h4>
          <table className="mini">
            <thead><tr><th>日期</th><th>币种</th><th className="num">填的</th><th className="num">按流水算的</th><th className="num">差</th><th /><th /></tr></thead>
            <tbody>{bals.map((b: any) => (
              <tr key={b.id}><td className="date">{b.on_date}</td><td>{curName(b.currency)}</td><td className="num">{money(Number(b.amount), b.currency)}</td>
                <td className="num">{b.check ? money(b.check.expected, b.currency) : <span className="muted">—</span>}</td>
                <td className={'num ' + (b.check ? cls(b.check.diff) : '')}>{b.check ? (b.check.diff === 0 ? '对上了' : signed(b.check.diff, b.currency)) : ''}</td>
                <td>{b.is_opening && <><Tag solo>期初</Tag>{a.kind !== 'bank' && <div className="hint nw">投入 {b.opening_invested ? money(Number(b.opening_invested), b.currency) : '按那天的现值'}</div>}</>}</td>
                <td className="num"><button className="btn small" onClick={() => edit(open, reload, `改${what}`, 'balances', balanceFields(what), b, { account_id: a.id })}>改</button></td></tr>
            ))}</tbody>
          </table>
          {a.balances.length > FIRST && <button className="btn link" onClick={() => setAllBals(!allBals)}>{allBals ? '收起' : `全部 ${a.balances.length} 条`}</button>}
        </section>
      )}

      <section className="wide">
        <h4>流水
          <Info>{a.method === 'polaris'
            ? '现值和投入是交易日志算的净值、累计入金；流水只用来对入金，券商记录还没到的那几笔先算进去'
            : `现值 = ${a.has_holdings ? '持仓的市值 + ' : ''}每种货币最近一次填的${what} + 之后的流水${a.has_holdings ? '、买卖' : ''}和确认过的还款；填那天的算在填的数里，转进来的按到账那天算`}</Info>
        </h4>
        {moves.length === 0 ? <div className="muted">还没有这个账户的流水</div> : (
          <table className="mini">
            <thead><tr><th>日期</th><th>是什么</th><th>对方</th><th className="num">这个账户</th><th>算进现值了没有</th><th /></tr></thead>
            <tbody>{shownMoves.map((f) => (f.items.length === 1 ? moveRow(f.items[0]) : foldRow(f)))}</tbody>
          </table>
        )}
        {folded.length > FIRST && <button className="btn link" onClick={() => setAllMoves(!allMoves)}>{allMoves ? '收起' : `全部 ${folded.length} 条`}</button>}
      </section>

      {(plans.length > 0 || loans.length > 0) && (
        <section>
          <h4>跟这个账户有关的</h4>
          {plans.map((p: any) => p.freq === 'daily' ? (
            <div key={p.id}>定投 {p.name}：每个交易日 {money(Number(p.amount), p.currency)}，{p.account_id === a.id ? '投到这里' : '从这里扣'}，自动记；这个月扣了 {p.month_done_days} 天 {money(p.month_done_amount, p.currency)}，开始以来 {p.done_count} 天 {money(p.done_amount, p.currency)}
              <button className="btn link" onClick={() => dcaDaysDialog(open, reload, p)}>没扣的日子</button></div>
          ) : (
            <div key={p.id}>定投 {p.name}：每期 {money(Number(p.amount), p.currency)}，{p.account_id === a.id ? '投到这里' : '从这里扣'}，下次 {p.next_due ? md(p.next_due) : '—'}</div>
          ))}
          {loans.length > 0 && (
            <div>从这里扣的贷款：<Names items={loans.map((l: any) => l.name)} />
              <span className="muted">（点了「已还」的从这里的{what}里减，不用另记流水）</span></div>
          )}
        </section>
      )}
    </div>
  )

  function moveRow({ key, on_date, m, ev }: Row, sub = false) {
    return (
      <tr key={key} className={sub ? 'sub' : undefined}>
        <td className="date">{on_date}</td>
        <td>{m ? moveKind(m) : LOAN_FLOW[ev[0].loan_kind] ?? '还款'}</td>
        <td>{m ? other(m) : `${loanById[ev[0].loan_id]?.name ?? '贷款'}${ev[0].period ? ` 第 ${ev[0].period} 期` : ''}`}</td>
        <td className="num">{ev.length === 0 ? <span className="muted">—</span> : ev.map((e: any, i: number) => (
          <div key={i} className={cls(e.amount)}>{e.role === 'fee' && <span className="muted">{e.fee_kind}费用 </span>}{signed(e.amount, e.currency)}</div>
        ))}</td>
        <td>{ev.length === 0 ? <span className="muted">期初，只用来算外币成本</span> : ev.map((e: any, i: number) => <div key={i}>{FLOW_STATUS[e.status](e)}</div>)}</td>
        <td className="num">{m
          ? <button className="btn small" onClick={() => edit(open, reload, '改流水', 'moves', moveFields(s), m)}>改</button>
          : <button className="btn small" onClick={() => go('loans')}>在贷款里改</button>}</td>
      </tr>
    )
  }

  // 折起来的一行：几天加起来进出多少；算进现值了没有，一样的放一起数天数
  function foldRow(f: Fold<Row>) {
    const isOpen = !!unfold[f.key]
    const toggle = () => setUnfold({ ...unfold, [f.key]: !isOpen })
    const ev = f.items.flatMap((g) => g.ev)
    const sums = new Map<string, number>()
    for (const e of ev) sums.set(e.currency, (sums.get(e.currency) ?? 0) + e.amount)
    const st = new Map<string, { e: any; n: number }>()
    for (const e of ev) {
      const k = `${e.status}${e.since ?? ''}`
      st.set(k, { e: st.get(k)?.e ?? e, n: (st.get(k)?.n ?? 0) + 1 })
    }
    return (
      <Fragment key={f.key}>
        <tr className={'click' + (isOpen ? ' open' : '')} onClick={toggle} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && toggle()}>
          <td><span className="chev" />{span(f.items.map((g) => g.on_date))}</td>
          <td>定投 <span className="muted nw">{f.items.length} 天</span></td>
          <td>{other(f.items[0].m)}</td>
          <td className="num">{[...sums].map(([c, v]) => <div key={c} className={cls(v)}>{signed(v, c)}</div>)}</td>
          <td>{st.size === 1 ? FLOW_STATUS[ev[0].status](ev[0]) : [...st.values()].map(({ e, n }, i) => <div key={i}>{n} 天{FLOW_STATUS[e.status](e)}</div>)}</td>
          <td />
        </tr>
        {isOpen && f.items.map((g) => moveRow(g, true))}
      </Fragment>
    )
  }
}

// 填余额（有股票的券商这类账户是填现金）：一次填几种货币，空着的不填；旁边写现在按流水算的是多少，填了以后差多少
function BalancesDialog({ a, inst, reload, close }: { a: any; inst: Institution | null; reload: () => Promise<void>; close: () => void }) {
  const what = a.cash_word ?? '余额'
  const today = todayBJ()
  const known: Record<string, number> = {}
  for (const r of a.rows) if (r.cash !== null && r.cash !== undefined) known[r.currency] = r.cash
  const [rows, setRows] = useState(() => currenciesFor(a, inst).map((c) => ({ currency: c, amount: '', invested: '', fixed: true, saved: false })))
  const [day, setDay] = useState(today)
  const [opening, setOpening] = useState(a.balances.length === 0)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const withInvested = opening && a.kind !== 'bank'
  const upd = (i: number, k: string, v: any) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, [k]: v } : r)))

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    const filled = rows.filter((r) => clean(r.amount) !== '')
    const curs = filled.map((r) => r.currency.trim().toUpperCase())
    if (!filled.length) return setErr(`至少填一种货币的${what}；空着的不填`)
    if (curs.some((c) => !/^[A-Z]{3}$/.test(c))) return setErr('加的那一行还没挑币种')
    if (new Set(curs).size !== curs.length) return setErr('同一种货币填了两行')
    setBusy(true)
    setErr(null)
    try {
      for (const r of filled) {
        if (r.saved) continue
        await api('POST', '/api/balances', {
          account_id: a.id, currency: r.currency.trim().toUpperCase(), on_date: day, amount: clean(r.amount), is_opening: opening,
          opening_invested: withInvested && clean(r.invested) ? clean(r.invested) : null,
        })
        // 中途有一条存不上的，存好的那几条标出来，再点「存」不重复存
        setRows((rs) => rs.map((x) => (x === r ? { ...x, saved: true } : x)))
        r.saved = true
      }
      await reload()
      close()
    } catch (x: any) {
      setErr(x.message)
      await reload()
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title={`${a.name}：填${what}`} wide={withInvested} onClose={close}>
      <form onSubmit={submit}>
        <div className="form">
          <label><span>日期</span><DateInput value={day} onChange={setDay} required /></label>
          <div className="check" style={{ alignSelf: 'end' }}>
            <Checkbox size="xs" checked={opening} onChange={(e) => setOpening(e.currentTarget.checked)} label="期初（这个账户第一次记）" />
          </div>
        </div>
        <div className="scroll"><table className="fill">
          <thead><tr><th>币种</th><th className="num">现在算的</th><th>这次填</th><th className="num">差</th>{withInvested && <th>期初投入</th>}<th /></tr></thead>
          <tbody>
            {rows.map((r, i) => {
              const now = known[r.currency.trim().toUpperCase()]
              const n = Number(clean(r.amount))
              const diff = day === today && now !== undefined && clean(r.amount) !== '' && !Number.isNaN(n) ? n - now : null
              return (
                <tr key={i}>
                  <td className="nw">{r.fixed ? curName(r.currency) : (
                    <CurrencySelect className="inline cur" v={r.currency} set={(c) => upd(i, 'currency', c)} />
                  )}</td>
                  <td className="num">{now === undefined ? <span className="muted">—</span> : (
                    <>{money(now, r.currency)} <button type="button" className="btn link" title="和银行 App 上的一样，照抄" disabled={r.saved}
                      onClick={() => upd(i, 'amount', String(now))}>一样</button></>
                  )}</td>
                  <td><TextInput className="inline number-in" inputMode="decimal" aria-label="这次填的数" value={r.amount} disabled={r.saved} data-autofocus={i === 0 ? '' : undefined}
                    onChange={(e) => upd(i, 'amount', e.currentTarget.value)} />{r.saved && <Tag kind="good">存了</Tag>}</td>
                  <td className={'num ' + cls(diff)}>{diff === null ? '' : diff === 0 ? '对上了' : signed(diff, r.currency)}</td>
                  {withInvested && <td><TextInput className="inline number-in" inputMode="decimal" aria-label="期初投入" value={r.invested} placeholder="不填按现值" disabled={r.saved}
                    onChange={(e) => upd(i, 'invested', e.currentTarget.value)} /></td>}
                  <td>{!r.fixed && !r.saved && <button type="button" className="btn small" onClick={() => setRows(rows.filter((_, j) => j !== i))}>去掉</button>}</td>
                </tr>
              )
            })}
          </tbody>
        </table></div>
        <button type="button" className="btn small" onClick={() => setRows([...rows, { currency: '', amount: '', invested: '', fixed: false, saved: false }])}>加一种货币</button>
        <div className="hint" style={{ marginTop: 8 }}>
          填的是那天晚上的数；空着的货币这次不记，还是现在算的那个数。现在算的 = 上次填的{what} + 之后的流水{a.has_holdings ? '和买卖' : ''}（没填过的就是流水加起来）；差的是利息、收益、工资、花销这些没记流水的，存了以后以填的为准{day !== today && '（日期不是今天，差先不算）'}。
          {withInvested && (a.has_holdings
            ? '期初投入：这个账户（含持仓）大概一共投进去多少；不填就当等于那天的现金加持仓市值，以前赚的不算。'
            : '期初投入：大概投进去多少；不填就当等于余额，以前赚的不算。')}
          {a.has_holdings && `只填${what}，不含股票：股票在「改持仓」里对，买卖在「买了」「卖了」里记。`}
        </div>
        {err && <div className="error">{err}</div>}
        <div className="actions">
          <button type="button" className="btn" onClick={close}>取消</button>
          <button type="submit" className="btn primary" disabled={busy}>存</button>
        </div>
      </form>
    </Dialog>
  )
}

// 改持仓（期初、和 App 对一下）：一行一只，股数和平均成本（每股）照 App 抄，改了的存成那天的新一条；卖光了填 0。
// 平均成本空着的按那天的收盘价算（以前赚的不算）。新加的代码存完马上去取价格
function PositionsDialog({ a, reload, close, next }: { a: any; reload: () => Promise<void>; close: () => void; next?: () => void }) {
  type R = { symbol: string; quantity: string; avg: string; old?: string; oldAvg?: string; price?: number | null; currency?: string | null; saved?: boolean }
  const avgText = (x: number | null | undefined) => (x == null ? '' : String(Math.round(x * 10000) / 10000))
  const [rows, setRows] = useState<R[]>(() => a.positions.length
    ? a.positions.map((p: any) => ({ symbol: p.symbol, quantity: String(p.quantity), old: String(p.quantity), avg: avgText(p.avg_cost),
      oldAvg: avgText(p.avg_cost), price: p.price, currency: p.currency }))
    : [{ symbol: '', quantity: '', avg: '' }])
  const [day, setDay] = useState(todayBJ())
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const upd = (i: number, k: keyof R, v: string) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, [k]: v } : r)))

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    const syms = rows.map((r) => normSymbol(r.symbol)).filter(Boolean)
    if (new Set(syms).size !== syms.length) return setErr('同一只写了两行（00700.HK 和 0700.HK 是同一只）')
    const avgChanged = (r: R) => clean(r.avg) !== (r.oldAvg ?? '')
    const todo = rows.filter((r) => r.symbol.trim() && !r.saved && (clean(r.quantity) !== (r.old ?? '') || avgChanged(r)))
    if (todo.some((r) => clean(r.quantity) === '' || Number.isNaN(Number(clean(r.quantity))))) return setErr('股数写数字，卖光了填 0')
    if (todo.some((r) => clean(r.avg) !== '' && Number.isNaN(Number(clean(r.avg))))) return setErr('平均成本写数字，不知道的空着')
    setBusy(true)
    setErr(null)
    try {
      for (const r of todo) {
        await api('POST', '/api/positions', { account_id: a.id, on_date: day, symbol: r.symbol.trim(), quantity: clean(r.quantity),
          avg_cost: avgChanged(r) && clean(r.avg) !== '' ? clean(r.avg) : null })
        setRows((rs) => rs.map((x) => (x === r ? { ...x, saved: true } : x)))
        r.saved = true
      }
      if (todo.some((r) => r.old === undefined)) await api('POST', '/api/refresh?force=true').catch(() => undefined)
      await reload()
      next ? next() : close()
    } catch (x: any) {
      setErr(x.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title={`${a.name}：改持仓`} onClose={close}>
      <form onSubmit={submit}>
        <div className="hint" style={{ marginBottom: 8 }}>
          {'和 App 上的对一下：股数、平均成本（每股）照抄，以前就有的股票在这里加；这次买了、卖了的记在「买了」「卖了」里，'}{a.cash_word ?? '余额'}跟着变。
          {'平均成本不知道的空着，按那天的收盘价算（以前赚的不算）。港股写 00700.HK 或 0700.HK 都行，A 股 510300.SS / 000001.SZ，美股 AAPL'}
        </div>
        <div className="form"><label><span>日期</span><DateInput value={day} onChange={setDay} required /></label></div>
        <div className="scroll"><table className="fill">
          <thead><tr><th>代码</th><th>股数</th><th>平均成本</th><th className="num">价格</th><th className="num">市值</th><th /></tr></thead>
          <tbody>
            {rows.map((r, i) => {
              const q = Number(clean(r.quantity))
              return (
                <tr key={i}>
                  <td>{r.old !== undefined ? r.symbol : <TextInput className="inline" aria-label="代码" value={r.symbol} placeholder="00700.HK" disabled={r.saved}
                    data-autofocus={i === 0 ? '' : undefined} onChange={(e) => upd(i, 'symbol', e.currentTarget.value.toUpperCase())} />}</td>
                  <td><TextInput className="inline number-in" inputMode="decimal" aria-label="股数" value={r.quantity} disabled={r.saved}
                    data-autofocus={i === 0 && r.old !== undefined ? '' : undefined} onChange={(e) => upd(i, 'quantity', e.currentTarget.value)} /></td>
                  <td><TextInput className="inline number-in" inputMode="decimal" aria-label="平均成本" value={r.avg} disabled={r.saved} placeholder="不知道空着"
                    onChange={(e) => upd(i, 'avg', e.currentTarget.value)} /></td>
                  <td className="num">{r.price != null ? money(r.price, r.currency ?? undefined, 3) : <span className="muted">{r.old !== undefined ? '取不到' : '存了以后取'}</span>}</td>
                  <td className="num">{r.price != null && !Number.isNaN(q) ? money(q * r.price, r.currency ?? undefined) : ''}</td>
                  <td>{r.old === undefined && !r.saved && <button type="button" className="btn small" onClick={() => setRows(rows.filter((_, j) => j !== i))}>去掉</button>}</td>
                </tr>
              )
            })}
          </tbody>
        </table></div>
        <button type="button" className="btn small" onClick={() => setRows([...rows, { symbol: '', quantity: '', avg: '' }])}>加一只</button>
        {err && <div className="error">{err}</div>}
        <div className="actions">
          <button type="button" className="btn" onClick={close}>{next ? '先不填' : '取消'}</button>
          <button type="submit" className="btn primary" disabled={busy}>{busy ? '存着…' : next ? '存，接着填现金' : '存'}</button>
        </div>
      </form>
    </Dialog>
  )
}

// 买了、卖了（方案第 5 节「股票」）：股数和现金一起变。买的写一共付了多少（含佣金、印花税这些），卖的写扣完费用到手多少，
// 照成交记录填，成本和 App 上的持仓成本才对得上；旁边按最近的收盘价估一个数，只是对一眼用。row 是改的那一条
function TradeDialog({ a, side, row, reload, close, open }: {
  a: any; side: string; row?: any; reload: () => Promise<void>; close: () => void; open: (el: React.ReactNode | null) => void
}) {
  const [v, setV] = useState(() => ({
    on_date: row?.on_date ?? todayBJ(), side: row?.side ?? side,
    symbol: row?.symbol ?? (side === 'sell' && a.positions.length === 1 ? a.positions[0].symbol : ''),
    quantity: row ? String(Number(row.quantity)) : '', amount: row ? String(Number(row.amount)) : '',
    currency: row?.currency ?? '', note: row?.note ?? '',
  }))
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const set = (k: string, x: string) => setV((o) => ({ ...o, [k]: x }))
  const sym = normSymbol(v.symbol)
  const held = a.positions.find((p: any) => p.symbol === sym)
  const cur = v.currency || held?.currency || (sym ? symbolCurrency(sym) : '')
  const q = Number(clean(v.quantity))
  const sell = v.side === 'sell'

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!sym) return setErr(sell ? '挑卖的是哪只' : '写代码')
    if (!(q > 0)) return setErr('股数写大于 0 的数')
    if (clean(v.amount) === '' || Number.isNaN(Number(clean(v.amount)))) return setErr(sell ? '写到手多少钱' : '写一共付了多少钱')
    setBusy(true)
    setErr(null)
    try {
      await save('trades', row ?? null, { account_id: a.id, on_date: v.on_date, symbol: sym, side: v.side, quantity: clean(v.quantity),
        amount: clean(v.amount), currency: cur, note: v.note.trim() || null })
      if (!held && !row) await api('POST', '/api/refresh?force=true').catch(() => undefined) // 新的代码马上去取价格
      await reload()
      close()
    } catch (x: any) {
      setErr(x.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title={`${a.name}：${row ? '改买卖' : sell ? '卖了' : '买了'}`} onClose={close}>
      <form className="form" onSubmit={submit}>
        <label><span>日期</span><DateInput value={v.on_date} onChange={(x) => set('on_date', x)} required /></label>
        {row ? (
          <label><span>买还是卖</span>
            <Pick value={v.side} options={[['buy', '买了'], ['sell', '卖了']]} onChange={(x) => set('side', x)} required label="买还是卖" />
          </label>
        ) : <span />}
        <label><span>哪只</span>
          {sell && !row && a.positions.length > 0 ? (
            <Pick value={v.symbol} options={a.positions.map((p: any): [string, string] => [p.symbol, `${p.symbol}（${num(p.quantity, 4)} 股）`])} onChange={(x) => set('symbol', x)} label="哪只" autofocus />
          ) : (
            <>
              <Autocomplete value={v.symbol} placeholder="00700.HK" aria-label="哪只" data-autofocus="" data={[...new Set<string>(a.positions.map((p: any) => p.symbol))]} onChange={(x) => set('symbol', x.toUpperCase())} />
            </>
          )}
          {held && <span className="hint">现在 {num(held.quantity, 4)} 股{held.price != null && `，${md(held.price_date)} 收盘 ${money(held.price, held.currency, 3)}`}</span>}
        </label>
        <label><span>{sell ? '卖了几股' : '买了几股'}</span><TextInput className="number-in" inputMode="decimal" value={v.quantity} onChange={(e) => set('quantity', e.currentTarget.value)} required /></label>
        <label className="full"><span>{sell ? '到手多少（扣完费用）' : '一共付了多少（含佣金、印花税这些）'}</span>
          <div className="amount"><CurrencySelect v={cur} set={(c) => set('currency', c)} required />
            <TextInput className="number-in" inputMode="decimal" value={v.amount} onChange={(e) => set('amount', e.currentTarget.value)} required aria-label="金额" /></div>
          <span className="hint">{`照成交记录填${held?.price != null && q > 0 && held.currency === cur ? `；按收盘价算约 ${money(q * held.price, cur)}` : ''}。`
            + `${sell ? `加进${a.cash_word ?? '余额'}` : `从${a.cash_word ?? '余额'}里减掉`}，成本、落袋的赚亏按这个算`}</span>
        </label>
        <label className="full"><span>备注</span><Textarea autosize minRows={3} maxRows={8} value={v.note} onChange={(e) => set('note', e.currentTarget.value)} /></label>
        {err && <div className="error full">{err}</div>}
        <div className="actions full">
          {row && <span className="left"><button type="button" className="btn danger" onClick={() => del(open, reload, 'trades', row)}>删掉这一条</button></span>}
          <button type="button" className="btn" onClick={close}>取消</button>
          <button type="submit" className="btn primary" disabled={busy}>{busy ? '存着…' : '存'}</button>
        </div>
      </form>
    </Dialog>
  )
}
