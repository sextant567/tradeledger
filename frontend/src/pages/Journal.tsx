// 交易日志（方案第 21 节）：/journal/<页签>，每日复盘、每日盈亏打开某天是 /journal/days/<日期>、/journal/daily/<日期>，单笔页是 /journal/trades/<编号>。
// 筛选（range、start、end、asset、direction、symbol）、对比页签选的维度（compare、a、b、rows、cols、metric）和散点图的两项（sx、sy）、
// 每日盈亏的仓位范围（scope）、看哪个账户（account）都记在地址里，刷新还在。地址里没写账户的（点侧栏的「交易」）打开上次看的那个。
// 数据和统计都从 tradeledger/journal/api.py 取，按页签分开：页头一份，正在看的页签要哪几份再取哪几份，取过的留着。不筛选时后端给存好的；
// 换了筛选、对比的维度或者仓位范围，后端按它现算。重算、AI 复盘在后台跑，这里隔两秒问一次跑完了没有。
// 指标走势、日记自己取数（trend.tsx、diary.tsx）。导入在设置页（pages/Settings.tsx）。

import { useCallback, useEffect, useMemo, useState } from 'react'
import { api as call } from '../api'
import type { PageProps } from '../App'
import { api, clearCache, clearErrors, type Job, jobNotice, type JournalAccount, keepPreviousData, useJob, useQuery } from '../journal/client'
import { type CompareChoice, DEFAULT_CHOICE, SCATTER_KEYS } from '../journal/compare'
import { JournalContext, type JournalContextValue } from '../journal/context'
import { AccountEmpty, JournalGuide } from '../journal/empty'
import { FuturesView, type FuturesHead } from '../journal/futures'
import { DEFAULT_FILTERS, hasTab, JournalView, REPORT_PARTS, reportSub, UNFILTERED, usesTrades as needsTrades } from '../journal/journal-view'
import { usePrivacy } from '../journal/lib/privacy'
import { useNavigate, useParams, useSearchParams } from '../journal/router'
import type { Filters, Unit } from '../journal/types'
import { Alert } from '../journal/ui'
import { Bar, JournalBodySkeleton, PageSkeleton } from '../skeleton'
import '../journal/journal.css'

const FILTER_KEYS = Object.keys(DEFAULT_FILTERS) as (keyof Filters)[]
// 地址里的参数名 → 对比的选择；metric 只是透视表换个指标显示，sx、sy 是散点图的两项，都不用重算
const CHOICE_PARAMS: [string, keyof CompareChoice][] = [['compare', 'key'], ['a', 'a'], ['b', 'b'], ['rows', 'rows'], ['cols', 'cols'], ['metric', 'metric'],
  ['sx', 'sx'], ['sy', 'sy']]
const LOCAL_CHOICES = new Set<keyof CompareChoice>(['metric', ...SCATTER_KEYS])
const LAST_ACCOUNT = 'tradeledger.journal.account' // 上次看的账户，记在这个浏览器里

function lastAccount(): number | null {
  try {
    return Number(localStorage.getItem(LAST_ACCOUNT)) || null
  } catch {
    return null
  }
}

function rememberAccount(id: number) {
  try {
    localStorage.setItem(LAST_ACCOUNT, String(id))
  } catch {
    /* 存不了下次就打开默认的账户 */
  }
}

function readFilters(params: URLSearchParams): Filters {
  return Object.fromEntries(FILTER_KEYS.map((k) => [k, params.get(k) ?? DEFAULT_FILTERS[k]])) as Filters
}

function readChoice(params: URLSearchParams): CompareChoice {
  return Object.fromEntries(CHOICE_PARAMS.map(([name, k]) => [k, params.get(name) ?? DEFAULT_CHOICE[k]])) as CompareChoice
}

/** 和默认不一样的筛选，放进地址和接口的查询参数 */
function changed(filters: Filters): Record<string, string> {
  return Object.fromEntries(FILTER_KEYS.filter((k) => filters[k] !== DEFAULT_FILTERS[k]).map((k) => [k, filters[k]]))
}

