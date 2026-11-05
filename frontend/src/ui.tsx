import { Component, Fragment, ReactNode, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from './api'
import { ACCOUNT_KIND, CURRENCIES, curName, REGION } from './fmt'
import { IconClose, IconInfo } from './icons'

// 里面画不出来时只在这一块写报错，外面的导航还能点，不白屏；resetKeys 里有一项变了（换了页签、数据到了）再试一次
export class ErrorBoundary extends Component<{ resetKeys: unknown[]; children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) { return { error } }
  componentDidUpdate(prev: { resetKeys: unknown[] }) {
    if (this.state.error && this.props.resetKeys.some((key, i) => key !== prev.resetKeys[i])) this.setState({ error: null })
  }
  render() {
    return this.state.error ? <div className="error">这里显示不出来：{this.state.error.message}</div> : this.props.children
  }
}

// 一个小 ⓘ：怎么算的、口径这些写在这里，指到（手机上点一下）才出来，不占页面。
// 弹出来的框直接挂在 body 上、用 fixed 定位贴着窗口算位置，不被表的横向滚动框裁掉，也不把页面撑出横向滚动；页面一滚就收起
export function Info({ children }: { children: ReactNode }) {
  const [at, setAt] = useState<{ left: number; top: number } | null>(null)
  const btn = useRef<HTMLButtonElement>(null)
  const pop = useRef<HTMLDivElement>(null)
  const show = () => {
    const r = btn.current!.getBoundingClientRect()
    setAt({ left: r.left - 8, top: r.bottom + 8 })
  }
  const hide = () => setAt(null)
  // 量出框的大小以后再往窗口里挪：右边放不下往左，下面放不下翻到按钮上面
  useLayoutEffect(() => {
    if (!at || !pop.current || !btn.current) return
    const p = pop.current.getBoundingClientRect()
    const r = btn.current.getBoundingClientRect()
    const left = Math.max(12, Math.min(at.left, window.innerWidth - p.width - 12))
    const top = at.top + p.height > window.innerHeight - 8 ? Math.max(8, r.top - p.height - 8) : at.top
    if (left !== at.left || top !== at.top) setAt({ left, top })
  }, [at])
  useEffect(() => {
    if (!at) return
    window.addEventListener('scroll', hide, true)
    window.addEventListener('resize', hide)
    return () => {
      window.removeEventListener('scroll', hide, true)
      window.removeEventListener('resize', hide)
    }
  }, [at])
  return (
    <>
      <button ref={btn} type="button" className="info-btn" aria-label="怎么算的" aria-expanded={!!at}
        onPointerEnter={(e) => e.pointerType === 'mouse' && show()} onPointerLeave={(e) => e.pointerType === 'mouse' && hide()}
        onFocus={show} onBlur={hide} onClick={(e) => { e.stopPropagation(); if (!at) show() }}>
        <IconInfo />
      </button>
      {at && createPortal(<div ref={pop} className="info-pop" role="tooltip" style={at}>{children}</div>, document.body)}
    </>
  )
}

export function Dialog(props: { title: string; wide?: boolean; onClose: () => void; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && props.onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [props.onClose])
  // 打开就能打字：先找标了 data-autofocus 的，没有就是第一个输入框（挑机构的框一聚焦就展开清单，跳过）
  useEffect(() => {
    const all = [...(box.current?.querySelectorAll<HTMLElement>('input, select, textarea') ?? [])]
      .filter((el) => !el.closest('.picker') && !el.classList.contains('native') && !(el as HTMLInputElement).disabled && (el as HTMLInputElement).type !== 'checkbox')
    ;(all.find((el) => el.dataset.autofocus !== undefined) ?? all[0])?.focus()
  }, [])
  return (
    <div className="overlay">
      <div className={'dialog' + (props.wide ? ' wide' : '')} role="dialog" aria-label={props.title} ref={box}>
        <h3>{props.title}</h3>
        <button type="button" className="icon-btn close" aria-label="关" onClick={props.onClose}><IconClose /></button>
        {props.children}
      </div>
    </div>
  )
}

