import { useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { CLASS_COLOR, CURRENCY_COLOR, PLACE_COLOR, REGION_COLOR, Share, ShareBar, TrendChart } from '../charts'
import { dcaDaysDialog, payDialog, quickDca, quickPay } from '../forms'
import { cls, curName, inBase, money, pct, signed, syncName } from '../fmt'
import { BarSeries, LegendRow, MonthBars } from '../monthCharts'
import { save } from '../api'
import { Field, FormDialog, Info, Tag } from '../ui'

const ICON: Record<string, string> = { red: '!', warn: '!', info: 'i' }
// 提醒点了去哪个页签
const TAB_NAME: Record<string, string> = { monthly: '每月', loans: '贷款', moves: '流水', accounts: '账户' }

// 累计图（第 22 节）：净资产是怎么来的，每个月从最初记的、收入、花销、投资、汇率、利息和路费累加，几块加起来正好是净资产。
// 从记全的那个月（full_from，最后一次大笔新记的）起累加：那以前还有没记的账户，净资产不全，不画（12-05 改的）。
// 收入（工资这些，含其他进来的）和花销分开画（12-05 改的：以前合成「攒的」一块，花得比挣得多就只看到往下的，看不出工资记了没有）；
// 和「每月」的涨跌图一样，花销（含银行余额倒算的）是正的时候也是绿的
const flow = (n: number) => ({ color: `var(--up-${n})`, down: `var(--down-${n})` })
const SOURCES: BarSeries[] = [
  { key: 'started', label: '最初记的', color: 'var(--text-3)' },
  { key: 'income', label: '收入', ...flow(3) },
  { key: 'spend', label: '花销', ...flow(3) },
  { key: 'invest', label: '投资', ...flow(1) },
  { key: 'fx', label: '汇率', ...flow(2) },
  { key: 'cost', label: '利息和路费', color: 'var(--debt-1)' },
]
const SOURCES_LEGEND: LegendRow[] = [
  { label: '加', items: [{ color: 'var(--text-3)', label: '最初记的' }, { color: 'var(--up-3)', label: '收入' }, { color: 'var(--up-1)', label: '投资' }, { color: 'var(--up-2)', label: '汇率' }] },
  { label: '减', items: [{ color: 'var(--down-3)', label: '花销' }, { color: 'var(--down-1)', label: '投资' }, { color: 'var(--down-2)', label: '汇率' }, { color: 'var(--debt-1)', label: '利息和路费' }] },
]

function sourcesOf(months: any[]) {
  const values: Record<string, number[]> = { started: [], income: [], spend: [], invest: [], fx: [], cost: [] }
  const sum = { started: months[0]?.net_prev ?? 0, income: 0, spend: 0, invest: 0, fx: 0, cost: 0 }
  for (const m of months) {
    const c = m.components
    sum.started += m.opening
    sum.income += c.income + c.other_in
    sum.spend += c.spend
    sum.invest += c.invest
    sum.fx += c.fx
    sum.cost += c.interest + c.costs
    for (const k of Object.keys(values) as (keyof typeof sum)[]) values[k].push(sum[k])
  }
  return values
}

const PLACE_OPTIONS: [string, string][] = [['us', '美国'], ['hk', '香港'], ['cn', '内地'], ['sg', '新加坡'], ['other', '其他']]
const placeName = (k: string) => PLACE_OPTIONS.find(([v]) => v === k)?.[1] ?? k

// 标资产在哪：没标的跟账户走，排在前面；空着的不存
function tagDialog(open: any, reload: () => Promise<void>, items: any[]) {
  const key = (i: number) => `t${i}`
  const fields: Field[] = items.map((r, i) => ({ key: key(i), label: r.label, type: 'select', options: PLACE_OPTIONS,
    hint: r.tag ? undefined : `现在按账户算${r.places.map(placeName).join('、')}` }))
  open(
    <FormDialog title="标资产在哪" submitLabel="存"
      initial={Object.fromEntries(items.map((r, i) => [key(i), r.tag?.region ?? '']))}
      fields={fields}
      onSubmit={async (d: any) => {
        for (const [i, r] of items.entries()) {
          const v = d[key(i)]
          if (v && v !== r.tag?.region) await save('asset_tags', r.tag ?? null, { key: r.key, region: v })
        }
      }}
      onDone={reload} onClose={() => open(null)} />,
  )
}

// 方案第 10 节：提醒、最上面一排、走势、这个月、按币种（主栏），资产构成、每月固定出去多少（侧栏）。
// 今年的费用在「流水」里，现在的汇率在「汇率」里，这里不再写一遍（10-25 定的）
export default function Overview({ s, reload, open, go }: PageProps) {
  const t = s.top
  const B = inBase(s)
  const name = curName(s.base)
  const [showFuture, setShowFuture] = useState(false)
  const [by, setBy] = useState<'class' | 'currency' | 'region' | 'place'>('class')
  const [err, setErr] = useState<string | null>(null)
  const act = (f: () => Promise<void>) => f().catch((e) => setErr(e.message))
  const loanById = Object.fromEntries(s.loans.map((l: any) => [l.id, l]))
  const planById = Object.fromEntries(s.dca_plans.map((p: any) => [p.id, p]))
  const daysTo = (d: string) => Math.round((Date.parse(d) - Date.parse(s.today)) / 86400000)
  // 比上月底：和「每月」页签同一个数（这个月才开始记的账户不算涨，另外写「新记的」）
  const [months, setMonths] = useState<any[]>([])
  const [fullFrom, setFullFrom] = useState<string | null | undefined>(undefined)  // undefined：每月的账还没取到
  useEffect(() => {
    api('GET', `/api/monthly?base=${s.base}`).then((r: any) => { setMonths(r.months); setFullFrom(r.full_from) },
      () => { setMonths([]); setFullFrom(null) })
  }, [s])
  const month = months.find((m: any) => m.partial) ?? null
  const full = months.slice(Math.max(0, months.findIndex((m: any) => m.month === fullFrom)))  // 记全以后的月份
  const notFull = full.length < months.length  // 记全以前还有月份：那时有没开始记的账户
  // 走势过去的点也从记全的那个月起画，和「净资产从哪来」一样（12-05 改的）；每月的账没取到的照样全画
  const trend = s.trend.filter((p: any) => (showFuture || p.kind !== 'future') && (p.kind !== 'past' || !notFull || p.month >= fullFrom!))
  // 资产构成：按资产类别、币种、钱放在哪、资产在哪四种分法，合计都是资产合计（含在途）
  const transit: Share[] = t.in_transit > 0 ? [{ key: 'transit', label: '在途', value: t.in_transit, color: 'var(--line-strong)' }] : []
  const shares: Record<typeof by, Share[]> = {
    class: [...s.assets.by_class.map((c: any) => ({ key: c.key, label: c.label, value: c.value, color: CLASS_COLOR[c.key] })), ...transit],
    place: [...s.assets.by_place.map((c: any) => ({ key: c.key, label: c.label, value: c.value, color: PLACE_COLOR[c.key] ?? 'var(--text-3)' })), ...transit],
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
        {/* 总盈亏（12-05 加的）：账户页「各账户赚亏」的合计，从开户起、销户的也算；不写其中汇率，和右边的汇兑盈亏口径不一样，
            放一起看着像对不上（那边是手里全部的外币，这边只算投进账户的钱）。点了去账户页最下面看每个账户的 */}
        {s.gains.rows.length > 0 && (
          <div className="tile">
            <div className="label">总盈亏<Info>各账户从开户起的赚亏加起来，销户的也算</Info></div>
            <div className={'value ' + cls(s.gains.total.gain)}>{signed(s.gains.total.gain, s.base, 0)}</div>
            <div className="note"><button className="btn link" onClick={() => go('accounts#gains')}>看各账户 →</button></div>
          </div>
        )}
        {/* 大数字写还没换回本位币的外币按现在的汇率赚亏多少；今年换回来已经实现的，大多数时候是 0，写在下面 */}
        <div className="tile">
          <div className="label">汇兑盈亏<Info>手里的外币按现在的汇率算，赚亏多少</Info></div>
          <div className={'value ' + cls(t.fx_unrealized)}>{signed(t.fx_unrealized, s.base, 0)}</div>
          {t.fx_realized_year ? <div className="note"><span className="nw">今年换回{name}的 {signed(t.fx_realized_year, s.base, 0)}</span></div> : null}
        </div>
      </div>

      {err && <div className="error" style={{ marginBottom: 'var(--gap)' }}>{err}</div>}

      {/* 一排一排对齐：走势挨着资产构成，净资产从哪来挨着每月固定出去多少，同一排等高；这个月、按币种占满一排，右边不空一大块 */}
      <div className="split">
      {/* 走势默认只画到现在；点「以后每个月」才把以后那段虚线和下面的表一起展开（10-26 定的） */}
      <div className="card main">
        <h2>
          <span className="t">走势{(showFuture || notFull) && <Info>{[showFuture && '虚线是以后，资产按现在的数不动', notFull && `${fullFrom} 以前账户没记全，不画`].filter(Boolean).join('；')}</Info>}</span>
          <span className="tools"><button className="btn small" onClick={() => setShowFuture((x) => !x)}>{showFuture ? '收起' : '以后每个月'}</button></span>
        </h2>
        {/* 每月的账取到了才画：不然先画全的，取到 full_from 又缩回去 */}
        {fullFrom !== undefined && <TrendChart points={trend} currency={s.base} />}
      </div>
      <div className="card side">
        <h2>
          <span className="t">资产构成
            {by === 'class' && <Info>短债 ETF 算现金，银行里的股票算股票</Info>}
            {by === 'currency' && <Info>不扣贷款</Info>}
            {by === 'region' && <Info>按账户开在哪分：香港银行里的美股算香港</Info>}
            {by === 'place' && <Info>跟账户的地区走；股票、基金能手动标</Info>}
          </span>
          <span className="tools">
            <span className="seg" role="group" aria-label="怎么分">
              {([['class', '类别'], ['currency', '币种'], ['region', '钱放在哪'], ['place', '资产在哪']] as const).map(([k, label]) => (
                <button key={k} className={by === k ? 'on' : ''} aria-pressed={by === k} onClick={() => setBy(k)}>{label}</button>
              ))}
            </span>
          </span>
        </h2>
        <ShareBar items={shares[by]} currency={s.base} />
        {by === 'place' && s.assets.tag_items.length > 0 && (
          <div style={{ marginTop: 8 }}><button className="btn small" onClick={() => tagDialog(open, reload, s.assets.tag_items)}>标资产在哪</button></div>
        )}
        {s.schwab_share !== null && <div className="hint" style={{ marginTop: 8 }}>{syncName(s)}占资产合计 {pct(s.schwab_share)}</div>}
      </div>
      {showFuture && (
        <div className="card wide">
          <h2>以后每个月</h2>
          <div className="scroll">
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
        </div>
      )}
      {months.length > 1 && (
        <div className="card main">
          <h2><span className="t">净资产从哪来<Info>{full.length < months.length ? `${full[0].month} 以前账户没记全，不画；` : ''}柱子是累计的，几块加起来是净资产</Info></span></h2>
          <MonthBars months={full.map((m: any) => m.month)} series={SOURCES} values={sourcesOf(full)} legendRows={SOURCES_LEGEND}
            net={full.map((m: any) => m.net_end)} netLabel="净资产" netPlain cumulative currency={s.base} partialLast={full[full.length - 1].partial}
            label="每月底的净资产拆成最初记的、收入、花销、投资、汇率、利息和路费" />
        </div>
      )}
      <div className={'card side' + (months.length > 1 ? '' : ' wide')}>
        <h2><span className="t">每月固定出去多少<Info>{s.cash.word === '应急金' ? '先息后本只算利息；现金只算打了应急金标签的账户' : '先息后本只算利息；现金只算内地的'}</Info></span></h2>
        <table>
          <tbody>
            <tr><td>月供</td><td className="num">{B(s.monthly_out.loans)}</td></tr>
            <tr><td>定投</td><td className="num">{B(s.monthly_out.dca)}</td></tr>
            <tr className="total"><td>合计</td><td className="num">{B(s.monthly_out.total)}</td></tr>
            <tr><td>{s.cash.word}</td><td className="num">{B(s.cash.amount)}</td></tr>
            <tr><td>现金够付几个月</td><td className="num">{s.cash.months === null ? '—' : s.cash.months.toFixed(1) + ' 个月'}</td></tr>
          </tbody>
        </table>
      </div>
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
              <Info>{s.usd_hkd && `美元、港币一起跌 5%，净资产少约 ${B(s.usd_hkd.per_5pct)}。`}{(s.base === 'USD' || s.base === 'HKD') && `港币和美元挂钩，${s.base === 'USD' ? '港币' : '美元'}那一行几乎不随汇率变`}</Info>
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
  )
}
