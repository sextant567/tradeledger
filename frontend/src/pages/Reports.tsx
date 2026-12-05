import { Fragment, ReactNode, useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api, Row } from '../api'
import { cls, curName, md, money, signed, syncName } from '../fmt'
import { Info, Tag } from '../ui'

// 方案第 27 节：月度、年度报表。数都是「每月」页算好的（tradeledger/report.py 只换个摆法、按年加起来）：
// 每月底、每年底各账户和各笔贷款有多少，每月、每年的收支，每年每个账户的账
type View = 'month' | 'year'
type Unit = 'base' | 'orig'
// 一列：at 是取哪个月底的数（月度是那个月，年度是那年最后一个月）
type Col = { key: string; at: string; label: ReactNode }

const ZERO = 0.5 // 不到 0.5 的写成 0，和不带小数的写法一样
const isZero = (v: number | null | undefined) => v === null || v === undefined || Math.abs(v) < ZERO

function head(label: string, partial: boolean): ReactNode {
  return partial ? <>{label}<div className="hint">到今天</div></> : label
}

export default function Reports({ s }: PageProps) {
  const base: string = s.base ?? 'CNY'
  const [r, setR] = useState<Row | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [view, setView] = useState<View>('month')
  const [unit, setUnit] = useState<Unit>('base')
  const [year, setYear] = useState<string | null>(null)

  useEffect(() => {
    api('GET', `/api/report?base=${base}`).then((x) => { setR(x); setErr(null) }, (e) => setErr(e.message))
  }, [s, base])

  if (err) return <div className="error">{err}</div>
  if (!r) return <div className="muted">读数中…</div>
  if (!r.months.length) return <div className="card muted">还没有账户的余额或流水；填了余额、记了流水以后按月算</div>

  const years: Row[] = r.years
  const y: Row = years.find((x) => x.key === year) ?? years[years.length - 1]
  const yLabel = `${y.key} 年${y.partial ? '（到今天）' : ''}`
  const months: Row[] = r.months.filter((m: Row) => m.key.startsWith(y.key))
  const prev: Row | undefined = r.months.find((m: Row) => m.key === `${Number(y.key) - 1}-12`)
  // 月度：上年底 + 那年每个月底；年度：每年底
  const balanceCols: Col[] = view === 'month'
    ? [...(prev ? [{ key: 'prev', at: prev.key, label: `${Number(y.key) - 1} 年底` }] : []),
      ...months.map((m) => ({ key: m.key, at: m.key, label: head(`${Number(m.key.slice(5))} 月`, m.partial) }))]
    : years.map((x) => ({ key: x.key, at: x.last, label: head(`${x.key} 年底`, x.partial) }))
  const flowCols: { key: string; label: ReactNode; f: Row }[] = view === 'month'
    ? [...months.map((m) => ({ key: m.key, label: head(`${Number(m.key.slice(5))} 月`, m.partial), f: r.flows[m.key] })),
      ...(months.length > 1 ? [{ key: 'all', label: head('全年', y.partial), f: r.year_flows[y.key] }] : [])]
    : years.map((x) => ({ key: x.key, label: head(`${x.key} 年`, x.partial), f: r.year_flows[x.key] }))
  const unitName = unit === 'base' ? `折${curName(base)}` : '原币'

  return (
    <div>
      <div className="page-tools">
        <span className="seg" role="group" aria-label="月度还是年度">
          {([['month', '月度'], ['year', '年度']] as const).map(([k, label]) => (
            <button key={k} className={view === k ? 'on' : ''} aria-pressed={view === k} onClick={() => setView(k)}>{label}</button>
          ))}
        </span>
        {years.length > 1 && (
          <span className="seg" role="group" aria-label={view === 'month' ? '看哪一年' : '每个账户的账看哪一年'}>
            {years.map((x) => <button key={x.key} className={y.key === x.key ? 'on' : ''} aria-pressed={y.key === x.key} onClick={() => setYear(x.key)}>{x.key}</button>)}
          </span>
        )}
        <span className="seg" role="group" aria-label="折本位币还是原币">
          {([['base', `折${curName(base)}`], ['orig', '原币']] as const).map(([k, label]) => (
            <button key={k} className={unit === k ? 'on' : ''} aria-pressed={unit === k} onClick={() => setUnit(k)}>{label}</button>
          ))}
        </span>
      </div>

      <div className="card">
        <h2><span className="t">{view === 'month' ? `${y.key} 年每月底的账户和负债` : '每年底的账户和负债'}（{unitName}）
          <Info>
            {view === 'month' ? '每月底' : '每年底'}各账户、各笔贷款有多少；这个月的是到今天。有股票的是现金加市值，{syncName(s)}是交易日志算的净值。
            {unit === 'base' ? `折${curName(base)}按那天的汇率和收盘价。` : '原币各写各的币种，合计那几行还是折' + curName(base) + '。'}
            「—」是那时候还没开始记、没有在途，或者贷款还没借、已经还清{view === 'year' ? '。比上年底含这一年新记的账户' : ''}
          </Info>
        </span></h2>
        <Balances r={r} cols={balanceCols} unit={unit} base={base} change={view === 'year'} />
      </div>

      <div className="card">
        <h2><span className="t">{view === 'month' ? `${y.key} 年每月的收支` : '每年的收支'}（折{curName(base)}）
          <Info>
            {'净资产的涨跌拆成几块，和「每月」页一样：花销是银行的余额倒算的（月初 + 记了的进出 − 月底），含没记的利息；投资涨跌含股票、基金、券商、理财这些的涨跌和收益；'}
            {'利息和手续费是贷款利息、换汇和汇款的费用、点差。新记的是那时候才开始记的账户第一天的数，和还没开始记的账户之间进出的钱，不算涨跌。'}
            {view === 'month' ? '上月底' : '上年底'} + 新记的 + 净资产变化 = {view === 'month' ? '月底' : '年底'}净资产
          </Info>
        </span></h2>
        <Flows cols={flowCols} base={base} end={view === 'month' ? '月底净资产' : '年底净资产'} />
      </div>

      {view === 'year' && (
        <div className="card">
          <h2><span className="t">{yLabel}每个账户的账（{unitName}）
            <Info>
              {'年初 + 新记的 + 收入 + 其他进来的 + 转进转出 + 贷款进出 + 记了的花出去 + 没记的 = 年末。新记的是年中才开始记的账户开始那天的数，这些账户的年初写「—」，合计的年初就是上年底的数（不含在途）。'}
              {'没记的是月底的数和记了的进出差的：银行的现金算花销等，股票、基金、券商、理财算投资涨跌。转进转出含换汇、汇款和定投，路上的费用也在里面。'}
              {unit === 'base' ? `折${curName(base)}的进出按每个月底的汇率，汇率那一列是手里的外币因为汇率变了多少，加起来也正好等于年末` : ''}
            </Info>
          </span></h2>
          <YearAccounts r={r} rows={r.year_accounts[y.key] ?? []} unit={unit} base={base} />
        </div>
      )}
    </div>
  )
}