export type Vals = Record<string, any>
export type Field = {
  key: string
  label: string
  // secret：key 这类，打的字显示成圆点（截图也看不到）
  type?: 'text' | 'money' | 'int' | 'date' | 'select' | 'cards' | 'check' | 'note' | 'currency' | 'fees' | 'institution' | 'secret'
  options?: [string | number, string][]
  // cards：几个选项摊开成卡片，每张下面一行说明（按选项的值找）
  notes?: Record<string, string>
  numeric?: boolean
  required?: boolean
  hint?: string
  full?: boolean
  show?: (v: Vals) => boolean
  placeholder?: string
  // 文字框下拉里给的几个（以前填过的名目），也能自己写
  suggest?: string[]
  // 挑了一个以后跟着改别的项（挑了机构，名称、地区、类型、记法跟着填）；vals 是改之前的
  fill?: (picked: any, vals: Vals) => Vals
  // 金额前面挑币种：币种那一项放在这里，和金额拼成一个框，存的时候还是两项
  unit?: Field
}

const withUnits = (fields: Field[]) => fields.flatMap((f) => (f.unit ? [f, f.unit] : [f]))

function toInput(f: Field, v: any): any {
  if (f.type === 'check') return !!v
  if (f.type === 'fees') return Array.isArray(v) ? v.map((x) => ({ kind: x.kind, currency: x.currency, amount: String(x.amount) })) : []
  return v === null || v === undefined ? '' : String(v)
}

function fromInput(f: Field, v: any): any {
  switch (f.type) {
    case 'check':
      return !!v
    case 'fees':
      return (v as any[]).filter((x) => String(x.amount).trim() !== '').map((x) => ({
        kind: x.kind || '其他', currency: (x.currency || 'CNY').toUpperCase(), amount: String(x.amount).replace(/,/g, '').trim(),
      }))
    case 'money':
      return v === '' ? null : String(v).replace(/,/g, '').trim()
    case 'int':
      return v === '' ? null : parseInt(v, 10)
    case 'currency':
      return v === '' ? null : String(v).trim().toUpperCase()
    case 'select':
      return v === '' ? null : f.numeric ? Number(v) : v
    default:
      return v === '' ? null : v
  }
}

