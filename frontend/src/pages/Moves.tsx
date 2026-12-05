import { Fragment, useState } from 'react'
import type { PageProps } from '../App'
import { save } from '../api'
import { edit, moveFields } from '../forms'
import { cls, foldDaily, inBase, md, money, moveKind, pct, rate, signed, span, todayBJ } from '../fmt'
import { Period, periodRange, usePeriod } from '../period'
import { FormDialog, PageHead, RowMenu, Tag } from '../ui'

// 费用栏里每项的先后：按钱走的顺序，换汇的点差、汇出行收的、路上扣的、到了收款行扣的
const COST_ORDER = ['点差', '汇出行', '电报费', '中转行', '中途扣费', '到账多出', '收款行', '其他']

// 一段时间的费用，按名目分、折本位币（和后端 calc.fx_history 的今年费用一个算法，只是跟着期间）。
// 后端每笔只给了折好的合计（fees_base）：本位币的几项照原数，剩下的按金额分给外币的几项；
// 一笔里有两种以上外币时按现在的汇率定比例（合计不变，只是各项之间的分法近似）
function periodFees(moves: any[], base: string, toCny: (cur: string) => number) {
  const out = { by_kind: {} as Record<string, number>, deducted_base: 0, spread_base: 0, total_base: 0, sent_base: 0, pct: null as number | null }
  for (const m of moves) {
    if (m.kind === 'opening' || m.kind === 'invalid') continue
    const c = m.costs
    const fees: any[] = c.fees
    const own = fees.filter((f) => f.currency === base)
    const other = fees.filter((f) => f.currency !== base)
    const rest = Number(c.fees_base) - own.reduce((t, f) => t + Number(f.amount), 0)
    for (const f of own) out.by_kind[f.kind] = (out.by_kind[f.kind] ?? 0) + Number(f.amount)
    const weight = (f: any) => Number(f.amount) * toCny(f.currency)
    const all = other.reduce((t, f) => t + weight(f), 0)
    for (const f of other) {
      const v = all ? (rest * weight(f)) / all : 0
      out.by_kind[f.kind] = (out.by_kind[f.kind] ?? 0) + v
    }
    out.deducted_base += Number(c.deducted_base)
    out.spread_base += Number(c.spread_base)
    out.total_base += Number(c.total_base)
    if (Number(c.total_base) || ['exchange', 'transfer', 'remit'].includes(m.kind)) out.sent_base += Number(c.sent_base)
  }
  out.pct = out.sent_base ? (out.total_base / out.sent_base) * 100 : null
  return out
}

