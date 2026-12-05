// 交易日志（方案第 21 节）：/journal/<页签>，分析的子页签是 /journal/reports/<子页签>，单笔页是 /journal/trades/<编号>。
// 筛选（range、start、end、asset、direction、symbol、status、outcome、hold_min、hold_max）、显示单位（unit）、看哪个账户（account）
// 都记在地址里，刷新还在。地址里没写账户的（点侧栏的「交易日志」）打开上次看的那个；地址里是已经删掉的页签（days、daily 这些）打开概览。
// 数据和统计都从 tradeledger/journal/api.py 取，按页签分开：页头一份，正在看的页签要哪几份再取哪几份，取过的留着。不筛选时后端给存好的；
// 换了筛选，后端按它现算。重算在后台跑，这里隔两秒问一次跑完了没有。导入在设置页（pages/Settings.tsx）。

import { useCallback, useEffect, useMemo, useState } from 'react'
import { api as call } from '../api'
import type { PageProps } from '../App'
import { api, clearCache, clearErrors, type Job, jobNotice, type JournalAccount, keepPreviousData, useJob, useQuery } from '../journal/client'
import { AccountEmpty, JournalGuide } from '../journal/empty'
import { FuturesView, type FuturesHead } from '../journal/futures'
import { DEFAULT_FILTERS, hasTab, JournalView, REPORT_PARTS, reportSub, UNFILTERED, usesTrades as needsTrades } from '../journal/journal-view'
import { usePrivacy } from '../journal/lib/privacy'
import { useNavigate, useParams, useSearchParams } from '../journal/router'
import type { Filters, Unit } from '../journal/types'
import { Alert } from '../journal/ui'
import { Wait } from '../busy'
import '../journal/journal.css'

const FILTER_KEYS = Object.keys(DEFAULT_FILTERS) as (keyof Filters)[]
const LAST_ACCOUNT = 'tradeledger.journal.account' // 上次看的账户，记在这个浏览器里
// 取过的账户列表：再切回交易日志先画它，不用再等一次，取到新的再换上
let keptAccounts: JournalAccount[] | null = null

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

/** 和默认不一样的筛选，放进地址和接口的查询参数 */
function changed(filters: Filters): Record<string, string> {
  return Object.fromEntries(FILTER_KEYS.filter((k) => filters[k] !== DEFAULT_FILTERS[k]).map((k) => [k, filters[k]]))
}