export function FormDialog(props: {
  title: string
  fields: Field[]
  initial?: Vals | null
  fixed?: Vals
  submitLabel?: string
  onSubmit: (data: Vals) => Promise<unknown>
  onClose: () => void
  onDone?: () => void
  extra?: ReactNode
  side?: ReactNode // 底部按钮那一行的左边（「删掉这一条」）
}) {
  const [vals, setVals] = useState<Vals>(() => {
    const o: Vals = {}
    for (const f of withUnits(props.fields)) o[f.key] = toInput(f, props.initial?.[f.key])
    return o
  })
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const set = (f: Field, v: any, picked?: any) =>
    setVals((s) => ({ ...s, [f.key]: v, ...(f.fill && picked ? f.fill(picked, s) : {}) }))

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    const data: Vals = { ...props.fixed }
    for (const f of withUnits(props.fields)) {
      const shown = !f.show || f.show(vals)
      data[f.key] = shown ? fromInput(f, vals[f.key]) : f.type === 'check' ? false : f.type === 'fees' ? [] : null
    }
    setBusy(true)
    setErr(null)
    try {
      await props.onSubmit(data)
      props.onDone?.()
      props.onClose()
    } catch (x: any) {
      setErr(x.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title={props.title} onClose={props.onClose} wide={props.fields.some((f) => f.type === 'fees')}>
      <form className="form" onSubmit={submit}>
        {props.fields.map((f) => (!f.show || f.show(vals) ? (
          <Input key={f.key} f={f} v={vals[f.key]} set={(v, picked) => set(f, v, picked)}
            unit={f.unit && { v: vals[f.unit.key], set: (v) => set(f.unit!, v) }} />
        ) : null))}
        {props.extra && <div className="full">{props.extra}</div>}
        {err && <div className="error full">{err}</div>}
        <div className="actions full">
          {props.side && <span className="left">{props.side}</span>}
          <button type="button" className="btn" onClick={props.onClose}>取消</button>
          <button type="submit" className="btn primary" disabled={busy}>{props.submitLabel ?? '存'}</button>
        </div>
      </form>
    </Dialog>
  )
}

function Input({ f, v, set, unit }: { f: Field; v: any; set: (v: any, picked?: any) => void; unit?: { v: string; set: (v: string) => void } }) {
  const label = f.label + (f.required ? '' : '')
  const wrap = (el: ReactNode) => (
    <label className={(f.full || f.type === 'note' || f.type === 'fees' ? 'full' : '') + (f.type === 'check' ? ' check' : '')}>
      {f.type !== 'check' && <span>{label}</span>}
      {el}
      {f.type === 'check' && <span>{label}</span>}
      {f.hint && <span className="hint">{f.hint}</span>}
    </label>
  )
  switch (f.type) {
    case 'select':
      return wrap(
        <select value={v} onChange={(e) => set(e.target.value)} required={f.required}>
          {!f.required && !f.options?.some(([val]) => val === '') && <option value="">—</option>}
          {f.options?.map(([val, lab]) => <option key={String(val)} value={String(val)}>{lab}</option>)}
        </select>,
      )
    // 一张卡片一个 label，外面不能再套 label
    case 'cards':
      return (
        <div className="field full" role="radiogroup" aria-label={f.label}>
          <span>{label}</span>
          <div className="cards">
            {f.options?.map(([val, lab]) => (
              <label key={String(val)} className={v === String(val) ? 'on' : ''}>
                <input type="radio" name={f.key} value={String(val)} checked={v === String(val)} onChange={() => set(String(val))} required={f.required} />
                <b>{lab}</b>
                {f.notes?.[String(val)] && <small>{f.notes[String(val)]}</small>}
              </label>
            ))}
          </div>
          {f.hint && <span className="hint">{f.hint}</span>}
        </div>
      )
    case 'check':
      return wrap(<input type="checkbox" checked={!!v} onChange={(e) => set(e.target.checked)} />)
    case 'date':
      return wrap(<DateInput value={v} onChange={set} required={f.required} />)
    case 'note':
      return wrap(<textarea value={v} onChange={(e) => set(e.target.value)} placeholder={f.placeholder} />)
    case 'currency':
      return wrap(<CurrencySelect v={v} set={set} required={f.required} />)
    case 'fees':
      return wrap(<Fees v={v} set={set} />)
    case 'institution':
      return wrap(<InstitutionPicker v={v} set={set} />)
    case 'secret':
      return wrap(<input type="password" value={v} onChange={(e) => set(e.target.value)} placeholder={f.placeholder}
        autoComplete="off" spellCheck={false} />)
    case 'money':
    case 'int': {
      const box = <input inputMode="decimal" value={v} onChange={(e) => set(e.target.value)} required={f.required} placeholder={f.placeholder}
        aria-label={unit ? f.label : undefined} />
      return wrap(unit ? <span className="amount"><CurrencySelect v={unit.v} set={unit.set} required={f.unit?.required} />{box}</span> : box)
    }
    default: {
      const list = f.suggest?.length ? `suggest-${f.key}` : undefined
      return wrap(
        <>
          <input value={v} onChange={(e) => set(e.target.value)} required={f.required} placeholder={f.placeholder} list={list} />
          {list && <datalist id={list}>{f.suggest!.map((x) => <option key={x} value={x} />)}</datalist>}
        </>,
      )
    }
  }
}

const FEE_KINDS = ['汇出行', '电报费', '中转行', '收款行', '其他']

function Fees({ v, set }: { v: any[]; set: (v: any[]) => void }) {
  const upd = (i: number, k: string, x: string) => set(v.map((r, j) => (j === i ? { ...r, [k]: x } : r)))
  return (
    <div className="fees">
      {v.map((r, i) => (
        <div className="row" key={i}>
          <select value={r.kind} onChange={(e) => upd(i, 'kind', e.target.value)}>
            {FEE_KINDS.map((k) => <option key={k}>{k}</option>)}
          </select>
          <CurrencySelect className="inline" v={r.currency} set={(c) => upd(i, 'currency', c)} required />
          <input className="inline" inputMode="decimal" value={r.amount} onChange={(e) => upd(i, 'amount', e.target.value)} placeholder="金额" />
          <button type="button" className="btn small" onClick={() => set(v.filter((_, j) => j !== i))}>去掉</button>
        </div>
      ))}
      <div>
        <button type="button" className="btn small" onClick={() => set([...v, { kind: '汇出行', currency: 'CNY', amount: '' }])}>加一项费用</button>
        <span className="hint"> 另外付的才填；从金额里直接扣掉的不用填，付出和到账同币种时差额自己算出来</span>
      </div>
    </div>
  )
}

// 币种：常用的几种挑一个，写中文名（存的还是 CNY 这种）；库里已经有、清单里没有的也放进去，不会因为打开改一下就变了
export function CurrencySelect({ v, set, required, className }: { v: string; set: (v: string) => void; required?: boolean; className?: string }) {
  const list = v && !CURRENCIES.includes(v) ? [v, ...CURRENCIES] : CURRENCIES
  return (
    <select className={className} value={v} onChange={(e) => set(e.target.value)} required={required} aria-label="币种">
      {(!required || !v) && <option value="">—</option>}
      {list.map((c) => <option key={c} value={c}>{curName(c)}</option>)}
    </select>
  )
}

// 2026-10-25、2026/10/25、2026.10.25、20261025 都认，写回 2026-10-25；没有这一天的（02-30）不认
function parseDate(t: string): string | null {
  const m = t.trim().match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$/) ?? t.trim().match(/^(\d{4})(\d{2})(\d{2})$/)
  if (!m) return null
  const [y, mo, d] = m.slice(1).map(Number)
  const day = new Date(Date.UTC(y, mo - 1, d))
  return day.getUTCFullYear() === y && day.getUTCMonth() === mo - 1 && day.getUTCDate() === d ? day.toISOString().slice(0, 10) : null
}

