import { Fragment, useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api, save } from '../api'
import { GainBars } from '../charts'
import { accountFields, balanceFields, dcaDaysDialog, dcaDaysLabel, dcaFields, del, edit, editSync, moveFields } from '../forms'
import { ACCOUNT_KIND, cls, curName, type Fold, foldDaily, FREQ, inBase, md, money, moveKind, normSymbol, num, pct, rate, REGION, REGION_CURRENCY, signed, span, symbolCurrency, TAG_IN_TABLE, TAG_NAME, TAG_STATUS, todayBJ, units, WEEKDAY, weekdayOf, whenBJ } from '../fmt'
import { Autocomplete, Checkbox, Textarea, TextInput } from '@mantine/core'
import { asOf, CurrencySelect, DateInput, Dialog, FormDialog, Institution, Names, PageHead, Pick, Tag, useInstitutions } from '../ui'

// 收在最下面一行里的：打了归档、中转的和销户的（第 28 节，以前是「折叠」的勾）
const tucked = (a: any) => a.closed || !!a.folded

// 地址上的 #a3：打开 3 号账户（从总览的提醒点过来、刷新页面都还开着）
const hashId = () => {
  const m = /^#a(\d+)$/.exec(window.location.hash)
  return m ? Number(m[1]) : null
}

const clean = (x: string) => x.replace(/,/g, '').trim()

// 各账户赚亏（12-05 加的）：每个投资账户从开户起赚亏多少，收起来的、销户的也算，以前的盈亏在这里看，不进净资产。
// 放在账户表、定投计划下面，只有一张按赚亏排的条（12-05 去掉了上面一排合计和「值多少、赚了多少」的图：投进去两边都算转账，
// 现在值和当时的投资页重复，赚的几个亏的几个数个数没意义）。每个账户数下面写开了多久、年化，合计下面写其中汇率多少
// ⓘ 只写一句看数时会疑惑的，怎么算的细节在方案第 5 节
function Gains({ g, base }: { g: any; base: string }) {
  const t = g.total
  const tag = (r: any) => (r.closed ? '销户' : r.tags.includes('archived') ? '归档' : r.tags.includes('transit') ? '中转' : undefined)
  const sub = (r: any) => r.years == null ? undefined : (
    <>{held(r.years)}{r.annual_pct != null && <> · 年化收益率 <span className={cls(r.annual_pct)}>{pct(r.annual_pct)}</span></>}</>
  )
  return (
    <div className="card" id="gains">
      <h2><span className="t">各账户累计盈亏</span></h2>
      <GainBars rows={g.rows.map((r: any) => ({ key: String(r.account_id), label: r.name, tag: tag(r), value: r.gain, sub: sub(r) }))}
        total={t.gain} totalLabel="合计" currency={base}
        totalSub={Math.round(t.fx_gain) !== 0 ? <>其中汇兑盈亏 <span className={cls(t.fx_gain)}>{signed(t.fx_gain, base, 0)}</span></> : undefined}
        label="各账户累计盈亏" />
    </div>
  )
}

// 开了多久：不到一个月、几个月、几点几年（一年以上、钱还在里面的才有年化）
function held(years: number): string {
  const months = Math.round(years * 12)
  if (years >= 1) return `${years.toFixed(1)} 年`
  return months < 1 ? '不足 1 个月' : `${months} 个月`
}

// 表里写哪几种货币：银行账户是 0 的不写（换汇、汇出去以后剩下的 0），别的账户投入还在的照写；
// 每种都是 0 的留一种，和别的账户一样写成 0：有地区本地货币的写它，没有写第一种。销户的一样写（12-05：销户只是个状态，数是销户那天的）
function shownRows(a: any): any[] {
  const rows = a.rows.filter((r: any) => r.value !== 0 || r.cash_negative || (a.kind !== 'bank' && r.invested !== 0))
  if (rows.length || !a.rows.length) return rows
  return [a.rows.find((r: any) => r.currency === REGION_CURRENCY[a.region]) ?? a.rows[0]]
}

// 填余额先给的币种：这个账户已有的，没有就用机构常用的，再没有按地区
function currenciesFor(a: any, inst: Institution | null): string[] {
  const have = a.rows.filter((r: any) => r.cash !== null && r.cash !== undefined).map((r: any) => r.currency)
  const out = [...new Set<string>([...have, ...(inst?.currencies ?? [])])]
  return out.length ? out : [REGION_CURRENCY[a.region] ?? 'CNY']
}

