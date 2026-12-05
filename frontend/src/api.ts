import { useEffect, useState } from 'react'

// 接口：都带 JSON 的 content-type（server.py 不认别的，防别的网页借浏览器来改）

export async function api<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  let r: Response
  try {
    r = await fetch(path, {
      method,
      headers: { 'content-type': 'application/json' },
      body: method === 'GET' ? undefined : JSON.stringify(body ?? {}),
    })
  } catch {
    // 浏览器只给一句 Failed to fetch：多半是服务没在跑，或者改了代码正在重启
    throw new Error('连不上服务，稍后刷新页面')
  }
  if (!r.ok) {
    let detail: unknown = r.statusText
    try {
      detail = (await r.json()).detail
    } catch {
      /* 不是 JSON */
    }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return r.json()
}

export type Summary = any
export type Row = Record<string, any>

// 页签自己另取的数（每月的账、走势、投资收益率、汇率）记在这里：换页签回来、总览取过每月的账再点「每月」，先画记着的，不用再等。
// 记着的是哪一份整页的数（App 的 s）时取的：s 没换的直接用；s 换了（改了东西、10 分钟重读）先画上次的，再取一遍换上。
// 几处同时要同一份的只发一次请求；取失败的不记，下次再取
const kept = new Map<string, { s: unknown; wait: Promise<unknown>; data?: unknown }>()

function fetchKept(path: string, s: unknown): Promise<unknown> {
  const had = kept.get(path)
  if (had && had.s === s) return had.wait
  const wait = api('GET', path)
  const entry: { s: unknown; wait: Promise<unknown>; data?: unknown } = { s, wait, data: had?.data }
  kept.set(path, entry)
  wait.then((data) => { entry.data = data }, () => { if (kept.get(path) === entry) kept.set(path, { ...entry, s: undefined }) })
  return wait
}

export function useData<T = any>(path: string, s: unknown): { data: T | undefined; err: string | null } {
  const [got, setGot] = useState<{ path: string; data: T | undefined; err: string | null }>(() => ({ path, data: kept.get(path)?.data as T | undefined, err: null }))
  useEffect(() => {
    let live = true
    fetchKept(path, s).then(
      (data) => live && setGot((g) => (g.path === path && g.data === data && !g.err ? g : { path, data: data as T, err: null })),
      (e) => live && setGot((g) => ({ path, data: g.path === path ? g.data : undefined, err: e.message })),
    )
    return () => { live = false }
  }, [path, s])
  // 换了地址（本位币换了）还没取到：先画记着的那一份
  return got.path === path ? got : { data: kept.get(path)?.data as T | undefined, err: null }
}

export const save = (table: string, row: Row | null, data: Row) =>
  row ? api('PUT', `/api/${table}/${row.id}`, { ...data, version: row.version }) : api('POST', `/api/${table}`, data)

export const remove = (table: string, row: Row) => api('DELETE', `/api/${table}/${row.id}?version=${row.version}`)
