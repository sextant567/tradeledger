import { Fragment, useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api, Row } from '../api'
import { cls, curName, money, pct, signed } from '../fmt'
import { IndexLines, Waterfall } from '../monthCharts'
import { Info, Tag } from '../ui'

type Period = 'ytd' | '12m' | 'all'
type Attr = 'group' | 'class' | 'account'
const PERIODS: [Period, string][] = [['ytd', '今年'], ['12m', '近 12 个月'], ['all', '全部']]
const ATTRS: [Attr, string][] = [['group', '按标的'], ['class', '按资产类别'], ['account', '按账户']]
const TOP_ROWS = 12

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
  if (!r) return <div className="muted">读数中…</div>
  const B = (x: number) => money(x, base, 0)
  const S = (x: number) => signed(x, base, 0)
  const h: Row = r.holdings
  const p: Row = r.periods[period]
  const d: Record<string, number> = p.detail ?? {}
  const places: Record<string, string> = r.places
  const classes: Record<string, string> = r.classes
  if (!h.rows.length && !h.balances.length) return <div className="card muted">还没有投资账户；加了券商、基金账户，或者在银行里记了股票以后这里合起来算</div>
  const attrRows: { key: string; label: string; note?: string; value: number }[] =
    attr === 'group' ? p.by_group.map((g: Row) => ({ key: g.key, label: g.key, note: classes[g.class], value: g.value }))
      : attr === 'class' ? p.by_class
        : p.by_account.map((a: Row) => ({ key: String(a.account_id), label: a.name, value: a.value }))
  const shownAttr = allAttr ? attrRows : attrRows.slice(0, TOP_ROWS)
  const steps = [
    { label: '价格涨跌', value: d.price ?? 0 },
    { label: '股息', value: d.dividend ?? 0 },
    { label: '利息', value: d.interest ?? 0 },
    { label: '其他', value: d.other ?? 0 },
    { label: '毛收益', value: p.gross, total: true },
    { label: '交易费', value: d.fees ?? 0 },
    { label: '融资利息', value: d.margin_interest ?? 0 },
    { label: '预扣税', value: d.tax ?? 0 },
    { label: '净收益', value: p.net, total: true },
    { label: '没拆开的', value: d.stock ?? 0 },
    { label: '没记的', value: d.unrecorded ?? 0 },
    { label: '投资涨跌', value: p.gain, total: true },
  ]
  const fx: Row = r.fx
  const series = [{ label: '合起来', color: 'var(--asset-2)' }, ...(r.bench ? [{ label: r.bench, color: 'var(--text-3)' }] : [])]
  return (
    <div>
      <div className="tiles">
        <div className="tile hero">
          <div className="label">投资的钱<Info>和每月的投资涨跌算一样的钱：所有股票，加上非银行账户的余额；银行的现金不算</Info></div>
          <div className="value">{B(h.total)}</div>
          <div className="note">{h.rows.length} 只标的，{h.balances.length} 个账户的余额</div>
        </div>
        <div className="tile"><div className="label">{p.label}投资涨跌</div>
          <div className={'value ' + cls(p.gain)}>{S(p.gain)}</div>
          <div className="note">不含汇率</div></div>
        <div className="tile"><div className="label">{p.label}收益率<Info>每月投资涨跌 ÷（月初的钱 + 净投入的一半），按月连乘，不年化；汇率不算在内。手填账户只有月度真数，所以按月算</Info></div>
          <div className={'value ' + cls(p.return_pct ?? 0)}>{p.return_pct === null ? '—' : `${p.return_pct >= 0 ? '+' : ''}${Number(p.return_pct).toFixed(1)}%`}</div>
          </div>
        <div className="tile"><div className="label">最大一只<Info>当现金用的短债 ETF 不算；占投资的钱的百分之几</Info></div>
          <div className="value">{h.top1 === null ? '—' : pct(h.top1)}</div>
          <div className="note">{h.top5 === null ? '' : `最大 5 只 ${pct(h.top5)}`}</div></div>
      </div>

      <div className="grid2 even">
        <div className="card">
          <h2>
            <span className="t">收益率<Info>都从这段开始那天的 0 起，合起来的不含汇率；{r.bench ? `${r.bench} 按美元、含分红` : '导入过交易记录才有基准'}</Info></span>
            <span className="tools">
              <span className="seg" role="group" aria-label="看哪段时间">
                {PERIODS.map(([k, label]) => <button key={k} className={period === k ? 'on' : ''} aria-pressed={period === k} onClick={() => setPeriod(k)}>{label}</button>)}
              </span>
            </span>
          </h2>
          <IndexLines points={p.series.map((x: Row) => ({ month: x.month, values: r.bench ? [x.index, x.bench] : [x.index] }))} series={series} label="合起来的收益率和基准" />
        </div>
        <div className="card">
          <h2><span className="t">{p.label}从毛到净<Info>导入账户从毛收益减到净收益；手记账户的买卖金额含佣金、股息不单独记，写「没拆开的」；基金、理财这些账户余额的变化写「没记的」</Info></span></h2>
          <Waterfall steps={steps} currency={base} label="从毛收益到净收益，再到投资涨跌" />
        </div>
      </div>

      <div className="card">
        <h2><span className="t">合并持仓<Info>同一标的跨账户合起来，期权挂到标的下面（点开看）。成本是加起来的：导入账户先进先出，手记账户平均成本；转进来的股票导出里没有成本，写未知</Info></span></h2>
        <div className="scroll">
          <table>
            <thead><tr><th>标的</th><th>类别</th><th>资产在哪</th><th>账户</th><th className="num">数量</th><th className="num">成本</th><th className="num">市值</th><th className="num">赚了</th><th className="num">折{curName(base)}</th><th className="num">占比</th></tr></thead>
            <tbody>
              {h.rows.map((x: Row) => (
                <Fragment key={x.key}>
                  <tr className={x.options.length ? 'click' + (opened === x.key ? ' open' : '') : undefined} onClick={x.options.length ? () => setOpened(opened === x.key ? null : x.key) : undefined}>
                    <td>{x.key}{x.name && x.name !== x.key && <span className="muted"> {x.name}</span>}{x.options.length > 0 && <Tag>{x.options.length} 个期权</Tag>}</td>
                    <td>{classes[x.class]}</td>
                    <td>{x.place === 'unknown' ? <span className="muted">未知</span> : places[x.place]}</td>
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
                  <td>{b.place === 'unknown' ? <span className="muted">未知</span> : places[b.place]}</td>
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

      <div className="grid2 even">
        <div className="card">
          <h2>
            <span className="t">{p.label}赚亏从哪来<Info>不含汇率；加起来等于投资涨跌。账户自己一行的是利息和没记的</Info></span>
            <span className="tools">
              <span className="seg" role="group" aria-label="怎么分">
                {ATTRS.map(([k, label]) => <button key={k} className={attr === k ? 'on' : ''} aria-pressed={attr === k} onClick={() => setAttr(k)}>{label}</button>)}
              </span>
            </span>
          </h2>
          {attrRows.length === 0 ? <div className="muted">这段时间没有</div> : (
            <>
              <table>
                <tbody>
                  {shownAttr.map((a) => (
                    <tr key={a.key}><td>{a.label}{a.note && <span className="muted">（{a.note}）</span>}</td><td className={'num ' + cls(a.value)}>{S(a.value)}</td></tr>
                  ))}
                  <tr className="total"><td>投资涨跌</td><td className={'num ' + cls(p.gain)}>{S(p.gain)}</td></tr>
                </tbody>
              </table>
              {attrRows.length > TOP_ROWS && <button className="btn link" onClick={() => setAllAttr(!allAttr)}>{allAttr ? '只看前面的' : `看全部 ${attrRows.length} 行`}</button>}
            </>
          )}
        </div>
        <div className="stack">
          <div className="card">
            <h2><span className="t">折成{curName(base)}赚了多少<Info>{'开始以来，银行不算。投资赚的 =（现值 − 投入）× 现在的汇率；第 8 节的平均成本已经含费用和点差，这里另算一份不含它们的：纯汇率 = 投入 ×（现在的汇率 − 不含费用的成本），路费 = 投入 ×（平均成本 − 不含费用的成本）'}</Info></span></h2>
            <table>
              <tbody>
                <tr><td>投进去</td><td className="num">{B(fx.total.invested_base)}</td></tr>
                <tr><td>现在值</td><td className="num">{B(fx.total.value_base)}</td></tr>
                <tr><td>投资赚的</td><td className={'num ' + cls(fx.total.invest_gain)}>{S(fx.total.invest_gain)}</td></tr>
                <tr><td>纯汇率</td><td className={'num ' + cls(fx.total.pure_fx)}>{S(fx.total.pure_fx)}</td></tr>
                <tr><td>路费（换汇的点差、汇款的费用）</td><td className={'num ' + cls(-fx.total.road)}>{S(-fx.total.road)}</td></tr>
                <tr className="total"><td>一共赚了</td><td className={'num ' + cls(fx.total.gain)}>{S(fx.total.gain)}</td></tr>
              </tbody>
            </table>
          </div>
          <div className="card">
            <h2><span className="t">定投和主动<Info>{`开始以来，都折${curName(base)}。第一次记的数当第一笔投入，之后转进转出的日子同样的钱买${r.bench ?? '基准'}（含分红），按当天汇率折成美元，现在值多少。账户的用途在「账户」里改，空着的按有没有定投计划定`}</Info></span></h2>
            {r.groups.length === 0 ? <div className="muted">还没有投资账户</div> : (
              <div className="scroll">
                <table>
                  <thead><tr><th>用途</th><th className="num">投进去</th><th className="num">现在值</th><th className="num">赚了</th>{r.bench && <th className="num">同样的钱买 {r.bench}</th>}{r.bench && <th className="num">比它</th>}</tr></thead>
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
      </div>
    </div>
  )
}
