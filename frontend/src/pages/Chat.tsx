import { Fragment, ReactNode, useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import type { PageProps } from '../App'
import { api, Row } from '../api'
import { accountOptions, incomeNames, moveFields } from '../forms'
import { FREQ, WEEKDAY, curName, md, money, moveKind, quoteRank, rate, signed, todayBJ, weekdayOf, ymd } from '../fmt'
import { ConfirmDialog, Field, FormDialog, Names, Tag, Vals } from '../ui'

// 方案第 19 节：说一句话，模型填成草稿，看一眼点「存」才记进账本。左边历史会话（窄屏收进「历史」），
// 中间说过的话，底下一个圆角的输入框（照 Gemini、ChatGPT 的样子）；地址 /chat#c12 是第 12 个会话
type Draft = {
  id: number; kind: string; status: 'pending' | 'saved' | 'dropped'; payload: Row; info: Row; problems: string[]; edited: boolean
  saved: Row[] | null; replaced_by: number | null; undone_by: number | null
}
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
  const picker = useModels(setErr)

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
      const r = await api<{ chat: ChatRow; messages: Msg[] }>('POST', '/api/chat/send', { chat_id: cur, text: body, base: s.base })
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
  const find = (id: number) => msgs.flatMap((m) => m.drafts).find((x) => x.id === id)
  async function saveDraft(d: Draft, payload?: Row) {
    putDraft(await api<Draft>('POST', `/api/chat/drafts/${d.id}/save`, payload ? { payload } : {}))
    // 改、撤销的是上面哪一张：那张跟着标「改过了」「撤销了」「换成了下面那张」
    const target = d.kind === 'undo' ? d.payload.draft_id : d.payload.replaces
    if (target != null && cur != null) {
      const c = await api<{ messages: Msg[] }>('GET', `/api/chat/${cur}`)
      if (shown.current === cur) setMsgs(c.messages)
    }
    if (d.kind === 'positions' || d.kind === 'trade') api('POST', '/api/refresh').catch(() => undefined) // 新的代码马上去取价格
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
                    {m.drafts.map((d) => (d.kind === 'answer' ? <AnswerCard key={d.id} d={d} s={s} go={go} /> : (
                      <DraftCard key={d.id} d={d} s={s} go={go} find={find} save={(p) => saveDraft(d, p)} drop={() => dropDraft(d)}
                        edit={() => editDraft(open, s, d, (p) => saveDraft(d, p))} />
                    )))}
                  </div>
                )))}
                {busy && <div className="msg bot"><span className="typing" role="status"><i /><i /><i /> 在想…</span></div>}
              </div>
            )}
            <div className="composer-wrap">
              {err && <div className="error chat-err">{err}</div>}
              <Composer value={text} set={setText} send={send} busy={busy} inputRef={input} picker={picker} />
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
  platforms: { id: string; name: string; models: string[]; fetched_at: string | null; error: string | null }[]
}
type Picker = ReturnType<typeof useModels>

function useModels(onError: (message: string) => void) {
  const [models, setModels] = useState<Models | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  // 打开页面取一次，点开下拉再取一次（后台刚加了、换了 key 的不用刷新页面）。打开页面就没读到的（后台的 llm.json 写错了之类）
  // 不放下拉，发的时候会说哪里不对；点开时没读到的，原因写在下拉底下
  const load = useCallback((first: boolean) => {
    api<Models>('GET', '/api/chat/models').then((m) => {
      setModels(m)
      setProblem(null)
    }, (e) => (first ? setModels(null) : setProblem(e.message)))
  }, [])
  useEffect(() => { load(true) }, [load])
  const reload = useCallback(() => load(false), [load])
  const pick = useCallback((platform: string, model: string) => {
    api<Models>('PUT', '/api/chat/model', { platform, model }).then(setModels, (e) => onError(e.message))
  }, [onError])
  return { models, problem, reload, pick }
}

