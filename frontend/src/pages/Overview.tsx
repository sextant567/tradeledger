import { useState } from 'react'
import type { PageProps } from '../App'
import { api, save, useData } from '../api'
import { CLASS_COLOR, PLACE_COLOR, Share, ShareBar, TrendChart } from '../charts'
import { dcaDaysDialog, dcaDaysLabel, edit, moveFields, payDialog, quickDca, quickPay } from '../forms'
import { cls, curName, FREQ, inBase, money, pct, rate, signed, todayBJ } from '../fmt'
import { Wait } from '../busy'
import { asOf, ConfirmDialog, Field, FormDialog, Info, PageHead, RowMenu, Tag } from '../ui'

const ICON: Record<string, string> = { red: '!', warn: '!', info: 'i' }

const PLACE_OPTIONS: [string, string][] = [['us', '美国'], ['hk', '香港'], ['cn', '内地'], ['sg', '新加坡'], ['other', '其他']]
const placeName = (k: string) => PLACE_OPTIONS.find(([v]) => v === k)?.[1] ?? k
// 多快能用上：越好拿出来越显眼，用顺序色一家（docs/ui.md 第 6.4 节）
const LIQUIDITY_COLOR: Record<string, string> = { now: 'var(--seq-1)', days: 'var(--seq-2)', sell: 'var(--seq-3)', locked: 'var(--seq-4)' }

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