// 方案第 7、8 节，docs/ui.md 第 8.3 节：页头挑期间（和报表共用一个）；待对账（在途、未匹配的出入金，不跟期间）在最上面；
// 下面这段时间的费用、流水，都占满整行（流水七列，窄了要横着拖）。外币成本 12-05 挪到总览的「按币种」。
// 每个交易日扣的定投一天一条，同一个月的折成一行，点开看每天
export default function Moves({ s, reload, open }: PageProps) {
  const [err, setErr] = useState<string | null>(null)
  const [unfold, setUnfold] = useState<Record<string, boolean>>({})
  const [period, setPeriod] = usePeriod()
  const B = inBase(s)
  // 费用折本位币到个位；不到一块的（到账多几分）写到分，不写成 ¥0
  const Bc = (x: number) => money(x, s.base, x !== 0 && Math.round(Math.abs(x)) === 0 ? 2 : 0)
  const acc = Object.fromEntries(s.accounts.map((a: any) => [a.id, a.name]))
  const side = (id: number | null, cur: string, amt: string | number) => <>{id ? acc[id] : <span className="muted">外部</span>} {money(Number(amt), cur)}</>
  const transit = s.moves.filter((m: any) => m.in_transit)
  const [from, to] = periodRange(period, s.today)
  const moves: any[] = s.moves.filter((m: any) => m.on_date >= from && m.on_date <= to)
  const first = s.moves.length ? s.moves[s.moves.length - 1].on_date : s.today
  const toCny = (cur: string) => (cur === 'CNY' ? 1 : Number(s.rates_now.find((r: any) => r.currency === cur && r.quote === 'CNY')?.rate ?? 1))
  const fees = periodFees(moves, s.base, toCny)
  const feeKinds = Object.keys(fees.by_kind).sort((a, b) => COST_ORDER.indexOf(a) - COST_ORDER.indexOf(b))
  const thisYear = s.today.slice(0, 4)
  const years = [...new Set<string>(s.moves.map((m: any) => m.on_date.slice(0, 4)))].filter((y) => y !== thisYear).sort().reverse()
  const add = () => edit(open, reload, '新增流水', 'moves', moveFields(s), null, undefined, { on_date: todayBJ(), from_currency: 'CNY', to_currency: 'CNY', fees: [] })
  async function arrived(m: any) {
    try {
      const { kind, with_fx, costs, in_transit, transit_overdue, avg_cost_after, realized, id, version, ...row } = m
      await save('moves', m, { ...row, arrived_on: todayBJ() })
      await reload()
    } catch (e: any) {
      setErr(e.message)
    }
  }
  const openMoves: any[] = s.transfers.open_moves
  const openFlows: any[] = s.transfers.open_flows
  const pending = transit.length + openMoves.length + openFlows.length
  // 没配上的流水点「配一笔」：挑这个账户没配上的那些出入金（金额不一样也能配，人认的）
  const pair = (x: any) => open(
    <FormDialog title={`手动匹配：${x.date} ${x.other} → ${x.account} ${money(Math.abs(x.amount), x.currency)}`} submitLabel="匹配"
      initial={{ flow: x.candidates[0]?.id ?? '' }}
      fields={[{ key: 'flow', label: '券商出入金', type: 'select', required: true,
        options: x.candidates.map((f: any): [string, string] => [f.id, `${f.date} ${money(f.amount, x.currency)} ${f.description}`]) }]}
      onSubmit={async (d: any) => { await save('transfer_links', null, { move_id: x.move_id, account_id: x.account_id, flow_id: d.flow }) }}
      onDone={reload} onClose={() => open(null)} />,
  )
  return (
    <div className="stack">
      <PageHead title="流水" sub={<Period value={period} onChange={setPeriod} years={years} max={s.today} dates={[from || first, to]} />}>
        <button className="btn primary" onClick={add} disabled={!s.accounts.length}>新增流水</button>
      </PageHead>

      {/* 待对账：在途的、券商和账本对不上的出入金，一行一笔，不跟期间（docs/ui.md 第 8.4 节） */}
      {pending > 0 && (
        <div className="card">
          <h2><span className="t">待对账 <span className="muted">{pending} 笔</span></span></h2>
          <div className="scroll"><table>
            <thead><tr><th>日期</th><th>摘要</th><th className="num">金额</th><th>状态</th><th /></tr></thead>
            <tbody>
              {transit.map((m: any) => (
                <tr key={m.id}>
                  <td className="date">{m.on_date}</td>
                  <td>{acc[m.from_account] ?? '外部'} → {acc[m.to_account] ?? '外部'}</td>
                  <td className="num">{money(Number(m.from_amount), m.from_currency)}</td>
                  <td>{m.transit_overdue ? <Tag kind="warn" solo>在途超时</Tag> : <Tag solo>在途</Tag>}</td>
                  <td className="num"><span className="row-ops"><button className="btn small primary" onClick={() => arrived(m)}>标记到账</button>
                    <RowMenu items={[['填写到账', () => edit(open, reload, '编辑流水', 'moves', moveFields(s), m)]]} /></span></td>
                </tr>
              ))}
              {openMoves.map((x) => (
                <tr key={`m${x.move_id}-${x.account_id}`}>
                  <td className="date">{x.date}</td>
                  <td>{x.amount > 0 ? `${x.other} → ${x.account}` : `${x.account} → ${x.other}`}</td>
                  <td className="num">{money(x.amount, x.currency)}</td>
                  <td><Tag solo>未匹配</Tag>{x.candidates.length === 0 && <span className="muted"> 券商无记录</span>}</td>
                  <td className="num">{x.candidates.length > 0 && <button className="btn small" onClick={() => pair(x)}>手动匹配</button>}</td>
                </tr>
              ))}
              {openFlows.map((f) => (
                <tr key={`f${f.account_id}-${f.id}`}>
                  <td className="date">{f.date}</td>
                  <td>{f.account} {f.description}</td>
                  <td className="num">{money(f.amount, 'USD')}</td>
                  <td><Tag solo>未匹配</Tag><span className="muted"> 账本无流水</span></td>
                  <td className="num"><button className="btn small" onClick={add}>新增流水</button></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        </div>
      )}
      {err && <div className="error">{err}</div>}

      {/* 费用：跟着期间，一行列各项（折本位币），最后是合计和占汇出金额 */}
      <div className="card">
        <h2><span className="t">费用</span></h2>
        {fees.total_base === 0 && feeKinds.length === 0 ? <div className="muted">暂无数据</div> : (
          <div className="scroll"><table>
            <thead><tr>{feeKinds.map((k) => <th key={k} className="num">{k}</th>)}<th className="num">中途扣费</th><th className="num">点差</th>
              <th className="num">合计</th><th className="num">占汇出金额</th></tr></thead>
            <tbody><tr>
              {feeKinds.map((k) => <td key={k} className="num">{B(fees.by_kind[k])}</td>)}
              <td className="num">{fees.deducted_base ? Bc(fees.deducted_base) : ''}</td>
              <td className="num">{fees.spread_base ? B(fees.spread_base) : ''}</td>
              <td className="num"><b>{B(fees.total_base)}</b></td>
              <td className="num">{pct(fees.pct, 2)}</td>
            </tr></tbody>
          </table></div>
        )}
      </div>

      <div className="card">
        <h2><span className="t">流水 <span className="muted">{moves.length} 笔</span></span></h2>
        {moves.length === 0 ? <div className="muted">暂无数据</div> : (
          <div className="scroll">
            <table>
              <thead><tr><th>日期</th><th>类型</th><th>转出方</th><th>转入方</th><th className="num">成交汇率</th><th className="num">费用</th><th /></tr></thead>
              <tbody>
                {foldDaily(moves, (m: any) => m, (m: any) => `m${m.id}`, s.dca_plans).map((f) => {
                  if (f.items.length === 1) return row(f.items[0])
                  const ms: any[] = f.items
                  const isOpen = !!unfold[f.key]
                  const toggle = () => setUnfold({ ...unfold, [f.key]: !isOpen })
                  const sum = (k: string) => ms.reduce((t, m) => t + Number(m[k]), 0)
                  return (
                    <Fragment key={f.key}>
                      <tr className={'click' + (isOpen ? ' open' : '')} onClick={toggle} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && toggle()}>
                        <td><span className="chev" />{span(ms.map((m) => m.on_date))}</td>
                        <td>定投 <span className="muted">{f.plan.name} · {ms.length} 期</span></td>
                        <td>{side(ms[0].from_account, ms[0].from_currency, sum('from_amount'))}</td>
                        <td>{side(ms[0].to_account, ms[0].to_currency, sum('to_amount'))}</td>
                        <td /><td /><td />
                      </tr>
                      {isOpen && ms.map((m) => row(m, true))}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )

  function row(m: any, sub = false) {
    return (
      <tr key={m.id} className={sub ? 'sub' : undefined}>
        <td className="date">{m.on_date}{m.kind === 'remit' && (m.arrived_on
          ? <div className="muted">{m.arrived_on === m.on_date ? '当天到账' : `${md(m.arrived_on)} 到账`}</div>
          : <div><Tag solo>在途</Tag></div>)}</td>
        <td>{moveKind(m)}{m.income_name && <span className="muted"> {m.income_name}</span>}{m.note && <div className="hint">{m.note}</div>}{m.realized ? <div className={'muted ' + cls(m.realized)}>已实现 {signed(m.realized, s.base, 0)}</div> : null}</td>
        <td>{side(m.from_account, m.from_currency, m.from_amount)}</td>
        <td>{side(m.to_account, m.to_currency, m.to_amount)}{m.avg_cost_after && m.to_currency !== s.base ? <div className="muted">平均成本变为 {rate(m.avg_cost_after)}</div> : null}</td>
        <td className="num">{m.costs.deal_rate ? rate(m.costs.deal_rate) : null}{m.costs.mid_rate && <div className="muted">市场价 {rate(m.costs.mid_rate)}</div>}</td>
        <td className="num costs">{costCell(m.costs, m.from_currency)}</td>
        <td className="num"><button className="btn small" onClick={() => edit(open, reload, '编辑流水', 'moves', moveFields(s), m)}>编辑</button></td>
      </tr>
    )
  }

  // 最上面是折本位币的合计，下面每项一行（名目在左、原币金额在右），最后一共占付出金额的百分之几；什么都没花的空着。
  // 只有一项、本来就是本位币的（只有点差），名目直接写在合计那行，不重复写一遍
  function costCell(c: any, fromCur: string) {
    const items: [string, string, string][] = c.fees.map((f: any) => [f.kind, money(f.amount, f.currency), f.currency])
    if (c.spread_base) items.push(['点差', Bc(c.spread_base), s.base])
    if (c.deducted) items.push([c.deducted > 0 ? '中途扣费' : '到账多出', money(Math.abs(c.deducted), fromCur), fromCur])
    if (items.length === 0) return null
    items.sort((a, b) => COST_ORDER.indexOf(a[0]) - COST_ORDER.indexOf(b[0]))
    const line = (key: string | number, k: string, v: string, main = false) => (
      <div key={key} className="cost-line"><span className="muted">{k}</span><span className={main ? undefined : 'muted'}>{v}</span></div>
    )
    const single = items.length === 1 && items[0][2] === s.base
    return (
      <>
        {single ? line('total', items[0][0], Bc(c.total_base), true) : Bc(c.total_base)}
        {!single && items.map(([k, v], i) => line(i, k, v))}
        {c.pct && Math.abs(c.pct) >= 0.005 ? line('pct', '占汇出金额', pct(c.pct, 2)) : null}
      </>
    )
  }
}