// 日期框：按 2026-10-25 写，和页面上别的日期一个写法（浏览器自带的跟着系统语言变成 10/25/2026）；
// 右边的日历图标弹出浏览器自带的挑日期。没写完、写错的不往外报，框标红，存不了
export function DateInput({ value, onChange, required }: { value: string; onChange: (v: string) => void; required?: boolean }) {
  const [text, setText] = useState(value)
  const sent = useRef(value) // 最后报出去的；外面改了值（比如挑了别的）才跟着换
  const box = useRef<HTMLInputElement>(null)
  const native = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (value !== sent.current) {
      sent.current = value
      setText(value)
      box.current?.setCustomValidity('')
    }
  }, [value])
  function put(t: string) {
    setText(t)
    const d = parseDate(t)
    box.current?.setCustomValidity(t.trim() && !d ? '写成 2026-10-25 这样' : '')
    if (d || !t.trim()) {
      sent.current = d ?? ''
      onChange(d ?? '')
    }
  }
  function pick() {
    try {
      native.current?.showPicker()
    } catch {
      box.current?.focus()
    }
  }
  return (
    <span className="date-in">
      <input ref={box} value={text} inputMode="numeric" placeholder="年-月-日" required={required}
        onChange={(e) => put(e.target.value)} onBlur={() => { const d = parseDate(text); if (d && d !== text) setText(d) }} />
      <button type="button" className="cal" tabIndex={-1} title="挑日期" aria-label="挑日期" onClick={pick}>
        <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round">
          <rect x="2" y="3" width="12" height="11" rx="2" /><path d="M2 6.5h12M5.5 1.5v3M10.5 1.5v3" />
        </svg>
      </button>
      <input ref={native} type="date" className="native" tabIndex={-1} aria-hidden value={parseDate(text) ?? ''}
        onChange={(e) => e.target.value && put(e.target.value)} />
    </span>
  )
}