// 能买卖股票的：有过持仓、买卖的，券商，和内地以外的银行（香港的银行里也能买股票；内地的银行不行，不放这几个按钮）
const canTrade = (a: any) => a.method !== 'journal' && (a.has_holdings || a.kind === 'broker' || (a.kind === 'bank' && a.region !== 'cn'))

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
    // 地址上的 #gains：总览的总盈亏点过来，滚到最下面的各账户赚亏
    if (window.location.hash === '#gains') document.getElementById('gains')?.scrollIntoView({ block: 'start' })
    const onHash = () => setOpenId(hashId())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  // 加完接着填：券商先填持仓再填现金，别的填期初余额（银行里的股票以后在「改持仓」「买了」里记）
  function addAccount() {
    let created: any = null
    const close = () => open(null)
    open(
      <FormDialog title="新增账户" fields={accountFields.filter((f) => f.key !== 'closed_on')}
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
  // 这一行只写「更多账户（N）」（12-05 晚上改的：以前分开写归档、中转、销户各几个，窄的时候折成三行）；点开中转、销户的名字后面有标签，
  // 不写的就是归档的（每行都挂「归档」看不出什么，同一天晚上去掉的）。
  // 和别的账户一样按列写现值、投入、收益，都折成本位币加起来（12-05 去掉了一个个的名字）；
  // 销户的不加（数是销户那天的、不算进资产），银行的只加现值，没有投入、收益
  const backLive = back.filter((a: any) => !a.closed)
  const backValue = backLive.reduce((t: number, a: any) => t + a.value_base, 0)
  const backInvest = backLive.filter((a: any) => a.kind !== 'bank').flatMap((a: any) => a.rows)
  const backInvested = backInvest.reduce((t: number, r: any) => t + r.invested_base, 0)
  const backGain = backInvest.reduce((t: number, r: any) => t + r.value_base - r.invested_base, 0)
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
        <td rowSpan={n} className={'acct' + (a.name.length > 10 ? ' long' : '')}><span className="chev" />{a.name}{a.last4 && <span className="muted nw"> ·{a.last4}</span>}{a.closed ? <Tag>销户</Tag> : a.tags.filter((k: string) => TAG_IN_TABLE.includes(k)).map((k: string) => <Tag key={k}>{TAG_NAME[k]}</Tag>)}</td>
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
            {head}<td colSpan={6} className="muted">{emptyText(a)}</td>{updated}
          </tr>
        ) : rows.map((r: any, i: number) => (
          <tr key={r.currency} {...rowProps} {...(i === 0 ? { id: `a${a.id}`, tabIndex: 0, onKeyDown: (e: React.KeyboardEvent) => e.key === 'Enter' && toggle() } : {})}>
            {i === 0 && head}
            <td>{curName(r.currency)}</td>
            <td className="num">{money(r.value, r.currency)}
              {/* 两次填余额之间跟着流水变（方案第 5 节）；其中多少是流水算的不在列表里写，点开账户写成算式（10-26 定的） */}
              {/* 标签放金额下面一行、只写状态：长了会把这一列撑宽，1440 宽的窗口整张表要横着拖；更新余额的按钮在点开的那一行 */}
              {r.cash_negative && <div><Tag kind="warn">余额为负</Tag></div>}
            </td>
            {/* 银行账户是钱进进出出的地方，投入、收益没有意义；里面有股票的，收益写持仓那一块赚了多少 */}
            <td className="num">{a.kind === 'bank' ? <span className="muted">—</span> : money(r.invested, r.currency)}</td>
            {/* 一格一数（docs/ui.md 第 3 节）：累计盈亏、收益率分两列；银行里有股票的写持仓那一块的。外币的折本位币拆成投资、汇兑两块，在展开行里 */}
            {(() => {
              const g = a.kind !== 'bank' ? r.gain : r.holdings?.gain
              const gp = a.kind !== 'bank' ? (r.invested > 0 ? r.gain_pct : null) : r.holdings?.gain_pct
              return <>
                <td className={'num ' + cls(g ?? 0)}>{g == null ? '' : signed(g, r.currency)}</td>
                <td className={'num ' + cls(gp ?? 0)}>{gp == null ? '' : `${gp >= 0 ? '+' : ''}${pct(gp)}`}</td>
              </>
            })()}
            <td className="num">{r.currency === s.base ? '' : B(r.value_base)}</td>
            {i === 0 && updated}
          </tr>
        ))}
        {isOpen && <tr className="detail"><td colSpan={10}><AccountDetail a={a} inst={inst} onTucked={() => show(null)} {...props} /></td></tr>}
      </Fragment>
    )
  }

  const g = s.gains.total
  return (
    <div className="stack">
      <PageHead title="账户" sub={asOf(s)}>
        <button className="btn primary" onClick={addAccount}>新增账户</button>
      </PageHead>
      {/* 指标行（docs/ui.md 第 8.3 节，12-05 改的）：三张并列，不放大。投资资产、累计盈亏是各账户累计盈亏那张的合计（投资账户，销户的也算）；
          净投入去掉了（= 投资资产 − 累计盈亏）。收益率和那张每个账户底下的一个算法：累计盈亏 ÷ 累计投入，和盈亏同正同负 */}
      <div className="tiles">
        <div className="tile"><div className="label">资产合计</div><div className="value">{B(s.top.assets)}</div>
          {s.top.in_transit > 0 && <div className="note">含在途 {B(s.top.in_transit)}</div>}</div>
        <div className="tile"><div className="label">投资资产</div><div className="value">{B(g.value)}</div>
          {s.top.assets > 0 && <div className="note">占资产 {pct((g.value / s.top.assets) * 100)}</div>}</div>
        <div className="tile"><div className="label">累计盈亏</div><div className={'value ' + cls(g.gain)}>{signed(g.gain, s.base, 0)}</div>
          {g.put_in > 0 && <div className="note">收益率 <span className={cls(g.gain)}>{g.gain >= 0 ? '+' : ''}{pct((g.gain / g.put_in) * 100)}</span></div>}</div>
      </div>
      <div className="card">
        <h2><span className="t">账户</span></h2>
        {s.accounts.length === 0 && <div className="muted">暂无账户</div>}
        {s.accounts.length > 0 && (
          <div className="scroll">
            <table>
              <thead><tr><th>名称</th><th>地区</th><th>类型</th><th>币种</th><th className="num">净值</th><th className="num">净投入</th><th className="num">累计盈亏</th><th className="num">收益率</th><th className="num">折{curName(s.base)}</th><th>上次更新</th></tr></thead>
              <tbody>
                {front.map(accountRows)}
                {back.length > 0 && (
                  <tr className={'click fold' + (backOpen ? ' open' : '')} onClick={toggleBack} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && toggleBack()}>
                    <td className="acct"><span className="chev" />更多账户（{back.length}）</td>
                    <td /><td /><td />
                    <td className="num">{B(backValue)}</td>
                    <td className="num">{backInvest.length ? B(backInvested) : <span className="muted">—</span>}</td>
                    <td className={'num ' + (backInvest.length ? cls(backGain) : '')}>{backInvest.length ? signed(backGain, s.base, 0) : ''}</td>
                    <td className={'num ' + (backInvested > 0 ? cls(backGain) : '')}>{backInvest.length && backInvested > 0 ? `${backGain >= 0 ? '+' : ''}${pct(backGain / backInvested * 100)}` : ''}</td>
                    <td className="num">{B(backValue)}</td><td />
                  </tr>
                )}
                {backOpen && back.map(accountRows)}
              </tbody>
              <tfoot>
                {s.top.in_transit > 0 && (
                  <tr><td colSpan={8}>在途</td><td className="num">{B(s.top.in_transit)}</td><td /></tr>
                )}
                <tr className="total"><td colSpan={8}>资产合计</td><td className="num">{B(s.top.assets)}</td><td /></tr>
              </tfoot>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h2><span className="t">定投计划</span>
          <span className="tools"><button className="btn" disabled={!s.accounts.length} onClick={() => edit(open, reloadPlans, '新增定投计划', 'dca_plans', dcaFields(s), null, undefined, { currency: 'CNY', freq: 'monthly', start_on: todayBJ() })}>新增定投计划</button></span>
        </h2>
        {s.dca_plans.length === 0 ? <div className="muted">暂无定投计划</div> : (
          <div className="scroll"><table>
            <thead><tr><th>标的</th><th>账户</th><th>频率</th><th className="num">每期金额</th><th className="num">月均</th><th>下次扣款</th><th>已扣期数</th><th /></tr></thead>
            <tbody>
              {s.dca_plans.map((p: any) => (
                <tr key={p.id} className={p.active ? '' : 'dim'}>
                  <td>{p.name}{!p.active && <Tag>{p.paused_on ? '已暂停' : '已结束'}</Tag>}</td>
                  <td>{s.accounts.find((a: any) => a.id === p.account_id)?.name}</td>
                  <td>{p.freq === 'daily'
                    ? (p.skip_us_holidays ? '按美股交易日' : FREQ.daily)
                    : `${FREQ[p.freq]} ${p.freq === 'monthly' ? `${p.day} 号` : WEEKDAY[p.day]}`}</td>
                  <td className="num">{money(Number(p.amount), p.currency)}</td>
                  <td className="num">{p.freq === 'monthly' ? money(p.monthly_amount, p.currency) : `约 ${money(p.monthly_amount, p.currency, 0)}`}</td>
                  <td className="date">{p.next_due ?? ''}</td>
                  <td className="num">{p.done_count} 期</td>
                  <td className="num">
                    {p.freq === 'daily' && <><button className="btn small" onClick={() => dcaDaysDialog(open, reload, p)}>{dcaDaysLabel(p)}</button>{' '}</>}
                    <button className="btn small" onClick={() => edit(open, reloadPlans, `编辑 ${p.name}`, 'dca_plans', dcaFields(s, p), p)}>编辑</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </div>

      {s.gains.rows.length > 0 && <Gains g={s.gains} base={s.base} />}
    </div>
  )
}

function emptyText(a: any): string {
  if (a.closed) return '无余额记录'
  if (a.method === 'journal') return '暂无交易日志数据'
  return '—'
}

const FLOW_STATUS: Record<string, (e: any) => React.ReactNode> = {
  counted: () => '已计入',
  in_fill: (e) => <span className="muted">已含在 {md(e.since)} 实际余额中</span>,
  transit: () => <Tag>在途</Tag>,
  later: () => <span className="muted">未到日期</span>,
  journal: () => <span className="muted">按交易日志入金计</span>,
  pending: () => <span className="muted">待导入</span>,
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
  // 对方账户只写账户名，方向看金额的正负；转账在这里按方向写转入、转出（术语表「流水」）
  const name = (id: number | null) => (id ? acc[id] : '外部')
  const other = (m: any) => m.from_account === a.id && m.to_account === a.id ? '本账户'
    : m.from_account === a.id ? name(m.to_account) : name(m.from_account)
  const kindHere = (m: any) => m.kind !== 'transfer' ? moveKind(m)
    : (m.from_account === a.id ? '转出' : '转入') + (m.with_fx ? '（含换汇）' : '')

  const plans = s.dca_plans.filter((p: any) => p.active && (p.account_id === a.id || p.from_account === a.id))
  const loans = s.loans.filter((l: any) => l.account_id === a.id && !l.settled && l.remaining > 0)
  const cur = currenciesFor(a, inst)[0]
  const bals = allBals ? a.balances : a.balances.slice(0, FIRST)
  // 每个交易日扣的定投一天一条，同一个月的折成一行，点开看每天
  const folded = foldDaily(moves, (g) => g.m, (g) => g.key, s.dca_plans)
  const shownMoves = allMoves ? folded : folded.slice(0, FIRST)
  const cashRows = a.rows.filter((r: any) => r.cash !== null && r.cash !== undefined && r.cash !== 0)
  // 全是场外基金的写份额、单位净值，和股票混着的写数量、价格
  const funds = a.positions.filter((p: any) => p.fund).length
  const [qtyHead, priceHead] = funds === 0 ? ['股数', '价格'] : funds === a.positions.length ? ['份额', '单位净值'] : ['数量', '价格']
  const trades = allTrades ? a.trades : a.trades.slice(0, FIRST)
  const tradeDialog = (side: string, row?: any) => open(<TradeDialog a={a} side={side} row={row} reload={reload} close={close} open={open} />)
  // 归档、取消归档：改账户里的状态，一下改好（状态最多一个，归档换掉常用、待销户；取消归档是一般）；归档的这一行收进最下面，点开的跟着合上
  const archived = a.tags.includes('archived')
  async function tuck() {
    try {
      const row = Object.fromEntries(['method', ...accountFields.map((f) => f.key)].map((k) => [k, a[k]]))
      const tags = archived ? a.tags.filter((k: string) => k !== 'archived') : [...a.tags.filter((k: string) => !TAG_STATUS.includes(k)), 'archived']
      await save('accounts', a, { ...row, tags })
      if (!archived && !a.folded) onTucked()
      await reload()
    } catch (x: any) {
      setErr(x.message)
    }
  }
  // 没股票的账户，现值拆成算式：哪天填的 + 之后的流水；一种货币没填过的全是流水算的；没流水的就是填的那个数
  const valueRows = shownRows(a)
  const last = s.journal_last
  const unmatched = s.transfers.open_moves.some((x: any) => x.account_id === a.id)
  const lastFill = (c: string) => a.balances.filter((b: any) => b.currency === c).map((b: any) => b.on_date as string).sort().pop()
  const valueSum = (r: any) => {
    const head = <span className="nw">{valueRows.length > 1 ? `${curName(r.currency)}：` : ''}净值 {money(r.value, r.currency)}</span>
    if (r.flow === 0) {
      const d = lastFill(r.currency)
      return <>{head}{d && <> = <span className="nw">{md(d)} 实际余额</span></>}</>
    }
    if (!r.flow_since) return <>{head} = <span className="nw">流水合计</span><span className="muted">（无{curName(r.currency)}{what}记录）</span></>
    return <>{head} = <span className="nw">{md(r.flow_since)} 实际余额 {money(r.value - r.flow, r.currency)}</span> + <span className="nw">此后流水 {signed(r.flow, r.currency)}</span></>
  }

  return (
    <div className="detail-body">
      <div className="tools">
        {a.method !== 'journal' && (
          <button className="btn primary" onClick={() => open(<BalancesDialog a={a} inst={inst} reload={reload} close={close} />)}>更新{what}</button>
        )}
        {canTrade(a) && !a.closed && (
          <>
            <button className="btn" onClick={() => tradeDialog('buy')}>买入</button>
            {a.positions.length > 0 && <button className="btn" onClick={() => tradeDialog('sell')}>卖出</button>}
            <button className="btn" onClick={() => open(<PositionsDialog a={a} reload={reload} close={close} />)}>调整持仓</button>
          </>
        )}
        {!a.closed && (
          <button className="btn" onClick={() => edit(open, reload, `新增流水：${a.name}`, 'moves', moveFields(s), null, undefined,
            { on_date: todayBJ(), from_account: a.id, from_currency: cur, to_currency: cur, fees: [] })}>新增流水</button>
        )}
        <button className="btn" onClick={() => a.method === 'journal' ? editSync(open, reload, a)
          : edit(open, reload, `编辑 ${a.name}`, 'accounts', accountFields, a)}>编辑账户</button>
        {!a.closed && <button className="btn" onClick={tuck}>{archived ? '取消归档' : '归档'}</button>}
      </div>
      {err && <div className="error">{err}</div>}
      {/* 标签都写在这里（状态、用途、自动的）；账户表上只写待销户、中转（TAG_IN_TABLE）。销户的只写哪天销的 */}
      {(inst || a.note || a.closed || a.tags.length > 0 || a.auto_tags.length > 0) && (
        <div className="muted">{[inst && `${inst.name} · ${inst.en}`, a.note, a.closed && `${a.closed_on} 销户`].filter(Boolean).join(' · ')}
          {[...(a.closed ? [] : a.tags), ...a.auto_tags].map((k: string) => <Tag key={k}>{TAG_NAME[k]}</Tag>)}
        </div>
      )}

      {/* 外币的投入按平均成本折本位币，累计盈亏拆成投资、汇兑两块（方案第 5 节；12-05 从表里的格子挪到这里：一格一数） */}
      {a.rows.some((r: any) => r.in_base) && (
        <section>
          <h4>折{curName(s.base)}</h4>
          <div className="scroll"><table className="tight">
            <thead><tr><th>币种</th><th className="num">净投入</th><th className="num">投资盈亏</th><th className="num">汇兑盈亏</th><th className="num">累计盈亏</th><th className="num">平均成本</th><th className="num">当前汇率</th></tr></thead>
            <tbody>
              {a.rows.filter((r: any) => r.in_base).map((r: any) => (
                <tr key={r.currency}>
                  <td>{curName(r.currency)}</td>
                  <td className="num">{inBase(s)(r.in_base.invested)}</td>
                  <td className={'num ' + cls(r.in_base.investment_gain)}>{signed(r.in_base.investment_gain, s.base, 0)}</td>
                  <td className={'num ' + cls(r.in_base.fx_gain)}>{signed(r.in_base.fx_gain, s.base, 0)}</td>
                  <td className={'num ' + cls(r.in_base.gain)}>{signed(r.in_base.gain, s.base, 0)}</td>
                  <td className="num">{rate(r.in_base.avg_cost)}</td>
                  <td className="num">{rate(r.in_base.rate)}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
        </section>
      )}

      {/* 净值从交易日志算的那条建库就有，删不了、记法改不了；换了账户点「改账户」换名称和机构（以前单独一张卡片，10-25 挪到这里）。还没有日志算的数就不写 */}
      {a.method === 'journal' && (last || unmatched || Number(a.pending) !== 0) && (
        <section>
          <h4>交易日志</h4>
          <dl className="kv">
            {last && <>
              <dt>账户净值</dt><dd className="num">{money(Number(last.equity), 'USD')}</dd>
              <dt>净入金</dt><dd className="num">{money(Number(last.deposits), 'USD')}</dd>
              <dt>数据日期</dt><dd>美股 {md(last.day)}（{weekdayOf(last.day)}）收盘</dd>
              <dt>更新时间</dt><dd>{whenBJ(last.updated_at, s.today)}</dd>
            </>}
            {Number(a.pending) !== 0 && <>
              <dt>待导入转账</dt><dd><span className="num">{money(Number(a.pending), 'USD')}</span></dd>
            </>}
            {unmatched && <>
              <dt>入金匹配</dt><dd><Tag solo>待对账</Tag></dd>
            </>}
          </dl>
        </section>
      )}

      {a.method !== 'journal' && !a.has_holdings && valueRows.length > 0 && (
        <section>
          <h4>净值构成</h4>
          {valueRows.map((r: any) => <div key={r.currency}>{valueSum(r)}</div>)}
        </section>
      )}

      {/* 有股票的（银行里的也一样）：现值 = 持仓的市值 + 现金；每只写成本和赚了多少（方案第 5 节「股票」） */}
      {a.has_holdings && (
        <section>
          <h4>净值构成</h4>
          {a.positions.length === 0 && cashRows.length === 0 ? <div className="muted">无持仓，{what}为 0</div> : (
            <div className="scroll"><table className="mini">
              <thead><tr><th>持仓</th><th className="num">{qtyHead}</th><th className="num">{priceHead}</th><th className="num">市值</th><th className="num">成本</th><th className="num">浮动盈亏</th></tr></thead>
              <tbody>
                {/* 定投买的场外基金：写名称、份额和单位净值，没到确认日的份额写在下面（第 7 节「场外基金」） */}
                {a.positions.map((p: any) => p.fund ? (
                  <tr key={p.symbol}><td>{p.name ?? p.code}<div className="hint">{p.code}</div></td>
                    <td className="num">{units(p.quantity)}{p.unconfirmed > 0 && <div className="hint nw">确认中 {units(p.unconfirmed)}</div>}</td>
                    <td className="num">{p.price === null ? <Tag kind="warn">无净值</Tag> : <>{rate(p.price)}<div className="hint">{md(p.price_date)} 净值</div></>}</td>
                    <td className="num">{p.value === null ? '—' : money(p.value, p.currency)}</td>
                    <td className="num">{p.cost === null ? <span className="muted">—</span> : <>{money(p.cost, p.currency)}<div className="hint"><span className="nw">每份 {rate(p.avg_cost)}</span></div></>}</td>
                    <td className={'num ' + cls(p.gain)}>{p.gain === null ? <span className="muted">—</span> : <>{signed(p.gain, p.currency)}{p.gain_pct !== null && <div className="hint">{pct(p.gain_pct)}</div>}</>}</td></tr>
                ) : (
                  <tr key={p.symbol}><td>{p.symbol}</td><td className="num">{num(p.quantity, 4)}</td>
                    <td className="num">{p.price === null ? <Tag kind="warn">无报价</Tag> : <>{money(p.price, p.currency, 3)}<div className="hint">{md(p.price_date)} 收盘</div></>}</td>
                    <td className="num">{p.value === null ? '—' : money(p.value, p.currency)}</td>
                    <td className="num">{p.cost === null ? <span className="muted">—</span> : <>{money(p.cost, p.currency)}<div className="hint"><span className="nw">每股 {money(p.avg_cost, p.currency, 3)}</span></div></>}</td>
                    <td className={'num ' + cls(p.gain)}>{p.gain === null ? <span className="muted">—</span> : <>{signed(p.gain, p.currency)}{p.gain_pct !== null && <div className="hint">{pct(p.gain_pct)}</div>}</>}</td></tr>
                ))}
                {cashRows.map((r: any) => (
                  <tr key={'c' + r.currency}><td colSpan={3}>{curName(r.currency)}{what}
                    {r.flow !== 0 && <div className="hint">{r.flow_since ? `${md(r.flow_since)} 实际余额 + 此后流水和买卖 ` : '全部按流水和买卖计 '}<span className="nw">{signed(r.flow, r.currency)}</span></div>}</td>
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
          <h4>交易记录</h4>
          <div className="scroll"><table className="mini">
            <thead><tr><th>日期</th><th>类型</th><th className="num">金额</th><th className="num">已实现盈亏</th><th>状态</th><th /></tr></thead>
            <tbody>{trades.map((t: any) => {
              const cash = t.side === 'buy' ? -Number(t.amount) : Number(t.amount)
              return (
                <tr key={t.id}><td className="date">{t.on_date}</td>
                  <td>{t.side === 'buy' ? '买入' : '卖出'} <span className="nw">{t.symbol}</span> <span className="nw">{num(Number(t.quantity), 4)} 股</span></td>
                  <td className={'num ' + cls(cash)}>{signed(cash, t.currency)}</td>
                  <td className={'num ' + cls(t.realized)}>{t.realized == null ? '' : signed(t.realized, t.currency)}</td>
                  <td>{t.status ? FLOW_STATUS[t.status](t) : ''}</td>
                  <td className="num"><button className="btn small" onClick={() => tradeDialog(t.side, t)}>编辑</button></td></tr>
              )
            })}</tbody>
          </table></div>
          {a.trades.length > FIRST && <button className="btn link" onClick={() => setAllTrades(!allTrades)}>{allTrades ? '收起' : `展开全部（${a.trades.length} 条）`}</button>}
        </section>
      )}

      {a.balances.length > 0 && (
        <section>
          <h4>{what}记录</h4>
          <table className="mini">
            <thead><tr><th>日期</th><th>币种</th><th className="num">实际余额</th><th className="num">账面余额</th><th className="num">差额</th><th /><th /></tr></thead>
            <tbody>{bals.map((b: any) => (
              <tr key={b.id}><td className="date">{b.on_date}</td><td>{curName(b.currency)}</td><td className="num">{money(Number(b.amount), b.currency)}</td>
                <td className="num">{b.check ? money(b.check.expected, b.currency) : <span className="muted">—</span>}</td>
                <td className={'num ' + (b.check ? cls(b.check.diff) : '')}>{b.check ? (b.check.diff === 0 ? '一致' : signed(b.check.diff, b.currency)) : ''}</td>
                <td>{!!b.is_opening && <><Tag solo>期初</Tag>{a.kind !== 'bank' && <div className="hint nw">期初投入 {b.opening_invested ? money(Number(b.opening_invested), b.currency) : '按当日净值'}</div>}</>}</td>
                <td className="num"><button className="btn small" onClick={() => edit(open, reload, `编辑${what}`, 'balances', balanceFields(what), b, { account_id: a.id })}>编辑</button></td></tr>
            ))}</tbody>
          </table>
          {a.balances.length > FIRST && <button className="btn link" onClick={() => setAllBals(!allBals)}>{allBals ? '收起' : `展开全部（${a.balances.length} 条）`}</button>}
        </section>
      )}

      <section className="wide">
        <h4>流水</h4>
        {moves.length === 0 ? <div className="muted">暂无流水</div> : (
          <table className="mini">
            <thead><tr><th>日期</th><th>类型</th><th>对方账户</th><th className="num">金额</th><th>状态</th><th /></tr></thead>
            <tbody>{shownMoves.map((f) => (f.items.length === 1 ? moveRow(f.items[0]) : foldRow(f)))}</tbody>
          </table>
        )}
        {folded.length > FIRST && <button className="btn link" onClick={() => setAllMoves(!allMoves)}>{allMoves ? '收起' : `展开全部（${folded.length} 条）`}</button>}
      </section>

      {(plans.length > 0 || loans.length > 0) && (
        <section>
          <h4>关联的定投和贷款</h4>
          {plans.map((p: any) => {
            const role = <Tag>{p.account_id === a.id ? '定投账户' : '扣款账户'}</Tag>
            return p.freq === 'daily' ? (
              <div key={p.id}>定投 {p.name}{role}：每个交易日 {money(Number(p.amount), p.currency)}；本月已扣 {p.month_done_days} 天 {money(p.month_done_amount, p.currency)}，累计 {p.done_count} 天 {money(p.done_amount, p.currency)}
                <button className="btn link" onClick={() => dcaDaysDialog(open, reload, p)}>{dcaDaysLabel(p)}</button></div>
            ) : (
              <div key={p.id}>定投 {p.name}{role}：每期金额 {money(Number(p.amount), p.currency)}，下次扣款 {p.next_due ? md(p.next_due) : '—'}</div>
            )
          })}
          {loans.length > 0 && (
            <div>贷款 <Names items={loans.map((l: any) => l.name)} /><Tag>扣款账户</Tag></div>
          )}
        </section>
      )}
    </div>
  )

  function moveRow({ key, on_date, m, ev }: Row, sub = false) {
    return (
      <tr key={key} className={sub ? 'sub' : undefined}>
        <td className="date">{on_date}</td>
        <td>{m ? kindHere(m) : LOAN_FLOW[ev[0].loan_kind] ?? '还款'}{m?.note && <div className="hint">{m.note}</div>}</td>
        <td>{m ? other(m) : `${loanById[ev[0].loan_id]?.name ?? '贷款'}${ev[0].period ? ` 第 ${ev[0].period} 期` : ''}`}</td>
        <td className="num">{ev.length === 0 ? <span className="muted">—</span> : ev.map((e: any, i: number) => (
          <div key={i} className={cls(e.amount)}>{e.role === 'fee' && <span className="muted">{e.fee_kind}费用 </span>}{signed(e.amount, e.currency)}</div>
        ))}</td>
        <td>{ev.length === 0 ? <span className="muted">—</span> : ev.map((e: any, i: number) => <div key={i}>{FLOW_STATUS[e.status](e)}</div>)}</td>
        <td className="num">{m
          ? <button className="btn small" onClick={() => edit(open, reload, '编辑流水', 'moves', moveFields(s), m)}>编辑</button>
          : <button className="btn small" onClick={() => go('loans')}>前往贷款</button>}</td>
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
    if (!filled.length) return setErr(`至少填一种币种的${what}`)
    if (curs.some((c) => !/^[A-Z]{3}$/.test(c))) return setErr('新增的一行未选币种')
    if (new Set(curs).size !== curs.length) return setErr('币种重复')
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
    <Dialog title={`${a.name}：更新${what}`} wide={withInvested} onClose={close}>
      <form onSubmit={submit}>
        <div className="form">
          <label><span>日期</span><DateInput value={day} onChange={setDay} required /></label>
          <div className="check" style={{ alignSelf: 'end' }}>
            <Checkbox size="xs" checked={opening} onChange={(e) => setOpening(e.currentTarget.checked)} label="期初" />
          </div>
        </div>
        <div className="scroll"><table className="fill">
          <thead><tr><th>币种</th><th className="num">账面余额</th><th>实际余额</th><th className="num">差额</th>{withInvested && <th>期初投入</th>}<th /></tr></thead>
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
                    <>{money(now, r.currency)} <button type="button" className="btn link" disabled={r.saved}
                      onClick={() => upd(i, 'amount', String(now))}>按账面</button></>
                  )}</td>
                  <td><TextInput className="inline number-in" inputMode="decimal" aria-label="实际余额" value={r.amount} disabled={r.saved} data-autofocus={i === 0 ? '' : undefined}
                    onChange={(e) => upd(i, 'amount', e.currentTarget.value)} />{r.saved && <Tag kind="done">已保存</Tag>}</td>
                  <td className={'num ' + cls(diff)}>{diff === null ? '' : diff === 0 ? '一致' : signed(diff, r.currency)}</td>
                  {withInvested && <td><TextInput className="inline number-in" inputMode="decimal" aria-label="期初投入" value={r.invested} placeholder="不填按净值" disabled={r.saved}
                    onChange={(e) => upd(i, 'invested', e.currentTarget.value)} /></td>}
                  <td>{!r.fixed && !r.saved && <button type="button" className="btn small" onClick={() => setRows(rows.filter((_, j) => j !== i))}>移除</button>}</td>
                </tr>
              )
            })}
          </tbody>
        </table></div>
        <button type="button" className="btn small" onClick={() => setRows([...rows, { currency: '', amount: '', invested: '', fixed: false, saved: false }])}>新增币种</button>
        {(a.has_holdings || day !== today) && (
          <div className="hint" style={{ marginTop: 8 }}>
            {[a.has_holdings && `只填${what}，不含持仓`, day !== today && '日期不是今天，不算差额'].filter(Boolean).join('；')}
          </div>
        )}
        {err && <div className="error">{err}</div>}
        <div className="actions">
          <button type="button" className="btn" onClick={close}>取消</button>
          <button type="submit" className="btn primary" disabled={busy}>保存</button>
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
    if (new Set(syms).size !== syms.length) return setErr('标的重复')
    const avgChanged = (r: R) => clean(r.avg) !== (r.oldAvg ?? '')
    const todo = rows.filter((r) => r.symbol.trim() && !r.saved && (clean(r.quantity) !== (r.old ?? '') || avgChanged(r)))
    if (todo.some((r) => clean(r.quantity) === '' || Number.isNaN(Number(clean(r.quantity))))) return setErr('股数须为数字，清仓填 0')
    if (todo.some((r) => clean(r.avg) !== '' && Number.isNaN(Number(clean(r.avg))))) return setErr('平均成本须为数字或留空')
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
    <Dialog title={`${a.name}：调整持仓`} onClose={close}>
      <form onSubmit={submit}>
        <div className="hint" style={{ marginBottom: 8 }}>
          代码：港股 0700.HK，A 股 510300.SS / 000001.SZ，美股 AAPL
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
                  <td><TextInput className="inline number-in" inputMode="decimal" aria-label="平均成本" value={r.avg} disabled={r.saved} placeholder="选填"
                    onChange={(e) => upd(i, 'avg', e.currentTarget.value)} /></td>
                  <td className="num">{r.price != null ? money(r.price, r.currency ?? undefined, 3) : <span className="muted">{r.old !== undefined ? '无报价' : '保存后获取'}</span>}</td>
                  <td className="num">{r.price != null && !Number.isNaN(q) ? money(q * r.price, r.currency ?? undefined) : ''}</td>
                  <td>{r.old === undefined && !r.saved && <button type="button" className="btn small" onClick={() => setRows(rows.filter((_, j) => j !== i))}>移除</button>}</td>
                </tr>
              )
            })}
          </tbody>
        </table></div>
        <button type="button" className="btn small" onClick={() => setRows([...rows, { symbol: '', quantity: '', avg: '' }])}>新增持仓</button>
        {err && <div className="error">{err}</div>}
        <div className="actions">
          <button type="button" className="btn" onClick={close}>{next ? '跳过' : '取消'}</button>
          <button type="submit" className="btn primary" disabled={busy}>{busy ? '保存中…' : next ? '保存并更新现金' : '保存'}</button>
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
    if (!sym) return setErr(sell ? '请选择标的' : '请填写代码')
    if (!(q > 0)) return setErr('股数须大于 0')
    if (clean(v.amount) === '' || Number.isNaN(Number(clean(v.amount)))) return setErr(sell ? '请填写到账金额' : '请填写付款金额')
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
    <Dialog title={`${a.name}：${row ? '编辑交易' : sell ? '卖出' : '买入'}`} onClose={close}>
      <form className="form" onSubmit={submit}>
        <label><span>日期</span><DateInput value={v.on_date} onChange={(x) => set('on_date', x)} required /></label>
        {row ? (
          <label><span>方向</span>
            <Pick value={v.side} options={[['buy', '买入'], ['sell', '卖出']]} onChange={(x) => set('side', x)} required label="方向" />
          </label>
        ) : <span />}
        <label><span>标的</span>
          {sell && !row && a.positions.length > 0 ? (
            <Pick value={v.symbol} options={a.positions.map((p: any): [string, string] => [p.symbol, `${p.symbol}（${num(p.quantity, 4)} 股）`])} onChange={(x) => set('symbol', x)} label="标的" autofocus />
          ) : (
            <>
              <Autocomplete value={v.symbol} placeholder="00700.HK" aria-label="标的" data-autofocus="" data={[...new Set<string>(a.positions.map((p: any) => p.symbol))]} onChange={(x) => set('symbol', x.toUpperCase())} />
            </>
          )}
          {held && <span className="hint">持有 {num(held.quantity, 4)} 股{held.price != null && `，${md(held.price_date)} 收盘 ${money(held.price, held.currency, 3)}`}</span>}
        </label>
        <label><span>{sell ? '卖出股数' : '买入股数'}</span><TextInput className="number-in" inputMode="decimal" value={v.quantity} onChange={(e) => set('quantity', e.currentTarget.value)} required /></label>
        <label className="full"><span>{sell ? '到账金额（已扣费用）' : '付款金额（含费用）'}</span>
          <div className="amount"><CurrencySelect v={cur} set={(c) => set('currency', c)} required />
            <TextInput className="number-in" inputMode="decimal" value={v.amount} onChange={(e) => set('amount', e.currentTarget.value)} required aria-label="金额" /></div>
          {held?.price != null && q > 0 && held.currency === cur && <span className="hint">按收盘价约 {money(q * held.price, cur)}</span>}
        </label>
        <label className="full"><span>备注</span><Textarea autosize minRows={3} maxRows={8} value={v.note} onChange={(e) => set('note', e.currentTarget.value)} /></label>
        {err && <div className="error full">{err}</div>}
        <div className="actions full">
          {row && <span className="left"><button type="button" className="btn danger" onClick={() => del(open, reload, 'trades', row)}>删除</button></span>}
          <button type="button" className="btn" onClick={close}>取消</button>
          <button type="submit" className="btn primary" disabled={busy}>{busy ? '保存中…' : '保存'}</button>
        </div>
      </form>
    </Dialog>
  )
}
