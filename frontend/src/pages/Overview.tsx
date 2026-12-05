import { useState } from 'react'
import type { PageProps } from '../App'
import { api, save, useData } from '../api'
import { CLASS_COLOR, PLACE_COLOR, Share, ShareBar, TrendChart } from '../charts'
import { dcaDaysDialog, edit, moveFields, payDialog, quickDca, quickPay } from '../forms'
import { cls, curName, inBase, money, pct, rate, signed, todayBJ } from '../fmt'
import { Bar } from '../skeleton'
import { asOf, Field, FormDialog, Info, PageHead, RowMenu, Tag } from '../ui'

const ICON: Record<string, string> = { red: '!', warn: '!' }
// 待办（docs/ui.md 第 8.4 节）：要动手处理的才进来，先后照这个；最多列 3 条，其余收起。
// 到期还本在贷款页、待扣款在本月到期、无报价在账户页、现金覆盖月数标在流动性里，不进待办
const TODO_ORDER = ['overdue', 'transit', 'unmatched', 'negative', 'due', 'short']
const TODO_SHOWN = 3

const PLACE_OPTIONS: [string, string][] = [['us', '美国'], ['hk', '香港'], ['cn', '内地'], ['sg', '新加坡'], ['other', '其他']]
const placeName = (k: string) => PLACE_OPTIONS.find(([v]) => v === k)?.[1] ?? k
// 多快能用上：越好拿出来越显眼，和资产类别一样用靛紫一家
const LIQUIDITY_COLOR: Record<string, string> = { now: 'var(--seq-1)', days: 'var(--seq-2)', sell: 'var(--seq-3)', locked: 'var(--seq-4)' }
// 能定目标的几类（assets.TARGET_CLASSES）；「其他」（类型是其他的账户）说不清是什么，不定
const TARGET_CLASSES: [string, string][] = [['cash', '现金'], ['stock', '股票'], ['fund', '基金'], ['wealth', '理财和保险'], ['option', '期权'], ['futures', '期货权益']]

