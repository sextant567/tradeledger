import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { api } from './api'

// 挑模型的下拉要的（/api/chat/models，设置页的 llm 里也有）：接口地址和 key 填好了没有、默认模型、那个接口取到的模型
// （服务一天取一次）、没取到的原因
export type Models = {
  ready: boolean; default: string | null; models: string[]; fetched_at: string | null; tried_at: string | null; error: string | null
}

export function useModels() {
  const [models, setModels] = useState<Models | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  // 打开页面取一次，点开下拉再取一次（设置页上刚填了、换了 key 的不用刷新页面）。打开页面就没读到的（服务正在重启之类）
  // 不放下拉，发的时候会说哪里不对；点开时没读到的，原因写在下拉底下
  const load = useCallback((first: boolean) => {
    api<Models>('GET', '/api/chat/models').then((m) => {
      setModels(m)
      setProblem(null)
    }, (e) => (first ? setModels(null) : setProblem(e.message)))
  }, [])
  useEffect(() => { load(true) }, [load])
  const reload = useCallback(() => load(false), [load])
  return { models, problem, reload }
}

// 挑模型照 ChatGPT、Gemini 的样子：点开弹一张圆角卡片（对话页往上弹、靠右，设置页往下弹、靠左），一行一个模型、
// 现在用的打勾，对话页上默认模型后面淡淡写「默认」；多过一屏（千问云有几十个）上面有个搜的框。
// 上下键挑、回车选、Esc 收起，点外面也收起
const SEARCH_FROM = 13
const bare = (t: string) => t.toLowerCase().replace(/[^a-z0-9]/g, '') // 搜的时候不管大小写、横杠和点：glm5 搜得到 glm-5.3

export function ModelPick({ models, current, problem, reload, pick, done, down, markDefault }: {
  models: Models; current: string | null; problem?: string | null; reload?: () => void; pick: (model: string) => void
  done?: () => void; down?: boolean; markDefault?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [hi, setHi] = useState(0)
  const wrap = useRef<HTMLDivElement>(null)
  const btn = useRef<HTMLButtonElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const id = useId()
  // 取到的列表里没有现在用的、默认的（换了接口地址、还没取到列表），照样列在最上面
  const all = [...new Set([current, models.default].filter((m): m is string => !!m && !models.models.includes(m)))]
    .concat(models.models)
  const many = all.length >= SEARCH_FROM
  const hits = q.trim() ? all.filter((m) => bare(q) !== '' && bare(m).includes(bare(q))) : all
  const notes = models.error ? [models.error + (models.fetched_at ? '，列的是上次取到的' : '')] : []
  if (problem) notes.push(problem)

  function show() {
    reload?.()
    setQ('')
    setHi(Math.max(0, all.findIndex((m) => m === current)))
    setOpen(true)
  }
  function hide() {
    setOpen(false)
    btn.current?.focus()
  }
  function choose(m: string) {
    setOpen(false)
    if (m !== current) pick(m)
    done?.()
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
    <div className={'model' + (down ? ' down' : '')} ref={wrap}
      onBlur={(e) => { if (e.relatedTarget && !wrap.current?.contains(e.relatedTarget)) setOpen(false) }}>
      <button ref={btn} type="button" className="model-pick" title="换模型" aria-haspopup="listbox" aria-expanded={open}
        onClick={() => (open ? hide() : show())}
        onKeyDown={(e) => {
          if (open || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return
          e.preventDefault()
          show()
        }}>
        <span>{current ?? '挑一个模型'}</span>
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
            {hits.map((m, n) => (
              <div key={m} id={`${id}-${n}`} role="option" aria-selected={m === current}
                className={'model-item' + (n === hi ? ' hi' : '')}
                onMouseDown={(e) => e.preventDefault()} onMouseMove={() => setHi(n)} onClick={() => choose(m)}>
                <span className="name">{m}</span>
                {markDefault && m === models.default && <span className="from">默认</span>}
                {m === current && (
                  <svg className="tick" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="M3.5 8.5 6.5 11.5 12.5 4.5" />
                  </svg>
                )}
              </div>
            ))}
          </div>
          {hits.length === 0 && <div className="model-none">{all.length ? '没有叫这个的模型' : '还没取到模型列表'}</div>}
          {notes.length > 0 && <div className="model-note">{notes.join('；')}</div>}
        </div>
      )}
    </div>
  )
}