// 挑模型照 ChatGPT、Gemini 的样子：点开往上弹一张圆角卡片，一行一个模型、现在用的打勾。不分是哪家的（后台配了哪家的 key
// 就是哪家的），两家都有的同名模型后面淡淡写上是哪家的；多过一屏（千问云有几十个）上面有个搜的框。
// 上下键挑、回车选、Esc 收起，点外面也收起
type ModelOpt = { platform: string; name: string; model: string; twin: boolean }
const SEARCH_FROM = 13
const bare = (t: string) => t.toLowerCase().replace(/[^a-z0-9]/g, '') // 搜的时候不管大小写、横杠和点：glm5 搜得到 glm-5.3

function ModelPick({ models, problem, reload, pick, done }: {
  models: Models; problem: string | null; reload: () => void; pick: (platform: string, model: string) => void; done: () => void
}) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [hi, setHi] = useState(0)
  const wrap = useRef<HTMLDivElement>(null)
  const btn = useRef<HTMLButtonElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const id = useId()
  const count = new Map<string, number>()
  for (const p of models.platforms) for (const m of p.models) count.set(m, (count.get(m) ?? 0) + 1)
  const all: ModelOpt[] = models.platforms.flatMap((p) => p.models.map((m) => ({ platform: p.id, name: p.name, model: m, twin: (count.get(m) ?? 0) > 1 })))
  const isCur = (o: ModelOpt) => o.platform === models.current?.platform && o.model === models.current.model
  const now = all.find(isCur)
  const many = all.length >= SEARCH_FROM
  const hits = q.trim() ? all.filter((o) => bare(q) !== '' && bare(o.model).includes(bare(q))) : all
  const notes = models.platforms.filter((p) => p.error).map((p) => p.error + (p.fetched_at ? '，列的是上次取到的' : ''))
  if (problem) notes.push(problem)

  function show() {
    reload()
    setQ('')
    setHi(Math.max(0, all.findIndex(isCur)))
    setOpen(true)
  }
  function hide() {
    setOpen(false)
    btn.current?.focus()
  }
  function choose(o: ModelOpt) {
    setOpen(false)
    if (!isCur(o)) pick(o.platform, o.model)
    done()
  }
  function go(n: number) {
    setHi(n)
    list.current?.children[n]?.scrollIntoView({ block: 'nearest' })
  }
  function onKey(e: React.KeyboardEvent) {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return // 输入法还在拼字：回车、上下键是给输入法的
    if (e.key === 'ArrowDown') go(Math.max(0, Math.min(hi + 1, hits.length - 1)))
    else if (e.key === 'ArrowUp') go(Math.max(hi - 1, 0))
    else if (e.key === 'Enter') {
      if (hits[hi]) choose(hits[hi]) // 没搜到也不放过回车：外面是输入框的表单，会把说的话发出去
    } else if (e.key === 'Escape') hide()
    else return
    e.preventDefault()
    e.stopPropagation()
  }
  // 点开时有搜的框进搜的框，没有就在清单上（上下键挑）；点开再取的列表回来多出了搜的框，也挪进去
  useLayoutEffect(() => {
    if (open) (search.current ?? list.current)?.focus({ preventScroll: true })
  }, [open, many])
  // 现在用的那个滚到清单中间
  useLayoutEffect(() => {
    if (!open) return
    const box = list.current
    const on = box?.querySelector<HTMLElement>('[aria-selected="true"]')
    if (box && on) box.scrollTop = on.offsetTop - (box.clientHeight - on.offsetHeight) / 2
  }, [open])
  useEffect(() => {
    if (!open) return
    const away = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', away)
    return () => document.removeEventListener('pointerdown', away)
  }, [open])

  return (
    // Tab 走到外面也收起（点外面的由上面的 pointerdown 管）
    <div className="model" ref={wrap} onBlur={(e) => { if (e.relatedTarget && !wrap.current?.contains(e.relatedTarget)) setOpen(false) }}>
      <button ref={btn} type="button" className="model-pick" title="换模型" aria-haspopup="listbox" aria-expanded={open}
        onClick={() => (open ? hide() : show())}
        onKeyDown={(e) => {
          if (open || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return
          e.preventDefault()
          show()
        }}>
        <span>{now ? (now.twin ? `${now.model}（${now.name}）` : now.model) : '挑一个模型'}</span>
        <svg width="10" height="6" viewBox="0 0 10 6" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M1 1l4 4 4-4" />
        </svg>
      </button>
      {open && (
        <div className="model-menu" onKeyDown={onKey}>
          {many && (
            <label className="model-search">
              <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true">
                <circle cx="6" cy="6" r="4.5" /><path d="M9.5 9.5 13 13" />
              </svg>
              <input ref={search} value={q} placeholder="搜模型" aria-label="搜模型" role="combobox" aria-expanded="true" aria-controls={id}
                aria-activedescendant={hits[hi] ? `${id}-${hi}` : undefined} autoComplete="off" spellCheck={false}
                onChange={(e) => {
                  setQ(e.target.value)
                  setHi(0)
                }} />
            </label>
          )}
          <div ref={list} id={id} className="model-list" role="listbox" aria-label="用哪个模型" tabIndex={-1}
            aria-activedescendant={!many && hits[hi] ? `${id}-${hi}` : undefined}>
            {hits.map((o, n) => (
              <div key={`${o.platform}:${o.model}`} id={`${id}-${n}`} role="option" aria-selected={isCur(o)}
                className={'model-item' + (n === hi ? ' hi' : '')}
                onMouseDown={(e) => e.preventDefault()} onMouseMove={() => setHi(n)} onClick={() => choose(o)}>
                <span className="name">{o.model}</span>
                {o.twin && <span className="from">{o.name}</span>}
                {isCur(o) && (
                  <svg className="tick" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="M3.5 8.5 6.5 11.5 12.5 4.5" />
                  </svg>
                )}
              </div>
            ))}
          </div>
          {hits.length === 0 && <div className="model-none">没有叫这个的模型</div>}
          {notes.length > 0 && <div className="model-note">{notes.join('；')}</div>}
        </div>
      )}
    </div>
  )
}