// 标资产在哪：没标的跟账户走，排在前面；空着的不存
function tagDialog(open: any, reload: () => Promise<void>, items: any[]) {
  const key = (i: number) => `t${i}`
  const fields: Field[] = items.map((r, i) => ({ key: key(i), label: r.label, type: 'select', options: PLACE_OPTIONS,
    hint: r.tag ? undefined : `按账户地区：${r.places.map(placeName).join('、')}` }))
  open(
    <FormDialog title="标注资产地区" submitLabel="保存"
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

// 定目标配置（12-05）：每类占资产合计的百分之几，加起来要是 100、空着算 0；都空着是不定了。存在 settings 的 targets
function targetDialog(open: any, reload: () => Promise<void>, alloc: any, now: Record<string, number>) {
  const had: Record<string, number> = Object.fromEntries((alloc?.rows ?? []).map((r: any) => [r.key, r.target]))
  const fields: Field[] = [
    ...TARGET_CLASSES.map(([k, label]): Field => ({ key: k, label: `${label}（%）`, type: 'int', hint: `当前 ${pct(now[k] ?? 0)}` })),
    { key: 'band', label: '偏离阈值（百分点）', type: 'int', placeholder: '5' },
  ]
  open(
    <FormDialog title="目标配置" submitLabel="保存"
      initial={{ ...Object.fromEntries(TARGET_CLASSES.map(([k]) => [k, alloc ? (had[k] ?? 0) : ''])), band: alloc?.band ?? '' }}
      fields={fields}
      extra={<div className="hint">合计须为 100；全部留空为不设</div>}
      onSubmit={(d: any) => api('PUT', '/api/settings/targets', d)}
      onDone={reload} onClose={() => open(null)} />,
  )
}

// 方案第 10 节：提醒、最上面一排（净资产、今年投资收益率、资产、负债）；净资产走势（近 12 个月）挨着资产构成（类别、地区，
// 目标配置），按币种挨着钱多快能用上（每月要付多少、现金够付几个月）；这个月占满一排。
// 今年的费用在「流水」里，现在的汇率在「汇率」里，这里不再写一遍（10-25 定的）；这个月应还、汇兑盈亏 12-05 从最上面一排挪进下面的卡片。
// 总览只看现在和最近一年（12-05 定的）：走势固定画近 12 个月，记了几年也不压扁；按日期挑一段、归因、更早的走势都在「每月」，
// 以后每个月的月供在「贷款」
export default function Overview({ s, reload, open, go }: PageProps) {
  const t = s.top
  const B = inBase(s)
  const name = curName(s.base)
  const [by, setBy] = useState<'class' | 'place'>('class')
  const [err, setErr] = useState<string | null>(null)
  const [allTodo, setAllTodo] = useState(false)
  const act = (f: () => Promise<void>) => f().catch((e) => setErr(e.message))
  const loanById = Object.fromEntries(s.loans.map((l: any) => [l.id, l]))
  const planById = Object.fromEntries(s.dca_plans.map((p: any) => [p.id, p]))
  const daysTo = (d: string) => Math.round((Date.parse(d) - Date.parse(s.today)) / 86400000)
  // 比上月底：和「每月」页签同一个数（这个月才开始记的账户不算涨，另外写「新记的」）。三样另取的数都记在 api.ts 的 useData 里，
  // 换页签回来不用再等；每月的账和「每月」页签是同一份
  const monthly = useData(`/api/monthly?base=${s.base}`, s)
  const months: any[] = monthly.data?.months ?? []
  const fullFrom: string | null | undefined = monthly.data ? monthly.data.full_from : monthly.err ? null : undefined  // undefined：每月的账还没取到
  // 今年投资收益率：所有投资账户合起来、按月连乘（不含汇率，方案第 22 节）；undefined 是还没取到，null 是没有投资账户或者取不到
  const invest = useData(`/api/invest?base=${s.base}`, s)
  const inv = invest.data ? (invest.data.empty ? null : invest.data) : invest.err ? null : undefined
  // 走势另取（12-05 从整页的数里拆出来的：要算每个过去的月底，上面的卡片不用等它）
  const trendData = useData<{ trend: any[] }>(`/api/trend?base=${s.base}`, s)
  const tr = trendData.data ?? null
  const ytdInv = inv?.periods.ytd
  const benchEnd: number | null = ytdInv?.series.length ? ytdInv.series[ytdInv.series.length - 1].bench : null
  const month = months.find((m: any) => m.partial) ?? null
  const full = months.slice(Math.max(0, months.findIndex((m: any) => m.month === fullFrom)))  // 记全以后的月份
  const notFull = full.length < months.length  // 记全以前还有月份：那时有没开始记的账户
  // 今年净资产涨了多少（不算新记的）：记全以后、今年的月份加起来；记全晚于 1 月的写「几月以来」
  const year = String(s.today).slice(0, 4)
  const ytd = full.filter((m: any) => m.month >= `${year}-01`)
  const ytdLabel = ytd.length && ytd[0].month > `${year}-01` ? `${Number(ytd[0].month.slice(5))} 月以来` : '今年'
  const ytdChange = ytd.reduce((a: number, m: any) => a + m.change, 0)
  // 走势：近 12 个月，从去年这个月底画到今天，和「每月」的近 12 个月同一段；记全的那个月更晚的从那个月起（12-05 改的：那以前有没开始记的账户）
  const from = `${Number(year) - 1}${String(s.today).slice(4, 7)}`
  const cut = notFull && fullFrom! > from ? fullFrom! : from
  const trend = (tr?.trend ?? []).filter((p: any) => p.kind === 'now' || (p.kind === 'past' && p.month >= cut))
  // 资产构成：按资产类别、按地区（资产在哪：跟账户走，标过的按标的），合计都是资产合计（含在途）
  const transit: Share[] = t.in_transit > 0 ? [{ key: 'transit', label: '在途', value: t.in_transit, color: 'var(--line-strong)' }] : []
  const alloc = s.allocation
  const classItems: Share[] = [
    ...s.assets.by_class.map((c: any) => ({ key: c.key, label: c.label, value: c.value, color: CLASS_COLOR[c.key] })),
    // 定了目标、现在一点没有的也列出来
    ...(alloc?.rows ?? []).filter((r: any) => !s.assets.by_class.some((c: any) => c.key === r.key))
      .map((r: any) => ({ key: r.key, label: r.label, value: 0, color: CLASS_COLOR[r.key] })),
    ...transit,
  ]
  const shares: Record<typeof by, Share[]> = {
    class: classItems,
    place: [...s.assets.by_place.map((c: any) => ({ key: c.key, label: c.label, value: c.value, color: PLACE_COLOR[c.key] ?? 'var(--text-3)' })), ...transit],
  }
  const positive = classItems.reduce((a, x) => a + (x.value > 0 ? x.value : 0), 0)
  const classPct = Object.fromEntries(classItems.map((x) => [x.key, positive && x.value > 0 ? (x.value / positive) * 100 : 0]))
  const marks = alloc ? Object.fromEntries(alloc.rows.map((r: any) => [r.key, r.far
    ? <Tag kind="warn" solo>目标 {pct(r.target, 0)}</Tag>
    : <span className="muted">目标 {pct(r.target, 0)}</span>])) : undefined
  // 钱放在哪（账户开在哪）和资产在哪只差手动标过的：差了才写一行
  const byRegion = s.by_region.filter((r: any) => r.region !== 'transit')
  const placeOf = Object.fromEntries(s.assets.by_place.map((c: any) => [c.key, c.value]))
  const regionDiffers = byRegion.some((r: any) => Math.abs((placeOf[r.region] ?? 0) - r.assets_base) > 0.5)
  const liquidity: Share[] = s.assets.liquidity.map((r: any) => ({ key: r.key, label: r.label, value: r.value, color: LIQUIDITY_COLOR[r.key] }))
  const mo = s.monthly_out
  const pool = Object.fromEntries(s.fx_pools.map((p: any) => [p.currency, p]))
  const fxOf = (c: string) => pool[c]?.unrealized ?? null
  const pegFx = ['USD', 'HKD'].some((c) => pool[c]) ? (fxOf('USD') ?? 0) + (fxOf('HKD') ?? 0) : null
  // 确认了没有：过了日期的红，三天内的黄，再往后的灰
  const due = (r: any) => {
    if (r.overdue) return <Tag kind="red" solo>逾期</Tag>
    const n = daysTo(r.due)
    return n <= 3 ? <Tag kind="warn" solo>{n === 0 ? '今天到期' : `${n} 天后到期`}</Tag> : <Tag solo>未到期</Tag>
  }
  // 待办：在途超时一笔一条、未匹配的合成「待对账 N 笔」，写法照第 8.4 节；别的用后端的话
  const acc = Object.fromEntries(s.accounts.map((a: any) => [a.id, a.name]))
  const todo = [...s.alerts.filter((a: any) => TODO_ORDER.includes(a.kind) && a.kind !== 'transit' && a.kind !== 'unmatched'),
    ...s.moves.filter((m: any) => m.transit_overdue).map((m: any) => ({ kind: 'transit', level: 'warn', tab: 'moves',
      text: `在途超时 · ${acc[m.from_account] ?? '外部'} → ${acc[m.to_account] ?? '外部'} ${money(Number(m.from_amount), m.from_currency)}` })),
    ...(s.transfers.open_moves.length + s.transfers.open_flows.length > 0
      ? [{ kind: 'unmatched', level: 'warn', tab: 'moves', text: `待对账 ${s.transfers.open_moves.length + s.transfers.open_flows.length} 笔` }] : []),
  ].sort((a: any, b: any) => TODO_ORDER.indexOf(a.kind) - TODO_ORDER.indexOf(b.kind))
  const shownTodo = allTodo ? todo : todo.slice(0, TODO_SHOWN)
  const holiday = s.alerts.find((a: any) => a.kind === 'holiday')
  // 本月到期：逾期的按贷款合成一行（逾期 N 期，批量确认），下面是本月没逾期的
  const lateByLoan = new Map<number, any[]>()
  for (const r of s.this_month.loans) if (r.overdue) lateByLoan.set(r.loan_id, [...(lateByLoan.get(r.loan_id) ?? []), r])
  const monthLoans = s.this_month.loans.filter((r: any) => !r.overdue)
  const confirmLate = (rows: any[]) => act(async () => {
    await api('POST', `/api/loans/${rows[0].loan_id}/confirm-through`, { until: rows[rows.length - 1].due })
    await reload()
  })
  const addMove = () => edit(open, reload, '新增流水', 'moves', moveFields(s), null, undefined, { on_date: todayBJ(), from_currency: 'CNY', to_currency: 'CNY', fees: [] })

  return (
    <div>
      <PageHead title="总览" sub={asOf(s)}>
        <button className="btn primary" onClick={addMove} disabled={!s.accounts.length}>新增流水</button>
      </PageHead>

      {todo.length > 0 && (
        <ul className="alerts" aria-label="待办">
          {shownTodo.map((a: any, i: number) => (
            <li key={i} className={a.level}><span className="icon" aria-hidden>{ICON[a.level]}</span><span>{a.text}</span>
              {a.account_id ? <button className="btn link" onClick={() => go(`accounts#a${a.account_id}`)}>查看</button>
                : a.tab && <button className="btn link" onClick={() => go(a.tab)}>查看</button>}</li>
          ))}
          {todo.length > TODO_SHOWN && (
            <li className="more"><button className="btn link" onClick={() => setAllTodo(!allTodo)}>{allTodo ? '收起' : `其余 ${todo.length - TODO_SHOWN} 条`}</button></li>
          )}
        </ul>
      )}

      <div className="tiles">
        <div className="tile hero">
          <div className="label">净资产</div>
          <div className="value">{B(t.net_worth)}</div>
          <div className="note">
            {month && <span className="nw">较上月末 <span className={cls(month.change)}>{signed(month.change, s.base, 0)}</span></span>}
            {month?.opening ? <> · <span className="nw">新纳入账户 {B(month.opening)}</span></> : null}
            {ytd.length > 1 && <> · <span className="nw">{ytdLabel} <span className={cls(ytdChange)}>{signed(ytdChange, s.base, 0)}</span></span></>}
          </div>
        </div>
        {inv !== null && (
          <div className="tile">
            <div className="label">今年收益率</div>
            <div className={'value ' + cls(ytdInv?.return_pct ?? 0)}>
              {ytdInv?.return_pct == null ? '—' : `${ytdInv.return_pct >= 0 ? '+' : ''}${Number(ytdInv.return_pct).toFixed(1)}%`}
            </div>
            {ytdInv && (
              <div className="note">
                <span className="nw">盈亏 <span className={cls(ytdInv.gain)}>{signed(ytdInv.gain, s.base, 0)}</span></span>
                {benchEnd !== null && <> · <span className="nw">{inv.bench} {benchEnd >= 1 ? '+' : ''}{((benchEnd - 1) * 100).toFixed(1)}%</span></>}
              </div>
            )}
          </div>
        )}
        {/* 累计盈亏（12-05 加的，叫法照 docs/ui.md 第 8.2 节）：账户页「各账户累计盈亏」的合计，从开户起、销户的也算；今年收益率看今年，这个看累计。
            不写其中汇率：和按币种的汇兑盈亏口径不一样（那边是手里全部的外币，这边只算投进账户的钱）。点了去账户页最下面看每个账户的 */}
        {s.gains.rows.length > 0 && (
          <div className="tile">
            <div className="label">累计盈亏</div>
            <div className={'value ' + cls(s.gains.total.gain)}>{signed(s.gains.total.gain, s.base, 0)}</div>
            <div className="note"><button className="btn link" onClick={() => go('accounts#gains')}>查看</button></div>
          </div>
        )}
        <div className="tile">
          <div className="label">资产合计</div><div className="value">{B(t.assets)}</div>
          {t.in_transit > 0 && <div className="note">含在途 {B(t.in_transit)}</div>}
        </div>
        {/* 负债占资产的百分之几（资产负债率）；平均年利率、年利息 12-05 挪到贷款页的指标行 */}
        <div className="tile">
          <div className="label">负债合计</div>
          <div className="value">{B(t.debt)}</div>
          {t.debt > 0 && t.assets > 0 && <div className="note"><span className="nw">资产负债率 {pct((t.debt / t.assets) * 100)}</span></div>}
        </div>
      </div>

      {(err ?? trendData.err) && <div className="error" style={{ marginBottom: 'var(--gap)' }}>{err ?? trendData.err}</div>}

      {/* 一排一排对齐：净资产挨着资产构成，按币种挨着钱多快能用上，同一排等高；这个月占满一排，右边不空一大块 */}
      <div className="split">
      <div className="card main">
        <h2>
          <span className="t">净资产走势<span className="muted">（近 12 个月）</span>
            {cut !== from && <Info>{fullFrom} 以前账户未记全</Info>}
          </span>
        </h2>
        {/* 每月的账取到了才画：不然先画全的，取到 full_from 又缩回去。没取到时的灰块和图例加图一样高 */}
        {fullFrom !== undefined && tr ? <TrendChart points={trend} currency={s.base} /> : <Bar h={308} />}
      </div>
      <div className="card side">
        <h2>
          <span className="t">资产构成
            {by === 'class' && <Info>短债 ETF 算现金</Info>}
          </span>
          <span className="tools">
            <span className="seg" role="group" aria-label="怎么分">
              {([['class', '类别'], ['place', '地区']] as const).map(([k, label]) => (
                <button key={k} className={by === k ? 'on' : ''} aria-pressed={by === k} onClick={() => setBy(k)}>{label}</button>
              ))}
            </span>
          </span>
        </h2>
        <ShareBar items={shares[by]} currency={s.base} marks={by === 'class' ? marks : undefined} />
        {by === 'class' && s.assets.risk > 0 && (
          <div className="hint" style={{ marginTop: 8 }}>
            风险资产 {B(s.assets.risk)}{t.net_worth > 0 && <> · 占净资产 {pct((s.assets.risk / t.net_worth) * 100)}</>}
          </div>
        )}
        {by === 'place' && regionDiffers && (
          <div className="hint" style={{ marginTop: 8 }}>按账户地区：{byRegion.map((r: any) => `${r.name} ${B(r.assets_base)}`).join('、')}</div>
        )}
        <div style={{ marginTop: 8 }}>
          {by === 'class' && <button className="btn small" onClick={() => targetDialog(open, reload, alloc, classPct)}>{alloc ? '编辑目标配置' : '设置目标配置'}</button>}
          {by === 'place' && s.assets.tag_items.length > 0 && <button className="btn small" onClick={() => tagDialog(open, reload, s.assets.tag_items)}>标注资产地区</button>}
        </div>
      </div>
      {/* 汇兑盈亏 12-05 从最上面一排挪进来：一种货币一行写换来的外币按平均成本算赚亏多少，和敞口、汇率变 1% 放在一起看；
          外币成本（平均成本、当前汇率）12-05 从流水页挪来：不跟期间走（docs/ui.md 第 8.2 节） */}
      <div className="card main">
        <h2>
          <span className="t">按币种</span>
        </h2>
        {s.by_currency.length === 0 ? <div className="muted">暂无账户</div> : <div className="scroll keep-rows">
          <table>
            <thead><tr><th>币种</th><th className="num">资产</th><th className="num">负债</th><th className="num">净额（折{name}）</th><th className="num">资产占比</th><th className="num">汇率变动 1%</th>
              <th className="num">平均成本</th><th className="num">汇兑盈亏</th></tr></thead>
            <tbody>
              {s.by_currency.map((c: any) => (
                <tr key={c.currency}>
                  <td>{curName(c.currency)}</td>
                  <td className="num">{money(c.assets, c.currency, 0)}</td>
                  <td className="num">{c.liabilities ? money(c.liabilities, c.currency, 0) : ''}</td>
                  <td className="num">{B(c.net_base)}</td>
                  <td className="num">{pct(c.pct_of_assets)}</td>
                  <td className="num">{c.currency === s.base ? '' : c.per_1pct === null ? '—' : B(c.per_1pct)}</td>
                  <td className="num">{pool[c.currency] ? rate(pool[c.currency].avg_cost) : ''}</td>
                  <td className={'num ' + cls(fxOf(c.currency) ?? 0)}>{fxOf(c.currency) === null ? '' : signed(fxOf(c.currency), s.base, 0)}</td>
                </tr>
              ))}
              {s.usd_hkd && (
                <tr>
                  <td>美元 + 港币</td><td className="num">{B(s.usd_hkd.assets_base)}</td><td className="num">{s.usd_hkd.liabilities_base ? B(s.usd_hkd.liabilities_base) : ''}</td>
                  <td className="num">{B(s.usd_hkd.net_base)}</td><td /><td className="num">{B(s.usd_hkd.per_1pct)}</td><td />
                  <td className={'num ' + cls(pegFx ?? 0)}>{pegFx === null ? '' : signed(pegFx, s.base, 0)}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>}
      </div>
      {/* 多快能用上（12-05）；每月要付的是月供加花销，定投能停、钱还是自己的，不算进去 */}
      <div className="card side">
        <h2><span className="t">流动性</span></h2>
        <ShareBar items={liquidity} currency={s.base} />
        <table>
          <tbody>
            <tr><td>月供</td><td className="num">{B(mo.loans)}</td></tr>
            <tr><td>月均支出<span className="muted">{mo.spend === null ? '（不足 3 个月）' : `（近 ${mo.spend_months} 个月中位数）`}</span></td>
              <td className="num">{mo.spend === null ? '—' : B(mo.spend)}</td></tr>
            <tr className="total"><td>每月刚性支出</td><td className="num">{B(mo.total)}</td></tr>
            <tr><td>现金覆盖月数<span className="muted">（{s.cash.word}）</span>{s.cash.months !== null && s.cash.months < 3 && <Tag kind="warn">不足 3 个月</Tag>}</td>
              <td className="num">{s.cash.months === null ? '—' : s.cash.months.toFixed(1) + ' 个月'}</td></tr>
            {mo.dca > 0 && <tr><td>定投<span className="muted">（未计入）</span></td><td className="num muted">{B(mo.dca)}</td></tr>}
          </tbody>
        </table>
      </div>
      </div>

      <div className="card">
        <h2>
          <span className="t">本月到期{holiday && <Info>{holiday.text}</Info>}</span>
          {t.month_due > 0 && <span className="tools"><span className="hint">应还 {B(t.month_due)} · 已还 {B(t.month_paid)}</span></span>}
        </h2>
        {s.this_month.loans.length === 0 && s.this_month.dca.length === 0 && <div className="muted">暂无数据</div>}
        {(s.this_month.loans.length > 0 || s.this_month.dca.length > 0) && (
          <div className="scroll">
            <table>
              <thead><tr><th>项目</th><th>到期日</th><th className="num">金额</th><th>状态</th><th /></tr></thead>
              <tbody>
                {[...lateByLoan.values()].map((rows) => (
                  <tr key={`late${rows[0].loan_id}`}>
                    <td>{rows[0].name} <span className="muted">第 {rows[0].period}{rows.length > 1 && `–${rows[rows.length - 1].period}`} 期</span></td>
                    <td className="date">{rows[rows.length - 1].due}</td>
                    <td className="num">{money(rows.reduce((a, r) => a + Number(r.payment), 0), rows[0].currency)}</td>
                    <td><Tag kind="red" solo>逾期 {rows.length} 期</Tag></td>
                    <td className="num">{rows.length > 1 ? <button className="btn small primary" onClick={() => confirmLate(rows)}>批量确认</button> : (
                      <span className="row-ops">
                        <button className="btn small primary" onClick={() => act(() => quickPay(rows[0].loan_id, rows[0].period, reload))}>确认还款</button>
                        <RowMenu items={[['按实际金额', () => payDialog(open, reload, loanById[rows[0].loan_id], rows[0])]]} />
                      </span>
                    )}</td>
                  </tr>
                ))}
                {monthLoans.map((r: any) => (
                  <tr key={`l${r.loan_id}-${r.period}`}>
                    <td>{r.name} <span className="muted">第 {r.period} 期</span></td>
                    <td className="date">{r.due}</td>
                    <td className="num">{money(r.payment, r.currency)}</td>
                    <td>{r.confirmed ? (r.short > 0 ? <Tag kind="warn" solo>部分还款，未还 {money(r.short, r.currency)}</Tag> : <Tag kind="done" solo>已还</Tag>) : due(r)}</td>
                    {/* 未到应还日的「确认还款」要问真正哪天还的，不直接记；按实际金额进行内菜单 */}
                    <td className="num">{!r.confirmed && (r.due <= s.today ? (
                      <span className="row-ops">
                        <button className="btn small primary" onClick={() => act(() => quickPay(r.loan_id, r.period, reload))}>确认还款</button>
                        <RowMenu items={[['按实际金额', () => payDialog(open, reload, loanById[r.loan_id], r)]]} />
                      </span>
                    ) : (
                      <button className="btn small" onClick={() => payDialog(open, reload, loanById[r.loan_id], r)}>确认还款</button>
                    ))}</td>
                  </tr>
                ))}
                {/* 每个交易日扣的一个计划一行：自动入账，不用点「已扣款」；没扣成的那天在「未扣款日」里标 */}
                {s.this_month.dca.map((r: any) => r.daily ? (
                  <tr key={`d${r.plan_id}`}>
                    <td>定投 {r.name} <span className="muted">本月 {r.month_days} 期</span></td>
                    <td>按交易日</td>
                    <td className="num">{money(r.month_amount, r.currency)}</td>
                    <td><span className="nw">已扣款 {r.done_days} 期</span>{r.skipped_days > 0 && <Tag kind="warn">未扣款 {r.skipped_days} 期</Tag>}</td>
                    <td className="num"><button className="btn small" onClick={() => dcaDaysDialog(open, reload, planById[r.plan_id], true)}>未扣款日</button></td>
                  </tr>
                ) : (
                  <tr key={`d${r.plan_id}-${r.due}`}>
                    <td>定投 {r.name}</td>
                    <td className="date">{r.due}</td>
                    <td className="num">{money(r.amount, r.currency)}</td>
                    <td>{r.confirmed ? <Tag kind="done" solo>已扣款</Tag> : due(r)}</td>
                    <td className="num">{!r.confirmed && <button className="btn small primary" onClick={() => act(() => quickDca(r.plan_id, r.due, reload))}>确认扣款</button>}</td>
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
