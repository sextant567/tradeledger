import { Component, Fragment, ReactNode, useEffect, useId, useRef, useState } from 'react'
import { Autocomplete, Checkbox, Chip, Combobox, Group, InputBase, Modal, Popover, Select, Textarea, TextInput, Tooltip, useCombobox } from '@mantine/core'
import { DateInput as MantineDateInput } from '@mantine/dates'
import { api } from './api'
import { ACCOUNT_KIND, ACCOUNT_TAGS, CURRENCIES, curName, REGION, TAG_GROUPS, TAG_STATUS } from './fmt'
import { IconClose, IconInfo, IconMore } from './icons'

// 里面画不出来时只在这一块写报错，外面的导航还能点，不白屏；resetKeys 里有一项变了（换了页签、数据到了）再试一次
export class ErrorBoundary extends Component<{ resetKeys: unknown[]; children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) { return { error } }
  componentDidUpdate(prev: { resetKeys: unknown[] }) {
    if (this.state.error && this.props.resetKeys.some((key, i) => key !== prev.resetKeys[i])) this.setState({ error: null })
  }
  render() {
    return this.state.error ? <div className="error">无法显示：{this.state.error.message}</div> : this.props.children
  }
}

// 一个小 ⓘ：怎么算的、口径这些写在这里，指到（手机上点一下）才出来，不占页面
export function Info({ children }: { children: ReactNode }) {
  return (
    <Tooltip label={children} multiline offset={8} position="bottom-start" events={{ hover: true, focus: true, touch: true }} classNames={{ tooltip: 'info-pop' }}>
      <button type="button" className="info-btn" aria-label="说明" onClick={(e) => e.stopPropagation()}><IconInfo /></button>
    </Tooltip>
  )
}

// 打开就能打字：先找标了 data-autofocus 的，没有就是第一个输入框（挑机构的框、日期框一聚焦就展开，跳过）；一个都没有落在关闭按钮上
function Autofocus() {
  const mark = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const box = mark.current?.closest('.mantine-Modal-content')
    if (!box) return
    const all = [...box.querySelectorAll<HTMLInputElement>('input:not([type="hidden"]), textarea')]
      .filter((el) => !el.closest('.picker, .date-in') && !el.disabled && el.type !== 'checkbox' && el.type !== 'radio')
    const target = box.querySelector('[data-autofocus]') ?? all[0] ?? box.querySelector('.mantine-Modal-close')
    target?.setAttribute('data-autofocus', '')
  }, [])
  return <span ref={mark} hidden />
}

export function Dialog(props: { title: string; wide?: boolean; onClose: () => void; children: ReactNode }) {
  return (
    <Modal opened onClose={props.onClose} title={props.title} size={props.wide ? 880 : 560} yOffset="7vh" xOffset={16} transitionProps={{ duration: 0 }} zIndex={200}
      classNames={{ content: 'dialog' }} closeButtonProps={{ 'aria-label': '关闭' }} overlayProps={{ backgroundOpacity: 1, color: 'var(--overlay)', blur: 3 }}>
      <Autofocus />
      {props.children}
    </Modal>
  )
}

