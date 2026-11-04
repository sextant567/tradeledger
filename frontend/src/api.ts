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
    throw new Error('连不上 TradeLedger 的服务（没在跑，或者正在重启）。起来以后刷新一下页面')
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

export const save = (table: string, row: Row | null, data: Row) =>
  row ? api('PUT', `/api/${table}/${row.id}`, { ...data, version: row.version }) : api('POST', `/api/${table}`, data)

export const remove = (table: string, row: Row) => api('DELETE', `/api/${table}/${row.id}?version=${row.version}`)