// 一格数：没有的写「—」；blank 的是 0 留空（进出这类，一屏 ¥0 看不出哪几格有数）
function Cell({ v, cur, sign, strong, blank }: { v: number | null; cur: string; sign?: boolean; strong?: boolean; blank?: boolean }) {
  if (v === null) return <td className="num muted">—</td>
  if (blank && isZero(v)) return <td className="num" />
  const text = sign ? signed(isZero(v) ? 0 : v, cur, 0) : money(isZero(v) ? 0 : v, cur, 0)
  return <td className={'num' + (sign ? ' ' + cls(isZero(v) ? 0 : v) : '')}>{strong ? <b>{text}</b> : text}</td>
}

const sum = (xs: (number | null)[]) => (xs.every((x) => x === null) ? null : xs.reduce<number>((a, x) => a + (x ?? 0), 0))

// 每月底、每年底的账户和负债：按地区分组带小计（原币没有小计），收起来的、关掉的一组折着；下面是在途、资产合计、各笔贷款、负债合计、净资产
// change：年度的多一列「比上年底」（最后一年减前一年，前一年没有的按 0）
function Balances({ r, cols, unit, base, change }: { r: Row; cols: Col[]; unit: Unit; base: string; change?: boolean }) {
  const [openTucked, setOpenTucked] = useState(false)
  const diff = change && cols.length > 1
  const withDiff = (vs: (number | null)[]): (number | null)[] => {
    if (!diff) return vs
    const [a, b] = [vs[vs.length - 2], vs[vs.length - 1]]
    return [...vs, a === null && b === null ? null : (b ?? 0) - (a ?? 0)]
  }
  const cells = (vs: (number | null)[], cur: string, strong?: boolean) => withDiff(vs).map((v, i) => (
    i < cols.length ? <Cell key={cols[i].key} v={v} cur={cur} strong={strong} /> : <Cell key="diff" v={v} cur={cur} sign blank strong={strong} />
  ))
  type Line = { key: string; name: ReactNode; cur: string; values: (number | null)[] }
  const linesOf = (a: Row): Line[] => {
    if (unit === 'base') {
      const values = cols.map((c) => sum(a.currencies.map((x: Row) => x.end[c.at]?.base ?? null)))
      return [{ key: `a${a.id}`, name: a.name, cur: base, values }]
    }
    return a.currencies.map((x: Row) => ({
      key: `a${a.id}-${x.currency}`, cur: x.currency, values: cols.map((c) => x.end[c.at]?.amount ?? null),
      name: <>{a.name}{a.currencies.length > 1 && <span className="muted">（{curName(x.currency)}）</span>}</>,
    }))
  }
  const visible = (l: Line) => l.values.some((v) => !isZero(v))
  const groups = (r.groups as Row[]).map((g) => {
    const lines = (r.accounts as Row[]).filter((a) => a.group === g.key).flatMap(linesOf).filter(visible)
    return { key: g.key as string, label: g.label as string, lines, total: cols.map((_, i) => sum(lines.map((l) => l.values[i]))) }
  }).filter((g) => g.lines.length > 0)

  const transit: Line[] = unit === 'base'
    ? [{ key: 'transit', name: '在途', cur: base, values: cols.map((c) => { const v = r.transit[c.at]?.base; return isZero(v) ? null : v }) }]
    : [...new Set(cols.flatMap((c) => Object.keys(r.transit[c.at]?.by_currency ?? {})))].map((cur) => ({
      key: `transit-${cur}`, name: <>在途<span className="muted">（{curName(cur)}）</span></>, cur,
      values: cols.map((c) => { const v = r.transit[c.at]?.by_currency?.[cur]; return isZero(v) ? null : v }),
    }))
  const loans: Line[] = (r.loans as Row[]).map((l) => ({
    key: `l${l.id}`, name: l.name, cur: unit === 'base' ? base : l.currency,
    values: cols.map((c) => { const v = l.end[c.at]?.[unit === 'base' ? 'base' : 'amount']; return isZero(v) ? null : v }),
  })).filter(visible)
  const total = (k: string) => cols.map((c) => r.totals[c.at]?.[k] ?? null)
  const baseNote = unit === 'orig' ? <span className="muted">（折{curName(base)}）</span> : null

  const row = (l: Line, indent = true) => (
    <tr key={l.key}>
      <td className={indent ? 'in' : undefined}>{l.name}</td>
      {cells(l.values, l.cur)}
    </tr>
  )
  return (
    <div className="scroll">
      <table className="tight report">
        <thead><tr><th>账户</th>{cols.map((c) => <th key={c.key} className="num">{c.label}</th>)}{diff && <th className="num">比上年底</th>}</tr></thead>
        <tbody>
          {groups.map((g) => {
            const folded = g.key === 'tucked' && !openTucked
            const fold = g.key === 'tucked'
            return (
              <Fragment key={g.key}>
                <tr className={'group' + (fold ? ' fold click' + (openTucked ? ' open' : '') : '')} onClick={fold ? () => setOpenTucked(!openTucked) : undefined}
                  aria-expanded={fold ? openTucked : undefined}>
                  <td>{fold && <span className="chev" />}{g.label}{fold && <span className="muted">（{g.lines.length} 个）</span>}</td>
                  {unit === 'base' ? cells(g.total, base) : withDiff(g.total).map((_, i) => <td key={i} />)}
                </tr>
                {!folded && g.lines.map((l) => row(l))}
              </Fragment>
            )
          })}
          {transit.filter(visible).map((l) => row(l, false))}
          <tr className="total"><td>资产合计{baseNote}</td>{cells(total('assets'), base)}</tr>
          {loans.length > 0 && (
            <>
              <tr className="group"><td>负债</td>{withDiff(cols.map(() => null)).map((_, i) => <td key={i} />)}</tr>
              {loans.map((l) => row(l))}
              <tr className="total"><td>负债合计{baseNote}</td>{cells(total('debt'), base)}</tr>
            </>
          )}
          <tr className="total"><td>净资产{baseNote}</td>{cells(total('net'), base, true)}</tr>
        </tbody>
      </table>
    </div>
  )
}

