// 交易日志（方案第 21 节）：/journal/<页签>，每日复盘、每日盈亏打开某天是 /journal/days/<日期>、/journal/daily/<日期>。
// 筛选（range、start、end、asset、direction、symbol）、对比页签选的维度（compare、a、b、rows、cols、metric）和散点图的两项（sx、sy）、
// 每日盈亏的仓位范围（scope）、看哪个账户（account）都记在地址里，刷新还在。地址里没写账户的（点侧栏的「交易」）打开上次看的那个。
// 数据和统计都从 tradeledger/journal/api.py 取，按页签分开：页头一份，正在看的页签要哪几份再取哪几份，取过的留着。不筛选时后端给存好的；
// 换了筛选、对比的维度或者仓位范围，后端按它现算。导入、重算、AI 复盘在后台跑，这里隔两秒问一次跑完了没有。

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api as call } from '../api'
import type { PageProps } from '../App'
import { Dialog } from '../ui'
import { api, clearCache, keepPreviousData, useQuery } from '../journal/client'
import { type CompareChoice, DEFAULT_CHOICE, SCATTER_KEYS } from '../journal/compare'
import { JournalContext, type JournalContextValue } from '../journal/context'
import { DEFAULT_FILTERS, hasTab, JournalView, TRADE_TABS, UNFILTERED } from '../journal/journal-view'
import { usePrivacy } from '../journal/lib/privacy'
import { useNavigate, useParams, useSearchParams } from '../journal/router'
import type { Filters } from '../journal/types'
import { Alert } from '../journal/ui'
import '../journal/journal.css'

type JournalAccount = { id: number; name: string; broker: string; can_import: boolean; files: number; built_at: string | null }
type Job = { running: string | null; last: { kind: string; ok: boolean; error?: string; finished_at: string; result?: { sync?: { synced: boolean; first?: string; earliest?: string } } } | null }

const FILTER_KEYS = Object.keys(DEFAULT_FILTERS) as (keyof Filters)[]
// 地址里的参数名 → 对比的选择；metric 只是透视表换个指标显示，sx、sy 是散点图的两项，都不用重算
const CHOICE_PARAMS: [string, keyof CompareChoice][] = [['compare', 'key'], ['a', 'a'], ['b', 'b'], ['rows', 'rows'], ['cols', 'cols'], ['metric', 'metric'],
  ['sx', 'sx'], ['sy', 'sy']]
const LOCAL_CHOICES = new Set<keyof CompareChoice>(['metric', ...SCATTER_KEYS])
const PARTS = new Set(['daily', 'reports', 'behavior', 'execution', 'context', 'compare', 'playbook']) // journal_stats.PARTS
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

/** 问后台跑完了没有：跑着的时候隔两秒问一次；跑完了清掉取过的，整页重新取。poke 是刚排了任务，马上问 */
function useJob(account: number | null, onFinished: () => void): [Job | null, () => void] {
  const [job, setJob] = useState<Job | null>(null)
  const wasRunning = useRef(false)
  const ask = useCallback(async () => {
    if (account === null) return
    const got = await call<Job>('GET', `/api/journal/job?account=${account}`)
    setJob(got)
    if (wasRunning.current && !got.running) onFinished()
    wasRunning.current = !!got.running
  }, [account, onFinished])
  useEffect(() => { wasRunning.current = false; void ask() }, [ask])
  useEffect(() => {
    if (!job?.running) return
    const t = setInterval(() => void ask(), 2000)
    return () => clearInterval(t)
  }, [job?.running, ask])
  const poke = useCallback(() => { wasRunning.current = true; void ask() }, [ask])
  return [job, poke]
}

