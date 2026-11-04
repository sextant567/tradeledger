import { Fragment, useState } from 'react'
import type { PageProps } from '../App'
import { save } from '../api'
import { edit, moveFields } from '../forms'
import { cls, curName, foldDaily, inBase, md, money, moveKind, pct, rate, signed, span, todayBJ } from '../fmt'
import { FormDialog, Info, Tag } from '../ui'

// 费用栏里每项的先后：按钱走的顺序，换汇的点差、汇出行收的、路上扣的、到了收款行扣的
const COST_ORDER = ['点差', '汇出行', '电报费', '中转行', '中途扣', '到账多', '收款行', '其他']

// 方案第 7、8 节：在途的在最上面；外币成本和今年的费用并排；下面是全部流水，占满整行（七列，窄了要横着拖）。
// 每个交易日扣的定投一天一条，同一个月的折成一行，点开看每天
export default function Moves({ s, reload, open }: PageProps) {
  const [err, setErr] = useState<string | null>(null)
  const [unfold, setUnfold] = useState<Record<string, boolean>>({})
  const B = inBase(s)
  // 费用折本位币到个位；不到一块的（到账多几分）写到分，不写成 ¥0
  const Bc = (x: number) => money(x, s.base, x !== 0 && Math.round(Math.abs(x)) === 0 ? 2 : 0)
  const name = curName(s.base)
  const acc = Object.fromEntries(s.accounts.map((a: any) => [a.id, a.name]))
  const side = (id: number | null, cur: string, amt: string | number) => <>{id ? acc[id] : <span className="muted">外面</span>} {money(Number(amt), cur)}</>
  const transit = s.moves.filter((m: any) => m.in_transit)
  const add = () => edit(open, reload, '记一笔', 'moves', moveFields(s), null, undefined, { on_date: todayBJ(), from_currency: 'CNY', to_currency: 'CNY', fees: [] })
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
  // 没配上的流水点「配一笔」：挑这个账户没配上的那些出入金（金额不一样也能配，人认的）
  const pair = (x: any) => open(
    <FormDialog title={`配一笔：${x.date} ${x.other} → ${x.account} ${money(Math.abs(x.amount), x.currency)}`} submitLabel="配上"
      initial={{ flow: x.candidates[0]?.id ?? '' }}
      fields={[{ key: 'flow', label: '券商记录的出入金', type: 'select', required: true,
        options: x.candidates.map((f: any): [string, string] => [f.id, `${f.date} ${money(f.amount, x.currency)} ${f.description}`]) }]}
      onSubmit={async (d: any) => { await save('transfer_links', null, { move_id: x.move_id, account_id: x.account_id, flow_id: d.flow }) }}
      onDone={reload} onClose={() => open(null)} />,
  )
  return (
    <div className="stack">
      {(openMoves.length > 0 || openFlows.length > 0) && (
        <div className="card">
          <h2><span className="t">没对上的汇款<Info>汇到导入账户的流水和券商记录的出入金一条对一条：金额一样、日期最近的自动配上，配不上的、有两条一样近的列在这里。开始用账本以前的不对，比导入的记录新的等下次导入</Info></span></h2>
          <div className="scroll"><table>
            <thead><tr><th>日期</th><th>是什么</th><th className="num">多少</th><th /></tr></thead>
            <tbody>
              {openMoves.map((x) => (
                <tr key={`m${x.move_id}-${x.account_id}`}>
                  <td className="date">{x.date}</td>
                  <td>{x.amount > 0 ? `${x.other} → ${x.account}` : `${x.account} → ${x.other}`}<span className="muted">（流水）</span></td>
                  <td className="num">{money(x.amount, x.currency)}</td>
                  <td className="num">{x.candidates.length > 0 ? <button className="btn small" onClick={() => pair(x)}>配一笔</button> : <span className="muted">券商记录里没有</span>}</td>
                </tr>
              ))}
              {openFlows.map((f) => (
                <tr key={`f${f.account_id}-${f.id}`}>
                  <td className="date">{f.date}</td>
                  <td>{f.account} {f.description}<span className="muted">（券商记录，流水里没记）</span></td>
                  <td className="num">{money(f.amount, 'USD')}</td>
                  <td className="num"><button className="btn small" onClick={add}>记一笔</button></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        </div>
      )}
      {transit.length > 0 && (
        <div className="card">
          <h2><span className="t">在途<Info>还没到账的按汇出的金额算进资产，净资产不会在路上少一块</Info></span></h2>
          <div className="scroll"><table>
            <tbody>
              {transit.map((m: any) => (
                <tr key={m.id}>
                  <td>{m.on_date} 汇出{m.transit_overdue && <Tag kind="warn">超过 5 个工作日</Tag>}</td>
                  <td>{side(m.from_account, m.from_currency, m.from_amount)} → {acc[m.to_account]}</td>
                  <td className="num"><button className="btn small primary" onClick={() => arrived(m)}>今天到账了</button>{' '}
                    <button className="btn small" onClick={() => edit(open, reload, '改流水', 'moves', moveFields(s), m)}>填到账</button></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        </div>
      )}
      {err && <div className="error">{err}</div>}

      <div className="grid2 even">
        <div className="card">
          <h2><span className="t">外币成本<Info>汇率、成本都是 1 单位合多少{name}。{name}以外的每种货币按日期顺序追回{name}成本，不管钱后来在哪个账户；汇兑盈亏 = 数量 ×（现在的汇率 − 平均成本）。美元的期初默认填嘉信的累计入金</Info></span></h2>
          {s.fx_pools.length === 0 ? <div className="muted">还没有换过外币</div> : (
            <div className="scroll"><table>
              <thead><tr><th>币种</th><th className="num">数量</th><th className="num">平均成本</th><th className="num">现在的汇率</th><th className="num">汇兑盈亏</th></tr></thead>
              <tbody>
                {s.fx_pools.map((p: any) => (
                  <tr key={p.currency}>
                    <td>{curName(p.currency)}</td>
                    <td className="num">{money(p.qty, p.currency, 0)}</td>
                    <td className="num">{rate(p.avg_cost)}</td>
                    <td className="num">{rate(p.rate)}</td>
                    <td className={'num ' + cls(p.unrealized)}>{signed(p.unrealized, s.base, 0)}{p.realized_year ? <div className="muted">今年已实现 {signed(p.realized_year, s.base, 0)}</div> : null}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
        </div>
        <div className="card">
          <h2>今年的费用</h2>
          <table>
            <tbody>
              {Object.entries(s.fees_year.by_kind).map(([k, v]: any) => <tr key={k}><td>{k}</td><td className="num">{B(v)}</td></tr>)}
              <tr><td>中途扣掉的</td><td className="num">{Bc(s.fees_year.deducted_base)}</td></tr>
              <tr><td>点差</td><td className="num">{B(s.fees_year.spread_base)}</td></tr>
              <tr className="total"><td>一共</td><td className="num">{B(s.fees_year.total_base)}</td></tr>
              <tr><td>占汇出金额</td><td className="num">{pct(s.fees_year.pct, 2)}</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h2>
          <span className="t">流水
            <Info>
              {'换汇、汇款、转账都在「记一笔」里，是什么看从哪到哪：同一个账户不同币种是换汇；不同账户是转账，跨了地区是跨境汇款；外面进来是存入，到外面是取出。'}
              {'成交汇率 = 付出 ÷ 到账；点差 = 成交汇率和当天的市场价（汇率页签上那天的）的差 × 金额，就是换汇时银行多收的钱。'}
              {`费用最上面是折${name}的合计（点差、另外付的、中途扣的），下面每项按原币，最后一共占付出金额的百分之几。`}
              {'每个交易日扣的定投一天一条，同一个月的折成一行，点开看每天。'}
            </Info>
          </span>
          <span className="tools"><button className="btn primary" onClick={add} disabled={!s.accounts.length}>记一笔</button></span>
        </h2>
        {s.moves.length === 0 ? <div className="muted">还没有流水</div> : (
          <div className="scroll">
            <table>
              <thead><tr><th>日期</th><th>是什么</th><th>从</th><th>到</th><th className="num">成交汇率</th><th className="num">费用</th><th /></tr></thead>
              <tbody>
                {foldDaily(s.moves, (m: any) => m, (m: any) => `m${m.id}`, s.dca_plans).map((f) => {
                  if (f.items.length === 1) return row(f.items[0])
                  const ms: any[] = f.items
                  const isOpen = !!unfold[f.key]
                  const toggle = () => setUnfold({ ...unfold, [f.key]: !isOpen })
                  const sum = (k: string) => ms.reduce((t, m) => t + Number(m[k]), 0)
                  return (
                    <Fragment key={f.key}>
                      <tr className={'click' + (isOpen ? ' open' : '')} onClick={toggle} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && toggle()}>
                        <td><span className="chev" />{span(ms.map((m) => m.on_date))}</td>
                        <td>定投 <span className="muted">{f.plan.name}，{ms.length} 天</span></td>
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
          : <div><Tag kind="warn" solo>在途</Tag></div>)}</td>
        <td>{moveKind(m)}{m.income_name && <span className="muted"> {m.income_name}</span>}{m.realized ? <div className={'muted ' + cls(m.realized)}>实现 {signed(m.realized, s.base, 0)}</div> : null}</td>
        <td>{side(m.from_account, m.from_currency, m.from_amount)}</td>
        <td>{side(m.to_account, m.to_currency, m.to_amount)}{m.avg_cost_after && m.to_currency !== s.base ? <div className="muted">之后成本 {rate(m.avg_cost_after)}</div> : null}</td>
        <td className="num">{m.costs.deal_rate ? rate(m.costs.deal_rate) : null}{m.costs.mid_rate && <div className="muted">市场价 {rate(m.costs.mid_rate)}</div>}</td>
        <td className="num costs">{costCell(m.costs, m.from_currency)}</td>
        <td className="num"><button className="btn small" onClick={() => edit(open, reload, '改流水', 'moves', moveFields(s), m)}>改</button></td>
      </tr>
    )
  }

  // 最上面是折本位币的合计，下面每项一行（名目在左、原币金额在右），最后一共占付出金额的百分之几；什么都没花的空着。
  // 只有一项、本来就是本位币的（只有点差），名目直接写在合计那行，不重复写一遍
  function costCell(c: any, fromCur: string) {
    const items: [string, string, string][] = c.fees.map((f: any) => [f.kind, money(f.amount, f.currency), f.currency])
    if (c.spread_base) items.push(['点差', Bc(c.spread_base), s.base])
    if (c.deducted) items.push([c.deducted > 0 ? '中途扣' : '到账多', money(Math.abs(c.deducted), fromCur), fromCur])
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
        {c.pct && Math.abs(c.pct) >= 0.005 ? line('pct', '一共', pct(c.pct, 2)) : null}
      </>
    )
  }
}