// 每月、每年的收支：一行一块，收入按名目再分几行；净资产变化 = 上面几块加起来，再加新记的是期末净资产
function Flows({ cols, base, end }: { cols: { key: string; label: ReactNode; f: Row }[]; base: string; end: string }) {
  const names = [...new Set(cols.flatMap((c) => (c.f.income_items as Row[]).map((i) => i.name as string)))]
  const income = (c: { f: Row }, name: string) => (c.f.income_items as Row[]).find((i) => i.name === name)?.base ?? 0
  const lines: [string, ReactNode, (f: Row) => number][] = [
    ['other_in', '其他进来的', (f) => f.other_in],
    ['spend', '花销（倒算）', (f) => f.spend],
    ['cost', '利息和手续费', (f) => f.cost],
    ['invest', '投资涨跌', (f) => f.invest],
    ['fx', '汇率', (f) => f.fx],
  ]
  const shown = (get: (f: Row) => number) => cols.some((c) => !isZero(get(c.f)))
  return (
    <div className="scroll">
      <table className="tight report">
        <thead><tr><th>　</th>{cols.map((c) => <th key={c.key} className="num">{c.label}</th>)}</tr></thead>
        <tbody>
          <tr><td>工资等收入</td>{cols.map((c) => <Cell key={c.key} v={c.f.income} cur={base} sign blank />)}</tr>
          {names.length > 1 && names.map((n) => (
            <tr key={n}><td className="in muted">{n}</td>{cols.map((c) => <td key={c.key} className="num muted">{isZero(income(c, n)) ? '' : money(income(c, n), base, 0)}</td>)}</tr>
          ))}
          {lines.filter(([, , get]) => shown(get)).map(([k, label, get]) => (
            <tr key={k}><td>{label}</td>{cols.map((c) => <Cell key={c.key} v={get(c.f)} cur={base} sign blank />)}</tr>
          ))}
          <tr className="total"><td>净资产变化</td>{cols.map((c) => <Cell key={c.key} v={c.f.change} cur={base} sign strong />)}</tr>
          {shown((f) => f.opening) && (
            <tr><td>新记的</td>{cols.map((c) => <td key={c.key} className="num muted">{isZero(c.f.opening) ? '' : signed(c.f.opening, base, 0)}</td>)}</tr>
          )}
          <tr className="total"><td>{end}</td>{cols.map((c) => <Cell key={c.key} v={c.f.net_end} cur={base} />)}</tr>
        </tbody>
      </table>
    </div>
  )
}

