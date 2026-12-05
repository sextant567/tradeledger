import { Fragment, useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api, Row, save } from '../api'
import { incomeDialog } from '../forms'
import { CLASS_COLOR, KIND_COLOR, KIND_ORDER, REGION_COLOR } from '../charts'
import { ACCOUNT_KIND, cls, curName, md, money, REGION, signed, todayBJ } from '../fmt'
import { BarSeries, LegendRow, MonthBars } from '../monthCharts'
import { FormDialog, Info, Names, Tag } from '../ui'

// 净资产的变化拆成这几块（利息和手续费合成一块画）；自己的收支贴着 0 线，市场带来的叠在外面。
// 往上的是绿、往下的是红，深浅分来源：投资最深、汇率中间、自己的收支最浅
const flow = (n: number) => ({ color: `var(--up-${n})`, down: `var(--down-${n})` })
const COMP: BarSeries[] = [
  { key: 'income', label: '工资等收入', ...flow(3) },
  { key: 'other_in', label: '其他进来的', ...flow(3) },
  { key: 'spend', label: '花销（倒算）', ...flow(3) },
  { key: 'cost', label: '利息和手续费', ...flow(3) },
  { key: 'invest', label: '投资涨跌', ...flow(1) },
  { key: 'fx', label: '汇率', ...flow(2) },
]
const COMP_LEGEND: LegendRow[] = [
  { label: '涨', items: [{ color: 'var(--up-1)', label: '投资' }, { color: 'var(--up-2)', label: '汇率' }, { color: 'var(--up-3)', label: '工资等收入、其他进来的' }] },
  { label: '跌', items: [{ color: 'var(--down-1)', label: '投资' }, { color: 'var(--down-2)', label: '汇率' }, { color: 'var(--down-3)', label: '花销、利息和手续费' }] },
]
const TRANSIT: BarSeries = { key: 'transit', label: '在途', color: 'var(--text-3)' }
const REGIONS: BarSeries[] = [
  ...['cn', 'hk', 'us', 'sg', 'other'].map((k) => ({ key: k, label: REGION[k], color: REGION_COLOR[k] })),
  TRANSIT,
]
// 按账户的类型：银行、券商、基金、理财和保险、其他（券商账户里的现金算券商）
const KINDS: BarSeries[] = [...KIND_ORDER.map((k) => ({ key: k, label: ACCOUNT_KIND[k], color: KIND_COLOR[k] })), TRANSIT]
// 按资产类别：钱是什么，券商里的现金算现金，银行里的股票算股票（第 22 节）
const CLASSES: BarSeries[] = [...([['cash', '现金'], ['stock', '股票'], ['fund', '基金'], ['wealth', '理财和保险'], ['option', '期权'], ['futures', '期货权益'], ['other', '其他']] as const)
  .map(([k, label]) => ({ key: k, label, color: CLASS_COLOR[k] })), TRANSIT]
type By = 'region' | 'kind' | 'class' | 'account'
const BY: [By, string][] = [['region', '按地区'], ['kind', '按类型'], ['class', '按资产类别'], ['account', '按账户']]
// 按账户只单列余额最多的 5 个（再多一摞太碎），颜色是 --acct-1..5
const TOP_ACCOUNTS = 5

const comp = (m: Row, k: string) => (k === 'cost' ? m.components.interest + m.components.costs : m.components[k])

