// 交易日志页取数：接口都带 account，一次看一个账户（tradeledger/journal/api.py）。取过的留着，切回来不用再取；重算完清掉。

import { useEffect, useState } from 'react'
import { api as call } from '../api'
import type { AccountView, JournalHead, JournalTrades, Review, TradeChart, TradeStats } from './types'

const withAccount = (path: string, account: number, query: Record<string, string> = {}) =>
  `${path}?${new URLSearchParams({ ...query, account: String(account) })}`

export const api = {
  journal: (account: number) => call<JournalHead>('GET', withAccount('/api/journal', account)),
  journalStats: (account: number, query: Record<string, string>) => call<TradeStats>('GET', withAccount('/api/journal/stats', account, query)),
  journalTrades: (account: number) => call<JournalTrades>('GET', withAccount('/api/journal/trades', account)),
  journalAccount: (account: number) => call<AccountView | null>('GET', withAccount('/api/journal/account', account)),
  journalReviews: (account: number) => call<Review[]>('GET', withAccount('/api/journal/reviews', account)),
  journalChart: (account: number, id: string) => call<TradeChart>('GET', withAccount(`/api/journal/trades/${encodeURIComponent(id)}/chart`, account)),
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