// 方案第 10 节：提醒、最上面一排（净资产、累计盈亏、资产、负债；今年收益率 12-05 去掉了：按月连乘的时间加权，本金小的月份涨得多就能
// 和亏钱的盈亏同时是正的，看不出钱赚没赚）；净资产走势（近 12 个月）挨着资产构成（类别、地区），
// 按币种挨着钱多快能用上（每月要付多少、现金够付几个月）；这个月占满一排。目标配置 12-05 晚上去掉了（方案第 10 节）
// 今年的费用在「流水」里，现在的汇率在「汇率」里，这里不再写一遍（10-25 定的）；这个月应还、汇兑盈亏 12-05 从最上面一排挪进下面的卡片。
// 总览只看现在和最近一年（12-05 定的）：走势固定画近 12 个月，记了几年也不压扁；按日期挑一段、归因、更早的走势都在「报表」，
// 以后每个月的月供在「贷款」
export default function Overview({ s, reload, open, go }: PageProps) {
  const t = s.top
  const B = inBase(s)
  const name = curName(s.base)
  const [by, setBy] = useState<'class' | 'place'>('class')
  const [err, setErr] = useState<string | null>(null)
  const [upkeepOpen, setUpkeepOpen] = useState(false)
  const act = (f: () => Promise<void>) => f().catch((e) => setErr(e.message))
  const loanById = Object.fromEntries(s.loans.map((l: any) => [l.id, l]))
  const planById = Object.fromEntries(s.dca_plans.map((p: any) => [p.id, p]))
  const daysTo = (d: string) => Math.round((Date.parse(d) - Date.parse(s.today)) / 86400000)
  // 比上月底：和「每月」页签同一个数（这个月才开始记的账户不算涨，另外写「新记的」）。两样另取的数都记在 api.ts 的 useData 里，
  // 换页签回来不用再等；每月的账和「每月」页签是同一份
  const monthly = useData(`/api/monthly?base=${s.base}`, s)
  const months: any[] = monthly.data?.months ?? []
  const fullFrom: string | null | undefined = monthly.data ? monthly.data.full_from : monthly.err ? null : undefined  // undefined：每月的账还没取到
  // 走势另取（12-05 从整页的数里拆出来的：要算每个过去的月底，上面的卡片不用等它）
  const trendData = useData<{ trend: any[] }>(`/api/trend?base=${s.base}`, s)
  const tr = trendData.data ?? null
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
  const shares: Record<typeof by, Share[]> = {
    class: [...s.assets.by_class.map((c: any) => ({ key: c.key, label: c.label, value: c.value, color: CLASS_COLOR[c.key] })), ...transit],
    place: [...s.assets.by_place.map((c: any) => ({ key: c.key, label: c.label, value: c.value, color: PLACE_COLOR[c.key] ?? 'var(--text-3)' })), ...transit],
  }
  // 钱放在哪（账户开在哪）和资产在哪只差手动标过的：差了才写一行
  const byRegion = s.by_region.filter((r: any) => r.region !== 'transit')
  const placeOf = Object.fromEntries(s.assets.by_place.map((c: any) => [c.key, c.value]))
  const regionDiffers = byRegion.some((r: any) => Math.abs((placeOf[r.region] ?? 0) - r.assets_base) > 0.5)
  const liquidity: Share[] = s.assets.liquidity.map((r: any) => ({ key: r.key, label: r.label, value: r.value, color: LIQUIDITY_COLOR[r.key] }))
  const mo = s.monthly_out
  // 现金覆盖月数：月均支出还没有的，写只按月供算的上限（真的只会更短）。是指标，不够 3 个月也不上色（docs/ui.md 第 13 节）
  const covers: number | null = s.cash.months ?? s.cash.months_max
  const cover = covers === null ? '—' : `${s.cash.months === null ? '不足 ' : ''}${covers.toFixed(1)} 个月`
  const pool = Object.fromEntries(s.fx_pools.map((p: any) => [p.currency, p]))
  const fxOf = (c: string) => pool[c]?.unrealized ?? null
  const pegFx = ['USD', 'HKD'].some((c) => pool[c]) ? (fxOf('USD') ?? 0) + (fxOf('HKD') ?? 0) : null
  // 外币成本：换过的外币，照按币种的先后；全换走了、账户里没有了的也列（累计换入还在），排在后面
  const order = (c: string) => { const i = s.by_currency.findIndex((x: any) => x.currency === c); return i < 0 ? 99 : i }
  const costs = s.fx_pools.filter((p: any) => Number(p.bought_qty) || p.avg_cost !== null)
    .sort((a: any, b: any) => order(a.currency) - order(b.currency))
  // 状态（docs/ui.md 第 13 节）：只有扣款账户按流水算不够的上色，今天要扣的红、3 天内的黄（后端 funding_short 算的那几期，期 → 哪天扣）；
  // 过了日期没确认的写「待确认」不写逾期（账本只知道没确认，不知道没还），到期了钱够的都不上色
  const shortDue: Record<string, string> = Object.assign({}, ...s.short_funds.map((x: any) => x.due))
  const short = (key: string) => shortDue[key] && <Tag kind={shortDue[key] <= s.today ? 'red' : 'warn'} solo>扣款不足</Tag>
  const due = (r: any, key: string) => {
    if (shortDue[key]) return short(key)
    if (r.overdue) return <Tag solo>待确认</Tag>
    const n = daysTo(r.due)
    return <Tag solo>{n === 0 ? '今天到期' : n <= 3 ? `${n} 天后到期` : '未到期'}</Tag>
  }
  // 提醒按级别（docs/ui.md 第 13 节）：危险、警示的一条一行，红的在前；info 的（待对账这类等你记一笔的）两条以上收成一行「记账待处理」，点了展开。
  // 好几期待确认的（带 loan_id）在下面「往月待确认」里合成了一行，这里不写。写法照第 8.4 节（「在途超时 · 汇丰港币 → 嘉信 HK$10,000.00」），按钮都叫「查看」
  const alerts = s.alerts.filter((a: any) => !a.loan_id)
  const moneyAlerts = alerts.filter((a: any) => a.level !== 'info')
  const upkeep = alerts.filter((a: any) => a.level === 'info')
  const alertRow = (a: any, i: number) => (
    <li key={`${a.kind ?? ''}${i}`} className={a.level}><span className="icon" aria-hidden>{ICON[a.level]}</span><span>{a.text}</span>
      {a.account_id ? <button className="btn link" onClick={() => go(`accounts#a${a.account_id}`)}>查看</button>
        : a.tab && <button className="btn link" onClick={() => go(a.tab)}>查看</button>}</li>
  )
  // 往月待确认和本月（12-05 晚上拆开的：以前一张「本月」里列着几个月前没确认的，标题右边的应还又只算本月，对不上）。
  // 往月待确认：上个月底以前到期、还没确认的；一笔贷款超过 2 期的合成一行，点「批量确认至上月」（和贷款页、飞书的提醒一样）。
  // 本月：这个月到期的，标题右边的应还、已还就是这些；每周、每两周扣的定投一个计划一行，写下一期，按钮确认下一期
  const monthStart = `${String(s.today).slice(0, 7)}-01`
  const [ty, tm] = String(s.today).split('-').map(Number)
  const lastMonthEnd = new Date(Date.UTC(ty, tm - 1, 0)).toISOString().slice(0, 10)
  const groupBy = (rows: any[], key: string) => {
    const out = new Map<number, any[]>()
    for (const r of rows) out.set(r[key], [...(out.get(r[key]) ?? []), r])
    return [...out.values()]
  }
  const pastLoans = groupBy(s.this_month.loans.filter((r: any) => r.due < monthStart), 'loan_id')
  const pastDca = s.this_month.dca.filter((r: any) => !r.daily && r.due < monthStart)
  const pastCount = pastLoans.reduce((a, rows) => a + rows.length, 0) + pastDca.length
  const nowLoans = s.this_month.loans.filter((r: any) => r.due >= monthStart)
  const nowDca = groupBy(s.this_month.dca.filter((r: any) => r.daily || r.due >= monthStart), 'plan_id')
  const through = (rows: any[]) => open(
    <ConfirmDialog title="批量确认至上月" okLabel="确认"
      text={`${rows[0].name}第 ${rows[0].period}–${rows[rows.length - 1].period} 期按计划确认为已还？`}
      onOk={() => api('POST', `/api/loans/${rows[0].loan_id}/confirm-through`, { until: lastMonthEnd })} onDone={reload} onClose={() => open(null)} />,
  )
  const head = <thead><tr><th>项目</th><th>到期日</th><th className="num">金额</th><th>状态</th><th /></tr></thead>
  const loanRow = (r: any) => (
    <tr key={`l${r.loan_id}-${r.period}`}>
      <td>{r.name} <span className="muted">第 {r.period} 期</span></td>
      <td className="date">{r.due}</td>
      <td className="num">{money(r.payment, r.currency)}</td>
      <td>{r.confirmed ? (r.short > 0 ? <Tag kind="warn" solo>部分还款，未还 {money(r.short, r.currency)}</Tag> : <Tag kind="done" solo>已还</Tag>) : due(r, `l${r.loan_id}-${r.period}`)}</td>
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
  )
  const lateGroup = (rows: any[]) => (
    <tr key={`lg${rows[0].loan_id}`}>
      <td>{rows[0].name} <span className="muted">第 {rows[0].period}–{rows[rows.length - 1].period} 期</span></td>
      <td className="date">{rows[0].due}<div className="hint">至 {rows[rows.length - 1].due}</div></td>
      <td className="num">{money(rows.reduce((a: number, r: any) => a + r.payment, 0), rows[0].currency)}</td>
      <td><Tag solo>待确认</Tag></td>
      <td className="num"><button className="btn small primary" onClick={() => through(rows)}>批量确认至上月</button></td>
    </tr>
  )
  const dcaRow = (r: any) => (
    <tr key={`d${r.plan_id}-${r.due}`}>
      <td>定投 {r.name}</td>
      <td className="date">{r.due}</td>
      <td className="num">{money(r.amount, r.currency)}</td>
      <td>{r.confirmed ? <Tag kind="done" solo>已扣款</Tag> : due(r, `d${r.plan_id}-${r.due}`)}</td>
      <td className="num">{!r.confirmed && <button className="btn small primary" onClick={() => act(() => quickDca(r.plan_id, r.due, reload))}>确认扣款</button>}</td>
    </tr>
  )
  // 每个交易日扣的一个计划一行：自动入账，不用点「已扣款」；没扣成的那天在「未扣款日」里标（未扣款是记下的事实，不上色）。
  // 3 天内要扣的扣款账户不够，标「扣款不足」
  const dailyRow = (r: any) => (
    <tr key={`d${r.plan_id}`}>
      <td>定投 {r.name} <span className="muted">本月 {r.month_days} 期</span></td>
      <td>按交易日</td>
      <td className="num">{money(r.month_amount, r.currency)}</td>
      <td><span className="nw">已扣款 {r.done_days} 期</span>{r.skipped_days > 0 && <Tag>未扣款 {r.skipped_days} 期</Tag>}
        {short(`d${r.plan_id}`)}</td>
      <td className="num"><button className="btn small" onClick={() => dcaDaysDialog(open, reload, planById[r.plan_id], true)}>{dcaDaysLabel(planById[r.plan_id])}</button></td>
    </tr>
  )
  // 一个月扣几期的（每周、每两周）：写下一期没扣的，按钮确认这一期；都扣了的写最后一期
  const planRow = (rows: any[]) => {
    const next = rows.find((r: any) => !r.confirmed)
    const shown = next ?? rows[rows.length - 1]
    const done = rows.filter((r: any) => r.confirmed).length
    return (
      <tr key={`dp${rows[0].plan_id}`}>
        <td>定投 {rows[0].name}</td>
        <td><span className="date">{shown.due}</span><div className="hint">{FREQ[planById[rows[0].plan_id]?.freq] ?? ''}</div></td>
        <td className="num">{money(rows.reduce((a: number, r: any) => a + r.amount, 0), rows[0].currency)}<div className="hint"><span className="nw">本月 {rows.length} 期</span></div></td>
        <td>{next ? due(next, `d${next.plan_id}-${next.due}`) : <Tag kind="done" solo>已扣款</Tag>}<div className="hint">已扣款 {done}/{rows.length} 期</div></td>
        <td className="num">{next && <button className="btn small primary" onClick={() => act(() => quickDca(next.plan_id, next.due, reload))}>确认扣款</button>}</td>
      </tr>
    )
  }
  const addMove = () => edit(open, reload, '新增流水', 'moves', moveFields(s), null, undefined, { on_date: todayBJ(), from_currency: 'CNY', to_currency: 'CNY', fees: [] })

  return (
    <div>
      <PageHead title="总览" sub={asOf(s)}>
        <button className="btn primary" onClick={addMove} disabled={!s.accounts.length}>新增流水</button>
      </PageHead>

      {alerts.length > 0 && (
        <ul className="alerts" aria-label="待办">
          {moneyAlerts.map(alertRow)}
          {upkeep.length === 1 && alertRow(upkeep[0], moneyAlerts.length)}
          {upkeep.length > 1 && (
            <li className="info"><span className="icon" aria-hidden>{ICON.info}</span><span>记账待处理 {upkeep.length} 项</span>
              <button className="btn link" aria-expanded={upkeepOpen} onClick={() => setUpkeepOpen((x) => !x)}>{upkeepOpen ? '收起' : '展开'}</button></li>
          )}
          {upkeepOpen && upkeep.map(alertRow)}
        </ul>
      )}

      <div className="tiles">
        <div className="tile hero">
          <div className="label">净资产</div>
          <div className="value">{B(t.net_worth)}</div>
          <div className="note">
            {month && <span className="nw">较上月末 <span className={cls(month.change)}>{signed(month.change, s.base, 0)}</span></span>}
            {ytd.length > 1 && <> · <span className="nw">{ytdLabel} <span className={cls(ytdChange)}>{signed(ytdChange, s.base, 0)}</span></span></>}
          </div>
        </div>
        {/* 累计盈亏（12-05 加的，叫法照 docs/ui.md 第 8.2 节）：账户页「各账户累计盈亏」的合计，从开户起、销户的也算。
            不写其中汇率：和按币种的汇兑盈亏口径不一样（那边是手里全部的外币，这边只算投进账户的钱）。每个账户的在账户页，卡片上不放「查看」（12-05 定的） */}
        {s.gains.rows.length > 0 && (
          <div className="tile">
            <div className="label">累计盈亏</div>
            <div className={'value ' + cls(s.gains.total.gain)}>{signed(s.gains.total.gain, s.base, 0)}</div>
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
        {/* 每月的账取到了才画：不然先画全的，取到 full_from 又缩回去。没取到时空出图例加图那么高 */}
        {fullFrom !== undefined && tr ? <TrendChart points={trend} currency={s.base} /> : <Wait h={308} />}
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
        <ShareBar items={shares[by]} currency={s.base} />
        {by === 'place' && regionDiffers && (
          <div className="hint" style={{ marginTop: 8 }}>按账户地区：{byRegion.map((r: any) => `${r.name} ${B(r.assets_base)}`).join('、')}</div>
        )}
        {by === 'place' && s.assets.tag_items.length > 0 && (
          <div style={{ marginTop: 8 }}>
            <button className="btn small" onClick={() => tagDialog(open, reload, s.assets.tag_items)}>标注资产地区</button>
          </div>
        )}
      </div>
      {/* 汇兑盈亏 12-05 从最上面一排挪进来：一种货币一行写换来的外币按平均成本算赚亏多少，和敞口、汇率变 1% 放在一起看；
          外币成本 12-05 从流水页挪来，不跟期间走（docs/ui.md 第 8.2 节）。累计换入、换入成本（12-05）是一共换进来多少、付了多少本位币（第 8 节），换出、花掉的不减；
          1440 宽十列挤一张表要横着拖，所以和平均成本放在下面另一张表 */}
      <div className="card main">
        <h2>
          <span className="t">按币种</span>
        </h2>
        {s.by_currency.length === 0 ? <div className="muted">暂无账户</div> : <div className="scroll keep-rows">
          <table>
            <thead><tr><th>币种</th><th className="num">资产</th><th className="num">负债</th><th className="num">净额（折{name}）</th><th className="num">资产占比</th><th className="num">汇率变动 1%</th>
              <th className="num">汇兑盈亏</th></tr></thead>
            <tbody>
              {s.by_currency.map((c: any) => (
                <tr key={c.currency}>
                  <td>{curName(c.currency)}</td>
                  <td className="num">{money(c.assets, c.currency, 0)}</td>
                  <td className="num">{c.liabilities ? money(c.liabilities, c.currency, 0) : ''}</td>
                  <td className="num">{B(c.net_base)}</td>
                  <td className="num">{pct(c.pct_of_assets)}</td>
                  <td className="num">{c.currency === s.base ? '' : c.per_1pct === null ? '—' : B(c.per_1pct)}</td>
                  <td className={'num ' + cls(fxOf(c.currency) ?? 0)}>{fxOf(c.currency) === null ? '' : signed(fxOf(c.currency), s.base, 0)}</td>
                </tr>
              ))}
              {s.usd_hkd && (
                <tr>
                  <td>美元 + 港币</td><td className="num">{B(s.usd_hkd.assets_base)}</td><td className="num">{s.usd_hkd.liabilities_base ? B(s.usd_hkd.liabilities_base) : ''}</td>
                  <td className="num">{B(s.usd_hkd.net_base)}</td><td /><td className="num">{B(s.usd_hkd.per_1pct)}</td>
                  <td className={'num ' + cls(pegFx ?? 0)}>{pegFx === null ? '' : signed(pegFx, s.base, 0)}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>}
        {costs.length > 0 && <>
          <h3>外币成本</h3>
          <div className="scroll keep-rows">
            <table>
              <thead><tr><th>币种</th><th className="num">累计换入</th><th className="num">换入成本</th><th className="num">平均成本</th></tr></thead>
              <tbody>
                {costs.map((p: any) => (
                  <tr key={p.currency}>
                    <td>{curName(p.currency)}</td>
                    <td className="num">{Number(p.bought_qty) ? money(p.bought_qty, p.currency, 0) : ''}</td>
                    <td className="num">{Number(p.bought_qty) ? B(p.bought_cost) : ''}</td>
                    <td className="num">{p.avg_cost === null ? '' : rate(p.avg_cost)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>}
      </div>
      {/* 多快能用上（12-05）；每月要付的是月供加花销，定投能停、钱还是自己的，不算进去 */}
      <div className="card side">
        <h2><span className="t">流动性</span></h2>
        <ShareBar items={liquidity} currency={s.base} />
        <table>
          <tbody>
            <tr><td>月供</td><td className="num">{B(mo.loans)}</td></tr>
            <tr><td>月均支出<span className="muted">{mo.spend === null ? '（数据不足 3 个月）' : `（近 ${mo.spend_months} 个月中位数）`}</span></td>
              <td className="num">{mo.spend === null ? '—' : B(mo.spend)}</td></tr>
            <tr className="total"><td>每月刚性支出</td><td className="num">{mo.total === null ? '—' : B(mo.total)}</td></tr>
            <tr><td>{s.cash.word}</td><td className="num">{B(s.cash.amount)}</td></tr>
            <tr><td>现金覆盖月数</td><td className="num">{cover}</td></tr>
            {mo.dca > 0 && <tr><td>定投<span className="muted">（未计入）</span></td><td className="num muted">{B(mo.dca)}</td></tr>}
          </tbody>
        </table>
      </div>
      </div>

      {pastCount > 0 && (
        <div className="card">
          <h2>
            <span className="t">往月待确认</span>
            <span className="tools"><span className="hint">共 {pastCount} 期</span></span>
          </h2>
          <div className="scroll">
            <table>
              {head}
              <tbody>
                {pastLoans.map((rows) => (rows.length > 2 ? lateGroup(rows) : rows.map(loanRow)))}
                {pastDca.map(dcaRow)}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card">
        <h2>
          <span className="t">本月</span>
          {t.month_due > 0 && <span className="tools"><span className="hint">应还 {B(t.month_due)} · 已还 {B(t.month_paid)}</span></span>}
        </h2>
        {nowLoans.length === 0 && nowDca.length === 0 ? <div className="muted">暂无数据</div> : (
          <div className="scroll">
            <table>
              {head}
              <tbody>
                {nowLoans.map(loanRow)}
                {nowDca.map((rows) => (rows[0].daily ? dailyRow(rows[0]) : rows.length > 1 ? planRow(rows) : dcaRow(rows[0])))}
              </tbody>
            </table>
          </div>
        )}
      </div>

    </div>
  )
}