export default function Journal({ reload, go }: PageProps) {
  const { tab: rawTab, focus } = useParams()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const [accounts, setAccounts] = useState<JournalAccount[] | null>(keptAccounts)
  const [loadError, setLoadError] = useState<string | null>(null)
  const loadAccounts = useCallback(() => call<JournalAccount[]>('GET', '/api/journal/accounts').then((list) => {
    keptAccounts = list
    setAccounts(list)
  }, (e) => setLoadError(e.message)), [])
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

  if (loadError) return <Alert tone="bad">{loadError}</Alert>
  if (!accounts) return <Wait />
  // 哪个账户都没传过：给引导，不落在某一个账户上
  if (!current || !accounts.some((a) => a.files || a.built_at)) return <JournalGuide go={go} />
  return (
    <Loaded key={current.id} account={current} accounts={accounts} job={job} rawTab={rawTab} focus={focus} params={params} setParams={setParams}
      navigate={navigate} go={go} poke={poke} />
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
  const extra = changed(filters)
  const [accountRange, setAccountRange] = useState('all') // 业绩页签自己的时间范围，切页签时留着

  // 没算出过数据的账户（built_at 是空的）取页头一定是「没有数据」：不取，直接写这个账户怎么了（AMP 这种以前先等一下才出提示）
  const head = useQuery({ queryKey: ['journal', id], queryFn: () => api.journal(id), enabled: !!account.built_at })
  // 地址里的页签这个账户没有时打开默认页签，地址不改：切回有这个页签的账户还在原来的页签
  const tab = rawTab && (!head.data || hasTab(rawTab, head.data)) ? rawTab : 'overview'
  const sub = tab === 'reports' ? reportSub(focus) : null
  const parts = sub ? REPORT_PARTS[sub] : []
  const unit: Unit = params.get('unit') === 'nav' ? 'nav' : 'pnl'
  const query: Record<string, string> = { ...extra, ...(parts.length ? { tab: parts.join(',') } : {}) }
  const compute = Object.keys(extra).length > 0
  const [privacy, setPrivacy] = usePrivacy()
  const futures = head.data?.kind === 'futures' // 期货账户另一套页签，下面股票的统计不取
  const ready = !!head.data && !futures
  const usesStats = !UNFILTERED.has(tab)
  const usesTrades = needsTrades(tab)
  const stats = useQuery({
    queryKey: ['journal-stats', id, query], queryFn: () => api.journalStats(id, query),
    enabled: ready && usesStats, placeholderData: keepPreviousData,
  })
  const trades = useQuery({ queryKey: ['journal-trades', id], queryFn: () => api.journalTrades(id), enabled: ready && usesTrades })
  // 仪表盘上的净值、回撤也用它，没取到不挡着别的
  const accountView = useQuery({ queryKey: ['journal-account', id], queryFn: () => api.journalAccount(id), enabled: ready && (tab === 'account' || (tab === 'overview' && !!head.data?.has_account)) })
  // 这个页签要的数据里没取到的那份（取到过的旧数据还在就先显示着）
  const needed = [[usesStats, stats], [usesTrades, trades], [tab === 'account', accountView]] as const
  const loadError = needed.find(([used, q]) => used && q.error && q.data === undefined)?.[1].error ?? null

  const search = useMemo(() => {
    const next = new URLSearchParams(params)
    next.set('account', String(id))
    return `?${next}`
  }, [params, id])
  const tabUrl = useCallback((key: string, at?: string) => `/journal/${key}${at ? `/${at}` : ''}${search}`, [search])
  const onUnit = (next: Unit) => {
    const kept = new URLSearchParams(params)
    if (next === 'pnl') kept.delete('unit')
    else kept.set('unit', next)
    setParams(kept, { replace: true })
  }
  const onFilters = (next: Filters) => {
    const kept = Object.fromEntries([...params].filter(([k]) => !FILTER_KEYS.includes(k as keyof Filters)))
    setParams({ ...kept, ...changed(next) }, { replace: true })
  }

  // 换账户不带筛选、不带打开的那笔，那些是这个账户的；页签照地址里的，没写的还是没写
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
      {running && account.built_at && <span className="muted small">计算中…</span>}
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
        <header className="page-title j-top"><div className="t"><h1>交易日志</h1><div className="j-head">{switcher}</div></div>{toolbar}</header>
        {notices}
        {!account.built_at ? <AccountEmpty account={account} running={!!running} rebuild={rebuild} go={go} />
          : head.error ? <Alert tone="bad">{head.error.message}</Alert> : <Wait />}
      </div>
    )
  }
  if (futures) {
    return <FuturesView head={head.data as unknown as FuturesHead} account={id} tab={rawTab} params={params} setParams={setParams}
      tabUrl={(key) => tabUrl(key)} switcher={switcher} toolbar={toolbar} notices={notices} />
  }
  return (
    <JournalView head={head.data} stats={stats.data} trades={trades.data} account={accountView.data}
      loadError={loadError} filters={filters} computing={stats.isPlaceholderData} statsError={compute ? stats.error : null}
      tab={tab} sub={sub} unit={unit} onUnit={onUnit} focus={tab === 'trades' ? focus ?? null : null} accountName={account.name} tabUrl={tabUrl}
      onFilters={onFilters} notices={notices} accountRange={accountRange} onAccountRange={setAccountRange} switcher={switcher} toolbar={toolbar} />
  )
}
