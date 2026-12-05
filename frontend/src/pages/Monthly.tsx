import { Fragment, useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api, Row, save } from '../api'
import { incomeDialog } from '../forms'
import { KIND_ORDER } from '../charts'
import { ACCOUNT_KIND, cls, curName, md, money, pct, REGION, signed, todayBJ, ymd } from '../fmt'
import { MonthBars, Waterfall } from '../monthCharts'
import { FormDialog, Info, Loading, Names, Tag } from '../ui'

// 方案第 10 节「每月对账」的页面（12-05 改的）：先挑一段时间，看这段时间净资产从期初到期末怎么变的：
// 最上面一排这段时间的数，一座桥（期初 → 每一类 → 期末），每期一根按类目叠的柱，期初期末手里有什么、欠多少，每行对得上的表；
// 点一根柱子或表里一行，上面的数、桥、期初期末和下面每个账户的账换成那一期

type Grain = 'month' | 'quarter' | 'year'
// 一类：工资、奖金这些收入按名目一类一类，后面几类是固定的；v 取一期里这一类多少（折本位币，正的让净资产多）
type Cat = { key: string; label: string; color: string; v: (p: Row) => number }
type Bucket = { key: string; label: string; axis: string; months: Row[]; p: Row }
// 某天晚上手里有什么、欠多少（后端 position）：月底的取那个月，第一个月的月初取 start
type Book = { day: string; net: number; assets: number; debt: number; by_region: Record<string, number>; by_account: Record<string, number>; by_class: Record<string, number>; by_loan: Record<string, number> }

// 收入的颜色是绿的一家，花销、利息、手续费是红的一家；投资、汇率、其他进来的、新记的各用一种不带涨跌意思的颜色，涨跌看在 0 线上面还是下面
const INCOME_COLOR = ['var(--up-1)', 'var(--up-2)', 'var(--up-3)']
const INCOME_OWN = 2 // 收入的名目超过 3 个时，最多的两个单独一类，别的合成「其他收入」
const FIXED: Cat[] = [
  { key: 'other_in', label: '其他进来的', color: 'var(--acct-3)', v: (p) => p.components.other_in },
  { key: 'spend', label: '花销', color: 'var(--down-2)', v: (p) => p.components.spend },
  { key: 'interest', label: '贷款利息', color: 'var(--debt-1)', v: (p) => p.components.interest },
  { key: 'costs', label: '手续费和点差', color: 'var(--down-3)', v: (p) => p.components.costs },
  { key: 'invest', label: '投资涨跌', color: 'var(--asset-2)', v: (p) => p.components.invest },
  { key: 'fx', label: '汇率', color: 'var(--acct-2)', v: (p) => p.components.fx },
  { key: 'opening', label: '新记的', color: 'var(--text-3)', v: (p) => p.opening },
]
const RECENT = 12 // 表里先列最近这么多行，更早的点开
const RANGES: [string, string][] = [['this', '这个月'], ['last', '上个月'], ['ytd', '今年'], ['12m', '近 12 个月']]
const RANGE_NAME: Record<string, string> = { this: '这个月', last: '上个月', ytd: '今年', '12m': '近 12 个月', all: '开始记账以来' }
const GRAIN_NAME: Record<Grain, string> = { month: '每个月', quarter: '每个季度', year: '每年' }
const NOW_NAME: Record<Grain, string> = { month: '本月', quarter: '本季', year: '今年' }
// 一张图不超过 24 根：24 个月以内按月，72 个月以内按季，再长按年
const grainOf = (n: number): Grain => (n <= 24 ? 'month' : n <= 72 ? 'quarter' : 'year')
const tiny = (x: number) => Math.abs(x) < 0.5

type By = 'class' | 'region' | 'kind' | 'account'
const BY: [By, string][] = [['class', '按资产类别'], ['region', '按地区'], ['kind', '按类型'], ['account', '按账户']]
const CLASS_NAME: Record<string, string> = { cash: '现金', stock: '股票', fund: '基金', wealth: '理财和保险', option: '期权', futures: '期货权益', other: '其他', transit: '在途' }

function rangeMonths(months: Row[], range: string): Row[] {
  const year = months[months.length - 1].month.slice(0, 4)
  if (range === 'this') return months.slice(-1)
  if (range === 'last') return months.length > 1 ? months.slice(-2, -1) : months.slice(-1)
  if (range === 'ytd') return months.filter((m) => m.month.startsWith(year))
  if (range === '12m') return months.slice(-12)
  if (range === 'all') return months
  return months.filter((m) => m.month.startsWith(range))
}

// 每个账户一段时间的账加起来的几样：记了的进出（加起来是应剩减期初）、没记的两块、折本位币的投资涨跌
const FLOWS = ['income', 'other_in', 'internal', 'opening', 'loans', 'spent']
const SUMS = [...FLOWS, 'residual_spend', 'residual_invest', 'invest_base']

