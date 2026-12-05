import { Fragment, useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api, Row } from '../api'
import { CLASS_COLOR } from '../charts'
import { cls, curName, money, pct, signed } from '../fmt'
import { GainBars, HoldingMap, MapItem } from '../investCharts'
import { BarSeries, IndexLines, LegendRow, MonthBars, Waterfall } from '../monthCharts'
import { Info, Loading, Tag } from '../ui'

type Period = 'ytd' | '12m' | 'all'
type Attr = 'group' | 'class' | 'account'
const PERIODS: [Period, string][] = [['ytd', '今年'], ['12m', '近 12 个月'], ['all', '全部']]
const ATTRS: [Attr, string][] = [['group', '按标的'], ['class', '按资产类别'], ['account', '按账户']]
const TOP_ROWS = 12
const TOP_STACK = 5
const MONEY: BarSeries[] = [
  { key: 'principal', label: '净投入', color: 'var(--text-3)' },
  { key: 'invest', label: '投资盈亏', color: 'var(--up-1)', down: 'var(--down-1)' },
  { key: 'fx', label: '汇兑盈亏', color: 'var(--up-2)', down: 'var(--down-2)' },
]
const MONEY_LEGEND: LegendRow[] = [
  { label: '增加', items: [{ color: 'var(--text-3)', label: '净投入' }, { color: 'var(--up-1)', label: '投资盈亏' }, { color: 'var(--up-2)', label: '汇兑盈亏' }] },
  { label: '减少', items: [{ color: 'var(--down-1)', label: '投资盈亏' }, { color: 'var(--down-2)', label: '汇兑盈亏' }] },
]

// 颜色跟着东西走，切时间段不换色：按「全部」那段的先后分位置，撞了往后挪
function paint(keys: string[], order: string[]): Record<string, string> {
  const rank = (k: string) => (order.indexOf(k) < 0 ? order.length : order.indexOf(k))
  const used = new Set<number>()
  const out: Record<string, string> = {}
  for (const k of [...keys].sort((a, b) => rank(a) - rank(b))) {
    let slot = rank(k) % TOP_STACK
    while (used.has(slot)) slot = (slot + 1) % TOP_STACK
    used.add(slot)
    out[k] = `var(--acct-${slot + 1})`
  }
  return out
}