export default function Journal({ open, reload, go }: PageProps) {
  const { tab: rawTab, focus } = useParams()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const [accounts, setAccounts] = useState<JournalAccount[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const loadAccounts = useCallback(() => call<JournalAccount[]>('GET', '/api/journal/accounts').then(setAccounts, (e) => setLoadError(e.message)), [])
  useEffect(() => { void loadAccounts() }, [loadAccounts])
  useEffect(() => clearErrors(), []) // 上次来时还没算好、这次算好了的，再取一次

  const wanted = Number(params.get('account')) || null
  const picked = accounts?.find((a) => a.id === wanted)?.id
  useEffect(() => { if (picked) rememberAccount(picked) }, [picked])
  const current = accounts?.find((a) => a.id === (picked ?? lastAccount())) ?? accounts?.find((a) => a.built_at) ?? accounts?.find((a) => a.files) ?? accounts?.[0] ?? null
  const account = current?.id ?? null

  const finished = useCallback(() => {
    clearCache()
    void loadAccounts()
    void reload() // 嘉信的净值跟着变
  }, [loadAccounts, reload])
  const [job, poke] = useJob(account, finished)

  // 对话框画在 App 那一层，不在这个页面里面：开的时候把现在的账户一起带过去
  const context = useMemo(() => {
    const value: JournalContextValue = {
      account: account ?? 0,
      poke,
      open: (el) => open(el ? <JournalContext.Provider value={value}>{el}</JournalContext.Provider> : null),
    }
    return value
  }, [account, poke, open])

  if (loadError) return <Alert tone="bad">{loadError}</Alert>
  if (!accounts) return <PageSkeleton tab="journal" />
  // 哪个账户都没传过：给引导，不落在某一个账户上
  if (!current || !accounts.some((a) => a.files || a.built_at)) return <JournalGuide go={go} />
  return (
    <JournalContext.Provider value={context}>
      <Loaded key={current.id} account={current} accounts={accounts} job={job} rawTab={rawTab} focus={focus} params={params} setParams={setParams}
        navigate={navigate} go={go} poke={poke} />
    </JournalContext.Provider>
  )
}

function Loaded({ account, accounts, job, rawTab, focus, params, setParams, navigate, go, poke }: {
  account: JournalAccount
  accounts: JournalAccount[]
  job: Job | null
  rawTab?: string
  focus?: string
  params: URLSearchParams
  setParams: (next: URLSearchParams | Record<string, string>, options?: { replace?: boolean }) => void
  navigate: (url: string, options?: { replace?: boolean }) => void
  go: PageProps['go']
  poke: () => void
}) {
  const id = account.id
  const filters = readFilters(params)
  const choice = readChoice(params)
  const extra = changed(filters)
  const [accountRange, setAccountRange] = useState('all') // 账户页签自己的时间范围，切页签时留着

  const head = useQuery({ queryKey: ['journal', id], queryFn: () => api.journal(id) })
  // 地址里的页签这个账户没有时打开默认页签，地址不改：切回有这个页签的账户还在原来的页签
  const tab = rawTab && (!head.data || hasTab(rawTab, head.data)) ? rawTab : 'overview'
  const sub = tab === 'reports' ? reportSub(focus) : null
  const parts = sub ? REPORT_PARTS[sub] : tab === 'daily' ? ['daily'] : []
  const unit: Unit = params.get('unit') === 'nav' ? 'nav' : params.get('unit') === 'r' ? 'r' : 'pnl'
  const scope = params.get('scope') === 'active' ? 'active' : 'all'
  // 对比页签换了维度、每日盈亏换了仓位范围也要现算；参数名和接口一样（key 是维度）
  const picked = sub === 'compare'
    ? Object.fromEntries(CHOICE_PARAMS.filter(([, k]) => !LOCAL_CHOICES.has(k) && choice[k] !== DEFAULT_CHOICE[k]).map(([, k]) => [k, choice[k]]))
    : tab === 'daily' && scope !== 'all' ? { scope } : {}
  const query: Record<string, string> = { ...extra, ...picked, ...(parts.length ? { tab: parts.join(',') } : {}) }
  const compute = Object.keys(extra).length > 0 || Object.keys(picked).length > 0
  const [privacy, setPrivacy] = usePrivacy()
  const futures = head.data?.kind === 'futures' // 期货账户另一套页签，下面股票的统计不取
  const ready = !!head.data && !futures
  const usesStats = !UNFILTERED.has(tab)
  const usesTrades = needsTrades(tab, sub)
  const stats = useQuery({
    queryKey: ['journal-stats', id, query], queryFn: () => api.journalStats(id, query),
    enabled: ready && usesStats, placeholderData: keepPreviousData,
  })
  const trades = useQuery({ queryKey: ['journal-trades', id], queryFn: () => api.journalTrades(id), enabled: ready && usesTrades })
  // 仪表盘上的净值、回撤也用它，没取到不挡着别的
  const accountView = useQuery({ queryKey: ['journal-account', id], queryFn: () => api.journalAccount(id), enabled: ready && (tab === 'account' || (tab === 'overview' && !!head.data?.has_account)) })
  const reviews = useQuery({ queryKey: ['journal-reviews', id], queryFn: () => api.journalReviews(id), enabled: ready && sub === 'review' })
  // 这个页签要的数据里没取到的那份（取到过的旧数据还在就先显示着）
  const needed = [[usesStats, stats], [usesTrades, trades], [tab === 'account', accountView], [sub === 'review', reviews]] as const
  const loadError = needed.find(([used, q]) => used && q.error && q.data === undefined)?.[1].error ?? null

  const search = useMemo(() => {
    const next = new URLSearchParams(params)
    next.set('account', String(id))
    return `?${next}`
  }, [params, id])
  const tabUrl = useCallback((key: string, at?: string) => `/journal/${key}${at ? `/${at}` : ''}${search}`, [search])
  const openDay = useCallback((d: string) => navigate(tabUrl('days', d)), [navigate, tabUrl])
  const pickDay = useCallback((d: string) => navigate(tabUrl('daily', d), { replace: true }), [navigate, tabUrl])
  const onUnit = (next: Unit) => {
    const kept = new URLSearchParams(params)
    if (next === 'pnl') kept.delete('unit')
    else kept.set('unit', next)
    setParams(kept, { replace: true })
  }
  const onScope = (next: string) => {
    const kept = new URLSearchParams(params)
    if (next === 'all') kept.delete('scope')
    else kept.set('scope', next)
    setParams(kept, { replace: true })
  }
  const onFilters = (next: Filters) => {
    const kept = Object.fromEntries([...params].filter(([k]) => !FILTER_KEYS.includes(k as keyof Filters)))
    setParams({ ...kept, ...changed(next) }, { replace: true })
  }
  const onChoice = (patch: Partial<CompareChoice>) => {
    const next = new URLSearchParams(params)
    const merged = { ...choice, ...patch }
    for (const [name, k] of CHOICE_PARAMS) {
      if (merged[k] === DEFAULT_CHOICE[k]) next.delete(name)
      else next.set(name, merged[k])
    }
    setParams(next, { replace: true })
  }

  // 换账户不带筛选、不带打开的那天，那些是这个账户的；页签照地址里的，没写的还是没写（每个账户的默认页签不一样）
  const switcher = accounts.length > 1 ? (
    <div className="seg" role="group" aria-label="账户">
      {accounts.map((a) => (
        <button key={a.id} type="button" aria-pressed={a.id === id}
          onClick={() => { if (a.id !== id) navigate(`/journal${rawTab ? `/${rawTab}` : ''}${sub ? `/${sub}` : ''}?account=${a.id}`) }}>{a.name}</button>
      ))}
    </div>
  ) : <span className="j-account">{account.name}</span>
  const running = job?.running
  const rebuild = () => void call('POST', '/api/journal/rebuild', { account: id }).then(poke)
  const toolbar = (
    <div className="j-tools">
      {running && account.built_at && <span className="muted small">{running === 'review' ? 'AI 复盘生成中…' : '计算中…'}</span>}
      {/* 隐私模式：金额显示成 •••，能换成百分比的换成百分比；记在这台电脑的浏览器里 */}
      {account.built_at && <button className={'btn' + (privacy ? ' primary' : '')} aria-pressed={privacy} onClick={() => setPrivacy(!privacy)}>隐私</button>}
      {head.data && !!account.files && (
        <button className="btn" disabled={!!running} onClick={rebuild}>重算</button>
      )}
    </div>
  )
  const notice = jobNotice(job)
  const notices = notice && <Alert tone={notice.tone}>{notice.text}</Alert>

  if (!head.data) {
    return (
      <div className="report journal">
        <header className="page-head"><div className="j-head">{switcher}</div>{toolbar}</header>
        {notices}
        {!head.error ? <><div className="skel-nav"><Bar h={38} /></div><JournalBodySkeleton /></>
          : account.built_at ? <Alert tone="bad">{head.error.message}</Alert>
          : <AccountEmpty account={account} running={!!running} rebuild={rebuild} go={go} />}
      </div>
    )
  }
  if (futures) {
    return <FuturesView head={head.data as unknown as FuturesHead} account={id} tab={rawTab} params={params} setParams={setParams}
      tabUrl={(key) => tabUrl(key)} switcher={switcher} toolbar={toolbar} notices={notices} />
  }
  return (
    <JournalView head={head.data} stats={stats.data} trades={trades.data} account={accountView.data} reviews={reviews.data}
      loadError={loadError} filters={filters} computing={stats.isPlaceholderData} statsError={compute ? stats.error : null}
      tab={tab} sub={sub} unit={unit} onUnit={onUnit} focus={tab === 'days' || tab === 'daily' || tab === 'trades' ? focus ?? null : null} accountName={account.name} tabUrl={tabUrl} onFilters={onFilters} openDay={openDay}
      pickDay={pickDay} scope={scope} onScope={onScope} notices={notices}
      accountRange={accountRange} onAccountRange={setAccountRange} choice={choice} onChoice={onChoice} switcher={switcher} toolbar={toolbar} />
  )
}