// 几个月合成一期（和后端 monthly.build_years 按年合的一个算法，测试在 tests/test_monthly.py）：
// 各块是每个月的合计（各按那个月底的汇率），期初是第一个月的月初，期末是最后一个月的月底。
// 每个账户的账：期初是那一期第一次出现那个月的月初（那期才开始记的是开始那天的数），进出、没记的是每个月加起来的，期末是最后一个月的；
// 期初 + 进出 = 应剩，应剩 + 没记的 = 期末。先后和最后一个月的一样，那期中间关掉的放最后
function sumMonths(ms: Row[]): Row {
  const last = ms[ms.length - 1]
  const out: Row = { net_prev: ms[0].net_prev, net_end: last.net_end, partial: last.partial, to: last.to, opening: 0, change: 0,
    components: {}, invest_detail: {}, new_accounts: [] }
  const income = new Map<string, Row>()
  const accts = new Map<string, Row>()
  for (const m of ms) {
    out.opening += m.opening
    out.change += m.change
    for (const [k, v] of Object.entries(m.components as Record<string, number>)) out.components[k] = (out.components[k] ?? 0) + v
    for (const [k, v] of Object.entries(m.invest_detail as Record<string, number>)) out.invest_detail[k] = (out.invest_detail[k] ?? 0) + v
    for (const it of m.income_items) {
      const k = `${it.name}\u0000${it.currency}`
      const got = income.get(k) ?? { ...it, amount: 0, base: 0 }
      got.amount += it.amount
      got.base += it.base
      income.set(k, got)
    }
    for (const a of m.accounts) {
      const k = `${a.account_id}-${a.currency}`
      let got = accts.get(k)
      if (!got) {
        got = { account_id: a.account_id, name: a.name, currency: a.currency, new: a.new, from_day: a.from_day, start: a.start, ...Object.fromEntries(SUMS.map((x) => [x, 0])) }
        accts.set(k, got)
      }
      for (const x of SUMS) got[x] += a[x]
      got.end = a.end
    }
    out.new_accounts.push(...m.new_accounts)
  }
  out.income_items = [...income.values()].sort((a, b) => b.base - a.base)
  const order = new Map<string, number>(last.accounts.map((a: Row, i: number) => [`${a.account_id}-${a.currency}`, i]))
  const at = (k: string) => order.get(k) ?? order.size
  out.accounts = [...accts.entries()].sort(([a], [b]) => at(a) - at(b))
    .map(([, a]) => ({ ...a, expected: a.start + FLOWS.reduce((s, x) => s + a[x], 0) }))
  return out
}

function bucketsOf(ms: Row[], grain: Grain): Bucket[] {
  const keyOf = (m: Row) => (grain === 'month' ? m.month : grain === 'quarter' ? `${m.month.slice(0, 4)}Q${Math.ceil(Number(m.month.slice(5, 7)) / 3)}` : m.month.slice(0, 4))
  const out: Bucket[] = []
  for (const m of ms) {
    const k = keyOf(m)
    const b = out[out.length - 1]
    if (b && b.key === k) b.months.push(m)
    else out.push({ key: k, label: k, axis: k, months: [m], p: m })
  }
  for (const b of out) {
    b.p = grain === 'month' ? b.months[0] : sumMonths(b.months)
    if (grain === 'month') b.axis = b.key.slice(2)
    if (grain === 'quarter') {
      b.label = `${b.key.slice(0, 4)} 年 ${b.key.slice(5)} 季度`
      b.axis = `${b.key.slice(2, 4)}Q${b.key.slice(5)}`
    }
    if (grain === 'year') b.label = `${b.key} 年`
  }
  return out
}

// 收入按名目一类一类：先后按开始记账以来一共多少，切时间段颜色不乱换
function incomeCats(all: Row[], ms: Row[]): Cat[] {
  const totals = (rows: Row[]) => {
    const t = new Map<string, number>()
    for (const m of rows) for (const it of m.income_items) t.set(it.name, (t.get(it.name) ?? 0) + it.base)
    return t
  }
  const rank = [...totals(all).entries()].sort((a, b) => b[1] - a[1]).map(([n]) => n)
  const names = [...totals(ms).keys()].sort((a, b) => rank.indexOf(a) - rank.indexOf(b))
  const own = names.length <= INCOME_OWN + 1 ? names : names.slice(0, INCOME_OWN)
  const of = (p: Row, pick: (n: string) => boolean) => p.income_items.filter((it: Row) => pick(it.name)).reduce((a: number, it: Row) => a + it.base, 0)
  const cats: Cat[] = own.map((n, i) => ({ key: `inc:${n}`, label: n, color: INCOME_COLOR[i], v: (p: Row) => of(p, (x) => x === n) }))
  if (own.length < names.length) cats.push({ key: 'inc:*', label: '其他收入', color: INCOME_COLOR[2], v: (p) => of(p, (x) => !own.includes(x)) })
  return cats
}

// 这段时间用得上的类：哪一期都是 0 的不画；几类加起来和净资产的变化差 1 块以上的，多一类「对不上」（按说没有）
function catsOf(all: Row[], ms: Row[], ps: Row[]): Cat[] {
  const cats = [...incomeCats(all, ms), ...FIXED]
  const gap: Cat = { key: 'gap', label: '对不上', color: 'var(--warn)', v: (p) => p.net_end - p.net_prev - cats.reduce((a, c) => a + c.v(p), 0) }
  return [...cats, gap].filter((c) => ps.some((p) => !tiny(c.v(p))))
}

