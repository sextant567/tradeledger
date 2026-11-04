// 交易日志页用的几个小零件。样式跟着 TradeLedger 的（styles.css、journal.css），不带 Polaris 的组件库。

import type { InputHTMLAttributes, ReactNode } from 'react'
import { direction, signed } from './lib/numbers'

export function Alert({ tone, children }: { tone?: 'bad' | 'warn'; children: ReactNode }) {
  return <div className={`alert-line ${tone ?? ''}`}>{children}</div>
}

export const TriangleAlert = () => <span className="icon" aria-hidden>!</span>

type InputProps = Omit<InputHTMLAttributes<HTMLInputElement>, 'size'> & { size?: 'sm' }

export function Input({ size, className, ...rest }: InputProps) {
  return <input {...rest} className={`j-input ${size ?? ''} ${className ?? ''}`} />
}

export const DateInput = Input

/** 一个时刻：按美东写 */
export function Time({ iso, label = true }: { iso: string | null | undefined; label?: boolean; className?: string }) {
  if (!iso) return <span>—</span>
  const text = new Date(iso).toLocaleString('zh-CN', {
    timeZone: 'America/New_York', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  }).replace(/\//g, '-')
  return <time dateTime={iso}>{label ? `美东 ${text}` : text}</time>
}

/** 带涨跌色的变化值；invert 用于「上升是坏事」的指标 */
export function Delta({ value, digits = 1, suffix = '%', invert = false }: { value: unknown; digits?: number; suffix?: string; invert?: boolean }) {
  let cls: string = direction(value, digits)
  if (invert && cls) cls = cls === 'up' ? 'down' : 'up'
  return <span className={`num ${cls}`}>{signed(value, digits, suffix)}</span>
}

/** 一格数字。note 是这个数旁边的数 */
export function Tile({ label, value, delta, note }: { label: string; value: ReactNode; delta?: ReactNode; note?: ReactNode }) {
  return (
    <div className="tile">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {delta ? <div className="delta">{delta}</div> : null}
      {note ? <div className="note">{note}</div> : null}
    </div>
  )
}

export const isDay = (text: string) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text)
  if (!m) return false
  const d = new Date(`${text}T00:00:00Z`)
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === text
}
