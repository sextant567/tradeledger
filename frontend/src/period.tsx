// 期间选择器（docs/ui.md 第 8.2 节）：全站一个组件、一套选项。常用的五个是分段按钮，近 7、30、90 天、往年和指定起止收进「更多」。
// 期间用一个字符串记：this、last、ytd、12m、all、7d、30d、90d、2025（那一年）、2026-01-01~2026-03-31（指定起止）。
// 报表、流水共用一个，写在地址的 ?p= 里（默认近 12 个月，不写），两页之间切换时带着（App 的 go）；交易日志自己记，默认全部

import { useEffect, useState } from 'react'
import { Popover } from '@mantine/core'
import { DatePicker } from '@mantine/dates'

export const PERIODS: [string, string][] = [['this', '本月'], ['last', '上月'], ['ytd', '今年'], ['12m', '近 12 个月'], ['all', '全部']]
const DAYS: [string, string][] = [['7d', '近 7 天'], ['30d', '近 30 天'], ['90d', '近 90 天']]
export const PERIOD_DEFAULT = '12m'

const addDays = (d: string, n: number) => new Date(Date.parse(d + 'T00:00:00Z') + n * 86_400_000).toISOString().slice(0, 10)
const monthStart = (d: string, back = 0) => {
  const y = Number(d.slice(0, 4)), m = Number(d.slice(5, 7)) - 1 - back
  const at = new Date(Date.UTC(y, m, 1))
  return at.toISOString().slice(0, 10)
}

export function periodName(k: string): string {
  const fixed = [...PERIODS, ...DAYS].find(([v]) => v === k)
  if (fixed) return fixed[1]
  if (/^\d{4}$/.test(k)) return `${k} 年`
  const [a, b] = k.split('~')
  return `${a} 至 ${b}`
}

/** 期间的头尾两天（都算在内，北京时间）。全部的头是空串，由用的地方换成最早一笔的日子 */
export function periodRange(k: string, today: string): [string, string] {
  if (k === 'this') return [monthStart(today), today]
  if (k === 'last') return [monthStart(today, 1), addDays(monthStart(today), -1)]
  if (k === 'ytd') return [today.slice(0, 4) + '-01-01', today]
  if (k === '12m') return [monthStart(today, 11), today]
  if (k === 'all') return ['', today]
  const days = /^(\d+)d$/.exec(k)
  if (days) return [addDays(today, 1 - Number(days[1])), today]
  if (/^\d{4}$/.test(k)) return [k + '-01-01', k + '-12-31']
  const [a, b] = k.split('~')
  return [a ?? '', b ?? today]
}

export const isPeriod = (k: string) => [...PERIODS, ...DAYS].some(([v]) => v === k) || /^\d{4}$/.test(k) || /^\d{4}-\d{2}-\d{2}~\d{4}-\d{2}-\d{2}$/.test(k)

/** 报表、流水的期间：读写地址里的 ?p= */
export function usePeriod(): [string, (k: string) => void] {
  const read = () => {
    const k = new URLSearchParams(window.location.search).get('p') ?? ''
    return isPeriod(k) ? k : PERIOD_DEFAULT
  }
  const [k, setK] = useState(read)
  useEffect(() => {
    const on = () => setK(read())
    window.addEventListener('popstate', on)
    return () => window.removeEventListener('popstate', on)
  }, [])
  const set = (v: string) => {
    const u = new URL(window.location.href)
    if (v === PERIOD_DEFAULT) u.searchParams.delete('p')
    else u.searchParams.set('p', v)
    window.history.replaceState(null, '', u)
    setK(v)
  }
  return [k, set]
}

/** 选择器本身。years：「更多」里列的往年（新的在前）；days：列不列近 7、30、90 天；dates：后面写的起止日期 */
export function Period({ value, onChange, years = [], days = true, dates, max }: {
  value: string; onChange: (k: string) => void; years?: string[]; days?: boolean; dates?: [string, string]; max?: string
}) {
  const [opened, setOpened] = useState(false)
  const custom = value.includes('~') ? (value.split('~') as [string, string]) : null
  const [picked, setPicked] = useState<[string | null, string | null]>(custom ?? [null, null])
  useEffect(() => setPicked(custom ?? [null, null]), [value]) // eslint-disable-line react-hooks/exhaustive-deps
  const more: [string, string][] = [...(days ? DAYS : []), ...years.map((y): [string, string] => [y, `${y} 年`])]
  const inMore = !PERIODS.some(([v]) => v === value)
  const choose = (k: string) => { onChange(k); setOpened(false) }
  return (
    <span className="period">
      <span className="seg" role="group" aria-label="期间">
        {PERIODS.map(([k, label]) => (
          <button key={k} className={value === k ? 'on' : ''} aria-pressed={value === k} onClick={() => choose(k)}>{label}</button>
        ))}
      </span>
      <Popover opened={opened} onChange={setOpened} position="bottom-start" shadow="md" withinPortal>
        <Popover.Target>
          <button type="button" className={'btn small drop' + (inMore ? ' on' : '')} aria-expanded={opened} onClick={() => setOpened((o) => !o)}>
            {inMore ? periodName(value) : '更多'}
          </button>
        </Popover.Target>
        <Popover.Dropdown className="period-pop">
          {more.length > 0 && (
            <div className="pop-list">
              {more.map(([k, label]) => (
                <button key={k} type="button" aria-pressed={value === k} onClick={() => choose(k)}>{label}</button>
              ))}
            </div>
          )}
          <DatePicker type="range" size="xs" locale="zh-cn" firstDayOfWeek={1} value={picked} maxDate={max} defaultDate={custom?.[1] ?? max}
            onChange={(v) => {
              const next = v as [string | null, string | null]
              setPicked(next)
              if (next[0] && next[1]) choose(`${next[0]}~${next[1]}`)
            }} />
        </Popover.Dropdown>
      </Popover>
      {dates && <span className="period-dates">{dates[0]} 至 {dates[1]}</span>}
    </span>
  )
}
