// 交易日志页取数：接口都带 account，一次看一个账户（tradeledger/journal/api.py）。取过的留着，切回来不用再取；重算完清掉。
// 设置页的导入也用这里的（后台跑完了没有、清掉取过的）：这个文件不带图表库，设置页不是用到才加载的

import { useCallback, useEffect, useRef, useState } from 'react'
import { api as call } from '../api'
import type { AccountView, Diary, JournalHead, JournalTrades, Review, TradeChart, TradeStats, TrendData } from './types'

export type JournalAccount = { id: number; name: string; broker: string; can_import: boolean; files: number; built_at: string | null }
export type Job = { running: string | null; last: { kind: string; ok: boolean; error?: string; finished_at: string; result?: { sync?: { synced: boolean; first?: string; earliest?: string; negative?: string } } } | null }

const withAccount = (path: string, account: number, query: Record<string, string> = {}) =>
  `${path}?${new URLSearchParams({ ...query, account: String(account) })}`

export const api = {
  journal: (account: number) => call<JournalHead>('GET', withAccount('/api/journal', account)),
  journalStats: (account: number, query: Record<string, string>) => call<TradeStats>('GET', withAccount('/api/journal/stats', account, query)),
  journalTrades: (account: number) => call<JournalTrades>('GET', withAccount('/api/journal/trades', account)),
  journalAccount: (account: number) => call<AccountView | null>('GET', withAccount('/api/journal/account', account)),
  journalReviews: (account: number) => call<Review[]>('GET', withAccount('/api/journal/reviews', account)),
  journalChart: (account: number, id: string) => call<TradeChart>('GET', withAccount(`/api/journal/trades/${encodeURIComponent(id)}/chart`, account)),
  journalTrend: (account: number, query: Record<string, string>) => call<TrendData>('GET', withAccount('/api/journal/trend', account, query)),
  diaryDays: () => call<{ day: string; updated_at: string }[]>('GET', '/api/journal/diary'),
  diary: (day: string) => call<Diary>('GET', `/api/journal/diary/${day}`),
}

// ---------- 取过的留着 ----------

type Entry = { data?: unknown; error?: Error; promise?: Promise<void> }
const cache = new Map<string, Entry>()
const listeners = new Set<() => void>()
const changed = () => listeners.forEach((l) => l())

/** 重算完了：取过的都不算了 */
export function clearCache() {
  cache.clear()
  changed()
}

/** 评分、已复盘（不用重算）：存完交易明细和统计再取一次，K 线不用 */
export async function saveScore(account: number, id: string, patch: { rating?: number | null; reviewed?: boolean }) {
  await call('PATCH', `/api/journal/notes/${encodeURIComponent(id)}`, { account, ...patch })
  for (const key of cache.keys()) if (!key.startsWith('["journal-chart"')) cache.delete(key)
  changed()
}

/** 打开交易页时：上次没取到的不留着（没算好时取到的是「没有数据」，这期间可能算好了） */
export function clearErrors() {
  for (const [key, entry] of cache) if (entry.error) cache.delete(key)
}

function load(key: string, fn: () => Promise<unknown>) {
  const have = cache.get(key)
  if (have && (have.promise || have.data !== undefined || have.error)) return
  const entry: Entry = {}
  entry.promise = fn().then(
    (data) => { entry.data = data; entry.promise = undefined; changed() },
    (error) => { entry.error = error; entry.promise = undefined; changed() },
  )
  cache.set(key, entry)
}

export function keepPreviousData() {}

/** 取一份数。placeholderData 时新的还没到先显示上一份（换筛选时不闪），isPlaceholderData 是正在显示上一份；
 * 重算完清掉以后，同一份在新的到之前也先显示旧的 */
export function useQuery<T>({ queryKey, queryFn, enabled = true, placeholderData }: {
  queryKey: unknown[]; queryFn: () => Promise<T>; enabled?: boolean; placeholderData?: unknown
}): { data?: T; error: Error | null; isPlaceholderData: boolean } {
  const key = JSON.stringify(queryKey)
  const [generation, setGeneration] = useState(0)
  useEffect(() => {
    const listener = () => setGeneration((n) => n + 1)
    listeners.add(listener)
    return () => { listeners.delete(listener) }
  }, [])
  useEffect(() => { if (enabled) load(key, queryFn) }, [key, enabled, generation]) // eslint-disable-line react-hooks/exhaustive-deps -- 同一个 key 只取一次（load 里看）
  const entry = enabled ? cache.get(key) : undefined
  const [previous, setPrevious] = useState<{ key: string; data: T } | null>(null)
  useEffect(() => {
    if (entry?.data !== undefined && (previous?.key !== key || previous.data !== entry.data)) setPrevious({ key, data: entry.data as T })
  }, [key, entry?.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const stale = entry?.data === undefined && previous && (previous.key === key || placeholderData) ? previous : null
  return {
    data: (entry?.data as T | undefined) ?? stale?.data,
    error: entry?.error ?? null,
    isPlaceholderData: !!stale && stale.key !== key,
  }
}

/** 存一天的日记（不用重算）：写了日记的日子、走势里写了日记的天数再取一次 */
export async function saveDiary(day: string, body: unknown) {
  await call('PUT', `/api/journal/diary/${day}`, { body })
  for (const key of cache.keys()) if (key.startsWith('["journal-diary') || key.startsWith('["journal-trend"')) cache.delete(key)
  changed()
}

// ---------- 后台跑的（导入以后的重算、AI 复盘） ----------

/** 问后台跑完了没有：跑着的时候隔两秒问一次；跑完了调 onFinished。poke 是刚排了任务，马上问 */
export function useJob(account: number | null, onFinished: () => void): [Job | null, () => void] {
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

/** 上次跑的结果里要告诉人的：没跑成；导出没从开户导起，净值没换 */
export function jobNotice(job: Job | null): { tone: 'bad' | 'warn'; text: string } | null {
  const last = job?.last
  if (!last) return null
  if (!last.ok) return { tone: 'bad', text: `${last.kind === 'review' ? 'AI 复盘' : '重算'}没成：${last.error}` }
  const sync = last.result?.sync
  if (sync?.synced === false) {
    return { tone: 'warn', text: sync.earliest
      ? `这些导出从 ${sync.first} 才开始，账本里这个账户 ${sync.earliest} 就有数了，净值没换：要从开户起导出`
      : `这些导出算出来 ${sync.negative} 的净值是负的，多半没从开户导起，净值没记进账本：要从开户起导出` }
  }
  return null
}
