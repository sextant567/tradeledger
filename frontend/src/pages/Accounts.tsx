import { Fragment, useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { accountFields, balanceFields, dcaFields, del, edit, foreignIncomeFields } from '../forms'
import { cls, FREQ, md, METHOD, money, moveKind, num, pct, REGION, signed, todayBJ, WEEKDAY, yuan } from '../fmt'
import { FormDialog, Tag } from '../ui'

// 方案第 5 节：一个账户一行；点开改持仓、填余额、看流水和定投计划；嘉信下面是人民币口径。最下面是境外收益的按年汇总（第 11 节）
export default function Accounts(props: PageProps) {
  const { s, reload, open } = props
  const [openId, setOpenId] = useState<number | null>(null)
  return (
    <div className="stack">
      <div className="card">
        <h2>账户
          <span className="tools"><button className="btn primary" onClick={() => edit(open, reload, '加一个账户', 'accounts', accountFields, null, undefined, { region: 'cn', kind: 'bank', method: 'balance' })}>加一个账户</button></span>
        </h2>
        {s.accounts.length === 0 && <div className="muted">还没有账户</div>}
        {s.accounts.length > 0 && (
          <div className="scroll">
            <table>
              <thead><tr><th>名称</th><th>地区</th><th>记法</th><th>币种</th><th className="num">现值</th><th className="num">投入</th><th className="num">收益</th><th className="num">折人民币</th><th>上次更新</th></tr></thead>
              <tbody>
                {s.accounts.map((a: any) => {
                  const rows = a.rows.length ? a.rows : [null]
                  return (
                    <Fragment key={a.id}>
                      {rows.map((r: any, i: number) => (
                        <tr key={i} className={'click' + (openId === a.id ? ' open' : '') + (a.closed ? ' dim' : '')} onClick={() => setOpenId(openId === a.id ? null : a.id)}>
                          {i === 0 && <td rowSpan={rows.length}>{a.name}{a.last4 && <span className="muted"> ·{a.last4}</span>}{a.closed && <Tag>关掉了</Tag>}</td>}
                          {i === 0 && <td rowSpan={rows.length}>{REGION[a.region]}</td>}
                          {i === 0 && <td rowSpan={rows.length}>{METHOD[a.method]}</td>}
                          {r ? (
                            <>
                              <td>{r.currency}</td>
                              <td className="num">{money(r.value, r.currency)}</td>
                              {/* 银行账户是钱进进出出的地方，投入、收益没有意义 */}
                              <td className="num">{a.kind === 'bank' ? <span className="muted">—</span> : money(r.invested, r.currency)}</td>
                              <td className={'num ' + (a.kind === 'bank' ? '' : cls(r.gain))}>
                                {a.kind === 'bank' ? <span className="muted">—</span> : <>{signed(r.gain, r.currency)}{r.invested > 0 && <span className="muted">（{pct(r.gain_pct)}）</span>}</>}
                              </td>
                              <td className="num">{yuan(r.value_cny)}</td>
                            </>
                          ) : <td colSpan={5} className="muted">还没有余额</td>}
                          {i === 0 && <td rowSpan={rows.length}>{a.updated_on ? md(a.updated_on) : '—'}{a.stale && <Tag kind="warn">超过 40 天</Tag>}</td>}
                        </tr>
                      ))}
                      {a.cny_view && (
                        <tr className="dim">
                          <td colSpan={3} className="muted" style={{ paddingLeft: 24 }}>人民币口径</td>
                          <td colSpan={6} className="wrap">
                            投进去 {yuan(a.cny_view.invested_cny)}（平均成本 {num(a.cny_view.avg_cost, 4)}）· 现值 {yuan(a.cny_view.value_cny)} ·
                            赚 <span className={cls(a.cny_view.gain_cny)}>{signed(a.cny_view.gain_cny, 'CNY', 0)}</span>：
                            投资 <span className={cls(a.cny_view.investment_gain)}>{signed(a.cny_view.investment_gain, 'CNY', 0)}</span>、
                            汇率 <span className={cls(a.cny_view.fx_gain)}>{signed(a.cny_view.fx_gain, 'CNY', 0)}</span>
                          </td>
                        </tr>
                      )}
                      {openId === a.id && <tr className="detail"><td colSpan={9}><AccountDetail a={a} {...props} /></td></tr>}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h2>定投计划
          <span className="tools"><button className="btn" disabled={!s.accounts.length} onClick={() => edit(open, reload, '加一个定投计划', 'dca_plans', dcaFields(s), null, undefined, { currency: 'CNY', freq: 'monthly', start_on: todayBJ() })}>加一个定投计划</button></span>
        </h2>
        {s.dca_plans.length === 0 ? <div className="muted">还没有定投计划</div> : (
          <table>
            <thead><tr><th>买什么</th><th>账户</th><th>频率</th><th className="num">每期</th><th className="num">折每月</th><th>下次</th><th>已扣几期</th><th /></tr></thead>
            <tbody>
              {s.dca_plans.map((p: any) => (
                <tr key={p.id} className={p.active ? '' : 'dim'}>
                  <td>{p.name}{p.symbol && <span className="muted"> {p.symbol}</span>}{!p.active && <Tag>{p.paused_on ? '暂停了' : '结束了'}</Tag>}</td>
                  <td>{s.accounts.find((a: any) => a.id === p.account_id)?.name}</td>
                  <td>{FREQ[p.freq]} {p.freq === 'monthly' ? `${p.day} 号` : WEEKDAY[p.day]}</td>
                  <td className="num">{money(Number(p.amount), p.currency)}</td>
                  <td className="num">{money(p.monthly_amount, p.currency)}</td>
                  <td>{p.next_due ? md(p.next_due) : '—'}</td>
                  <td>{p.done_count}</td>
                  <td className="num"><button className="btn small" onClick={() => edit(open, reload, `改 ${p.name}`, 'dca_plans', dcaFields(s), p)}>改</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <ForeignIncome {...props} />
    </div>
  )
}

function AccountDetail({ a, s, reload, open }: any) {
  const moves = s.moves.filter((m: any) => m.from_account === a.id || m.to_account === a.id).slice(0, 20)
  const acc = Object.fromEntries(s.accounts.map((x: any) => [x.id, x.name]))
  const lastCur = a.rows[0]?.currency ?? (a.region === 'hk' ? 'HKD' : a.region === 'us' ? 'USD' : 'CNY')
  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="tools">
        <button className="btn" onClick={() => edit(open, reload, `改 ${a.name}`, 'accounts', accountFields, a)}>改账户</button>
        {a.method !== 'polaris' && (
          <button className="btn primary" onClick={() => edit(open, reload, a.method === 'holdings' ? `${a.name}：填现金` : `${a.name}：填余额`, 'balances',
            balanceFields(a.method), null, { account_id: a.id }, { currency: lastCur, on_date: todayBJ(), is_opening: a.balances.length === 0 })}>
            {a.method === 'holdings' ? '填现金' : '填余额'}
          </button>
        )}
        {a.method === 'holdings' && <button className="btn primary" onClick={() => open(<PositionsDialog a={a} reload={reload} close={() => open(null)} />)}>改持仓</button>}
        {a.method === 'polaris' && <button className="btn" onClick={() => open(
          <FormDialog title="手填嘉信" submitLabel="记下" initial={{ day: todayBJ() }}
            fields={[{ key: 'day', label: '截至哪天', type: 'date', required: true }, { key: 'equity', label: '净值（美元）', type: 'money', required: true },
              { key: 'deposits', label: '累计入金（美元）', type: 'money', required: true }]}
            onSubmit={(d) => api('POST', '/api/polaris/manual', d)} onDone={reload} onClose={() => open(null)} />,
        )}>Polaris 没开：手填一次</button>}
        {a.note && <span className="muted">{a.note}</span>}
      </div>
      {a.method === 'polaris' && s.polaris && (
        <div className="muted">Polaris：截至 {s.polaris.day}，净值 {money(Number(s.polaris.equity), 'USD')}，累计入金 {money(Number(s.polaris.deposits), 'USD')}（{s.polaris.source === 'manual' ? '手填' : '取的时间 ' + s.polaris.fetched_at.slice(5, 16).replace('T', ' ')}）
          {s.polaris_check && !s.polaris_check.ok && <Tag kind="warn">和流水对不上，差 {money(s.polaris_check.diff, 'USD')}</Tag>}
        </div>
      )}
      {a.positions.length > 0 && (
        <table>
          <thead><tr><th>代码</th><th className="num">数量</th><th className="num">价格</th><th>价格日期</th><th className="num">市值</th></tr></thead>
          <tbody>{a.positions.map((p: any) => (
            <tr key={p.symbol}><td>{p.symbol}</td><td className="num">{num(p.quantity, 4)}</td><td className="num">{p.price === null ? <Tag kind="warn">取不到</Tag> : money(p.price, p.currency, 3)}</td>
              <td>{p.price_date ? md(p.price_date) : '—'}</td><td className="num">{p.value === null ? '—' : money(p.value, p.currency)}</td></tr>
          ))}</tbody>
        </table>
      )}
      {a.balances.length > 0 && (
        <table>
          <thead><tr><th>{a.method === 'holdings' ? '现金' : '余额'}记录</th><th>币种</th><th className="num">金额</th><th>期初</th><th /></tr></thead>
          <tbody>{a.balances.slice(0, 12).map((b: any) => (
            <tr key={b.id}><td>{b.on_date}</td><td>{b.currency}</td><td className="num">{money(Number(b.amount), b.currency)}</td>
              <td>{b.is_opening ? `期初，投入 ${b.opening_invested ? money(Number(b.opening_invested), b.currency) : '按余额'}` : ''}</td>
              <td className="num"><button className="btn small" onClick={() => edit(open, reload, '改余额', 'balances', balanceFields(a.method), b, { account_id: a.id })}>改</button></td></tr>
          ))}</tbody>
        </table>
      )}
      {moves.length > 0 && (
        <table>
          <thead><tr><th>流水</th><th>是什么</th><th>从</th><th>到</th></tr></thead>
          <tbody>{moves.map((m: any) => (
            <tr key={m.id}><td>{m.on_date}</td><td>{moveKind(m)}</td>
              <td>{m.from_account ? acc[m.from_account] : '外面'} {money(Number(m.from_amount), m.from_currency)}</td>
              <td>{m.to_account ? acc[m.to_account] : '外面'} {money(Number(m.to_amount), m.to_currency)}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  )
}

// 改持仓：一行一只，改了的存成今天的新一条；卖光了填 0
function PositionsDialog({ a, reload, close }: any) {
  const [rows, setRows] = useState<{ symbol: string; quantity: string; old?: string }[]>(
    a.positions.map((p: any) => ({ symbol: p.symbol, quantity: String(p.quantity), old: String(p.quantity) })),
  )
  const [day, setDay] = useState(todayBJ())
  const [err, setErr] = useState<string | null>(null)
  async function submit() {
    try {
      for (const r of rows) {
        if (!r.symbol.trim() || r.quantity === r.old) continue
        await api('POST', '/api/positions', { account_id: a.id, on_date: day, symbol: r.symbol, quantity: r.quantity.replace(/,/g, '') || '0' })
      }
      await reload()
      close()
    } catch (e: any) {
      setErr(e.message)
    }
  }
  return (
    <div className="overlay"><div className="dialog">
      <h3>{a.name}：改持仓</h3>
      <div className="hint" style={{ marginBottom: 8 }}>代码按 Yahoo 的写法：港股 0700.HK，A 股 510300.SS / 000001.SZ，美股 AAPL。买卖以后改数量，卖光了填 0；现金在「填现金」里改</div>
      <div className="form">
        <label className="full"><span>日期</span><input type="date" value={day} onChange={(e) => setDay(e.target.value)} /></label>
        {rows.map((r, i) => (
          <Fragment key={i}>
            <label><span>代码</span><input value={r.symbol} disabled={r.old !== undefined} onChange={(e) => setRows(rows.map((x, j) => j === i ? { ...x, symbol: e.target.value.toUpperCase() } : x))} /></label>
            <label><span>数量</span><input inputMode="decimal" value={r.quantity} onChange={(e) => setRows(rows.map((x, j) => j === i ? { ...x, quantity: e.target.value } : x))} /></label>
          </Fragment>
        ))}
        <div className="full"><button className="btn small" onClick={() => setRows([...rows, { symbol: '', quantity: '' }])}>加一只</button></div>
      </div>
      {err && <div className="error">{err}</div>}
      <div className="actions"><button className="btn" onClick={close}>取消</button><button className="btn primary" onClick={submit}>存</button></div>
    </div></div>
  )
}

function ForeignIncome({ s, reload, open }: PageProps) {
  const years: any[] = s.foreign_income
  const [year, setYear] = useState<number>(years.find((y) => y.rows.length)?.year ?? years[1]?.year ?? years[0]?.year)
  const y = years.find((x) => x.year === year) ?? years[0]
  if (!y) return null
  const hasForeign = s.accounts.some((a: any) => a.region !== 'cn')
  return (
    <div className="card">
      <h2>境外收益按年汇总（报个税用）
        <span className="tools">
          <span className="seg">{years.map((x) => <button key={x.year} className={x.year === y.year ? 'on' : ''} onClick={() => setYear(x.year)}>{x.year}</button>)}</span>
          <button className="btn" disabled={!hasForeign} onClick={() => edit(open, reload, '记一条年度收益', 'foreign_income', foreignIncomeFields(s), null, undefined, { year: y.year, source: '手填' })}>记一条</button>
        </span>
      </h2>
      <table>
        <thead><tr><th>账户</th><th>币种</th><th className="num">已实现收益</th><th className="num">股息</th><th className="num">境外已扣的税</th><th>来源</th><th /></tr></thead>
        <tbody>
          {y.rows.map((r: any) => (
            <tr key={r.id}>
              <td>{r.account}</td><td>{r.currency}</td>
              {(['realized', 'dividends', 'tax_withheld'] as const).map((k) => (
                <td key={k} className="num">{r[k] === null ? '—' : <>{money(r[k], r.currency)}<div className="muted">{r[k + '_cny'] === null ? '缺汇率' : yuan(r[k + '_cny'])}</div></>}</td>
              ))}
              <td className="muted">{r.source ?? ''}</td>
              <td className="num"><button className="btn small" onClick={() => edit(open, reload, '改年度收益', 'foreign_income', foreignIncomeFields(s), r)}>改</button></td>
            </tr>
          ))}
          {y.missing.map((m: any) => <tr key={'m' + m.account_id} className="dim"><td>{m.account}</td><td colSpan={6}>没记</td></tr>)}
          <tr><td colSpan={2}><b>合计（人民币）</b></td>
            <td className="num"><b>{yuan(y.totals.realized_cny)}</b></td><td className="num"><b>{yuan(y.totals.dividends_cny)}</b></td>
            <td className="num"><b>{yuan(y.totals.tax_withheld_cny)}</b></td><td colSpan={2} /></tr>
        </tbody>
      </table>
      <div className="hint" style={{ marginTop: 8 }}>
        按 {y.year}-12-31 的汇率折（那天没有用之前最近的一个）：
        {Object.entries(y.rate_used).map(([c, v]: any) => `${c} ${num(v.rate, 4)}（${v.date}，${v.source === 'manual' ? '手填' : 'Yahoo'}）`).join('，') || '还没用到'}。
        报税要用中国外汇交易中心公布的中间价，Yahoo 的是市场价，差一点；要对上的话在「汇率」页签把 12-31 那天改成中间价。
        赚的亏的能不能互抵、境外扣的税能抵多少，以税务局说的为准。
      </div>
    </div>
  )
}
