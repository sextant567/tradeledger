import { useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { CURRENCY_COLOR, KIND_COLOR, KIND_ORDER, REGION_COLOR, Share, ShareBar, TrendChart } from '../charts'
import { dcaDaysDialog, payDialog, quickDca, quickPay } from '../forms'
import { ACCOUNT_KIND, cls, curName, inBase, money, pct, signed, syncName } from '../fmt'
import { Info, Tag } from '../ui'

const ICON: Record<string, string> = { red: '!', warn: '!', info: 'i' }
// 提醒点了去哪个页签
const TAB_NAME: Record<string, string> = { monthly: '每月', loans: '贷款', moves: '流水', accounts: '账户' }

// 方案第 10 节：提醒、最上面一排、走势、这个月、按币种（主栏），资产构成、每月固定出去多少（侧栏）。
// 今年的费用在「流水」里，现在的汇率在「汇率」里，这里不再写一遍（10-25 定的）
export default function Overview({ s, reload, open, go }: PageProps) {
  const t = s.top
  const B = inBase(s)
  const name = curName(s.base)
  const [showFuture, setShowFuture] = useState(false)
  const [by, setBy] = useState<'kind' | 'currency' | 'region'>('kind')
  const [err, setErr] = useState<string | null>(null)
  const act = (f: () => Promise<void>) => f().catch((e) => setErr(e.message))
  const loanById = Object.fromEntries(s.loans.map((l: any) => [l.id, l]))
  const planById = Object.fromEntries(s.dca_plans.map((p: any) => [p.id, p]))
  const daysTo = (d: string) => Math.round((Date.parse(d) - Date.parse(s.today)) / 86400000)
  // 比上月底：和「每月」页签同一个数（这个月才开始记的账户不算涨，另外写「新记的」）
  const [month, setMonth] = useState<any>(null)
  useEffect(() => {
    api('GET', `/api/monthly?base=${s.base}`).then((r) => setMonth(r.months.find((m: any) => m.partial) ?? null), () => setMonth(null))
  }, [s])
  // 资产构成：按账户类型、币种、地区三种分法，合计都是资产合计（含在途）
  const transit: Share[] = t.in_transit > 0 ? [{ key: 'transit', label: '在途', value: t.in_transit, color: 'var(--text-3)' }] : []
  const kindSum = (k: string) => s.accounts.filter((a: any) => a.kind === k).reduce((x: number, a: any) => x + a.value_base, 0)
  const shares: Record<typeof by, Share[]> = {
    kind: [...KIND_ORDER.map((k) => ({ key: k, label: ACCOUNT_KIND[k], value: kindSum(k), color: KIND_COLOR[k] })), ...transit],
    currency: s.by_currency.map((c: any) => ({ key: c.currency, label: curName(c.currency), value: c.assets_base, color: CURRENCY_COLOR[c.currency] ?? 'var(--text-2)' })),
    region: s.by_region.map((r: any) => ({ key: r.region, label: r.name, value: r.assets_base, color: REGION_COLOR[r.region] ?? 'var(--text-3)' })),
  }
  // 确认了没有：过了日期的红，三天内的黄，再往后的灰
  const due = (r: any) => {
    if (r.overdue) return <Tag kind="red" solo>过了还没确认</Tag>
    const n = daysTo(r.due)
    return n <= 3 ? <Tag kind="warn" solo>{n === 0 ? '今天' : `${n} 天后`}</Tag> : <span className="muted">还没到</span>
  }

  return (
    <div>
      {s.alerts.length > 0 && (
        <ul className="alerts">
          {s.alerts.map((a: any, i: number) => (
            <li key={i} className={a.level}><span className="icon" aria-label={a.level}>{ICON[a.level]}</span><span>{a.text}</span>
              {a.account_id && <button className="btn link" onClick={() => go(`accounts#a${a.account_id}`)}>打开这个账户 →</button>}
              {!a.account_id && a.tab && <button className="btn link" onClick={() => go(a.tab)}>去「{TAB_NAME[a.tab]}」→</button>}</li>
          ))}
        </ul>
      )}

      <div className="tiles">
        <div className="tile hero">
          <div className="label">净资产<Info>资产 − 负债，全部折{name}</Info></div>
          <div className="value">{B(t.net_worth)}</div>
          <div className="note">
            {month && <span className="nw">比上月底 <span className={cls(month.change)}>{signed(month.change, s.base, 0)}</span></span>}
            {month?.opening ? <>，<span className="nw">另外新记的 {B(month.opening)}</span></> : null}
          </div>
        </div>
        {/* 负债占资产的百分之几（负债率）：越低越稳 */}
        <div className="tile"><div className="label">负债合计</div><div className="value">{B(t.debt)}</div>
          {t.debt > 0 && t.assets > 0 && <div className="note">占资产 {pct((t.debt / t.assets) * 100)}</div>}</div>
        <div className="tile">
          <div className="label">资产合计</div><div className="value">{B(t.assets)}</div>
          {t.in_transit > 0 && <div className="note">含在途 {B(t.in_transit)}</div>}
        </div>
        <div className="tile">
          <div className="label">这个月应还</div>
          <div className="value">{B(t.month_due)}</div>
          <div className="note">已还 {B(t.month_paid)}</div>
        </div>
        {/* 大数字写还没换回本位币的外币按现在的汇率赚亏多少；今年换回来已经实现的，大多数时候是 0，写在下面 */}
        <div className="tile">
          <div className="label">汇兑盈亏<Info>手里的外币按现在的汇率算，赚亏多少</Info></div>
          <div className={'value ' + cls(t.fx_unrealized)}>{signed(t.fx_unrealized, s.base, 0)}</div>
          {t.fx_realized_year ? <div className="note"><span className="nw">今年换回{name}的 {signed(t.fx_realized_year, s.base, 0)}</span></div> : null}
        </div>
      </div>

      {err && <div className="error" style={{ marginBottom: 'var(--gap)' }}>{err}</div>}

      {/* 左边一栏走势、这个月、按币种，右边一栏资产构成、每月固定出去多少；窄了排成一列 */}
      <div className="split">
      <div className="stack">
      {/* 走势默认只画到现在；点「以后每个月」才把以后那段虚线和下面的表一起展开（10-26 定的） */}
      <div className="card">
        <h2>
          <span className="t">走势<Info>{showFuture ? '实线是过去，虚线是以后（资产按现在的数不动，不假设收益）' : '每月底一个点，按当时的汇率和收盘价折算，最右边是今天'}</Info></span>
          <span className="tools"><button className="btn small" onClick={() => setShowFuture((x) => !x)}>{showFuture ? '收起' : '以后每个月'}</button></span>
        </h2>
        <TrendChart points={showFuture ? s.trend : s.trend.filter((p: any) => p.kind !== 'future')} currency={s.base} />
        {showFuture && (
          <div className="scroll" style={{ marginTop: 14 }}>
            <table>
              <thead><tr><th>月份</th><th className="num">月供</th><th className="num">定投</th><th className="num">合计</th><th className="num">月底的负债</th></tr></thead>
              <tbody>
                {s.future.map((r: any) => (
                  <tr key={r.month}>
                    <td className="date">{r.month}</td><td className="num">{B(r.loan_payments)}</td><td className="num">{B(r.dca)}</td>
                    <td className="num">{B(r.loan_payments + r.dca)}</td><td className="num">{B(r.debt_end)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h2>这个月</h2>
        {s.this_month.loans.length === 0 && s.this_month.dca.length === 0 && <div className="muted">这个月没有要还的款、要扣的定投</div>}
        {(s.this_month.loans.length > 0 || s.this_month.dca.length > 0) && (
          <div className="scroll">
            <table>
              <thead><tr><th>哪笔</th><th>应还 / 应扣日</th><th className="num">金额</th><th>确认了没有</th><th /></tr></thead>
              <tbody>
                {s.this_month.loans.map((r: any) => (
                  <tr key={`l${r.loan_id}-${r.period}`}>
                    <td>{r.name} <span className="muted">第 {r.period} 期</span></td>
                    <td className="date">{r.due}</td>
                    <td className="num">{money(r.payment, r.currency)}</td>
                    <td>{r.confirmed ? <>已还 {money(r.paid, r.currency)}{r.short > 0 && <Tag kind="warn">少还 {money(r.short, r.currency)}</Tag>}</> : due(r)}</td>
                    {/* 还没到应还日的「已还」要问真正哪天还的，不直接记 */}
                    <td className="num">{!r.confirmed && (r.due <= s.today ? (
                      <>
                        <button className="btn small primary" onClick={() => act(() => quickPay(r.loan_id, r.period, reload))}>已还</button>{' '}
                        <button className="btn small" onClick={() => payDialog(open, reload, loanById[r.loan_id], r)}>金额不一样</button>
                      </>
                    ) : (
                      <button className="btn small" onClick={() => payDialog(open, reload, loanById[r.loan_id], r)}>已还</button>
                    ))}</td>
                  </tr>
                ))}
                {/* 每个交易日扣的一个计划一行：自动记，不用点「已扣」；没扣成的那天在「没扣的日子」里标 */}
                {s.this_month.dca.map((r: any) => r.daily ? (
                  <tr key={`d${r.plan_id}`}>
                    <td>定投 {r.name}</td>
                    <td>每个交易日</td>
                    <td className="num">{money(r.month_amount, r.currency)}<div className="hint"><span className="nw">这个月 {r.month_days} 天</span></div></td>
                    <td>自动记，<span className="nw">到今天扣了 {r.done_days} 天 {money(r.done_amount, r.currency)}</span>{r.skipped_days > 0 && <Tag kind="warn">{r.skipped_days} 天没扣</Tag>}</td>
                    <td className="num"><button className="btn small" onClick={() => dcaDaysDialog(open, reload, planById[r.plan_id], true)}>没扣的日子</button></td>
                  </tr>
                ) : (
                  <tr key={`d${r.plan_id}-${r.due}`}>
                    <td>定投 {r.name}</td>
                    <td className="date">{r.due}</td>
                    <td className="num">{money(r.amount, r.currency)}</td>
                    <td>{r.confirmed ? '已扣' : due(r)}</td>
                    <td className="num">{!r.confirmed && <button className="btn small primary" onClick={() => act(() => quickDca(r.plan_id, r.due, reload))}>已扣</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h2>
          <span className="t">按币种
            {(s.usd_hkd || s.base === 'USD' || s.base === 'HKD') && (
              <Info>
                {s.usd_hkd && `港币和美元挂钩，算汇率风险时合在一起看：美元、港币对${name}一起跌 5%，净资产少约 ${B(s.usd_hkd.per_5pct)}。`}
                {(s.base === 'USD' || s.base === 'HKD') && `港币和美元挂钩（1 美元在 7.75 到 7.85 港币之间），按${name}看时${s.base === 'USD' ? '港币' : '美元'}那一行几乎不随汇率变。`}
              </Info>
            )}
          </span>
        </h2>
        {s.by_currency.length === 0 ? <div className="muted">还没有账户</div> : <div className="scroll">
          <table>
            <thead><tr><th>币种</th><th className="num">资产</th><th className="num">负债</th><th className="num">净额（折{name}）</th><th className="num">占资产</th><th className="num">汇率变 1%</th></tr></thead>
            <tbody>
              {s.by_currency.map((c: any) => (
                <tr key={c.currency}>
                  <td>{curName(c.currency)}</td>
                  <td className="num">{money(c.assets, c.currency, 0)}</td>
                  <td className="num">{c.liabilities ? money(c.liabilities, c.currency, 0) : '—'}</td>
                  <td className="num">{B(c.net_base)}</td>
                  <td className="num">{pct(c.pct_of_assets)}</td>
                  <td className="num">{c.per_1pct === null ? '—' : B(c.per_1pct)}</td>
                </tr>
              ))}
              {s.usd_hkd && (
                <tr>
                  <td>美元 + 港币<span className="muted">（折{name}）</span></td><td className="num">{B(s.usd_hkd.assets_base)}</td><td className="num">{s.usd_hkd.liabilities_base ? B(s.usd_hkd.liabilities_base) : '—'}</td>
                  <td className="num">{B(s.usd_hkd.net_base)}</td><td /><td className="num">{B(s.usd_hkd.per_1pct)}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>}
      </div>
      </div>

      <div className="stack">
        <div className="card">
          <h2>
            <span className="t">资产构成
              {by === 'kind' && <Info>按账户的类型分，券商账户里的现金算在券商，银行里买的股票算在银行</Info>}
              {by === 'currency' && <Info>每种货币的资产，不扣贷款；汇率风险看「按币种」</Info>}
            </span>
            <span className="tools">
              <span className="seg" role="group" aria-label="怎么分">
                {([['kind', '按类型'], ['currency', '按币种'], ['region', '按地区']] as const).map(([k, label]) => (
                  <button key={k} className={by === k ? 'on' : ''} aria-pressed={by === k} onClick={() => setBy(k)}>{label}</button>
                ))}
              </span>
            </span>
          </h2>
          <ShareBar items={shares[by]} currency={s.base} />
          {s.schwab_share !== null && <div className="hint" style={{ marginTop: 8 }}>{syncName(s)}占资产合计 {pct(s.schwab_share)}</div>}
        </div>
        <div className="card">
          <h2><span className="t">每月固定出去多少<Info>先息后本只算利息，到期那笔本金在提醒里单独写。现金只算内地的：银行账户的余额加券商账户里的现金，香港、美国这些地方的不算</Info></span></h2>
          <table>
            <tbody>
              <tr><td>月供</td><td className="num">{B(s.monthly_out.loans)}</td></tr>
              <tr><td>定投</td><td className="num">{B(s.monthly_out.dca)}</td></tr>
              <tr className="total"><td>合计</td><td className="num">{B(s.monthly_out.total)}</td></tr>
              <tr><td>内地的现金</td><td className="num">{B(s.cash.amount)}</td></tr>
              <tr><td>现金够付几个月</td><td className="num">{s.cash.months === null ? '—' : s.cash.months.toFixed(1) + ' 个月'}</td></tr>
            </tbody>
          </table>
        </div>
      </div>
      </div>

    </div>
  )
}