// 常用机构清单（tradeledger/institutions.py，写在代码里，不在库里）：打开页面以后只取一次
export type Institution = {
  id: string; short: string; name: string; en: string; region: string; kind: string; method: string
  currencies: string[]; aliases: string[]; place: string | null
  pinyin: string[] // 叫法、全称、别名的拼音：一个字一段、空格隔开，多音字 / 隔开
}
let instCache: Institution[] | null = null
let instLoading: Promise<Institution[]> | null = null

export function useInstitutions(): Institution[] {
  const [list, setList] = useState<Institution[]>(instCache ?? [])
  useEffect(() => {
    if (instCache) return
    instLoading ??= api<Institution[]>('GET', '/api/institutions').then((x) => (instCache = x))
    instLoading.then(setList).catch(() => { instLoading = null })
  }, [])
  return list
}

export const institution = (id: string | null | undefined) => (id && instCache?.find((i) => i.id === id)) || null

export const instPlace = (i: Institution) => REGION[i.region] + (i.place ? ` · ${i.place}` : '')

// 拼音：每个字写全拼、首字母或者前几个字母都行（nanfang、nf、nanf 都对上南方），从哪个字开始都行。
// main：多音字只认第一种读法（最常用的那种）
function pinyinHit(py: string, k: string, main: boolean): boolean {
  const syl = py.split(' ').map((x) => (main ? [x.split('/')[0]] : x.split('/')))
  const go = (i: number, j: number): boolean => j === k.length || (i < syl.length && syl[i].some((r) => {
    for (let n = 0; n < r.length && r[n] === k[j + n]; n++) if (go(i + 1, j + n + 1)) return true
    return false
  }))
  return syl.some((_, i) => go(i, 0))
}

// 一个词对上了几成，越小越前，对不上 -1：叫法、全称开头 0；中文名里有、英文或别名的一个词开头、代号开头 1；
// 拼音 2，多音字别的读法 3；英文、代号半中间凑上的 4（nf 对上 Tianfeng 排在南方后面）；地区、类型（香港、券商）5
function termScore(i: Institution, k: string): number {
  const names = [i.short, i.name].map((s) => s.toLowerCase())
  const others = [i.en, ...i.aliases].map((s) => s.toLowerCase())
  if (names.some((s) => s.startsWith(k))) return 0
  if (names.some((s) => s.includes(k)) || i.id.startsWith(k)
    || others.some((s) => s.startsWith(k) || s.split(/[^a-z0-9]+/).some((w) => w.startsWith(k)))) return 1
  if (/^[a-z]+$/.test(k)) {
    if (i.pinyin.some((p) => pinyinHit(p, k, true))) return 2
    if (i.pinyin.some((p) => pinyinHit(p, k, false))) return 3
  }
  if (others.some((s) => s.includes(k)) || i.id.includes(k)) return 4
  if ([REGION[i.region], i.place ?? '', ACCOUNT_KIND[i.kind]].some((s) => s.includes(k))) return 5
  return -1
}