export type Vals = Record<string, any>
export type Field = {
  key: string
  label: string
  // secret：key 这类，打的字显示成圆点（截图也看不到）
  // tags：账户的标签，状态单选、用途多选
  type?: 'text' | 'money' | 'int' | 'date' | 'select' | 'cards' | 'check' | 'note' | 'currency' | 'fees' | 'institution' | 'secret' | 'tags'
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

// 账户状态里的「一般」：哪个状态都不打，不存
const NORMAL = 'normal'

const withUnits = (fields: Field[]) => fields.flatMap((f) => (f.unit ? [f, f.unit] : [f]))

function toInput(f: Field, v: any): any {
  if (f.type === 'check') return !!v
  if (f.type === 'tags') return Array.isArray(v) ? v : []
  if (f.type === 'fees') return Array.isArray(v) ? v.map((x) => ({ kind: x.kind, currency: x.currency, amount: String(x.amount) })) : []
  return v === null || v === undefined ? '' : String(v)
}

function fromInput(f: Field, v: any): any {
  switch (f.type) {
    case 'check':
      return !!v
    case 'tags':
      return v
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
    // 下拉是只读的框，浏览器不管它的必填，这里拦
    const missing = withUnits(props.fields).find((f) => f.required && (f.type === 'select' || f.type === 'currency') && (!f.show || f.show(vals)) && vals[f.key] === ''
      && !f.options?.some(([value]) => String(value) === ''))
    if (missing) {
      setErr(`请选择「${missing.label}」`)
      return
    }
    const data: Vals = { ...props.fixed }
    for (const f of withUnits(props.fields)) {
      const shown = !f.show || f.show(vals)
      data[f.key] = shown ? fromInput(f, vals[f.key]) : f.type === 'check' ? false : f.type === 'fees' || f.type === 'tags' ? [] : null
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
          <button type="submit" className="btn primary" disabled={busy}>{props.submitLabel ?? '保存'}</button>
        </div>
      </form>
    </Dialog>
  )
}

// 下拉：[值, 写什么]。值是空字符串的选项（「外面」「—」）Mantine 不认，换成一个记号；required 的没有「—」。
// 只读的框，浏览器不管 required，表单提交时自己查（FormDialog）
const EMPTY = '\u0000empty'
export function Pick({ value, options, onChange, required, size, className, id, label, autofocus }: {
  value: string; options: [string | number, string][]; onChange: (v: string) => void; required?: boolean
  size?: 'xs' | 'sm'; className?: string; id?: string; label?: string; autofocus?: boolean
}) {
  const known = options.some(([v]) => String(v) === '')
  const data = [...(!required && !known ? [{ value: EMPTY, label: '—' }] : []), ...options.map(([v, text]) => ({ value: String(v) === '' ? EMPTY : String(v), label: text }))]
  return (
    <Select id={id} className={className} size={size} aria-label={label} data={data} allowDeselect={false} withCheckIcon={false} placeholder="—" required={required}
      value={value === '' ? (data.some((x) => x.value === EMPTY) ? EMPTY : null) : value} onChange={(v) => onChange(v === EMPTY || v === null ? '' : v)}
      data-autofocus={autofocus ? '' : undefined} maxDropdownHeight={280} />
  )
}

function Input({ f, v, set, unit }: { f: Field; v: any; set: (v: any, picked?: any) => void; unit?: { v: string; set: (v: string) => void } }) {
  const id = useId()
  const wrap = (el: ReactNode) => (
    <div className={'field' + (f.full || f.type === 'note' || f.type === 'fees' ? ' full' : '')}>
      <label htmlFor={id}>{f.label}</label>
      {el}
      {f.hint && <span className="hint">{f.hint}</span>}
    </div>
  )
  switch (f.type) {
    case 'select':
      return wrap(<Pick id={id} value={v} options={f.options ?? []} onChange={set} required={f.required} />)
    // 一张卡片一个 label，外面不能再套 label
    case 'cards':
      return (
        <div className="field full" role="radiogroup" aria-label={f.label}>
          <span>{f.label}</span>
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
    case 'tags': {
      // 状态一排单选（常用、一般、归档、待销户；一般就是哪个都不打），用途一排多选；只写名字。存的时候按清单的先后
      const state: string = v.find((k: string) => TAG_STATUS.includes(k)) ?? NORMAL
      const uses: string[] = v.filter((k: string) => !TAG_STATUS.includes(k))
      const put = (st: string, u: string[]) => set(ACCOUNT_TAGS.map((t) => t[0]).filter((k) => k === st || u.includes(k)))
      const states: [string, string][] = ACCOUNT_TAGS.filter((t) => t[2] === 'state').map(([k, n]) => [k, n])
      states.splice(1, 0, [NORMAL, '一般'])
      const group = Object.fromEntries(TAG_GROUPS)
      return (
        <div className="field full" role="group" aria-label={f.label}>
          <span>{f.label}</span>
          <div className="tag-pick">
            <span>{group.state}</span>
            <Chip.Group value={state} onChange={(st) => put(st, uses)}>
              <Group gap={6}>{states.map(([k, n]) => <Chip key={k} size="xs" value={k}>{n}</Chip>)}</Group>
            </Chip.Group>
            <span>{group.use}</span>
            <Chip.Group multiple value={uses} onChange={(u) => put(state, u)}>
              <Group gap={6}>{ACCOUNT_TAGS.filter((t) => t[2] === 'use').map(([k, n]) => <Chip key={k} size="xs" value={k}>{n}</Chip>)}</Group>
            </Chip.Group>
          </div>
          {f.hint && <span className="hint">{f.hint}</span>}
        </div>
      )
    }
    case 'check':
      return (
        <div className={'check' + (f.full ? ' full' : '')}>
          <Checkbox size="xs" label={f.label} checked={!!v} onChange={(e) => set(e.currentTarget.checked)} />
          {f.hint && <span className="hint">{f.hint}</span>}
        </div>
      )
    case 'date':
      return wrap(<DateInput id={id} value={v} onChange={set} required={f.required} />)
    case 'note':
      return wrap(<Textarea id={id} autosize minRows={3} maxRows={8} value={v} onChange={(e) => set(e.currentTarget.value)} placeholder={f.placeholder} />)
    case 'currency':
      return wrap(<CurrencySelect id={id} v={v} set={set} required={f.required} />)
    case 'fees':
      return wrap(<Fees v={v} set={set} />)
    case 'institution':
      return wrap(<InstitutionPicker id={id} v={v} set={set} />)
    case 'secret':
      return wrap(<TextInput id={id} type="password" value={v} onChange={(e) => set(e.currentTarget.value)} placeholder={f.placeholder}
        autoComplete="off" spellCheck={false} />)
    case 'money':
    case 'int': {
      const box = <TextInput id={id} inputMode="decimal" className="number-in" value={v} onChange={(e) => set(e.currentTarget.value)} required={f.required} placeholder={f.placeholder}
        aria-label={unit ? f.label : undefined} />
      return wrap(unit ? <div className="amount"><CurrencySelect v={unit.v} set={unit.set} required={f.unit?.required} />{box}</div> : box)
    }
    default:
      return wrap(f.suggest?.length
        ? <Autocomplete id={id} value={v} onChange={set} required={f.required} placeholder={f.placeholder} data={[...new Set(f.suggest)]} />
        : <TextInput id={id} value={v} onChange={(e) => set(e.currentTarget.value)} required={f.required} placeholder={f.placeholder} />)
  }
}

const FEE_KINDS = ['汇出行', '电报费', '中转行', '收款行', '其他']

function Fees({ v, set }: { v: any[]; set: (v: any[]) => void }) {
  const upd = (i: number, k: string, x: string) => set(v.map((r, j) => (j === i ? { ...r, [k]: x } : r)))
  return (
    <div className="fees">
      {v.map((r, i) => (
        <div className="row" key={i}>
          <Pick value={r.kind} options={FEE_KINDS.map((k): [string, string] => [k, k])} onChange={(k) => upd(i, 'kind', k)} required label="费用类型" />
          <CurrencySelect v={r.currency} set={(c) => upd(i, 'currency', c)} required />
          <TextInput inputMode="decimal" className="number-in" value={r.amount} onChange={(e) => upd(i, 'amount', e.currentTarget.value)} placeholder="金额" aria-label="费用金额" />
          <button type="button" className="btn small" onClick={() => set(v.filter((_, j) => j !== i))}>移除</button>
        </div>
      ))}
      <div>
        <button type="button" className="btn small" onClick={() => set([...v, { kind: '汇出行', currency: 'CNY', amount: '' }])}>新增费用</button>
        <span className="hint"> 已从金额扣除的不填</span>
      </div>
    </div>
  )
}

// 币种：常用的几种挑一个，写中文名（存的还是 CNY 这种）；库里已经有、清单里没有的也放进去，不会因为打开改一下就变了
export function CurrencySelect({ v, set, required, className, id }: { v: string; set: (v: string) => void; required?: boolean; className?: string; id?: string }) {
  const list = v && !CURRENCIES.includes(v) ? [v, ...CURRENCIES] : CURRENCIES
  return <Pick id={id} className={className} value={v} options={list.map((c): [string, string] => [c, curName(c)])} onChange={set} required={required && !!v} label="币种" />
}

// 2026-10-25、2026/10/25、2026.10.25、20261025 都认，写回 2026-10-25；没有这一天的（02-30）不认
function parseDate(t: string): string | null {
  const m = t.trim().match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$/) ?? t.trim().match(/^(\d{4})(\d{2})(\d{2})$/)
  if (!m) return null
  const [y, mo, d] = m.slice(1).map(Number)
  const day = new Date(Date.UTC(y, mo - 1, d))
  return day.getUTCFullYear() === y && day.getUTCMonth() === mo - 1 && day.getUTCDate() === d ? day.toISOString().slice(0, 10) : null
}

// 日期框：按 2026-10-25 写，和页面上别的日期一个写法，点开是日历；没写完、写错的，离开框时回到上一个对的
export function DateInput({ value, onChange, required, id }: { value: string; onChange: (v: string) => void; required?: boolean; id?: string }) {
  const icon = (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" aria-hidden>
      <rect x="2" y="3" width="12" height="11" rx="2" /><path d="M2 6.5h12M5.5 1.5v3M10.5 1.5v3" />
    </svg>
  )
  return (
    <MantineDateInput id={id} className="date-in number-in" value={value || null} onChange={(d) => onChange(d ?? '')} valueFormat="YYYY-MM-DD" dateParser={parseDate} locale="zh-cn" firstDayOfWeek={1}
      required={required} clearable={!required} placeholder="年-月-日" {...(required || !value ? { rightSection: icon, rightSectionPointerEvents: 'none' as const } : {})}
      popoverProps={{ zIndex: 300 }} />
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

// 挑机构：点进框里是整张清单，打字按叫法、全称、英文、别名搜；上下键挑、回车选、Esc 收起（输入法拼字时不算）。挑完框就失焦，再点进去从空的搜起
function InstitutionPicker({ v, set, id }: { v: string; set: (v: any, picked?: any) => void; id?: string }) {
  const list = useInstitutions()
  const cur = list.find((i) => i.id === v)
  const label = cur ? `${cur.name}（${instPlace(cur)}）` : ''
  const [q, setQ] = useState<string | null>(null) // null：不在框里，框里写挑好的那个
  const input = useRef<HTMLInputElement>(null)
  const combobox = useCombobox()
  const hits = q !== null ? searchInstitutions(list, q) : []
  useEffect(() => { combobox.selectFirstOption() }, [q]) // eslint-disable-line react-hooks/exhaustive-deps
  const search = (text: string) => {
    setQ(text)
    combobox.openDropdown()
  }
  return (
    <div className="picker">
      <Combobox store={combobox} withinPortal zIndex={300} width="target" onOptionSubmit={(picked) => {
        set(picked, list.find((i) => i.id === picked))
        combobox.closeDropdown()
        input.current?.blur()
      }}>
        <Combobox.Target>
          <InputBase id={id} ref={input} value={q ?? label} placeholder={label || '搜索：招行、HSBC、nanfang、zsyh……支持中文、英文、拼音、首字母'} autoComplete="off"
            onFocus={() => search('')} onClick={() => { if (!combobox.dropdownOpened) search(q ?? '') }} onChange={(e) => search(e.currentTarget.value)}
            onBlur={() => { setQ(null); combobox.closeDropdown() }} />
        </Combobox.Target>
        <Combobox.Dropdown>
          <Combobox.Options className="picker-list">
            {hits.length === 0 ? <Combobox.Empty>未收录，按输入名称保存</Combobox.Empty> : hits.map((i) => (
              <Combobox.Option key={i.id} value={i.id}>
                <span>{i.name}</span>
                <span className="muted">{i.en !== i.name ? i.en : ''}</span>
                <span className="tag">{instPlace(i)} · {ACCOUNT_KIND[i.kind]}</span>
              </Combobox.Option>
            ))}
          </Combobox.Options>
        </Combobox.Dropdown>
      </Combobox>
      {cur && <button type="button" className="btn" onClick={() => set('')}>清除</button>}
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
// 标签的颜色照 docs/ui.md 第 13 节：red 已经出事或今天不处理就出事，warn 有期限、不处理会出事或数确定错了，
// 不写是正常状态和等你点一下的待处理（灰底），done 是做完了的（不上色、不带底）
export function Tag(props: { kind?: 'red' | 'warn' | 'done'; solo?: boolean; children: ReactNode }) {
  return <span className={'tag' + (props.kind ? ' ' + props.kind : '') + (props.solo ? ' solo' : '')}>{props.children}</span>
}

// 页头（docs/ui.md 第 8.1 节）：页面标题；时点页后面写截至哪天、本位币（asOf），期间页后面是期间选择器（period.tsx）；右边是这一页的主操作
export function PageHead({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-title">
      <div className="t"><h1>{title}</h1>{sub}</div>
      {children && <div className="tools">{children}</div>}
    </header>
  )
}
export const asOf = (s: { today: string; base: string }) => <span className="as-of">截至 {s.today} · {curName(s.base)}</span>

// 行内菜单（docs/ui.md 第 8.4 节）：一行只放一个主按钮，次要的操作（按实际金额、填写到账……）收进「⋯」
export function RowMenu({ items, label = '更多操作' }: { items: [string, () => void][]; label?: string }) {
  const [opened, setOpened] = useState(false)
  return (
    <Popover opened={opened} onChange={setOpened} position="bottom-end" shadow="md" withinPortal>
      <Popover.Target>
        <button type="button" className="icon-btn" aria-label={label} aria-expanded={opened} onClick={() => setOpened((o) => !o)}><IconMore /></button>
      </Popover.Target>
      <Popover.Dropdown className="pop-list">
        {items.map(([text, run]) => <button key={text} type="button" onClick={() => { setOpened(false); run() }}>{text}</button>)}
      </Popover.Dropdown>
    </Popover>
  )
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