// 方案第 10 节「每月对账」：每月底手里有多少、净资产涨跌从哪来、按月的表和每个账户的账（按年的是那一年的）、记的收入
export default function Monthly({ s, reload, open }: PageProps) {
  const [r, setR] = useState<Row | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [by, setBy] = useState<By>('region')
  const [openMonth, setOpenMonth] = useState<string | null>(null)
  const [period, setPeriod] = useState<'month' | 'year'>('month')
  const [openYear, setOpenYear] = useState<string | null>(null)
  const base = s.base ?? 'CNY'
  const b = (x: number | null | undefined) => money(x, base, 0)

  useEffect(() => {
    api('GET', `/api/monthly?base=${base}`).then((x) => { setR(x); setErr(null) }, (e) => setErr(e.message))
  }, [s, base])

  if (err) return <div className="error">{err}</div>
  if (!r) return <div className="muted">读数中…</div>
  const months: Row[] = r.months
  // 上面的卡片和下面的明细都看表里点的那个月，没点就是这个月（到今天）
  const years: Row[] = r.years ?? []
  const year = period === 'year' ? years.find((y) => y.year === openYear) ?? years[years.length - 1] : null
  const shown = months.find((m) => m.month === openMonth) ?? months[months.length - 1]
  const labels = months.map((m) => m.month)
  const partialLast = months.length > 0 && months[months.length - 1].partial

  // 按账户画时，最近一个月最多的几个单独画，别的合成「其他」
  const lastByAccount: Record<string, number> = months.length ? months[months.length - 1].by_account_end : {}
  const top = Object.entries(lastByAccount).sort((x, y) => y[1] - x[1]).slice(0, TOP_ACCOUNTS).map(([id]) => id)
  const names = Object.fromEntries(r.accounts.map((a: Row) => [String(a.id), a.name]))
  const kindOf = Object.fromEntries(r.accounts.map((a: Row) => [String(a.id), a.kind]))
  const accountSeries: BarSeries[] = [
    ...top.map((id, i) => ({ key: id, label: names[id], color: `var(--acct-${i + 1})` })),
    { key: 'rest', label: '其他', color: 'var(--text-3)' },
  ]
  const stackSeries = by === 'region' ? REGIONS : by === 'kind' ? KINDS : by === 'class' ? CLASSES : accountSeries
  const stackValues: Record<string, number[]> = {}
  for (const se of stackSeries) {
    stackValues[se.key] = months.map((m) => {
      if (by === 'region') return m.by_region_end[se.key] ?? 0
      if (by === 'class') return m.by_class_end[se.key] ?? 0
      if (by === 'kind') {
        if (se.key === 'transit') return m.by_region_end.transit ?? 0
        return Object.entries(m.by_account_end as Record<string, number>).filter(([id]) => kindOf[id] === se.key).reduce((a, [, v]) => a + v, 0)
      }
      if (se.key !== 'rest') return m.by_account_end[se.key] ?? 0
      const rest = Object.entries(m.by_account_end as Record<string, number>).filter(([id]) => !top.includes(id))
      return rest.reduce((a, [, v]) => a + v, 0) + (m.by_region_end.transit ?? 0)
    })
  }
  const usedSeries = stackSeries.filter((se) => stackValues[se.key].some((v) => v))
  const compValues = Object.fromEntries(COMP.map((c) => [c.key, months.map((m) => comp(m, c.key))]))
  const when = year ? `${year.year} 年` : shown?.partial ? '这个月的' : `${shown?.month} `
  const head = year ?? shown
  const picked = openMonth ? labels.indexOf(openMonth) : null
  const pick = (i: number) => setOpenMonth(labels[i])

  return (
    <div>
      {months.length === 0 && <div className="card muted">还没有账户的余额或流水；填了余额、记了流水以后按月算</div>}
      {head && (
        <div className="tiles">
          <div className="tile hero">
            <div className="label">{head.partial ? '今天的净资产' : year ? `${year.year} 年底净资产` : `${head.month} 月底净资产`}</div>
            <div className="value">{b(head.net_end)}</div>
            <div className="note"><span className="nw">{year ? '比上年底' : '比上月底'} <span className={cls(head.change)}>{signed(head.change, base, 0)}</span></span>
              {head.opening ? <>，<span className="nw">另外新记的 {b(head.opening)}</span></> : ''}</div>
          </div>
          <div className="tile"><div className="label">{when}收入</div><div className="value">{b(head.components.income)}</div>
            <div className="note">{head.income_items.length ? <Names items={head.income_items.map((i: Row) => i.name)} /> : '没记收入'}</div></div>
          <div className="tile"><div className="label">{when}花销</div><div className="value">{b(-head.components.spend)}</div>
            <div className="note">{head.partial ? '月底填了余额才算得全' : '从银行余额倒算，含没记的利息'}</div></div>
          <div className="tile"><div className="label">{when}投资涨跌<Info>含还拿着的浮盈，不含汇率</Info></div>
            <div className={'value ' + cls(head.components.invest)}>{signed(head.components.invest, base, 0)}</div>
            <div className="note">汇率 {signed(head.components.fx, base, 0)}</div></div>
        </div>
      )}

      {months.length > 0 && (
        <div className="grid2 even">
          <div className="card">
            <h2>
              <span className="t">每月底手里有多少<Info>只算资产，不扣贷款</Info></span>
              <span className="tools">
                <span className="seg" role="group" aria-label="怎么分">
                  {BY.map(([k, label]) => <button key={k} className={by === k ? 'on' : ''} aria-pressed={by === k} onClick={() => setBy(k)}>{label}</button>)}
                </span>
              </span>
            </h2>
            <MonthBars months={labels} series={usedSeries} values={stackValues} currency={base} partialLast={partialLast}
              totalLabel="资产合计" showTotals label="每月底各地区、各类型或各账户的资产，叠在一起" picked={picked} onPick={pick} />
          </div>

          <div className="card">
            <h2>
              <span className="t">每月净资产涨跌从哪来
                <Info>花销是银行余额倒算的；借、还的本金不算</Info>
              </span>
            </h2>
            <MonthBars months={labels} series={COMP} values={compValues} legendRows={COMP_LEGEND} net={months.map((m) => m.change)}
              netLabel="净资产变化" currency={base} partialLast={partialLast} label="每月净资产变化拆成收入、其他进来的、投资涨跌、汇率、花销、利息和手续费" picked={picked} onPick={pick} />
          </div>
        </div>
      )}

      {months.length > 0 && (
        <div className="card">
          <h2>
            <span className="t">{year ? '每年' : '每个月'}</span>
            <span className="tools">
              <span className="seg" role="group" aria-label="按月还是按年">
                {([['month', '按月'], ['year', '按年']] as const).map(([k, label]) => (
                  <button key={k} className={period === k ? 'on' : ''} aria-pressed={period === k} onClick={() => setPeriod(k)}>{label}</button>
                ))}
              </span>
            </span>
          </h2>
          <div className="scroll">
            <table>
              <thead><tr><th>{year ? '年份' : '月份'}</th>{COMP.map((c) => <th key={c.key} className="num">{c.label}</th>)}
                <th className="num">净资产变化</th><th className="num">{year ? '年底净资产' : '月底净资产'}</th><th /></tr></thead>
              <tbody>
                {year && [...years].reverse().map((y) => (
                  <tr key={y.year} className={'click' + (year.year === y.year ? ' open' : '')} onClick={() => setOpenYear(y.year)}>
                    <td className="date">{y.year}{y.partial && <span className="muted">（到今天）</span>}</td>
                    {COMP.map((c) => <td key={c.key} className={'num ' + cls(comp(y, c.key))}>{signed(comp(y, c.key), base, 0)}</td>)}
                    <td className={'num ' + cls(y.change)}><b>{signed(y.change, base, 0)}</b></td>
                    <td className="num">{b(y.net_end)}</td>
                    <td>{y.opening !== 0 && <Tag>新记的 {b(y.opening)}</Tag>}</td>
                  </tr>
                ))}
                {!year && [...months].reverse().map((m) => (
                  <tr key={m.month} className={'click' + (shown?.month === m.month ? ' open' : '')} onClick={() => setOpenMonth(m.month)}>
                    <td className="date">{m.month}{m.partial && <span className="muted">（到今天）</span>}</td>
                    {COMP.map((c) => <td key={c.key} className={'num ' + cls(comp(m, c.key))}>{signed(comp(m, c.key), base, 0)}</td>)}
                    <td className={'num ' + cls(m.change)}><b>{signed(m.change, base, 0)}</b></td>
                    <td className="num">{b(m.net_end)}</td>
                    <td>{m.archive && <Tag kind="warn">{m.archive.net_end ? `比存的时候 ${signed(m.archive.net_end, base, 0)}` : '和存的时候不一样'}</Tag>}
                      {m.opening !== 0 && <Tag>新记的 {b(m.opening)}</Tag>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {head && <InvestDetail m={head} title={year ? `${year.year} 年` : head.month} base={base} />}

      {shown && !year && <MonthDetail key={shown.month} m={shown} s={s} base={base} open={open} reload={reload} />}
      {year && <YearDetail y={year} />}

      <Income s={s} open={open} reload={reload} />
    </div>
  )
}

// 投资涨跌拆开（方案第 22 节）：导入账户从毛算到净，手记账户的股票拆不开手续费和股息，只分落袋和浮盈；旁边是这个月每个账户多少
function InvestDetail({ m, title, base }: { m: Row; title: string; base: string }) {
  const d: Record<string, number> = m.invest_detail
  const B = (x: number) => signed(x, base, 0)
  const gross = d.price + d.dividend + d.interest + d.other
  const net = gross + d.fees + d.margin_interest + d.tax
  const costs: [string, number][] = [['交易费', d.fees], ['融资利息', d.margin_interest], ['预扣税', d.tax]]
  const line = (id: string, label: string, x: number, sub = false) => x !== 0 && (
    <tr key={id}>
      <td className={sub ? 'muted' : undefined}>{sub ? `　其中${label}` : label}</td>
      <td className={sub ? 'num muted' : 'num ' + cls(x)}>{B(x)}</td>
    </tr>
  )
  const total = (label: string, x: number) => (
    <tr className="total" key={label}><td>{label}</td><td className={'num ' + cls(x)}>{B(x)}</td></tr>
  )
  const imported = d.price !== 0 || d.dividend !== 0 || d.interest !== 0 || d.other !== 0 || costs.some(([, x]) => x !== 0)
  const rows: Row[] = m.accounts.filter((a: Row) => a.invest_base !== 0).sort((a: Row, c: Row) => Math.abs(c.invest_base) - Math.abs(a.invest_base))
  const label = <>{title}{m.partial && <span className="muted">（到今天）</span>}</>
  if (!imported && !rows.length) return null
  return (
    <div className="grid2 even">
      <div className="card">
        <h2><span className="t"><span>{label} 投资涨跌</span>
          <Info>没拆开的是手记账户的买卖，没记的是基金、理财余额的变化</Info>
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
        <h2><span className="t"><span>{label} 每个账户的投资涨跌</span></span></h2>
        {rows.length === 0 ? <div className="muted">这个月没有</div> : (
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
const flowCols = (rows: Row[]) => FLOW_COLS.filter((c) => rows.some((a) => c.v(a) !== 0))
const z = (x: number, cur: string) => (x ? money(x, cur) : '')
const multiOf = (rows: Row[]) => (a: Row) => rows.filter((x) => x.account_id === a.account_id).length > 1

// 没记的分两块：银行现金那块是花销、利息这些，持仓和别的账户是投资涨跌（10-28）；两块都有的分两行写
function Residual({ a }: { a: Row }) {
  return (
    <td className="num">
      {[[a.residual_spend, ' 花销等', '花销、利息这些没记的'], [a.residual_invest, ' 投资', '投资涨跌']]
        .filter(([x]) => x).map(([x, label, title]) => (
          <div key={label} className={cls(x)} title={title}>{z(x, a.currency)}<span className="muted">{label}</span></div>
        ))}
    </td>
  )
}

// 一年每个账户的账（12-05 从删掉的「报表」页挪过来）：和一个月的一个样子，年初是那年第一个月的月初（那年才开始记的是开始那天的数），
// 进出、没记的是每个月加起来的；明细按月取，这里不能点开。一整年都是 0 的账户不画
function YearDetail({ y }: { y: Row }) {
  const rows: Row[] = y.accounts.filter((a: Row) => [a.start, a.end, a.residual_spend, a.residual_invest, ...FLOW_COLS.map((c) => c.v(a))].some((x) => x))
  const cols = flowCols(rows)
  const multi = multiOf(rows)
  if (!rows.length) return null
  return (
    <div className="card">
      <h2>
        <span className="t"><span>{y.year} 年每个账户的账{y.partial && <span className="muted">（到今天）</span>}</span>
          <Info>没记的 = 年底 − 应剩：银行的是花销，投资账户的是涨跌</Info>
        </span>
      </h2>
      <div className="scroll">
        <table className="tight">
          <thead>
            <tr><th>账户</th><th className="num">年初</th>{cols.map((c) => <th key={c.label} className="num">{c.label}</th>)}
              <th className="num">应剩</th><th className="num">年底</th><th className="num">没记的</th></tr>
          </thead>
          <tbody>
            {rows.map((a) => (
              <tr key={`${a.account_id}-${a.currency}`}>
                <td>{a.name}{multi(a) && <span className="muted">（{curName(a.currency)}）</span>}{a.new && <Tag>{md(a.from_day)} 开始记</Tag>}</td>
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
        <span className="t"><span>{m.month} 每个账户的账{m.partial && <span className="muted">（到今天）</span>}</span>
          <Info>没记的 = 月底 − 应剩：银行的是花销，投资账户的是涨跌</Info>
        </span>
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
                    {detail === null ? <div className="muted">读数中…</div> : detail.length === 0 ? <div className="muted">这个月没有明细</div> : (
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
      <h2><span className="t">收入<Info>只记税后到手的；名目空着的不算收入</Info></span><span className="tools"><button className="btn small" onClick={() => incomeDialog(open, reload, s, null)} disabled={!s.accounts.length}>记一笔收入</button></span></h2>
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