// 方案第 22 节：所有投资账户合起来。算哪些钱和每月的投资涨跌一样：所有股票，加上非银行账户的余额
export default function Invest({ s }: PageProps) {
  const base = s.base ?? 'CNY'
  const [r, setR] = useState<Row | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [period, setPeriod] = useState<Period>('ytd')
  const [attr, setAttr] = useState<Attr>('group')
  const [opened, setOpened] = useState<string | null>(null)
  const [allAttr, setAllAttr] = useState(false)
  useEffect(() => {
    api('GET', `/api/invest?base=${base}`).then((x: any) => { setR(x); setErr(null) }, (e) => setErr(e.message))
  }, [s, base])
  if (err) return <div className="error">{err}</div>
  if (!r) return <Loading page />
  const B = (x: number) => money(x, base, 0)
  const S = (x: number) => signed(x, base, 0)
  const h: Row = r.holdings
  const p: Row = r.periods[period]
  const d: Record<string, number> = p.detail ?? {}
  const places: Record<string, string> = r.places
  const classes: Record<string, string> = r.classes
  if (!h.rows.length && !h.balances.length) return <div className="card muted">还没有投资账户；新增券商、基金账户，或在银行账户里记录股票后按组合计算</div>
  const attrRows: { key: string; label: string; note?: string; value: number }[] =
    attr === 'group' ? p.by_group.map((g: Row) => ({ key: g.key, label: g.key, note: classes[g.class], value: g.value }))
      : attr === 'class' ? p.by_class
        : p.by_account.map((a: Row) => ({ key: String(a.account_id), label: a.name, value: a.value }))
  const shownAttr = allAttr ? attrRows : attrRows.slice(0, TOP_ROWS)
  const points: Row[] = p.series.slice(1)
  const labels = points.map((x) => x.month)
  const partialLast = points.length > 0 && points[points.length - 1].partial
  const moneyValues = Object.fromEntries(MONEY.map((k) => [k.key, points.map((x) => x[k.key])]))
  // 每月赚亏叠起来：按资产类别的一类一块，按标的、账户的最多的几个单独画，别的合成「其他」
  const field = attr === 'group' ? 'by_group' : attr === 'class' ? 'by_class' : 'by_account'
  const stackKeys = (attr === 'class' ? attrRows : attrRows.slice(0, TOP_STACK)).map((a) => a.key)
  const allPeriod: Row = r.periods.all
  const colors = attr === 'class' ? CLASS_COLOR
    : paint(stackKeys, attr === 'group' ? allPeriod.by_group.map((g: Row) => g.key) : allPeriod.by_account.map((a: Row) => String(a.account_id)))
  const stackSeries: BarSeries[] = stackKeys.map((k) => ({ key: k, label: attrRows.find((a) => a.key === k)!.label, color: colors[k] ?? 'var(--text-3)' }))
  const stackValues: Record<string, number[]> = Object.fromEntries(stackKeys.map((k) => [k, points.map((x) => x[field][k] ?? 0)]))
  if (attrRows.length > stackKeys.length) {
    stackSeries.push({ key: 'rest', label: '其他', color: 'var(--text-3)' })
    stackValues.rest = points.map((x) => Object.entries(x[field] as Record<string, number>).filter(([k]) => !stackKeys.includes(k)).reduce((a, [, v]) => a + v, 0))
  }
  const steps = [
    { label: '已实现盈亏', value: d.price_realized ?? 0 },
    { label: '浮动盈亏变动', value: d.price_unrealized ?? 0 },
    { label: '股息', value: d.dividend ?? 0 },
    { label: '利息', value: d.interest ?? 0 },
    { label: '其他', value: d.other ?? 0 },
    { label: '毛盈亏', value: p.gross, total: true },
    { label: '交易费', value: d.fees ?? 0 },
    { label: '融资利息', value: d.margin_interest ?? 0 },
    { label: '预扣税', value: d.tax ?? 0 },
    { label: '净盈亏', value: p.net, total: true },
    { label: '未拆分', value: d.stock ?? 0 },
    { label: '轧差', value: d.unrecorded ?? 0 },
    { label: '投资盈亏', value: p.gain, total: true },
  ]
  const fx: Row = r.fx
  const series = [{ label: '组合', color: 'var(--asset-2)' }, ...(r.bench ? [{ label: r.bench, color: 'var(--text-3)' }] : [])]
  const benchEnd: number | null = p.series.length ? p.series[p.series.length - 1].bench : null
  const hasDrawdown = p.series.some((x: Row) => x.drawdown < 0 || (x.bench_drawdown ?? 0) < 0)
  const mapItems: MapItem[] = [
    ...h.rows.map((x: Row) => ({
      key: x.key, label: x.key, cls: x.class, value: x.value_base, share: x.share,
      rows: [['类别', classes[x.class]], ['市值', money(x.value, x.currency, 0)], ['折' + curName(base), B(x.value_base)], ['占比', x.share === null ? '—' : pct(x.share)],
        ...(x.gain === null ? [] : [['浮动盈亏', signed(x.gain, x.currency, 0)]])] as [string, string][],
    })),
    ...h.balances.map((b: Row) => {
      const share = h.total ? (b.value_base / h.total) * 100 : null
      return {
        key: `b${b.account_id}-${b.currency}`, label: `${b.name} ${curName(b.currency)}`, cls: b.class, value: b.value_base, share,
        rows: [['类别', classes[b.class]], ['余额', money(b.value, b.currency, 0)], ['折' + curName(base), B(b.value_base)], ['占比', share === null ? '—' : pct(share)]] as [string, string][],
      }
    }),
  ]
  return (
    <div>
      <div className="page-tools">
        <span className="seg" role="group" aria-label="看哪段时间">
          {PERIODS.map(([k, label]) => <button key={k} className={period === k ? 'on' : ''} aria-pressed={period === k} onClick={() => setPeriod(k)}>{label}</button>)}
        </span>
      </div>
      <div className="tiles">
        <div className="tile hero">
          <div className="label">投资资产</div>
          <div className="value">{B(h.total)}</div>
          <div className="note">{h.rows.length} 个标的，{h.balances.length} 个账户余额</div>
        </div>
        <div className="tile"><div className="label">{p.label}投资盈亏</div>
          <div className={'value ' + cls(p.gain)}>{S(p.gain)}</div>
          <div className="note">不含汇兑盈亏</div></div>
        <div className="tile"><div className="label">{p.label}收益率（TWR）</div>
          <div className={'value ' + cls(p.return_pct ?? 0)}>{p.return_pct === null ? '—' : `${p.return_pct >= 0 ? '+' : ''}${Number(p.return_pct).toFixed(1)}%`}</div>
          <div className="note">
            {benchEnd !== null && <span className="nw">{r.bench} {benchEnd >= 1 ? '+' : ''}{((benchEnd - 1) * 100).toFixed(1)}%</span>}
            {benchEnd !== null && p.max_drawdown ? '，' : ''}
            {p.max_drawdown ? <span className="nw">最大回撤 {pct(p.max_drawdown)}</span> : ''}
          </div></div>
        <div className="tile"><div className="label">最大持仓</div>
          <div className="value">{h.top1 === null ? '—' : pct(h.top1)}</div>
          <div className="note">{h.top5 === null ? '' : `前 5 大持仓 ${pct(h.top5)}`}</div></div>
      </div>

      <div className="grid2 even">
        <div className="card">
          <h2><span className="t">时间加权收益率</span></h2>
          <IndexLines points={p.series.map((x: Row) => ({ month: x.month, values: r.bench ? [x.index, x.bench] : [x.index] }))} series={series} label="组合时间加权收益率与基准" />
        </div>
        <div className="card">
          <h2><span className="t">回撤</span></h2>
          {p.series.length >= 2 && !hasDrawdown ? <div className="muted">每个月末都创本期新高，没有回撤</div> : (
            <IndexLines points={p.series.map((x: Row) => ({ month: x.month, values: r.bench ? [1 + x.drawdown, x.bench_drawdown === null ? null : 1 + x.bench_drawdown] : [1 + x.drawdown] }))}
              series={series} label="组合与基准的回撤" area />
          )}
        </div>
      </div>

      <div className="card">
        <h2><span className="t">合并持仓</span></h2>
        <HoldingMap items={mapItems} classes={classes} currency={base} label="持仓分布：方块大小是市值，颜色是资产类别" />
        <div className="scroll">
          <table>
            <thead><tr><th>标的</th><th>类别</th><th>资产地区</th><th>账户</th><th className="num">数量</th><th className="num">成本</th><th className="num">市值</th><th className="num">浮动盈亏</th><th className="num">折{curName(base)}</th><th className="num">占比</th></tr></thead>
            <tbody>
              {h.rows.map((x: Row) => (
                <Fragment key={x.key}>
                  <tr className={x.options.length ? 'click' + (opened === x.key ? ' open' : '') : undefined} onClick={x.options.length ? () => setOpened(opened === x.key ? null : x.key) : undefined}>
                    <td>{x.key}{x.name && x.name !== x.key && <span className="muted"> {x.name}</span>}{x.options.length > 0 && <Tag>{x.options.length} 个期权</Tag>}</td>
                    <td>{classes[x.class]}</td>
                    <td>{x.places.map((k: string) => places[k]).join('、')}</td>
                    <td className="muted">{x.accounts.join('、')}</td>
                    <td className="num">{x.quantity ? Number(x.quantity).toLocaleString() : ''}</td>
                    <td className="num">{x.cost_known ? money(x.cost, x.currency, 0) : <span className="muted">未知</span>}</td>
                    <td className="num">{money(x.value, x.currency, 0)}</td>
                    <td className={'num ' + (x.gain === null ? '' : cls(x.gain))}>{x.gain === null ? '' : signed(x.gain, x.currency, 0)}</td>
                    <td className="num">{B(x.value_base)}</td>
                    <td className="num">{x.share === null ? '' : pct(x.share)}</td>
                  </tr>
                  {opened === x.key && x.options.map((o: Row) => (
                    <tr key={o.symbol}>
                      <td colSpan={4} className="muted">　{o.symbol}<span> {o.account}</span></td>
                      <td className="num muted">{Number(o.quantity).toLocaleString()}</td>
                      <td colSpan={3} />
                      <td className="num muted">{B(o.value_base)}</td>
                      <td />
                    </tr>
                  ))}
                </Fragment>
              ))}
              {h.balances.map((b: Row) => (
                <tr key={`b${b.account_id}-${b.currency}`}>
                  <td>{b.name}<span className="muted">（{curName(b.currency)}余额）</span></td>
                  <td>{classes[b.class]}</td>
                  <td>{places[b.place]}</td>
                  <td className="muted">{b.name}</td>
                  <td /><td />
                  <td className="num">{money(b.value, b.currency, 0)}</td>
                  <td />
                  <td className="num">{B(b.value_base)}</td>
                  <td className="num">{h.total ? pct((b.value_base / h.total) * 100) : ''}</td>
                </tr>
              ))}
              <tr className="total"><td colSpan={8}>合计</td><td className="num">{B(h.total)}</td><td /></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h2>
          <span className="t">{p.label}盈亏归因<Info>账户那一行是利息和轧差</Info></span>
          <span className="tools">
            <span className="seg" role="group" aria-label="怎么分">
              {ATTRS.map(([k, label]) => <button key={k} className={attr === k ? 'on' : ''} aria-pressed={attr === k} onClick={() => setAttr(k)}>{label}</button>)}
            </span>
          </span>
        </h2>
        {attrRows.length === 0 ? <div className="muted">本期没有</div> : (
          <div className={'grid2 attr' + (allAttr ? '' : ' even')}>
            <div>
              <MonthBars months={labels} series={stackSeries} values={stackValues} net={points.map((x) => x.gain)} netLabel="投资盈亏" currency={base} partialLast={partialLast}
                label="每月投资盈亏，按标的、资产类别或账户堆叠" />
            </div>
            <div>
              <GainBars rows={shownAttr} total={p.gain} totalLabel="投资盈亏" currency={base} label="本期投资盈亏按标的、资产类别或账户排序" />
              {attrRows.length > TOP_ROWS && <button className="btn link" onClick={() => setAllAttr(!allAttr)}>{allAttr ? '收起' : `展开全部（${attrRows.length} 条）`}</button>}
            </div>
          </div>
        )}
      </div>

      <div className="grid2 even">
        <div className="card">
          <h2><span className="t">投资资产构成</span></h2>
          <MonthBars months={labels} series={MONEY} values={moneyValues} legendRows={MONEY_LEGEND} net={points.map((x) => x.value)} netLabel="投资资产" netPlain currency={base} partialLast={partialLast}
            label="月末投资资产拆成净投入、投资盈亏和汇兑盈亏" />
        </div>
        <div className="card">
          <h2><span className="t">折{curName(base)}盈亏<Info>自开始记录以来，不随所选时间段</Info></span></h2>
          <table>
            <tbody>
              <tr><td>净投入</td><td className="num">{B(fx.total.invested_base)}</td></tr>
              <tr><td>净值</td><td className="num">{B(fx.total.value_base)}</td></tr>
              <tr><td>投资盈亏</td><td className={'num ' + cls(fx.total.invest_gain)}>{S(fx.total.invest_gain)}</td></tr>
              <tr><td>汇兑盈亏</td><td className={'num ' + cls(fx.total.pure_fx)}>{S(fx.total.pure_fx)}</td></tr>
              <tr><td>汇兑成本（点差 + 汇款费用）</td><td className={'num ' + cls(-fx.total.road)}>{S(-fx.total.road)}</td></tr>
              <tr className="total"><td>盈亏</td><td className={'num ' + cls(fx.total.gain)}>{S(fx.total.gain)}</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h2><span className="t">{p.label}毛盈亏到净盈亏<Info>未拆分是手记账户的买卖，轧差是基金、理财余额的变动</Info></span></h2>
        {points.length === 0 ? <div className="muted">本期没有</div> : <Waterfall steps={steps} currency={base} label="从毛盈亏到净盈亏，再到投资盈亏" />}
      </div>

      <div className="card">
        <h2><span className="t">定投和主动</span></h2>
        {r.groups.length === 0 ? <div className="muted">还没有投资账户</div> : (
          <div className="scroll">
            <table>
              <thead><tr><th>用途</th><th className="num">净投入</th><th className="num">净值</th><th className="num">盈亏</th>{r.bench && <th className="num">同等资金买入 {r.bench}</th>}{r.bench && <th className="num">相对基准</th>}</tr></thead>
              <tbody>
                {r.groups.map((g: Row) => (
                  <tr key={g.key}>
                    <td title={g.accounts.join('、')}>{g.label}<span className="muted">（{g.accounts.length} 个账户）</span></td>
                    <td className="num">{B(g.invested)}</td>
                    <td className="num">{B(g.value)}</td>
                    <td className={'num ' + cls(g.gain)}>{S(g.gain)}</td>
                    {r.bench && <td className="num">{g.shadow === null ? '—' : B(g.shadow)}</td>}
                    {r.bench && <td className={'num ' + (g.diff === null ? '' : cls(g.diff))}>{g.diff === null ? '—' : S(g.diff)}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
