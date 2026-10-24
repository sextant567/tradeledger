import { useState } from 'react'
import type { PageProps } from '../App'
import { save } from '../api'
import { edit, moveFields } from '../forms'
import { cls, md, money, moveKind, num, pct, signed, todayBJ, yuan } from '../fmt'
import { Tag } from '../ui'

// 方案第 7、8 节：记一笔；在途的在最上面；全部流水；右边是外币成本和今年的费用
export default function Moves({ s, reload, open }: PageProps) {
  const [err, setErr] = useState<string | null>(null)
  const acc = Object.fromEntries(s.accounts.map((a: any) => [a.id, a.name]))
  const side = (id: number | null, cur: string, amt: string) => <>{id ? acc[id] : <span className="muted">外面</span>} {money(Number(amt), cur)}</>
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
  return (
    <div className="split">
      <div className="stack">
        {transit.length > 0 && (
          <div className="card">
            <h2>在途</h2>
            <table>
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
            </table>
            <div className="hint">还没到账的按汇出的金额算进资产，净资产不会在路上少一块</div>
          </div>
        )}
        {err && <div className="error">{err}</div>}
        <div className="card">
          <h2>流水<span className="tools"><button className="btn primary" onClick={add} disabled={!s.accounts.length}>记一笔</button></span></h2>
          <div className="hint" style={{ marginBottom: 8 }}>换汇、汇款、转账都是这一个表单。是什么看从哪到哪：同一个账户不同币种是换汇；不同账户是转账，跨了地区是跨境汇款；外面进来是存入，到外面是取出</div>
          {s.moves.length === 0 ? <div className="muted">还没有流水</div> : (
            <div className="scroll">
              <table>
                <thead><tr><th>日期</th><th>是什么</th><th>从</th><th>到</th><th className="num">成交汇率</th><th className="num">点差</th><th className="num">费用</th><th>到账</th><th /></tr></thead>
                <tbody>
                  {s.moves.map((m: any) => (
                    <tr key={m.id}>
                      <td>{m.on_date}</td>
                      <td>{moveKind(m)}{m.realized ? <div className={'muted ' + cls(m.realized)}>实现 {signed(m.realized, 'CNY', 0)}</div> : null}</td>
                      <td>{side(m.from_account, m.from_currency, m.from_amount)}</td>
                      <td>{side(m.to_account, m.to_currency, m.to_amount)}{m.avg_cost_after && m.to_currency !== 'CNY' ? <div className="muted">之后成本 {num(m.avg_cost_after, 4)}</div> : null}</td>
                      <td className="num">{m.costs.deal_rate ? num(m.costs.deal_rate, 4) : '—'}{m.costs.mid_rate && <div className="muted">中间价 {num(m.costs.mid_rate, 4)}</div>}</td>
                      <td className="num">{m.costs.spread_cny ? yuan(m.costs.spread_cny) : '—'}</td>
                      <td className="num">
                        {m.costs.fees_cny || m.costs.deducted_cny ? yuan(m.costs.fees_cny + m.costs.deducted_cny) : '—'}
                        {m.costs.deducted > 0 && <div className="muted">中途扣 {money(m.costs.deducted, m.from_currency)}</div>}
                        {m.costs.pct ? <div className="muted">一共 {pct(m.costs.pct, 2)}</div> : null}
                      </td>
                      <td>{m.kind === 'remit' ? (m.arrived_on ? md(m.arrived_on) : <Tag kind="warn">在途</Tag>) : ''}</td>
                      <td className="num"><button className="btn small" onClick={() => edit(open, reload, '改流水', 'moves', moveFields(s), m)}>改</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="hint">成交汇率 = 付出 ÷ 到账；点差 = 成交汇率和当天中间价（Yahoo）的差 × 金额，就是换汇时银行多收的钱</div>
        </div>
      </div>

      <div className="stack">
        <div className="card">
          <h2>外币成本</h2>
          {s.fx_pools.length === 0 ? <div className="muted">还没有换过外币</div> : (
            <div className="scroll"><table>
              <thead><tr><th>币种</th><th className="num">数量</th><th className="num">平均成本</th><th className="num">现在</th><th className="num">汇兑盈亏</th></tr></thead>
              <tbody>
                {s.fx_pools.map((p: any) => (
                  <tr key={p.currency}>
                    <td>{p.currency}</td>
                    <td className="num">{money(p.qty, p.currency, 0)}</td>
                    <td className="num">{p.avg_cost ? num(p.avg_cost, 4) : '—'}</td>
                    <td className="num">{p.rate ? num(p.rate, 4) : '—'}</td>
                    <td className={'num ' + cls(p.unrealized)}>{signed(p.unrealized, 'CNY', 0)}{p.realized_year ? <div className="muted">今年已实现 {signed(p.realized_year, 'CNY', 0)}</div> : null}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
          <div className="hint" style={{ marginTop: 8 }}>每种外币按日期顺序追回人民币成本，不管钱后来在哪个账户。还没换回人民币的：数量 ×（现在的汇率 − 平均成本）。美元的期初默认填嘉信的累计入金</div>
        </div>
        <div className="card">
          <h2>今年的费用</h2>
          <table>
            <tbody>
              {Object.entries(s.fees_year.by_kind).map(([k, v]: any) => <tr key={k}><td>{k}</td><td className="num">{yuan(v)}</td></tr>)}
              <tr><td>中途扣掉的</td><td className="num">{yuan(s.fees_year.deducted_cny)}</td></tr>
              <tr><td>点差</td><td className="num">{yuan(s.fees_year.spread_cny)}</td></tr>
              <tr><td><b>一共</b></td><td className="num"><b>{yuan(s.fees_year.total_cny)}</b></td></tr>
              <tr><td>占汇出金额</td><td className="num">{pct(s.fees_year.pct, 2)}</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