// 空格隔开几个词的，每个都要对上（「汇丰 新加坡」「香港 券商」）；对得好的排前面，一样的按清单的顺序（按地区、类型排好的）。
// 输入法拼字时框里是 nan'fang 这样的，引号去掉照样按拼音搜
function searchInstitutions(list: Institution[], q: string): Institution[] {
  const words = q.toLowerCase().replace(/['’]/g, '').split(/\s+/).filter(Boolean)
  if (!words.length) return list
  const scored = list.map((i) => {
    const s = words.map((k) => termScore(i, k))
    return [s.includes(-1) ? -1 : s.reduce((a, b) => a + b, 0), i] as const
  })
  return scored.filter(([s]) => s >= 0).sort((a, b) => a[0] - b[0]).map(([, i]) => i)
}

// 挑机构：点进框里是整张清单，打字按叫法、全称、英文、别名搜；上下键挑、回车选、Esc 收起。挑完框就失焦，再点进去从空的搜起
function InstitutionPicker({ v, set }: { v: string; set: (v: any, picked?: any) => void }) {
  const list = useInstitutions()
  const cur = list.find((i) => i.id === v)
  const label = cur ? `${cur.name}（${instPlace(cur)}）` : ''
  const [q, setQ] = useState<string | null>(null) // null：不在框里，框里写挑好的那个
  const [open, setOpen] = useState(false)
  const [hi, setHi] = useState(0)
  const input = useRef<HTMLInputElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const hits = open && q !== null ? searchInstitutions(list, q) : []
  useEffect(() => {
    box.current?.querySelector('.item.on')?.scrollIntoView({ block: 'nearest' })
  }, [hi, q, open])
  function search(text: string) {
    setQ(text)
    setOpen(true)
    setHi(0)
  }
  function pick(i: Institution) {
    set(i.id, i)
    input.current?.blur()
  }
  function onKey(e: React.KeyboardEvent) {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return // 输入法还在拼字：回车、上下键是给输入法的，不是挑机构
    if (!open) {
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        search(q ?? '')
      }
      return
    }
    if (e.key === 'ArrowDown') setHi((h) => Math.min(h + 1, hits.length - 1))
    else if (e.key === 'ArrowUp') setHi((h) => Math.max(h - 1, 0))
    else if (e.key === 'Enter' && hits[hi]) pick(hits[hi])
    else if (e.key === 'Escape') setOpen(false)
    else return
    e.preventDefault()
    e.stopPropagation() // Esc 只收起清单，不关对话框
  }
  return (
    <div className="picker">
      <input ref={input} value={q ?? label} placeholder={label || '搜：招行、HSBC、nanfang、zsyh……中文、英文、拼音、首字母都行'}
        onFocus={() => search('')} onBlur={() => { setQ(null); setOpen(false) }}
        onClick={() => !open && search(q ?? '')} onChange={(e) => search(e.target.value)} onKeyDown={onKey} />
      {cur && <button type="button" className="btn" onClick={() => set('')}>不挑</button>}
      {open && (
        <div className="picker-list" ref={box}>
          {hits.length === 0 ? <div className="muted">清单里没有，不挑，自己填名称</div> : hits.map((i, n) => (
            <div key={i.id} className={'item' + (n === hi ? ' on' : '')}
              onMouseDown={(e) => { e.preventDefault(); pick(i) }} onMouseEnter={() => setHi(n)}>
              <span>{i.name}</span>
              <span className="muted">{i.en !== i.name ? i.en : ''}</span>
              <span className="tag">{instPlace(i)} · {ACCOUNT_KIND[i.kind]}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export function ConfirmDialog(props: { title: string; text: ReactNode; okLabel?: string; onOk: () => Promise<unknown>; onClose: () => void; onDone?: () => void }) {
  const [err, setErr] = useState<string | null>(null)
  return (
    <Dialog title={props.title} onClose={props.onClose}>
      <div>{props.text}</div>
      {err && <div className="error">{err}</div>}
      <div className="actions">
        <button className="btn" onClick={props.onClose}>取消</button>
        <button className="btn primary" onClick={async () => {
          try {
            await props.onOk()
            props.onDone?.()
            props.onClose()
          } catch (x: any) {
            setErr(x.message)
          }
        }}>{props.okLabel ?? '确定'}</button>
      </div>
    </Dialog>
  )
}

// solo：格子里只有这一个标签，前面没有字，不留左边的空
export function Tag(props: { kind?: 'red' | 'warn' | 'good'; solo?: boolean; children: ReactNode }) {
  return <span className={'tag' + (props.kind ? ' ' + props.kind : '') + (props.solo ? ' solo' : '')}>{props.children}</span>
}

// 弹出对话框的小工具：const [dlg, open] = useDialog(); open(<FormDialog .../>)
export function useDialog(): [ReactNode, (el: ReactNode | null) => void] {
  const [el, setEl] = useState<ReactNode | null>(null)
  return [el, setEl]
}

// 一串名字用顿号连起来：每个名字不拆开（不会「嘉」在上一行、「信」在下一行），只在两个名字之间折行
export function Names({ items }: { items: string[] }) {
  return <>{items.map((n, i) => <Fragment key={i}>{i > 0 && '、'}<span className="nw">{n}</span></Fragment>)}</>
}