function Composer({ value, set, send, busy, inputRef: ta, picker }: {
  value: string; set: (v: string) => void; send: () => void; busy: boolean; inputRef: React.RefObject<HTMLTextAreaElement>
  picker: Picker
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
        {picker.models && picker.models.platforms.length > 0 && (
          <ModelPick models={picker.models} problem={picker.problem} reload={picker.reload} pick={picker.pick} done={() => ta.current?.focus()} />
        )}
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
  const stock = live.find((a: Row) => a.has_holdings || a.kind === 'broker')?.name ?? hk
  const examples = [
    `昨天${bank}换了 6 万 8 人民币，到账 1 万美元`,
    `从${hk}汇 5000 美元到${sync}，汇出行收了 100 港币`,
    `工资到了 2 万 3，进${bank}`,
    `上个月底：${bank} 5 万 5，${other} 1 万 1200`,
    `${stock}买了 100 股 00700.HK，一共付了 3 万 8 港币`,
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

type View = { title: string; sub?: string; lines: [string, ReactNode][]; table?: ReactNode; warn?: ReactNode; go?: [string, string] }
type Find = (id: number) => Draft | undefined

const line = (k: string, v: ReactNode): [string, ReactNode][] => [[k, v]]
const DCA_ACTION: Record<string, string> = { pause: '暂停', resume: '恢复', stop: '停掉', amount: '改金额' }

// 定投什么时候扣：每月 8 号、每周三、每个交易日
function dcaWhen(i: Row): string {
  if (i.freq === 'monthly') return `每月 ${i.day} 号`
  if (i.freq === 'daily') return FREQ.daily
  return `${FREQ[i.freq]}的${WEEKDAY[i.day] ?? ''}`
}

const dayWeek = (d: string | null | undefined) => (d ? <span className="nw">{day(d)} {weekdayOf(d)}</span> : '—')

function view(s: S, d: Draft, find: Find = () => undefined): View {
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
                  <td className="nw">{accName(s, r.account_id)}{accOf(s, r.account_id)?.cash_word === '现金' && <span className="muted">（现金）</span>}</td>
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
      if (d.info.payoff) {
        const interest = Number(r.amount) - Number(r.principal)
        const assumed: number[] = d.info.assumed ?? []
        return {
          title: '全部还清', sub: d.info.name,
          lines: [
            ['日期', day(r.paid_on)],
            ['剩的本金', amt(r.principal, cur)],
            ['一共扣了', amt(r.amount, cur)],
            ...(interest > 0 ? line('其中利息', amt(interest, cur)) : []),
            ...note(r.note),
          ],
          warn: d.status !== 'pending' ? undefined : assumed.length
            ? `第 ${assumed.join('、')} 期还没确认，先按已经按计划还了算；存完去「贷款」把${assumed.length > 1 ? '那几期' : '那一期'}确认了`
            : interest <= 0 ? '扣了多少没说，先按剩的本金写；银行连利息一起扣的，点「改一下」填上实际扣的' : undefined,
          go: ['loans', '贷款'],
        }
      }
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
      const avg = rows.some((r) => r.avg_cost != null)
      return {
        title: '改持仓', sub: rows[0] ? accName(s, rows[0].account_id) : undefined,
        lines: [['日期', day(rows[0]?.on_date)]],
        table: (
          <table className="mini">
            <thead><tr><th>代码</th><th className="num">原来</th><th className="num">改成</th>{avg && <th className="num">平均成本</th>}</tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.symbol}>
                  <td>{r.symbol}</td>
                  <td className="num">{before[r.symbol] == null ? <span className="muted">没有</span> : `${Number(before[r.symbol]).toLocaleString('en-US')} 股`}</td>
                  <td className="num">{Number(r.quantity).toLocaleString('en-US')} 股</td>
                  {avg && <td className="num">{r.avg_cost == null ? '' : Number(r.avg_cost).toLocaleString('en-US')}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        ),
        go: rows[0] ? [`accounts#a${rows[0].account_id}`, '账户'] : undefined,
      }
    }
    case 'trade': {
      const r = p.row ?? {}
      const sell = r.side === 'sell'
      const est = d.info.estimate
      return {
        title: sell ? '卖了' : '买了', sub: r.account_id ? accName(s, r.account_id) : undefined,
        lines: [
          ['日期', day(r.on_date)],
          ['哪只', <span className="nw">{r.symbol} {r.quantity != null && `${Number(r.quantity).toLocaleString('en-US')} 股`}</span>],
          [sell ? '到手' : '付了', r.amount == null ? '—' : <>{amt(r.amount, r.currency)}{est && <Tag kind="warn">按 {day(est.date)} 收盘价估的，照成交记录改一下</Tag>}</>],
          ...(d.info.held != null ? [['原来', `${Number(d.info.held).toLocaleString('en-US')} 股`] as [string, ReactNode]] : []),
          ...note(r.note),
        ],
        go: r.account_id ? [`accounts#a${r.account_id}`, '账户'] : undefined,
      }
    }
    case 'arrive': {
      const i = d.info
      if (!p.move_id) return { title: '汇款到了', lines: [] }
      const fees: Row[] = p.fees ?? []
      const changed = p.to_amount != null && Number(p.to_amount) !== Number(i.to_amount)
      return {
        title: '汇款到了',
        lines: [
          ['汇出', <span className="nw">{day(i.on_date)} {accName(s, i.from_account)} {amt(i.from_amount, i.from_currency)}</span>],
          ['到账', <span className="nw">{day(p.arrived_on)} {accName(s, i.to_account)} {amt(changed ? p.to_amount : i.to_amount, i.to_currency)}</span>],
          ...(changed ? line('原来记的', amt(i.to_amount, i.to_currency)) : []),
          ...(fees.length ? line('收款行扣了', <Names items={fees.map((f) => amt(f.amount, f.currency))} />) : []),
        ],
        go: ['moves', '流水'],
      }
    }
    case 'dca_change': {
      const i = d.info
      if (!p.action) return { title: '定投', lines: [] }
      const cur = i.currency ?? 'CNY'
      const lines: [string, ReactNode][] = [['原来', <span className="nw">{dcaWhen(i)} {amt(i.amount, cur)}</span>]]
      if (p.action === 'pause') lines.push(['从哪天起不扣', dayWeek(p.from_date)])
      if (p.action === 'stop') lines.push(['从哪天起不再扣', dayWeek(p.from_date)])
      if (p.action === 'resume') lines.push(['暂停的', <span className="nw">{day(i.paused_on)} 起</span>], ['接着扣', dayWeek(p.from_date)])
      if (p.action === 'amount') lines.push(['改成', <span className="nw">每期 {amt(p.amount, cur)}，下一次扣起</span>])
      return {
        title: `定投${DCA_ACTION[p.action] ?? ''}`, sub: i.name, lines,
        warn: p.action === 'resume' && d.status === 'pending' ? '暂停的那几天不补记，也不算没扣' : undefined,
        go: i.account_id ? [`accounts#a${i.account_id}`, '账户'] : undefined,
      }
    }
    case 'close_account': {
      const left: Row[] = d.info.left ?? []
      return {
        title: '销户', sub: d.info.name,
        lines: p.account_id ? [
          ['哪天关的', day(p.closed_on)],
          ...(left.length ? line('里面还有', <Names items={left.map((r) => amt(r.value, r.currency))} />) : []),
        ] : [],
        warn: left.length && d.status === 'pending' ? '关掉以后这些钱不再算进资产：还在的先转走、记一笔，再关' : undefined,
        go: p.account_id ? [`accounts#a${p.account_id}`, '账户'] : undefined,
      }
    }
    case 'undo': {
      const t = p.draft_id != null ? find(p.draft_id) : undefined
      const v = t ? view(s, t, find) : null
      return { title: '撤销', sub: v ? v.title + (v.sub ? ` ${v.sub}` : '') : undefined, lines: v?.lines ?? [], table: v?.table }
    }
    default:
      return { title: '看不懂的一张', lines: [] }
  }
}

// 草稿现在怎么样了：存了、改过以后存了、不要了；改、撤销以后上面那张写「改成了下面那张」「撤销了」
function statusTag(d: Draft): ReactNode {
  if (d.status === 'dropped') return <Tag>{d.replaced_by != null ? '换成了下面那张' : '不要了'}</Tag>
  if (d.status !== 'saved') return null
  if (d.undone_by != null) return <Tag>撤销了</Tag>
  if (d.replaced_by != null) return <Tag>改成了下面那张</Tag>
  if (d.kind === 'undo') return <Tag kind="good">撤销了</Tag>
  if (d.payload.replaces != null) return <Tag kind="good">改好了</Tag>
  return <Tag kind="good">{d.edited ? '改过以后存了' : '存了'}</Tag>
}

function DraftCard({ d, s, go, find, save, drop, edit }: {
  d: Draft; s: S; go: (path: string) => void; find: Find; save: (payload?: Row) => Promise<void>; drop: () => Promise<void>
  edit: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const v = view(s, d, find)
  const undo = d.kind === 'undo'
  // 存过、后来撤销了或者改成了下面那张的：灰掉，不再给「去哪看」
  const gone = d.status === 'saved' && (d.undone_by != null || d.replaced_by != null)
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
    <div className={'draft ' + d.status + (gone ? ' gone' : '')}>
      <div className="draft-head">
        <b>{v.title}</b>
        {v.sub && <span className="nw">{v.sub}</span>}
        {d.payload.replaces != null && d.status === 'pending' && <span className="muted nw">改上面那张</span>}
        {statusTag(d)}
      </div>
      {v.lines.length > 0 && (
        <dl className="draft-lines">
          {v.lines.map(([k, x]) => <Fragment key={k}><dt>{k}</dt><dd>{x}</dd></Fragment>)}
        </dl>
      )}
      {v.table}
      {v.warn && <div className="draft-warn">{v.warn}</div>}
      {d.problems.map((p) => <div key={p} className="draft-problem">{p}</div>)}
      {err && <div className="error">{err}</div>}
      {d.status === 'pending' && (
        <div className="draft-actions">
          <button className="btn primary" disabled={busy || d.problems.length > 0} onClick={() => run(() => save())}>{undo ? '撤销' : '存'}</button>
          {d.kind !== 'unknown' && !undo && <button className="btn" disabled={busy} onClick={edit}>改一下</button>}
          <button className="btn link" disabled={busy} onClick={() => run(drop)}>不要了</button>
          {d.problems.length > 0 && <span className="hint">改好了才能存；也可以直接跟它说哪里不对</span>}
        </div>
      )}
      {d.status === 'saved' && !gone && v.go && (
        <div className="draft-actions"><button className="btn link" onClick={() => go(v.go![0])}>去{v.go[1]}看</button></div>
      )}
    </div>
  )
}

// ---------- 问数：账本算好的数，只给你看（模型看不到） ----------

const ANSWER_GO: Record<string, [string, string]> = {
  loans: ['loans', '贷款'], upcoming: ['overview', '总览'], transit: ['moves', '流水'], accounts: ['accounts', '账户'],
  month: ['monthly', '每月'],
}

// 2026-10 写成「10 月」，不是今年的带上年
const monthName = (m: string) => (m.slice(0, 4) === todayBJ().slice(0, 4) ? '' : `${m.slice(0, 4)} 年 `) + `${Number(m.slice(5, 7))} 月`

function AnswerCard({ d, s, go }: { d: Draft; s: S; go: (path: string) => void }) {
  const p = d.payload
  const base: string = d.info.base ?? s.base
  const b = (x: any) => money(Number(x), base, 0)
  const at: string = d.info.at ?? ''
  const [title, body] = answerBody(s, p, b, base)
  const to = ANSWER_GO[p.topic]
  return (
    <div className="draft answer">
      <div className="draft-head">
        <b>{title}</b>
        {at && <span className="muted nw">{day(at)} {at.slice(11, 16)} 算的</span>}
      </div>
      {d.problems.length > 0 ? d.problems.map((x) => <div key={x} className="draft-problem">{x}</div>) : body}
      {d.problems.length === 0 && (p.missing ?? []).length > 0 && (
        <div className="draft-warn">缺{(p.missing as string[]).map(curName).join('、')}的汇率，折成{curName(base)}的数不全</div>
      )}
      {d.problems.length === 0 && to && (
        <div className="draft-actions"><button className="btn link" onClick={() => go(to[0])}>去{to[1]}看</button></div>
      )}
    </div>
  )
}

function answerBody(s: S, p: Row, b: (x: any) => string, base: string): [string, ReactNode] {
  const empty = (t: string) => <div className="muted">{t}</div>
  switch (p.topic) {
    case 'loans': {
      const rows: Row[] = p.rows ?? []
      return [rows.length === 1 ? `${rows[0].name}还欠多少` : '贷款还欠多少', rows.length === 0 ? empty('没有没还完的贷款') : (
        <table className="mini">
          <tbody>
            {rows.map((r) => (
              <tr key={r.loan_id}>
                <td className="wrap">
                  <span className="nw">{r.name}</span>
                  <div className="muted">
                    {r.next ? (
                      <><span className="nw">下一期 {day(r.next.due)}</span> <span className="nw">应还 {amt(r.next.payment, r.currency)}</span>
                        {r.next.due < todayBJ() && <span className="nw">，还没确认</span>}</>
                    ) : '还清了'}
                    {' · '}<span className="nw">已还 {r.done}/{r.periods} 期</span>
                  </div>
                </td>
                <td className="num">{amt(r.remaining, r.currency)}</td>
              </tr>
            ))}
          </tbody>
          {rows.length > 1 && <tfoot><tr className="total"><td>一共还欠</td><td className="num">{b(p.total_base)}</td></tr></tfoot>}
        </table>
      )]
    }
    case 'upcoming': {
      const items: Row[] = p.items ?? []
      const status = (r: Row) => (r.kind === 'dca_daily' ? `扣了 ${r.done_days}/${r.days} 天`
        : r.done ? (r.kind === 'loan' ? '还了' : '扣了') : r.due < todayBJ() ? '还没确认' : '')
      return [`${day(p.from)} 到 ${day(p.to)} 要还、要扣的`, items.length === 0 ? empty('这几天没有要还的贷款、要扣的定投') : (
        <table className="mini">
          <tbody>
            {items.map((r, i) => (
              <tr key={i}>
                <td className="nw">{r.kind === 'dca_daily' ? `${md(r.due)}–${md(r.last)}` : md(r.due)}</td>
                <td className="wrap">
                  <span className="nw">{r.name}</span>{' '}
                  <span className="nw">{r.kind === 'loan' ? '还款' : r.kind === 'dca_daily' ? '每个交易日' : '定投'}</span>
                  {status(r) && <>{' '}<span className="muted nw">· {status(r)}</span></>}
                </td>
                <td className="num">{amt(r.amount, r.currency)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot><tr className="total"><td colSpan={2} className="wrap">一共 {b(p.total_base)}，还没还、没扣的</td><td className="num">{b(p.left_base)}</td></tr></tfoot>
        </table>
      )]
    }
    case 'transit': {
      const rows: Row[] = p.rows ?? []
      return ['在路上的汇款', rows.length === 0 ? empty('没有在路上的汇款，都到了') : (
        <table className="mini">
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="nw">{md(r.on_date)}</td>
                <td className="wrap">
                  <span className="nw">{accName(s, r.from_account)} →</span> <span className="nw">{accName(s, r.to_account)}</span>
                  {r.transit_overdue && <> <Tag kind="warn">超过 5 个工作日</Tag></>}
                </td>
                <td className="num">{amt(r.from_amount, r.from_currency)}</td>
              </tr>
            ))}
          </tbody>
          {rows.length > 1 && <tfoot><tr className="total"><td colSpan={2}>一共</td><td className="num">{b(p.total_base)}</td></tr></tfoot>}
        </table>
      )]
    }
    case 'accounts': {
      const rows: Row[] = p.rows ?? []
      const one = rows.length === 1 && !p.top
      const top = p.top
      return [one ? `${rows[0].name}现在有多少` : '账户现在有多少', (
        <>
          {top && (
            <dl className="draft-lines">
              <dt>净资产</dt><dd>{b(top.net_worth)}</dd>
              <dt>资产</dt><dd>{b(top.assets)}{Number(top.in_transit) ? <span className="muted">（含在路上的 {b(top.in_transit)}）</span> : null}</dd>
              <dt>负债</dt><dd>{b(top.debt)}</dd>
            </dl>
          )}
          {rows.length === 0 ? empty('这个账户里没有钱') : (
            <table className="mini">
              <tbody>
                {rows.map((r) => (
                  <tr key={r.account_id}>
                    <td className="wrap">
                      <span className="nw">{r.name}</span>
                      {r.updated_on && r.method === 'balance' && <div className="muted">{day(r.updated_on)} 填的加之后的流水</div>}
                      {r.stale && <> <Tag kind="warn">很久没填了</Tag></>}
                    </td>
                    <td className="num">
                      {(r.rows as Row[]).map((x) => <div key={x.currency} className="nw">{amt(x.value, x.currency)}</div>)}
                      {(r.rows as Row[]).some((x) => x.currency !== base) && Number(r.value_base) !== 0 && <div className="muted nw">≈ {b(r.value_base)}</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )]
    }
    case 'month': {
      const c: Row = p.components ?? {}
      const n = (k: string) => Number(c[k] ?? 0)
      const items: Row[] = p.income_items ?? []
      return [`${monthName(p.month)}的账${p.partial ? `（到 ${day(p.to)}）` : ''}`, (
        <dl className="draft-lines">
          <dt>收入</dt><dd>{b(n('income'))}{items.length > 0 && <span className="muted">（<Names items={items.map((i) => i.name)} />）</span>}</dd>
          <dt>花销</dt><dd>{b(-n('spend'))}</dd>
          <dt>投资涨跌</dt><dd>{signed(n('invest'), base, 0)}</dd>
          <dt>汇率涨跌</dt><dd>{signed(n('fx'), base, 0)}</dd>
          <dt>利息和费用</dt><dd>{signed(n('interest') + n('costs'), base, 0)}</dd>
          <dt>净资产</dt><dd>{signed(Number(p.change), base, 0)}<span className="muted">，{p.partial ? '现在' : '月底'} {b(p.net_end)}</span></dd>
        </dl>
      )]
    }
    default:
      return ['账本里的数', null]
  }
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
      toPayload = (v) => ({ ...p, row: { ...p.row, ...v, is_opening: false } })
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
      toPayload = (v) => ({ ...p, row: { ...p.row, ...v, from_account: null, from_currency: v.to_currency, from_amount: v.to_amount } })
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
        ...p,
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
      toPayload = (v) => ({ ...p, row: { ...p.row, ...v } })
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
    case 'trade':
      fields = [
        { key: 'account_id', label: '账户', type: 'select', numeric: true, options: accountOptions(s), required: true },
        { key: 'on_date', label: '日期', type: 'date', required: true },
        { key: 'side', label: '买还是卖', type: 'select', options: [['buy', '买了'], ['sell', '卖了']], required: true },
        { key: 'symbol', label: '代码', required: true, placeholder: '00700.HK' },
        { key: 'quantity', label: '几股', type: 'money', required: true },
        { key: 'amount', label: '金额', type: 'money', required: true,
          hint: '买的写一共付了多少（含佣金、印花税这些），卖的写扣完费用到手多少，照成交记录填',
          unit: { key: 'currency', label: '币种', type: 'currency', required: true } },
        { key: 'note', label: '备注', type: 'note' },
      ]
      initial = p.row
      toPayload = (v) => ({ ...p, row: { ...p.row, ...v } })
      break
    case 'arrive': {
      // 实际到账和原来记的一样的不写（存的时候照原来的）
      const i = d.info
      const fee: Row = (p.fees ?? [])[0] ?? {}
      fields = [
        { key: 'arrived_on', label: '到账日期', type: 'date', required: true },
        { key: 'to_amount', label: `实际到账（${curName(i.to_currency)}）`, type: 'money', required: true,
          hint: `原来记的 ${amt(i.to_amount, i.to_currency)}；中转行扣掉的直接少写` },
        { key: 'fee', label: '收款行扣了', type: 'money', hint: '到了以后收款行另外扣的；没有就空着',
          unit: { key: 'fee_currency', label: '币种', type: 'currency', required: true } },
      ]
      initial = { arrived_on: p.arrived_on, to_amount: p.to_amount ?? i.to_amount, fee: fee.amount, fee_currency: fee.currency ?? i.to_currency }
      toPayload = (v) => ({
        ...p, arrived_on: v.arrived_on,
        to_amount: v.to_amount == null || Number(v.to_amount) === Number(i.to_amount) ? null : v.to_amount,
        fees: v.fee ? [{ kind: '收款行', currency: v.fee_currency, amount: v.fee }] : [],
      })
      break
    }
    case 'dca_change':
      fields = p.action === 'amount'
        ? [{ key: 'amount', label: '每期改成', type: 'money', required: true }]
        : [{ key: 'from_date', label: p.action === 'resume' ? '从哪天起接着扣' : '从哪天起不扣', type: 'date', required: true }]
      initial = p
      toPayload = (v) => ({ ...p, ...v })
      break
    case 'close_account':
      fields = [{ key: 'closed_on', label: '哪天关的', type: 'date', required: true, hint: '从这天起不再算进资产，以前的记录还在' }]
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