// 一年每个账户的账：年初、新记的（年中才开始记的账户开始那天的数）、几样进出、没记的、（折本位币的多一列汇率）、年末；全是 0 的那几列不画
const YEAR_COLS: [string, string][] = [
  ['new', '新记的'], ['income', '收入'], ['other_in', '其他进来的'], ['transfer', '转进转出'], ['loans', '贷款进出'], ['spent', '记了的花出去'],
  ['residual_spend', '花销等（倒算）'], ['residual_invest', '投资涨跌'], ['fx', '汇率'],
]

function YearAccounts({ r, rows, unit, base }: { r: Row; rows: Row[]; unit: Unit; base: string }) {
  const [openTucked, setOpenTucked] = useState(false)
  const acct = Object.fromEntries((r.accounts as Row[]).map((a) => [a.id, a]))
  type Line = { key: string; id: number; name: ReactNode; cur: string; v: Record<string, number>; endBase: number; started: string | null }
  const lines: Line[] = []
  if (unit === 'base') {
    // 一个账户几种货币合成一行
    const by = new Map<number, Line>()
    for (const x of rows) {
      const got: Line = by.get(x.account_id) ?? { key: `a${x.account_id}`, id: x.account_id, name: x.name, cur: base, v: {}, endBase: 0, started: x.started }
      for (const [k, v] of Object.entries(x.base as Record<string, number>)) got.v[k] = (got.v[k] ?? 0) + v
      got.endBase += x.base.end
      if (x.started && (!got.started || x.started < got.started)) got.started = x.started
      by.set(x.account_id, got)
    }
    lines.push(...by.values())
  } else {
    const multi = (id: number) => rows.filter((x) => x.account_id === id).length > 1
    for (const x of rows) {
      lines.push({ key: `a${x.account_id}-${x.currency}`, id: x.account_id, cur: x.currency, v: x.orig, endBase: x.base.end, started: x.started,
        name: <>{x.name}{multi(x.account_id) && <span className="muted">（{curName(x.currency)}）</span>}</> })
    }
  }
  const groupOf = (l: Line) => acct[l.id]?.group ?? 'other'
  const live = lines.filter((l) => !isZero(l.v.start) || !isZero(l.v.end) || YEAR_COLS.some(([k]) => !isZero(l.v[k])))
  const cols = YEAR_COLS.filter(([k]) => (k !== 'fx' || unit === 'base') && live.some((l) => !isZero(l.v[k])))
  const groups = (r.groups as Row[]).map((g) => ({ key: g.key as string, label: g.label as string, lines: live.filter((l) => groupOf(l) === g.key) }))
    .filter((g) => g.lines.length > 0)
  const total = (ls: Line[], k: string) => ls.reduce((a, l) => a + (l.v[k] ?? 0), 0)
  const totalBase = (ls: Line[]) => ls.reduce((a, l) => a + l.endBase, 0)

  if (!live.length) return <div className="muted">这一年没有账户的数</div>
  const sumRow = (key: string, label: ReactNode, ls: Line[], className: string, onClick?: () => void, expanded?: boolean) => (
    <tr key={key} className={className} onClick={onClick} aria-expanded={expanded}>
      <td>{label}</td>
      {unit === 'base' ? (
        <>
          <Cell v={ls.every((l) => l.started && isZero(l.v.start)) ? null : total(ls, 'start')} cur={base} />
          {cols.map(([k]) => <Cell key={k} v={total(ls, k)} cur={base} sign={k !== 'new'} blank />)}
          <Cell v={total(ls, 'end')} cur={base} />
        </>
      ) : (
        <>{Array.from({ length: cols.length + 2 }, (_, i) => <td key={i} />)}<Cell v={totalBase(ls)} cur={base} /></>
      )}
    </tr>
  )
  return (
    <div className="scroll">
      <table className="tight report">
        <thead>
          <tr><th>账户</th><th className="num">年初</th>{cols.map(([k, label]) => <th key={k} className="num">{label}</th>)}<th className="num">年末</th>
            {unit === 'orig' && <th className="num">年末折{curName(base)}</th>}</tr>
        </thead>
        <tbody>
          {groups.map((g) => {
            const fold = g.key === 'tucked'
            return (
              <Fragment key={g.key}>
                {sumRow(`g-${g.key}`, <>{fold && <span className="chev" />}{g.label}{fold && <span className="muted">（{g.lines.length} 个）</span>}</>, g.lines,
                  'group' + (fold ? ' fold click' + (openTucked ? ' open' : '') : ''), fold ? () => setOpenTucked(!openTucked) : undefined, fold ? openTucked : undefined)}
                {(!fold || openTucked) && g.lines.map((l) => (
                  <tr key={l.key}>
                    <td className="in">{l.name}{l.started && <Tag>{md(l.started)} 开始记</Tag>}</td>
                    <Cell v={l.started && isZero(l.v.start) ? null : l.v.start} cur={l.cur} />
                    {cols.map(([k]) => <Cell key={k} v={l.v[k] ?? 0} cur={l.cur} sign={k !== 'new'} blank />)}
                    <Cell v={l.v.end} cur={l.cur} />
                    {unit === 'orig' && <Cell v={l.endBase} cur={base} />}
                  </tr>
                ))}
              </Fragment>
            )
          })}
          {sumRow('total', <>合计{unit === 'orig' && <span className="muted">（折{curName(base)}）</span>}</>, live, 'total')}
        </tbody>
      </table>
    </div>
  )
}
