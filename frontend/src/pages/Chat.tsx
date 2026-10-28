import { Fragment, ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { PageProps } from '../App'
import { api, Row } from '../api'
import { accountOptions, incomeNames, moveFields } from '../forms'
import { curName, md, money, moveKind, quoteRank, rate, todayBJ, weekdayOf, ymd } from '../fmt'
import { ConfirmDialog, Field, FormDialog, Names, Tag, Vals } from '../ui'

// 方案第 19 节：说一句话，模型填成草稿，看一眼点「存」才记进账本。左边历史会话（窄屏收进「历史」），
// 中间说过的话，底下一个圆角的输入框（照 Gemini、ChatGPT 的样子）；地址 /chat#c12 是第 12 个会话
type Draft = { id: number; kind: string; status: 'pending' | 'saved' | 'dropped'; payload: Row; info: Row; problems: string[]; edited: boolean; saved: Row[] | null }
type Msg = { id: number; role: 'user' | 'assistant'; content: string; at: string; drafts: Draft[] }
type ChatRow = { id: number; title: string; created_at: string; updated_at: string }
type Home = { chats: ChatRow[] }
type S = PageProps['s']

// 地址里的会话；没写的（点页签进来）接着上次在这个浏览器页面里开着的那个（去别的页签看一眼再回来，还在原来的对话里）
const chatInHash = () => {
  const m = /^#c(\d+)$/.exec(window.location.hash)
  if (m) return Number(m[1])
  try {
    const last = Number(sessionStorage.getItem('ledger.chat'))
    return last > 0 ? last : null
  } catch {
    return null
  }
}

function remember(id: number | null) {
  try {
    if (id) sessionStorage.setItem('ledger.chat', String(id))
    else sessionStorage.removeItem('ledger.chat')
  } catch {
    /* 存不了就算了，回来是新对话 */
  }
}

export default function Chat({ s, reload, open, go }: PageProps) {
  const [home, setHome] = useState<Home | null>(null)
  const [cur, setCur] = useState<number | null>(chatInHash)
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [loading, setLoading] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [side, setSide] = useState(false)
  const shown = useRef<number | null | undefined>(undefined) // msgs 是哪个会话的
  const box = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)

  const loadHome = useCallback(() => api<Home>('GET', '/api/chat').then(setHome, (e) => setErr(e.message)), [])
  useEffect(() => { loadHome() }, [loadHome])
  const [models, pickModel] = useModels(setErr)

  useEffect(() => {
    const onHash = () => setCur(chatInHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  // 换了会话就读它说过的话（刚发完第一句、新开的那个不用再读）
  useEffect(() => {
    if (cur === shown.current) return
    shown.current = cur
    setErr(null)
    if (cur === null) return setMsgs([])
    setMsgs([])
    setLoading(true)
    if (window.location.hash !== `#c${cur}`) window.history.replaceState(null, '', `/chat#c${cur}`)
    remember(cur)
    api<{ messages: Msg[] }>('GET', `/api/chat/${cur}`)
      .then((c) => shown.current === cur && setMsgs(c.messages), (e) => { setErr(e.message); pick(null) })
      .finally(() => setLoading(false))
  }, [cur]) // eslint-disable-line react-hooks/exhaustive-deps -- pick 只改地址和 cur

  // 输入框贴着窗口底下：整块至少占满标题、页签下面剩的高度
  useLayoutEffect(() => {
    const fit = () => {
      const top = (box.current?.getBoundingClientRect().top ?? 0) + window.scrollY
      box.current?.style.setProperty('--chat-h', `calc(100dvh - ${Math.round(top)}px)`)
    }
    fit()
    window.addEventListener('resize', fit)
    return () => window.removeEventListener('resize', fit)
  }, [])

  // 说完、读完一个会话：翻到最底下。刷新页面时浏览器会把上次的位置放回来、盖掉这里翻的，这一页不让它放
  useEffect(() => {
    const prev = window.history.scrollRestoration
    window.history.scrollRestoration = 'manual'
    return () => { window.history.scrollRestoration = prev }
  }, [])
  useEffect(() => {
    window.scrollTo({ top: document.documentElement.scrollHeight, behavior: busy ? 'smooth' : 'auto' })
  }, [msgs.length, busy])

  function pick(id: number | null) {
    window.history.replaceState(null, '', '/chat' + (id ? `#c${id}` : ''))
    remember(id)
    setCur(id)
    setSide(false)
  }

  async function send() {
    const body = text.trim()
    if (!body || busy) return
    const mine: Msg = { id: -Date.now(), role: 'user', content: body, at: '', drafts: [] }
    setBusy(true)
    setErr(null)
    setText('')
    setMsgs((m) => [...m, mine])
    try {
      const r = await api<{ chat: ChatRow; messages: Msg[] }>('POST', '/api/chat/send', { chat_id: cur, text: body })
      setMsgs((m) => [...m.filter((x) => x !== mine), ...r.messages])
      if (cur !== r.chat.id) {
        shown.current = r.chat.id
        pick(r.chat.id)
      }
      setHome((h) => h && { ...h, chats: [r.chat, ...h.chats.filter((c) => c.id !== r.chat.id)] })
    } catch (e: any) {
      // 没发成：那句话放回输入框，改一改再发
      setMsgs((m) => m.filter((x) => x !== mine))
      setText(body)
      setErr(e.message)
    } finally {
      setBusy(false)
    }
  }

  // 点了例子：放进输入框，光标在最后，改一改再发
  function example(t: string) {
    setText(t)
    requestAnimationFrame(() => {
      input.current?.focus()
      input.current?.setSelectionRange(t.length, t.length)
    })
  }

  const putDraft = (d: Draft) => setMsgs((ms) => ms.map((m) => ({ ...m, drafts: m.drafts.map((x) => (x.id === d.id ? d : x)) })))
  async function saveDraft(d: Draft, payload?: Row) {
    putDraft(await api<Draft>('POST', `/api/chat/drafts/${d.id}/save`, payload ? { payload } : {}))
    if (d.kind === 'positions') api('POST', '/api/refresh').catch(() => undefined) // 新的代码马上去取价格
    await reload()
  }
  async function dropDraft(d: Draft) {
    putDraft(await api<Draft>('POST', `/api/chat/drafts/${d.id}/drop`))
  }

  function rename(c: ChatRow) {
    open(
      <FormDialog title="改名" initial={{ title: c.title }} fields={[{ key: 'title', label: '名字', required: true }]}
        onSubmit={(v) => api('PUT', `/api/chat/${c.id}`, v)} onDone={loadHome} onClose={() => open(null)} />,
    )
  }
  function remove(c: ChatRow) {
    open(
      <ConfirmDialog title="删掉这个对话" okLabel="删" text={`删掉「${c.title}」？里面已经存进账本的不受影响。`}
        onOk={() => api('DELETE', `/api/chat/${c.id}`)} onDone={() => { if (c.id === cur) pick(null); loadHome() }}
        onClose={() => open(null)} />,
    )
  }

  const title = home?.chats.find((c) => c.id === cur)?.title
  return (
    <div className="chat" ref={box}>
      <aside className={'chat-side' + (side ? ' open' : '')} aria-label="历史会话">
        <button className="btn chat-new" onClick={() => pick(null)}><PlusIcon /> 新对话</button>
        {groups(home?.chats ?? []).map(([label, list]) => (
          <section key={label}>
            <h4>{label}</h4>
            {list.map((c) => (
              <div key={c.id} className={'chat-item' + (c.id === cur ? ' on' : '')}>
                <button className="title" title={c.title} onClick={() => pick(c.id)}>{c.title}</button>
                <span className="ops">
                  <button className="icon-btn" title="改名" aria-label="改名" onClick={() => rename(c)}><PencilIcon /></button>
                  <button className="icon-btn" title="删掉" aria-label="删掉" onClick={() => remove(c)}><TrashIcon /></button>
                </span>
              </div>
            ))}
          </section>
        ))}
        {home && home.chats.length === 0 && <div className="hint chat-none">说过的话会留在这里</div>}
      </aside>
      {side && <div className="chat-scrim" onClick={() => setSide(false)} />}

      <section className="chat-main">
        <div className="chat-bar">
          <button className="btn" onClick={() => setSide(true)}>历史</button>
          <b>{title ?? '新对话'}</b>
          <button className="btn" onClick={() => pick(null)}>新对话</button>
        </div>
        {!home ? (err ? <div className="error">{err}</div> : <div className="muted">读数中…</div>) : (
          <>
            {msgs.length === 0 ? (loading ? <div className="msgs muted">读数中…</div> : <Welcome s={s} pick={example} />) : (
              <div className="msgs">
                {msgs.map((m) => (m.role === 'user' ? (
                  <div key={m.id} className="msg user"><div className="bubble">{m.content}</div></div>
                ) : (
                  <div key={m.id} className="msg bot">
                    {m.content && <div className="text">{m.content}</div>}
                    {m.drafts.map((d) => (
                      <DraftCard key={d.id} d={d} s={s} go={go} save={(p) => saveDraft(d, p)} drop={() => dropDraft(d)}
                        edit={() => editDraft(open, s, d, (p) => saveDraft(d, p))} />
                    ))}
                  </div>
                )))}
                {busy && <div className="msg bot"><span className="typing" role="status"><i /><i /><i /> 在想…</span></div>}
              </div>
            )}
            <div className="composer-wrap">
              {err && <div className="error chat-err">{err}</div>}
              <Composer value={text} set={setText} send={send} busy={busy} inputRef={input} models={models} pickModel={pickModel} />
            </div>
          </>
        )}
      </section>
    </div>
  )
}

// 历史会话按最近说话的那天分几段：今天、昨天、7 天内、更早（北京时间）
function groups(chats: ChatRow[]): [string, ChatRow[]][] {
  const today = todayBJ()
  const ago = (n: number) => new Date(Date.parse(today + 'T00:00:00Z') - n * 864e5).toISOString().slice(0, 10)
  const label = (d: string) => (d === today ? '今天' : d === ago(1) ? '昨天' : d >= ago(7) ? '7 天内' : '更早')
  const out: [string, ChatRow[]][] = []
  for (const c of chats) {
    const l = label(c.updated_at.slice(0, 10))
    const last = out[out.length - 1]
    if (last && last[0] === l) last[1].push(c)
    else out.push([l, [c]])
  }
  return out
}

// 输入框里挑模型：有 key 的那几家、各家的模型（服务一天取一次列表）、现在用的哪个；挑了以后每句都用它（记在库里）
type Models = {
  current: { platform: string; model: string } | null
  platforms: { id: string; name: string; models: string[]; error: string | null }[]
}

function useModels(onError: (message: string) => void): [Models | null, (platform: string, model: string) => void] {
  const [models, setModels] = useState<Models | null>(null)
  // 没读到（后台的 llm.json 写错了之类）就不放下拉，发的时候会说哪里不对
  useEffect(() => { api<Models>('GET', '/api/chat/models').then(setModels, () => setModels(null)) }, [])
  const pick = useCallback((platform: string, model: string) => {
    api<Models>('PUT', '/api/chat/model', { platform, model }).then(setModels, (e) => onError(e.message))
  }, [onError])
  return [models, pick]
}

function ModelPick({ models, pick }: { models: Models; pick: (platform: string, model: string) => void }) {
  const cur = models.current
  // 两家都有的同名模型，后面写上是哪家的
  const count = new Map<string, number>()
  for (const p of models.platforms) for (const m of p.models) count.set(m, (count.get(m) ?? 0) + 1)
  const text = (p: { name: string }, m: string) => ((count.get(m) ?? 0) > 1 ? `${m}（${p.name}）` : m)
  const curPlatform = models.platforms.find((p) => p.id === cur?.platform)
  // 看得见的是现在用的那个（框跟着字宽），点开是盖在上面的、看不见的下拉（各家浏览器自己的列表）
  return (
    <label className="model-pick" title="用哪个模型">
      <span>{cur && curPlatform ? text(curPlatform, cur.model) : '挑一个模型'}</span>
      <select aria-label="用哪个模型" value={cur ? `${cur.platform}:${cur.model}` : ''}
        onChange={(e) => {
          const v = e.target.value
          const i = v.indexOf(':')
          pick(v.slice(0, i), v.slice(i + 1))
        }}>
        {models.platforms.map((p) => (
          <optgroup key={p.id} label={p.error ? `${p.name}（今天的列表没取到）` : p.name}>
            {p.models.map((m) => <option key={m} value={`${p.id}:${m}`}>{text(p, m)}</option>)}
          </optgroup>
        ))}
      </select>
    </label>
  )
}

function Composer({ value, set, send, busy, inputRef: ta, models, pickModel }: {
  value: string; set: (v: string) => void; send: () => void; busy: boolean; inputRef: React.RefObject<HTMLTextAreaElement>
  models: Models | null; pickModel: (platform: string, model: string) => void
}) {
  // 跟着字数长高，最多 8 行左右，再多在框里滚；框变宽变窄（窗口拉伸、页面在后台时没量准）再量一次
  const fit = useCallback(() => {
    const el = ta.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, 200) + 'px'
  }, [ta])
  useLayoutEffect(fit, [value, fit])
  useEffect(() => {
    const el = ta.current
    if (!el) return
    el.focus()
    let w = el.clientWidth
    const ro = new ResizeObserver(() => {
      if (el.clientWidth !== w) {
        w = el.clientWidth
        fit()
      }
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [ta, fit])
  const can = value.trim() !== '' && !busy
  return (
    <form className="composer" onSubmit={(e) => { e.preventDefault(); if (can) send() }}>
      <textarea ref={ta} rows={1} value={value} aria-label="说一句" placeholder="说一句，比如：昨天工资到了 2 万 3"
        onChange={(e) => set(e.target.value)}
        onKeyDown={(e) => {
          // 回车发出去，Shift+回车换行；输入法还在拼字时的回车是给输入法的
          if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing || e.keyCode === 229) return
          e.preventDefault()
          if (can) send()
        }} />
      <div className="composer-bar">
        {models && models.platforms.length > 0 && <ModelPick models={models} pick={pickModel} />}
        <button type="submit" className="send" disabled={!can} title="发出去（回车）" aria-label="发出去">
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" />
          </svg>
        </button>
      </div>
    </form>
  )
}

// 还没说话：几句例子（点了放进输入框，改一改再发），账户名用自己的
function Welcome({ s, pick }: { s: S; pick: (t: string) => void }) {
  const live = s.accounts.filter((a: Row) => !a.closed && a.method !== 'polaris')
  const bank = live.find((a: Row) => a.region === 'cn' && a.kind === 'bank')?.name ?? '招行'
  const hk = live.find((a: Row) => a.region === 'hk')?.name ?? '汇丰'
  const sync = s.accounts.find((a: Row) => a.method === 'polaris')?.name ?? '嘉信'
  const other = live.find((a: Row) => a.name !== bank)?.name ?? '蚂蚁基金'
  const examples = [
    `昨天${bank}换了 6 万 8 人民币，到账 1 万美元`,
    `从${hk}汇 5000 美元到${sync}，汇出行收了 100 港币`,
    `工资到了 2 万 3，进${bank}`,
    `上个月底：${bank} 5 万 5，${other} 1 万 1200`,
  ]
  return (
    <div className="welcome">
      <h2>说一句，帮你填好</h2>
      <p className="muted"><Names items={['换汇', '汇款', '工资', '还款', '定投', '月底的余额', '买卖股票都行']} /></p>
      <div className="chips">
        {examples.map((t) => <button key={t} className="chip" onClick={() => pick(t)}>{t}</button>)}
      </div>
    </div>
  )
}

// ---------- 草稿卡片 ----------

const accOf = (s: S, id: number | null | undefined) => (id == null ? null : s.accounts.find((a: Row) => a.id === id) ?? null)
const accName = (s: S, id: number | null | undefined) => (id == null ? '外面' : accOf(s, id)?.name ?? `账户 ${id}`)
const day = (d: string | null | undefined) => (!d ? '—' : d.slice(0, 4) === todayBJ().slice(0, 4) ? md(d) : ymd(d))
const amt = (x: any, cur: string) => money(Number(x), cur)

// 是什么看从哪到哪（和 calc.move_kind 一样）
function kindOf(s: S, r: Row): string {
  if (r.from_account == null) return 'deposit'
  if (r.to_account == null) return 'withdraw'
  if (r.from_account === r.to_account) return 'exchange'
  return accOf(s, r.from_account)?.region !== accOf(s, r.to_account)?.region ? 'remit' : 'transfer'
}

// 成交汇率照习惯的写法，和汇率页签一样哪种在前（1 美元 = 6.68 人民币、1 港币 = 0.915 人民币、1 人民币 = 20.8 日元）
function dealRate(r: Row): string | null {
  const a = Number(r.from_amount)
  const b = Number(r.to_amount)
  if (r.from_currency === r.to_currency || !a || !b) return null
  return quoteRank(r.from_currency) <= quoteRank(r.to_currency)
    ? `1 ${curName(r.from_currency)} = ${rate(b / a)} ${curName(r.to_currency)}`
    : `1 ${curName(r.to_currency)} = ${rate(a / b)} ${curName(r.from_currency)}`
}

type View = { title: string; sub?: string; lines: [string, ReactNode][]; table?: ReactNode; go?: [string, string] }

function view(s: S, d: Draft): View {
  const p = d.payload
  const note = (x: string | null | undefined): [string, ReactNode][] => (x ? [['备注', x]] : [])
  switch (d.kind) {
    case 'move': {
      const r = p.row ?? {}
      const kind = kindOf(s, r)
      const fees: Row[] = r.fees ?? []
      return {
        title: moveKind({ kind, with_fx: r.from_currency !== r.to_currency }),
        lines: [
          ['日期', day(r.on_date)],
          ['从', <span className="nw">{accName(s, r.from_account)} {amt(r.from_amount, r.from_currency)}</span>],
          ['到', <span className="nw">{accName(s, r.to_account)} {amt(r.to_amount, r.to_currency)}</span>],
          ...(dealRate(r) ? [['成交汇率', dealRate(r)] as [string, ReactNode]] : []),
          ...(fees.length ? [['费用', <Names items={fees.map((f) => `${f.kind} ${amt(f.amount, f.currency)}`)} />] as [string, ReactNode]] : []),
          ...(kind === 'remit' ? [['到账', r.arrived_on ? day(r.arrived_on) : <Tag kind="warn" solo>在路上</Tag>] as [string, ReactNode]] : []),
          ...note(r.note),
        ],
        go: ['moves', '流水'],
      }
    }
    case 'income': {
      const r = p.row ?? {}
      return {
        title: '收入', sub: r.income_name ?? undefined,
        lines: [['日期', day(r.on_date)], ['进', <span className="nw">{accName(s, r.to_account)} {amt(r.to_amount, r.to_currency)}</span>], ...note(r.note)],
        go: ['moves', '流水'],
      }
    }
    case 'balances': {
      const rows: Row[] = p.rows ?? []
      return {
        title: '填余额',
        lines: [['日期', day(rows[0]?.on_date)]],
        table: (
          <table className="mini">
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td className="nw">{accName(s, r.account_id)}{accOf(s, r.account_id)?.method === 'holdings' && <span className="muted">（现金）</span>}</td>
                  <td className="num">{amt(r.amount, r.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ),
        go: rows[0] ? [`accounts#a${rows[0].account_id}`, '账户'] : undefined,
      }
    }
    case 'pay_loan': {
      const cur = d.info.currency ?? 'CNY'
      const same = p.amount != null && d.info.planned != null && Number(p.amount) === Number(d.info.planned)
      return {
        title: '还款', sub: d.info.name,
        lines: p.period ? [
          ['哪一期', <span className="nw">第 {p.period} 期，{day(d.info.due)} 应还</span>],
          ['还了', <>{amt(p.amount, cur)}<span className="muted">{same ? '（按计划）' : `（计划 ${amt(d.info.planned, cur)}）`}</span></>],
          ['还款日', day(p.paid_on)],
          ...(p.principal != null ? [['其中本金', amt(p.principal, cur)] as [string, ReactNode]] : []),
          ...note(p.note),
        ] : [],
        go: ['loans', '贷款'],
      }
    }
    case 'prepay': {
      const r = p.row ?? {}
      const cur = d.info.currency ?? 'CNY'
      return {
        title: '提前还款', sub: d.info.name,
        lines: [
          ['日期', day(r.paid_on)],
          ['金额', amt(r.amount, cur)],
          ...(r.principal != null ? [['其中本金', amt(r.principal, cur)] as [string, ReactNode]] : []),
          ['之后', r.recalc === 'reduce' ? '减少月供：剩下的期数不变' : '缩短期限：月供不变，还清为止'],
          ...note(r.note),
        ],
        go: ['loans', '贷款'],
      }
    }
    case 'dca':
      return {
        title: '定投扣了', sub: d.info.name,
        lines: p.due ? [
          ['哪一期', day(p.due)],
          ['扣了', amt(p.amount, d.info.currency ?? 'CNY')],
          ['从哪到哪', <span className="nw">{accName(s, d.info.from_account)} → {accName(s, d.info.account_id)}</span>],
        ] : [],
        go: d.info.account_id ? [`accounts#a${d.info.account_id}`, '账户'] : undefined,
      }
    case 'dca_skip':
      return {
        title: '定投没扣', sub: d.info.name,
        lines: p.due ? [['哪天', <span className="nw">{day(p.due)} {weekdayOf(p.due)}</span>]] : [],
      }
    case 'positions': {
      const rows: Row[] = p.rows ?? []
      const before: Row = d.info.before ?? {}
      return {
        title: '改持仓', sub: rows[0] ? accName(s, rows[0].account_id) : undefined,
        lines: [['日期', day(rows[0]?.on_date)]],
        table: (
          <table className="mini">
            <thead><tr><th>代码</th><th className="num">原来</th><th className="num">改成</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.symbol}>
                  <td>{r.symbol}</td>
                  <td className="num">{before[r.symbol] == null ? <span className="muted">没有</span> : `${Number(before[r.symbol]).toLocaleString('en-US')} 股`}</td>
                  <td className="num">{Number(r.quantity).toLocaleString('en-US')} 股</td>
                </tr>
              ))}
            </tbody>
          </table>
        ),
        go: rows[0] ? [`accounts#a${rows[0].account_id}`, '账户'] : undefined,
      }
    }
    default:
      return { title: '看不懂的一张', lines: [] }
  }
}

function DraftCard({ d, s, go, save, drop, edit }: {
  d: Draft; s: S; go: (path: string) => void; save: (payload?: Row) => Promise<void>; drop: () => Promise<void>; edit: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const v = view(s, d)
  async function run(f: () => Promise<void>) {
    setBusy(true)
    setErr(null)
    try {
      await f()
    } catch (x: any) {
      setErr(x.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className={'draft ' + d.status}>
      <div className="draft-head">
        <b>{v.title}</b>
        {v.sub && <span className="nw">{v.sub}</span>}
        {d.status === 'saved' && <Tag kind="good">{d.edited ? '改过以后存了' : '存了'}</Tag>}
        {d.status === 'dropped' && <Tag>不要了</Tag>}
      </div>
      {v.lines.length > 0 && (
        <dl className="draft-lines">
          {v.lines.map(([k, x]) => <Fragment key={k}><dt>{k}</dt><dd>{x}</dd></Fragment>)}
        </dl>
      )}
      {v.table}
      {d.problems.map((p) => <div key={p} className="draft-problem">{p}</div>)}
      {err && <div className="error">{err}</div>}
      {d.status === 'pending' && (
        <div className="draft-actions">
          <button className="btn primary" disabled={busy || d.problems.length > 0} onClick={() => run(() => save())}>存</button>
          {d.kind !== 'unknown' && <button className="btn" disabled={busy} onClick={edit}>改一下</button>}
          <button className="btn link" disabled={busy} onClick={() => run(drop)}>不要了</button>
          {d.problems.length > 0 && <span className="hint">改好了才能存；也可以直接跟它说哪里不对</span>}
        </div>
      )}
      {d.status === 'saved' && v.go && (
        <div className="draft-actions"><button className="btn link" onClick={() => go(v.go![0])}>去{v.go[1]}看</button></div>
      )}
    </div>
  )
}

// 「改一下」：和页面上对应的对话框一样的几项，存的时候还是走这张草稿（存了就标「改过以后存了」）
function editDraft(open: PageProps['open'], s: S, d: Draft, save: (payload: Row) => Promise<void>) {
  const p = d.payload
  let fields: Field[]
  let initial: Vals
  let toPayload: (v: Vals) => Row
  switch (d.kind) {
    case 'move':
      fields = moveFields(s).filter((f) => f.key !== 'is_opening')
      initial = p.row
      toPayload = (v) => ({ row: { ...p.row, ...v, is_opening: false } })
      break
    case 'income':
      fields = [
        { key: 'income_name', label: '名目', required: true, suggest: incomeNames(s), placeholder: '工资、奖金、房租收入……' },
        { key: 'on_date', label: '到账日期', type: 'date', required: true },
        { key: 'to_account', label: '进哪个账户', type: 'select', numeric: true, options: accountOptions(s), required: true },
        { key: 'to_amount', label: '到手多少', type: 'money', required: true, hint: '税后，到账户里的数',
          unit: { key: 'to_currency', label: '币种', type: 'currency', required: true } },
        { key: 'note', label: '备注', type: 'note' },
      ]
      initial = p.row
      toPayload = (v) => ({ row: { ...p.row, ...v, from_account: null, from_currency: v.to_currency, from_amount: v.to_amount } })
      break
    case 'balances':
    case 'positions': {
      const rows: Row[] = p.rows ?? []
      const qty = d.kind === 'positions'
      fields = [
        { key: 'on_date', label: '日期', type: 'date', required: true },
        ...rows.map((r, i): Field => ({
          key: `x${i}`, type: 'money', hint: qty ? undefined : '空着的这次不记',
          label: qty ? `${r.symbol}（股）` : `${accName(s, r.account_id)} · ${curName(r.currency)}`,
        })),
      ]
      initial = { on_date: rows[0]?.on_date, ...Object.fromEntries(rows.map((r, i) => [`x${i}`, qty ? r.quantity : r.amount])) }
      toPayload = (v) => ({
        rows: rows.map((r, i) => ({ ...r, on_date: v.on_date, [qty ? 'quantity' : 'amount']: v[`x${i}`] }))
          .filter((r) => r[qty ? 'quantity' : 'amount'] !== null),
      })
      break
    }
    case 'pay_loan':
      fields = [
        { key: 'paid_on', label: '实际还款日', type: 'date', required: true },
        { key: 'amount', label: '实际金额', type: 'money', required: true,
          hint: d.info.planned ? `计划 ${amt(d.info.planned, d.info.currency ?? 'CNY')}。少还的先抵利息；多还的算提前还本` : undefined },
        { key: 'principal', label: '其中本金', type: 'money', hint: '银行写了这一期还了多少本金就填上' },
        { key: 'note', label: '备注', type: 'note' },
      ]
      initial = p
      toPayload = (v) => ({ ...p, ...v })
      break
    case 'prepay':
      fields = [
        { key: 'paid_on', label: '日期', type: 'date', required: true },
        { key: 'amount', label: '金额', type: 'money', required: true, hint: '扣了多少；下面没填本金的，全部算本金' },
        { key: 'principal', label: '其中本金', type: 'money', hint: '连利息一起付的，填其中本金多少，剩下的算利息' },
        { key: 'recalc', label: '之后怎么算', type: 'select', required: true,
          options: [['shorten', '缩短期限：月供不变，还清为止'], ['reduce', '减少月供：剩下的期数不变']] },
        { key: 'note', label: '备注', type: 'note' },
      ]
      initial = p.row
      toPayload = (v) => ({ row: { ...p.row, ...v } })
      break
    case 'dca':
      fields = [{ key: 'amount', label: '扣了多少', type: 'money', required: true }]
      initial = p
      toPayload = (v) => ({ ...p, ...v })
      break
    case 'dca_skip':
      fields = [{ key: 'due', label: '哪天没扣', type: 'date', required: true }]
      initial = p
      toPayload = (v) => ({ ...p, ...v })
      break
    default:
      return
  }
  const v = view(s, d)
  open(
    <FormDialog title={`改一下：${v.title}${v.sub ? ' ' + v.sub : ''}`} fields={fields} initial={initial} submitLabel="存"
      onSubmit={(vals) => save(toPayload(vals))} onClose={() => open(null)} />,
  )
}

const PlusIcon = () => (
  <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="M8 3v10M3 8h10" /></svg>
)
const PencilIcon = () => (
  <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
    <path d="M10.5 2.5l3 3L6 13H3v-3z" />
  </svg>
)
const TrashIcon = () => (
  <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
    <path d="M2.5 4h11M6 4V2.5h4V4M4 4l.7 9.5h6.6L12 4" />
  </svg>
)