export default function Journal({ open, reload }: PageProps) {
  const { tab: rawTab, focus } = useParams()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const [accounts, setAccounts] = useState<JournalAccount[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const loadAccounts = useCallback(() => call<JournalAccount[]>('GET', '/api/journal/accounts').then(setAccounts, (e) => setLoadError(e.message)), [])
  useEffect(() => { void loadAccounts() }, [loadAccounts])

  const wanted = Number(params.get('account')) || null
  const picked = accounts?.find((a) => a.id === wanted)?.id
  useEffect(() => { if (picked) rememberAccount(picked) }, [picked])
  const current = accounts?.find((a) => a.id === (picked ?? lastAccount())) ?? accounts?.find((a) => a.built_at) ?? accounts?.[0] ?? null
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
  if (!accounts) return <div className="muted">读数中…</div>
  if (!current) return <div className="card muted">账户里还没有能导入交易记录的券商</div>
  return (
    <JournalContext.Provider value={context}>
      <Loaded key={current.id} account={current} accounts={accounts} job={job} rawTab={rawTab} focus={focus} params={params} setParams={setParams}
        navigate={navigate} open={context.open} poke={poke} />
    </JournalContext.Provider>
  )
}

function Loaded({ account, accounts, job, rawTab, focus, params, setParams, navigate, open, poke }: {
  account: JournalAccount
  accounts: JournalAccount[]
  job: Job | null
  rawTab?: string
  focus?: string
  params: URLSearchParams
  setParams: (next: URLSearchParams | Record<string, string>, options?: { replace?: boolean }) => void
  navigate: (url: string, options?: { replace?: boolean }) => void
  open: PageProps['open']
  poke: () => void
}) {
  const id = account.id
  const filters = readFilters(params)
  const choice = readChoice(params)
  const extra = changed(filters)
  const [accountRange, setAccountRange] = useState('all') // 账户页签自己的时间范围，切页签时留着

  const head = useQuery({ queryKey: ['journal', id], queryFn: () => api.journal(id) })
  // 地址里的页签这个账户没有时打开默认页签，地址不改：切回有这个页签的账户还在原来的页签
  const tab = rawTab && (!head.data || hasTab(rawTab, head.data)) ? rawTab : head.data?.has_account ? 'account' : 'overview'
  const part = PARTS.has(tab) ? tab : null
  const scope = params.get('scope') === 'active' ? 'active' : 'all'
  // 对比页签换了维度、每日盈亏换了仓位范围也要现算；参数名和接口一样（key 是维度）
  const picked = part === 'compare'
    ? Object.fromEntries(CHOICE_PARAMS.filter(([, k]) => !LOCAL_CHOICES.has(k) && choice[k] !== DEFAULT_CHOICE[k]).map(([, k]) => [k, choice[k]]))
    : part === 'daily' && scope !== 'all' ? { scope } : {}
  const query: Record<string, string> = { ...extra, ...picked, ...(part ? { tab: part } : {}) }
  const compute = Object.keys(extra).length > 0 || Object.keys(picked).length > 0
  const [privacy, setPrivacy] = usePrivacy()
  const ready = !!head.data
  const usesStats = !UNFILTERED.has(tab)
  const usesTrades = TRADE_TABS.has(tab)
  const stats = useQuery({
    queryKey: ['journal-stats', id, query], queryFn: () => api.journalStats(id, query),
    enabled: ready && usesStats, placeholderData: keepPreviousData,
  })
  const trades = useQuery({ queryKey: ['journal-trades', id], queryFn: () => api.journalTrades(id), enabled: ready && usesTrades })
  const accountView = useQuery({ queryKey: ['journal-account', id], queryFn: () => api.journalAccount(id), enabled: ready && tab === 'account' })
  const reviews = useQuery({ queryKey: ['journal-reviews', id], queryFn: () => api.journalReviews(id), enabled: ready && tab === 'playbook' })
  // 这个页签要的数据里没取到的那份（取到过的旧数据还在就先显示着）
  const needed = [[usesStats, stats], [usesTrades, trades], [tab === 'account', accountView], [tab === 'playbook', reviews]] as const
  const loadError = needed.find(([used, q]) => used && q.error && q.data === undefined)?.[1].error ?? null

  const search = useMemo(() => {
    const next = new URLSearchParams(params)
    next.set('account', String(id))
    return `?${next}`
  }, [params, id])
  const tabUrl = useCallback((key: string, at?: string) => `/journal/${key}${at ? `/${at}` : ''}${search}`, [search])
  const openDay = useCallback((d: string) => navigate(tabUrl('days', d)), [navigate, tabUrl])
  const pickDay = useCallback((d: string) => navigate(tabUrl('daily', d), { replace: true }), [navigate, tabUrl])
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
  const importDialog = () => open(<ImportDialog account={account} poke={poke} onClose={() => open(null)} />)

  // 换账户不带筛选、不带打开的那天，那些是这个账户的；页签照地址里的，没写的还是没写（每个账户的默认页签不一样）
  const switcher = accounts.length > 1 ? (
    <div className="seg" role="group" aria-label="看哪个账户">
      {accounts.map((a) => (
        <button key={a.id} type="button" aria-pressed={a.id === id}
          onClick={() => { if (a.id !== id) navigate(`/journal${rawTab ? `/${rawTab}` : ''}?account=${a.id}`) }}>{a.name}</button>
      ))}
    </div>
  ) : <span className="j-account">{account.name}</span>
  const running = job?.running
  const toolbar = (
    <div className="j-tools">
      {running && <span className="muted small">{running === 'review' ? 'AI 复盘写着…' : '正在算…'}</span>}
      {/* 隐私模式：金额显示成 •••，能换成百分比的换成百分比；记在这台电脑的浏览器里 */}
      <button className={'btn' + (privacy ? ' primary' : '')} aria-pressed={privacy} onClick={() => setPrivacy(!privacy)}>隐私</button>
      <button className="btn" onClick={importDialog}>导入</button>
      {head.data && !!account.files && (
        <button className="btn" disabled={!!running} onClick={() => call('POST', '/api/journal/rebuild', { account: id }).then(poke)}>重算</button>
      )}
    </div>
  )
  const last = job?.last
  const notices = (
    <>
      {last && !last.ok && <Alert tone="bad">{last.kind === 'review' ? 'AI 复盘' : '重算'}没成：{last.error}</Alert>}
      {last?.ok && last.result?.sync?.synced === false && (
        <Alert tone="warn">这些导出从 {last.result.sync.first} 才开始，账本里这个账户 {last.result.sync.earliest} 就有数了，净值没换：要从开户起导出</Alert>
      )}
    </>
  )

  if (!head.data) {
    return (
      <div className="report journal">
        <header className="page-head"><div className="j-head">{switcher}</div>{toolbar}</header>
        {notices}
        <div className="card">
          {head.error
            ? (account.can_import ? <span className="muted">{`${account.name}还没有交易记录`}</span> : <span className="muted">{`${account.name}的导出还不能导入`}</span>)
            : <span className="muted">读数中…</span>}
        </div>
      </div>
    )
  }
  return (
    <JournalView head={head.data} stats={stats.data} trades={trades.data} account={accountView.data} reviews={reviews.data}
      loadError={loadError} filters={filters} computing={stats.isPlaceholderData} statsError={compute ? stats.error : null}
      tab={tab} focus={tab === 'days' || tab === 'daily' ? focus ?? null : null} tabUrl={tabUrl} onFilters={onFilters} openDay={openDay}
      pickDay={pickDay} scope={scope} onScope={onScope} notices={notices}
      accountRange={accountRange} onAccountRange={setAccountRange} choice={choice} onChoice={onChoice} switcher={switcher} toolbar={toolbar} />
  )
}

type FileRow = { id: number; name: string; uploaded_at: string; from: string | null; to: string | null; executions: number | null; cash_flows: number | null }

/** 传券商的导出（可以一次几份，时间范围重叠也没关系），下面是传过的 */
function ImportDialog({ account, poke, onClose }: { account: JournalAccount; poke: () => void; onClose: () => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [rows, setRows] = useState<FileRow[] | null>(null)
  const [results, setResults] = useState<{ name: string; ok: boolean; text: string }[]>([])
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => call<FileRow[]>('GET', `/api/journal/files?account=${account.id}`).then(setRows), [account.id])
  useEffect(() => { void load() }, [load])

  async function send(files: FileList | null) {
    if (!files?.length) return
    setBusy(true)
    const out: typeof results = []
    for (const file of Array.from(files)) {
      try {
        const got = await call<{ new: boolean; executions: number; cash_flows: number; added: number; flows_added: number }>(
          'POST', '/api/journal/files', { account: account.id, name: file.name, text: await file.text() })
        out.push({ name: file.name, ok: true, text: got.new ? `${got.executions} 笔成交、${got.cash_flows} 条资金流水，新增 ${got.added} 笔、${got.flows_added} 条` : '传过了' })
      } catch (e: any) {
        out.push({ name: file.name, ok: false, text: e.message })
      }
    }
    setResults(out)
    setBusy(false)
    if (input.current) input.current.value = ''
    await load()
    poke()
  }

  async function remove(row: FileRow) {
    await call('DELETE', `/api/journal/files/${row.id}?account=${account.id}`)
    await load()
    clearCache()
    poke()
  }

  return (
    <Dialog title={`导入${account.name}的交易记录`} wide onClose={onClose}>
      {account.can_import ? (
        <>
          <div className="j-tools" style={{ marginBottom: 12 }}>
            <input ref={input} type="file" accept=".json,.csv" multiple hidden onChange={(e) => void send(e.target.files)} />
            <button className="btn primary" disabled={busy} onClick={() => input.current?.click()}>{busy ? '导入中…' : '选文件'}</button>
            <span className="muted">{account.broker}网站交易历史导出的 JSON 或 CSV</span>
          </div>
          {results.map((r) => <div key={r.name} className={r.ok ? '' : 'error'} style={{ marginBottom: 6 }}>{r.name}：{r.text}</div>)}
        </>
      ) : <div className="muted" style={{ marginBottom: 12 }}>{account.name}的导出还不能导入</div>}
      {rows && rows.length > 0 && (
        <div className="scroll">
          <table>
            <thead><tr><th>文件</th><th>起止</th><th className="num">成交</th><th className="num">流水</th><th>传的时间</th><th /></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>{r.name}</td>
                  <td className="nw">{r.from ? `${r.from} – ${r.to}` : '—'}</td>
                  <td className="num">{r.executions ?? '—'}</td>
                  <td className="num">{r.cash_flows ?? '—'}</td>
                  <td className="muted nw">{r.uploaded_at.slice(0, 16).replace('T', ' ')}</td>
                  <td className="num"><button className="btn small danger" onClick={() => void remove(r)}>删</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="actions"><button className="btn" onClick={onClose}>关</button></div>
    </Dialog>
  )
}
