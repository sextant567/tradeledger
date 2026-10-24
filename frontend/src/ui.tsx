import { ReactNode, useEffect, useState } from 'react'
import { CURRENCIES } from './fmt'

export function Dialog(props: { title: string; wide?: boolean; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && props.onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [props.onClose])
  return (
    <div className="overlay">
      <div className={'dialog' + (props.wide ? ' wide' : '')} role="dialog" aria-label={props.title}>
        <h3>{props.title}</h3>
        {props.children}
      </div>
    </div>
  )
}

export type Vals = Record<string, any>
export type Field = {
  key: string
  label: string
  type?: 'text' | 'money' | 'int' | 'date' | 'select' | 'check' | 'note' | 'currency' | 'fees'
  options?: [string | number, string][]
  numeric?: boolean
  required?: boolean
  hint?: string
  full?: boolean
  show?: (v: Vals) => boolean
  placeholder?: string
}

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
}) {
  const [vals, setVals] = useState<Vals>(() => {
    const o: Vals = {}
    for (const f of props.fields) o[f.key] = toInput(f, props.initial?.[f.key])
    return o
  })
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const set = (k: string, v: any) => setVals((s) => ({ ...s, [k]: v }))

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    const data: Vals = { ...props.fixed }
    for (const f of props.fields) {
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
        {props.fields.map((f) => (!f.show || f.show(vals) ? <Input key={f.key} f={f} v={vals[f.key]} set={(v) => set(f.key, v)} /> : null))}
        {props.extra && <div className="full">{props.extra}</div>}
        {err && <div className="error full">{err}</div>}
        <div className="actions full">
          <button type="button" className="btn" onClick={props.onClose}>取消</button>
          <button type="submit" className="btn primary" disabled={busy}>{props.submitLabel ?? '存'}</button>
        </div>
      </form>
    </Dialog>
  )
}

function Input({ f, v, set }: { f: Field; v: any; set: (v: any) => void }) {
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
    case 'check':
      return wrap(<input type="checkbox" checked={!!v} onChange={(e) => set(e.target.checked)} />)
    case 'date':
      return wrap(<input type="date" value={v} onChange={(e) => set(e.target.value)} required={f.required} />)
    case 'note':
      return wrap(<textarea value={v} onChange={(e) => set(e.target.value)} placeholder={f.placeholder} />)
    case 'currency':
      return wrap(
        <>
          <input list="currencies" value={v} onChange={(e) => set(e.target.value.toUpperCase())} required={f.required} maxLength={3} placeholder="CNY" />
          <datalist id="currencies">{CURRENCIES.map((c) => <option key={c} value={c} />)}</datalist>
        </>,
      )
    case 'fees':
      return wrap(<Fees v={v} set={set} />)
    case 'money':
    case 'int':
      return wrap(<input inputMode="decimal" value={v} onChange={(e) => set(e.target.value)} required={f.required} placeholder={f.placeholder} />)
    default:
      return wrap(<input value={v} onChange={(e) => set(e.target.value)} required={f.required} placeholder={f.placeholder} />)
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
          <input className="inline" value={r.currency} onChange={(e) => upd(i, 'currency', e.target.value.toUpperCase())} maxLength={3} />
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

export function Tag(props: { kind?: 'red' | 'warn' | 'good'; children: ReactNode }) {
  return <span className={'tag' + (props.kind ? ' ' + props.kind : '')}>{props.children}</span>
}

// 弹出对话框的小工具：const [dlg, open] = useDialog(); open(<FormDialog .../>)
export function useDialog(): [ReactNode, (el: ReactNode | null) => void] {
  const [el, setEl] = useState<ReactNode | null>(null)
  return [el, setEl]
}