export default function Monthly({ s, reload, open }: PageProps) {
  const [r, setR] = useState<Row | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [range, setRange] = useState('12m')
  const [picked, setPicked] = useState<string | null>(null)
  const [by, setBy] = useState<By>('class')
  const [more, setMore] = useState(false)
  const base = s.base ?? 'CNY'
  const b = (x: number | null | undefined) => money(x, base, 0)
  const S = (x: number) => signed(tiny(x) ? 0 : x, base, 0)

  useEffect(() => {
    api('GET', `/api/monthly?base=${base}`).then((x) => { setR(x); setErr(null) }, (e) => setErr(e.message))
  }, [s, base])

  if (err) return <div className="error">{err}</div>
  if (!r) return <Loading page />
  const months: Row[] = r.months
  if (!months.length) return (
    <div>
      <div className="card muted">还没有账户的余额或流水；填了余额、记了流水以后按月算</div>
      <Income s={s} open={open} reload={reload} />
    </div>
  )
  const choose = (k: string) => { setRange(k); setPicked(null); setMore(false) }
  const thisYear = months[months.length - 1].month.slice(0, 4)
  const years = [...new Set(months.map((m) => m.month.slice(0, 4)))].filter((y) => y !== thisYear).reverse()
  const ms = rangeMonths(months, range)
  const grain = grainOf(ms.length)
  const bs = bucketsOf(ms, grain)
  const pickedB = bs.find((x) => x.key === picked) ?? null
  const fm: Row[] = pickedB ? pickedB.months : ms // 上面的数、桥、期初期末、下面的账看的这几个月
  const focus: Row = fm.length === 1 ? fm[0] : pickedB ? pickedB.p : sumMonths(ms)
  const name = pickedB ? pickedB.label : RANGE_NAME[range] ?? `${range} 年`
  const of = `${name}${/\d$/.test(name) ? ' ' : ''}的`
  const bookOf = (m: Row): Book => ({ day: m.to, net: m.net_end, assets: m.assets_end, debt: m.debt_end, by_region: m.by_region_end,
    by_account: m.by_account_end, by_class: m.by_class_end, by_loan: m.by_loan_end })
  const i0 = months.indexOf(fm[0])
  const start: Book = i0 > 0 ? bookOf(months[i0 - 1]) : r.start
  const end = bookOf(fm[fm.length - 1])
  const endDay = focus.partial ? '今天' : end.day
  const cats = catsOf(months, ms, bs.map((x) => x.p))
  const lastFull = [...months].reverse().find((m) => !m.partial)

  // 最上面一排：期末净资产，收入、花销、储蓄率、投资涨跌
  const comp = focus.components
  const into = comp.income + comp.other_in
  const saved = into + comp.spend + comp.interest + comp.costs
  const full = fm.filter((m) => !m.partial)
  const usual: number | null = s.monthly_out?.spend ?? null
  const spendNote = (fm.length === 1 && focus.partial) || tiny(comp.spend) ? '月底填了余额才算得全'
    : [full.length > 1 && `月均 ${b(-full.reduce((a, m) => a + m.components.spend, 0) / full.length)}`, usual !== null && `平时每月 ${b(usual)}`].filter(Boolean).join('，') || '从银行余额倒算'

  const steps = [
    { label: '期初', value: start.net, total: true },
    ...cats.map((c) => ({ label: c.label, value: tiny(c.v(focus)) ? 0 : c.v(focus) })),
    { label: '期末', value: end.net, total: true },
  ]
  const series = cats.filter((c) => c.key !== 'gap').map((c) => ({ key: c.key, label: c.label, color: c.color }))
  const values = Object.fromEntries(cats.map((c) => [c.key, bs.map((x) => c.v(x.p))]))
  const pickedAt = pickedB ? bs.indexOf(pickedB) : null
  const toggle = (k: string) => setPicked((x) => (x === k ? null : k))
  const lastPartial = bs[bs.length - 1].p.partial
  const shownRows = [...bs].reverse()
  const rows = more ? shownRows : shownRows.slice(0, RECENT)

  return (
    <div>
      <div className="page-tools">
        {pickedB && <button className="btn" onClick={() => setPicked(null)}>回到{RANGE_NAME[range] ?? `${range} 年`}</button>}
        {lastFull && <button className="btn" onClick={() => fillDialog(open, reload, lastFull)}>填 {lastFull.month.slice(5)} 月底的余额</button>}
        <span className="seg" role="group" aria-label="看哪段时间">
          {[...RANGES, ...years.map((y): [string, string] => [y, y]), ['all', '全部'] as [string, string]].map(([k, label]) => (
            <button key={k} className={range === k ? 'on' : ''} aria-pressed={range === k} onClick={() => choose(k)}>{label}</button>
          ))}
        </span>
      </div>

      <div className="tiles">
        <div className="tile hero">
          <div className="label">{focus.partial ? '今天的净资产' : `${end.day} 的净资产`}</div>
          <div className="value">{b(end.net)}</div>
          <div className="note"><span className="nw">{fm.length === 1 ? '比上月底' : `比 ${start.day}`} <span className={cls(end.net - start.net)}>{S(end.net - start.net)}</span></span>
            {!tiny(focus.opening) && <>，<span className="nw">其中新记的 {S(focus.opening)}</span></>}</div>
        </div>
        <div className="tile"><div className="label">{of}收入</div><div className="value">{b(comp.income)}</div>
          <div className="note">{focus.income_items.length ? <Names items={[...new Set<string>(focus.income_items.map((i: Row) => i.name))]} /> : '没记收入'}
            {!tiny(comp.other_in) && <>，<span className="nw">另有其他进来的 {b(comp.other_in)}</span></>}</div></div>
        <div className="tile"><div className="label">{of}花销</div><div className="value">{b(-comp.spend)}</div>
          <div className="note">{spendNote}</div></div>
        <div className="tile"><div className="label">{of}储蓄率</div>
          <div className={'value ' + (into > 0 ? cls(saved) : '')}>{into > 0 ? pct((saved / into) * 100) : '—'}</div>
          <div className="note">{into > 0 ? <>结余 {S(saved)}</> : '没记收入，算不了'}</div></div>
        <div className="tile"><div className="label">{of}投资涨跌</div>
          <div className={'value ' + cls(comp.invest)}>{S(comp.invest)}</div>
          <div className="note">汇率 {S(comp.fx)}</div></div>
      </div>

      <div className="card">
        <h2><span className="t"><span>净资产从 {start.day} 到{endDay === '今天' ? '今天' : ` ${endDay}`}</span>
          {steps.some((x) => x.label === '新记的' && x.value) && <Info>新记的是刚开始记的账户带进来的数，不是赚的，也不是花的</Info>}
        </span></h2>
        <Waterfall steps={steps} currency={base} label={`${name}净资产从期初到期末：每一类加多少、减多少`} />
      </div>

      {bs.length > 1 ? (
        <div className="grid2 even">
          <div className="card">
            <h2><span className="t">{GRAIN_NAME[grain]}净资产变化</span></h2>
            <MonthBars months={bs.map((x) => x.key)} series={series} values={values} net={bs.map((x) => x.p.net_end - x.p.net_prev)} netLabel="净资产变化"
              currency={base} partialLast={lastPartial} picked={pickedAt} onPick={(i) => toggle(bs[i].key)}
              axisOf={(i) => (lastPartial && i === bs.length - 1 ? NOW_NAME[grain] : bs[i].axis)} titleOf={(i) => bs[i].label}
              label={`${GRAIN_NAME[grain]}净资产变化，按收入的名目、花销、利息、手续费、投资、汇率、新记的叠起来`} />
          </div>
          <Sheet start={start} end={end} endDay={endDay} by={by} setBy={setBy} r={r} base={base} />
        </div>
      ) : <Sheet start={start} end={end} endDay={endDay} by={by} setBy={setBy} r={r} base={base} />}

      <div className="card">
        <h2>
          <span className="t">{GRAIN_NAME[grain]}</span>
        </h2>
        <div className="scroll">
          <table className="tight">
            <thead><tr><th>{grain === 'month' ? '月份' : grain === 'quarter' ? '季度' : '年份'}</th><th className="num">期初</th>
              {cats.map((c) => <th key={c.key} className="num">{c.label}</th>)}<th className="num">期末</th><th /></tr></thead>
            <tbody>
              {rows.map((x) => (
                <tr key={x.key} className={'click' + (picked === x.key ? ' open' : '')} onClick={() => toggle(x.key)}>
                  <td className="date">{x.label}{x.p.partial && <span className="muted">（到今天）</span>}</td>
                  <td className="num">{b(x.p.net_prev)}</td>
                  {cats.map((c) => <td key={c.key} className={'num ' + cls(tiny(c.v(x.p)) ? 0 : c.v(x.p))}>{S(c.v(x.p))}</td>)}
                  <td className="num"><b>{b(x.p.net_end)}</b></td>
                  <td>{grain === 'month' && x.p.archive && <Tag kind="warn">{x.p.archive.net_end ? `比存的时候 ${signed(x.p.archive.net_end, base, 0)}` : '和存的时候不一样'}</Tag>}</td>
                </tr>
              ))}
              {bs.length > 1 && (
                <tr className="total">
                  <td>{RANGE_NAME[range] ?? `${range} 年`}</td>
                  <td className="num">{b(bs[0].p.net_prev)}</td>
                  {cats.map((c) => { const v = bs.reduce((a, x) => a + c.v(x.p), 0); return <td key={c.key} className={'num ' + cls(tiny(v) ? 0 : v)}>{S(v)}</td> })}
                  <td className="num">{b(bs[bs.length - 1].p.net_end)}</td><td />
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {shownRows.length > RECENT && (
          <button className="btn link" onClick={() => setMore(!more)}>{more ? '只看最近的' : `看更早的 ${shownRows.length - RECENT} 行`}</button>
        )}
      </div>

      <InvestDetail m={focus} title={name} base={base} />

      {fm.length === 1 ? <MonthDetail key={fm[0].month} m={fm[0]} s={s} base={base} open={open} reload={reload} />
        : <PeriodDetail p={focus} title={name} />}

      <Income s={s} open={open} reload={reload} />
    </div>
  )
}

// 期初、期末手里有什么、欠多少：资产按类别、地区、类型或账户分行，负债一笔贷款一行，最后是净资产（和最上面的数、桥的两头对得上）
function Sheet({ start, end, endDay, by, setBy, r, base }: { start: Book; end: Book; endDay: string; by: By; setBy: (b: By) => void; r: Row; base: string }) {
  const b = (x: number) => money(x, base, 0)
  const S = (x: number) => signed(tiny(x) ? 0 : x, base, 0)
  const names: Record<string, string> = Object.fromEntries(r.accounts.map((a: Row) => [String(a.id), a.name]))
  const kindOf: Record<string, string> = Object.fromEntries(r.accounts.map((a: Row) => [String(a.id), a.kind]))
  const loanName: Record<string, string> = Object.fromEntries(r.loans.map((l: Row) => [String(l.id), l.name]))
  const split = (e: Book): Record<string, number> => {
    if (by === 'class') return e.by_class
    if (by === 'region') return e.by_region
    const out: Record<string, number> = {}
    for (const [id, v] of Object.entries(e.by_account)) {
      const k = by === 'kind' ? kindOf[id] : id
      out[k] = (out[k] ?? 0) + v
    }
    if (e.by_region.transit) out.transit = e.by_region.transit
    return out
  }
  const s0 = split(start)
  const s1 = split(end)
  const keys = [...new Set([...Object.keys(s0), ...Object.keys(s1)])].filter((k) => !tiny(s0[k] ?? 0) || !tiny(s1[k] ?? 0))
  const fixed = by === 'class' ? Object.keys(CLASS_NAME) : by === 'region' ? [...Object.keys(REGION), 'transit'] : by === 'kind' ? [...KIND_ORDER, 'transit'] : null
  keys.sort(fixed ? (x, y) => fixed.indexOf(x) - fixed.indexOf(y) : (x, y) => (x === 'transit' ? 1 : y === 'transit' ? -1 : (s1[y] ?? 0) - (s1[x] ?? 0)))
  const label = (k: string) => (k === 'transit' ? '在途' : by === 'class' ? CLASS_NAME[k] ?? k : by === 'region' ? REGION[k] ?? k : by === 'kind' ? ACCOUNT_KIND[k] ?? k : names[k] ?? k)
  const loans = [...new Set([...Object.keys(start.by_loan), ...Object.keys(end.by_loan)])]
    .sort((x, y) => (end.by_loan[y] ?? 0) - (end.by_loan[x] ?? 0))
  const line = (k: string, text: string, a: number, z: number, total = false) => (
    <tr key={k} className={total ? 'total' : undefined}>
      <td>{text}</td><td className="num">{b(a)}</td><td className="num">{b(z)}</td><td className={'num ' + cls(tiny(z - a) ? 0 : z - a)}>{S(z - a)}</td>
    </tr>
  )
  return (
    <div className="card">
      <h2>
        <span className="t">期初、期末手里有什么</span>
        <span className="tools">
          <span className="seg" role="group" aria-label="资产怎么分">
            {BY.map(([k, text]) => <button key={k} className={by === k ? 'on' : ''} aria-pressed={by === k} onClick={() => setBy(k)}>{text}</button>)}
          </span>
        </span>
      </h2>
      <div className="scroll">
        <table>
          <thead><tr><th /><th className="num">{start.day}</th><th className="num">{endDay}</th><th className="num">变化</th></tr></thead>
          <tbody>
            {keys.map((k) => line(k, label(k), s0[k] ?? 0, s1[k] ?? 0))}
            {line('assets', '资产合计', start.assets, end.assets, true)}
            {loans.map((k) => line(`l${k}`, loanName[k] ?? '贷款', -(start.by_loan[k] ?? 0), -(end.by_loan[k] ?? 0)))}
            {loans.length > 1 && line('debt', '负债合计', -start.debt, -end.debt, true)}
            {line('net', '净资产', start.net, end.net, true)}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// 投资涨跌拆开（方案第 22 节）：导入账户从毛算到净，手记账户的股票拆不开手续费和股息，只分落袋和浮盈；旁边是这段时间每个账户多少
function InvestDetail({ m, title, base }: { m: Row; title: string; base: string }) {
  const d: Record<string, number> = m.invest_detail
  const B = (x: number) => signed(x, base, 0)
  const gross = d.price + d.dividend + d.interest + d.other
  const net = gross + d.fees + d.margin_interest + d.tax
  const costs: [string, number][] = [['交易费', d.fees], ['融资利息', d.margin_interest], ['预扣税', d.tax]]
  const line = (id: string, label: string, x: number, sub = false) => !tiny(x) && (
    <tr key={id}>
      <td className={sub ? 'muted' : undefined}>{sub ? `　其中${label}` : label}</td>
      <td className={sub ? 'num muted' : 'num ' + cls(x)}>{B(x)}</td>
    </tr>
  )
  const total = (label: string, x: number) => (
    <tr className="total" key={label}><td>{label}</td><td className={'num ' + cls(x)}>{B(x)}</td></tr>
  )
  const imported = [d.price, d.dividend, d.interest, d.other, ...costs.map(([, x]) => x)].some((x) => !tiny(x))
  const rows: Row[] = m.accounts.filter((a: Row) => !tiny(a.invest_base)).sort((a: Row, c: Row) => Math.abs(c.invest_base) - Math.abs(a.invest_base))
  const when = <>{title}{m.partial && <span className="muted">（到今天）</span>}</>
  const gap = /\d$/.test(title) && !m.partial ? ' ' : ''
  if (!imported && !rows.length) return null
  return (
    <div className="grid2 even">
      <div className="card">
        <h2><span className="t"><span>{when}{gap || '的'}投资涨跌</span>
          <Info>没记的是基金、理财余额的变化</Info>
        </span></h2>
        <table>
          <tbody>
            {imported && line('price', '价格涨跌', d.price)}
            {imported && line('price_realized', '落袋', d.price_realized, true)}
            {imported && line('price_unrealized', '浮盈的变化', d.price_unrealized, true)}
            {imported && line('dividend', '股息', d.dividend)}
            {imported && line('interest', '利息', d.interest)}
            {imported && line('other', '其他', d.other)}
            {imported && total('毛收益', gross)}
            {imported && costs.map(([k, x]) => line(k, k, x))}
            {imported && total('净收益', net)}
            {line('stock', '手记账户的股票', d.stock)}
            {line('stock_realized', '落袋', d.stock_realized, true)}
            {line('stock_unrealized', '浮盈的变化', d.stock_unrealized, true)}
            {line('unrecorded', '没记的', d.unrecorded)}
            {total('投资涨跌', m.components.invest)}
          </tbody>
        </table>
      </div>
      <div className="card">
        <h2><span className="t"><span>{when}{gap}每个账户的投资涨跌</span></span></h2>
        {rows.length === 0 ? <div className="muted">这段时间没有</div> : (
          <div className="scroll">
            <table>
              <thead><tr><th>账户</th><th className="num">原币</th><th className="num">折{curName(base)}</th></tr></thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={`${a.account_id}-${a.currency}`}>
                    <td>{a.name}<span className="muted">（{curName(a.currency)}）</span></td>
                    <td className={'num ' + cls(a.residual_invest)}>{signed(a.residual_invest, a.currency, 0)}</td>
                    <td className={'num ' + cls(a.invest_base)}>{B(a.invest_base)}</td>
                  </tr>
                ))}
                {rows.length > 1 && <tr className="total"><td>合计</td><td /><td className={'num ' + cls(m.components.invest)}>{B(m.components.invest)}</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}

// 每个账户的账的几样进出，一个月的、一年的一样；这段时间全是 0 的几列不画，表窄一点
const FLOW_COLS: { label: string; v: (a: Row) => number }[] = [
  { label: '收入', v: (a) => a.income },
  { label: '其他进来的', v: (a) => a.other_in },
  { label: '转进转出', v: (a) => a.internal + a.opening },
  { label: '贷款进出', v: (a) => a.loans },
  { label: '记了的花出去', v: (a) => a.spent },
]
// 几个月加起来的是浮点数，差一点点的当 0
const nil = (x: number) => Math.abs(x) < 0.005
const flowCols = (rows: Row[]) => FLOW_COLS.filter((c) => rows.some((a) => !nil(c.v(a))))
const z = (x: number, cur: string) => (nil(x) ? '' : money(x, cur))
const multiOf = (rows: Row[]) => (a: Row) => rows.filter((x) => x.account_id === a.account_id).length > 1

// 没记的分两块：银行现金那块是花销、利息这些，持仓和别的账户是投资涨跌（10-28）；两块都有的分两行写
function Residual({ a }: { a: Row }) {
  return (
    <td className="num">
      {[[a.residual_spend, ' 花销等', '花销、利息这些没记的'], [a.residual_invest, ' 投资', '投资涨跌']]
        .filter(([x]) => !nil(x as number)).map(([x, label, title]) => (
          <div key={label} className={cls(x)} title={title}>{z(x, a.currency)}<span className="muted">{label}</span></div>
        ))}
    </td>
  )
}

// 一段时间（一季、一年、近 12 个月……）每个账户的账（12-05 从删掉的「报表」页挪过来，按年的改成哪一段都行）：和一个月的一个样子，
// 期初是那段第一个月的月初（那段才开始记的是开始那天的数），进出、没记的是每个月加起来的（sumMonths）；明细按月取，这里不能点开。
// 整段都是 0 的账户不画
function PeriodDetail({ p, title }: { p: Row; title: string }) {
  const rows: Row[] = p.accounts.filter((a: Row) => [a.start, a.end, a.residual_spend, a.residual_invest, ...FLOW_COLS.map((c) => c.v(a))].some((x) => !nil(x)))
  const cols = flowCols(rows)
  const multi = multiOf(rows)
  if (!rows.length) return null
  return (
    <div className="card">
      <h2>
        <span className="t">{title}每个账户的账{p.partial && <span className="muted">（到今天）</span>}</span>
      </h2>
      <div className="scroll">
        <table className="tight">
          <thead>
            <tr><th>账户</th><th className="num">期初</th>{cols.map((c) => <th key={c.label} className="num">{c.label}</th>)}
              <th className="num">应剩</th><th className="num">期末</th><th className="num">没记的</th></tr>
          </thead>
          <tbody>
            {rows.map((a) => (
              <tr key={`${a.account_id}-${a.currency}`}>
                <td>{a.name}{multi(a) && <span className="muted">（{curName(a.currency)}）</span>}{a.new && <Tag>{ymd(a.from_day)} 开始记</Tag>}</td>
                <td className="num">{money(a.start, a.currency)}</td>
                {cols.map((c) => <td key={c.label} className="num">{z(c.v(a), a.currency)}</td>)}
                <td className="num">{money(a.expected, a.currency)}</td>
                <td className="num">{money(a.end, a.currency)}</td>
                <Residual a={a} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function MonthDetail({ m, s, base, open, reload }: { m: Row; s: PageProps['s']; base: string; open: PageProps['open']; reload: () => Promise<void> }) {
  const rows: Row[] = m.accounts
  const multi = multiOf(rows)
  const [opened, setOpened] = useState<string | null>(null)
  const [detail, setDetail] = useState<Row[] | null>(null)
  function toggle(a: Row) {
    const k = `${a.account_id}-${a.currency}`
    setDetail(null)
    if (opened === k) return setOpened(null)
    setOpened(k)
    api('GET', `/api/monthly/detail?month=${m.month}&account=${a.account_id}&currency=${a.currency}&base=${base}`)
      .then((r: any) => setDetail(r.rows), () => setDetail([]))
  }
  const cols = flowCols(rows)
  const span = cols.length + 6
  return (
    <div className="card">
      {/* 标题两头对齐：「（到今天）」和标题包在一起，不然会被挤到中间 */}
      <h2>
        <span className="t">{m.month} 每个账户的账{m.partial && <span className="muted">（到今天）</span>}</span>
        <span className="tools">
          <button className="btn small" onClick={() => incomeDialog(open, reload, s, null, m.partial ? todayBJ() : m.to)}>记 {m.month.slice(5)} 月的收入</button>
          {!m.partial && <button className="btn small primary" onClick={() => fillDialog(open, reload, m)}>填 {m.month.slice(5)} 月底的余额</button>}
        </span>
      </h2>
      {m.archive && <ArchiveNote m={m} base={base} reload={reload} />}
      {m.income_items.length > 0 && (
        <div className="card-note">收入：{m.income_items.map((i: Row) => `${i.name} ${money(i.amount, i.currency)}`).join('，')}</div>
      )}
      {m.new_accounts.length > 0 && <div className="card-note">这个月开始记的：<Names items={m.new_accounts} />（开始那天的数是新记的，不算增长）</div>}
      <div className="scroll">
        <table className="tight">
          <thead>
            <tr><th>账户</th><th className="num">月初</th>{cols.map((c) => <th key={c.label} className="num">{c.label}</th>)}
              <th className="num">应剩</th><th className="num">月底</th><th className="num">没记的</th><th>月底的数</th></tr>
          </thead>
          <tbody>
            {rows.map((a) => (
              <Fragment key={`${a.account_id}-${a.currency}`}>
              <tr className={'click' + (opened === `${a.account_id}-${a.currency}` ? ' open' : '')} onClick={() => toggle(a)}>
                <td>{a.name}{multi(a) && <span className="muted">（{curName(a.currency)}）</span>}{a.new && <Tag>{md(a.from_day)} 开始记</Tag>}</td>
                <td className="num">{money(a.start, a.currency)}</td>
                {cols.map((c) => <td key={c.label} className="num">{z(c.v(a), a.currency)}</td>)}
                <td className="num">{money(a.expected, a.currency)}</td>
                <td className="num">{money(a.end, a.currency)}</td>
                <Residual a={a} />
                <td>{a.method === 'journal' ? <span className="muted">按交易日志算{Number(a.pending) !== 0 && `，含券商记录还没到的 ${money(Number(a.pending), a.currency)}`}</span>
                  : a.filled_on ? <span className="muted">{md(a.filled_on)} 填的</span>
                    : <span className="muted">按流水算</span>}</td>
              </tr>
              {opened === `${a.account_id}-${a.currency}` && (
                <tr>
                  <td colSpan={span}>
                    {detail === null ? <Loading /> : detail.length === 0 ? <div className="muted">这个月没有明细</div> : (
                      <table className="tight">
                        <thead><tr><th>日期</th><th>是什么</th><th className="num">多少</th><th>从哪来</th></tr></thead>
                        <tbody>
                          {detail.map((d, i) => (
                            <tr key={i}>
                              <td className="date">{d.date ? md(d.date) : ''}</td>
                              <td>{d.what}</td>
                              <td className={'num ' + cls(d.amount)}>{signed(d.amount, a.currency)}</td>
                              <td className="muted">{d.source}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </td>
                </tr>
              )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// 过去的月份和存的时候不一样（第 22 节）：差多少、为什么；认了就按现在的存
const COMP_NAME: Record<string, string> = { income: '收入', other_in: '其他进来的', spend: '花销', invest: '投资涨跌', fx: '汇率', interest: '利息', costs: '手续费' }

function ArchiveNote({ m, base, reload }: { m: Row; base: string; reload: () => Promise<void> }) {
  const a = m.archive
  const [err, setErr] = useState<string | null>(null)
  const parts = Object.entries(a.components as Record<string, number>).map(([k, v]) => `${COMP_NAME[k] ?? k} ${signed(v, base, 0)}`)
  const why: string[] = []
  if (a.records_total) why.push(`记录改了：${(a.records as Row[]).map((r) => `${r.op}${r.table} ${md(r.date)}`).join('、')}${a.records_total > a.records.length ? ` 等 ${a.records_total} 条` : ''}`)
  if (a.imported) why.push('重新导入过')
  if (a.market) why.push('记录和导入都没动，是行情改了')
  const accept = () => api('POST', `/api/monthly/${m.month}/archive`, {}).then(reload, (e) => setErr(e.message))
  return (
    <div className="card-note">
      和 {md(a.archived_at)} 存的比{a.net_end !== 0 && `，月底净资产 ${signed(a.net_end, base, 0)}`}{parts.length > 0 && `：${parts.join('，')}`}；{why.join('；')}{' '}
      <button className="btn small" onClick={accept}>按现在的存</button>
      {err && <span className="error">{err}</span>}
    </div>
  )
}

// 一次填完一个月底各账户的余额：日期写月底，空着的不填
function fillDialog(open: PageProps['open'], reload: () => Promise<void>, m: Row) {
  const rows: Row[] = m.accounts.filter((a: Row) => a.method !== 'journal')
  const key = (a: Row) => `a${a.account_id}_${a.currency}`
  open(
    <FormDialog title={`填 ${m.to} 的余额`} submitLabel="存"
      initial={Object.fromEntries(rows.map((a) => [key(a), a.fill_row?.amount ?? '']))}
      fields={rows.map((a) => ({
        // 有股票的只填现金（余额），不含股票：股票按股数和收盘价算
        key: key(a), label: `${a.name}（${curName(a.currency)}${a.has_holdings ? a.cash_word : ''}）`, type: 'money' as const,
        hint: `按流水${a.has_holdings ? '和买卖' : ''}算 ${money(a.cash_end, a.currency)}${a.filled_on ? `，${md(a.filled_on)} 填过` : ''}`,
      }))}
      extra={<div className="hint">填 {m.to} 那天晚上的数：App 交易明细里每笔后面的余额，或者月结单上的。空着的不填，按流水算</div>}
      onSubmit={async (d) => {
        for (const a of rows) {
          const v = d[key(a)]
          if (v === null || (a.fill_row && Number(a.fill_row.amount) === Number(v))) continue
          await save('balances', a.fill_row, { account_id: a.account_id, currency: a.currency, on_date: m.to, amount: v })
        }
      }}
      onDone={reload} onClose={() => open(null)} />,
  )
}

const RECENT_INCOME = 12

// 记的收入：外面进来的流水，最近的在上面
function Income({ s, open, reload }: { s: PageProps['s']; open: PageProps['open']; reload: () => Promise<void> }) {
  const [all, setAll] = useState(false)
  const rows: Row[] = s.moves.filter((m: Row) => m.kind === 'deposit')
  const names = Object.fromEntries(s.accounts.map((a: Row) => [a.id, a.name]))
  return (
    <div className="card">
      <h2><span className="t">收入</span><span className="tools"><button className="btn small" onClick={() => incomeDialog(open, reload, s, null)} disabled={!s.accounts.length}>记一笔收入</button></span></h2>
      {rows.length === 0 ? (
        <div className="muted">工资、奖金这些到手的钱，到一次记一次税后的数，每月多少不一样没关系；每月对账按记的算收入</div>
      ) : (
        <>
          <div className="scroll">
            <table>
              <thead><tr><th>到账日期</th><th>名目</th><th>进哪个账户</th><th className="num">到手</th><th>备注</th><th /></tr></thead>
              <tbody>
                {(all ? rows : rows.slice(0, RECENT_INCOME)).map((m) => (
                  <tr key={m.id}>
                    <td className="date">{m.on_date}</td>
                    <td>{m.income_name ?? <span className="muted">其他进来的</span>}</td>
                    <td>{names[m.to_account] ?? '—'}</td>
                    <td className="num">{money(Number(m.to_amount), m.to_currency)}</td>
                    <td className="muted">{m.note}</td>
                    <td className="num"><button className="btn small" onClick={() => incomeDialog(open, reload, s, m)}>改</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > RECENT_INCOME && (
            <button className="btn link" onClick={() => setAll(!all)}>{all ? '只看最近的' : `看全部 ${rows.length} 笔`}</button>
          )}
        </>
      )}
    </div>
  )
}
