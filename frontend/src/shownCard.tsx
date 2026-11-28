// 对话里模型排的卡片（chat.py 的 show，方案第 19 节「看了数再说」）：一段话、表、横条、柱子（一组或几组）、折线、进度条。
// 数存成 {value, unit}，这里照单位写；在模型这一句看过的账本数里找不到出处的（ok 是 false，多半是它自己算的合计、差）
// 后面带 ※，卡片底下一行说明。飞书上的同一张在 feishu_card.py 的 shown。
import { useCallback } from 'react'
import type { Row } from './api'
import { axisText, baseOption, type ChartColors, EChart, tipBox, tipHtml } from './echart'
import { compact, money } from './fmt'

type Num = { value: string | null; unit: string; ok?: boolean }
type Cell = Num | { text: string }
type Block = Row

export const MARK = '※'
const isNum = (c: Cell): c is Num => 'value' in c
const isMoney = (unit: string) => /^[A-Z]{3}$/.test(unit)

/** 一个数照单位写：币种 ¥12,000（有小数的写到分），%、股照模型写的位数；找不到出处的带 ※ */
export function fmtNum(v: Num): string {
  if (v.value == null) return '—'
  const n = Number(v.value)
  const places = (v.value.split('.')[1] ?? '').length
  const plain = (digits: number) => n.toLocaleString('en-US', { maximumFractionDigits: digits })
  const s = isMoney(v.unit) ? money(n, v.unit, places === 0 ? 0 : 2)
    : v.unit === '%' ? `${plain(places)}%` : v.unit === '股' ? `${plain(8)} 股` : plain(8)
  return v.ok === false ? `${s} ${MARK}` : s
}

type Series = { name: string; points: { x: string; y: Num }[] }[]

function numbers(b: Block): Num[] {
  if (b.type === 'table') return (b.rows as Cell[][]).flat().filter(isNum)
  if (b.type === 'progress') return (b.items as { value: Num; total: Num }[]).flatMap((i) => [i.value, i.total])
  if (b.series) return (b.series as Series).flatMap((s) => s.points.map((p) => p.y))
  if (b.type === 'bar' || b.type === 'column') return (b.items as { value: Num }[]).map((i) => i.value)
  return []
}

export function ShownCard({ payload, problems, when }: { payload: Row; problems: string[]; when?: string }) {
  const blocks: Block[] = payload.blocks ?? []
  const flagged = blocks.some((b) => numbers(b).some((v) => v.ok === false))
  return (
    <div className="draft answer shown">
      <div className="draft-head">
        <b>{payload.title || '账本里的数'}</b>
        {when && <span className="muted nw">{when}</span>}
      </div>
      {problems.length > 0 ? problems.map((x) => <div key={x} className="draft-problem">{x}</div>)
        : blocks.map((b, i) => <ShownBlock key={i} b={b} />)}
      {flagged && <div className="hint shown-note">{MARK} 是模型自己算的，这一句看过的账本数里没有这个数</div>}
    </div>
  )
}

function ShownBlock({ b }: { b: Block }) {
  if (b.type === 'text') return <p className="shown-text">{b.text}</p>
  return (
    <div className="shown-block">
      {b.title && <div className="shown-title">{b.title}</div>}
      {b.type === 'table' ? <ShownTable b={b} /> : b.type === 'line' ? <Lines b={b} />
        : b.type === 'progress' ? <Progress b={b} /> : b.series ? <GroupBars b={b} /> : <Bars b={b} />}
    </div>
  )
}

function ShownTable({ b }: { b: Block }) {
  const columns: string[] = b.columns
  const rows: Cell[][] = b.rows
  const numeric = columns.map((_, k) => rows.some((r) => isNum(r[k])))
  return (
    <div className="scroll">
      <table className="mini">
        <thead><tr>{columns.map((c, k) => <th key={k} className={numeric[k] ? 'num' : undefined}>{c}</th>)}</tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>{r.map((c, k) => <td key={k} className={numeric[k] ? 'num' : undefined}>{isNum(c) ? fmtNum(c) : c.text}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const val = (v: Num) => Number(v.value ?? 0)

/** 横条（比多少，从上往下照模型给的顺序）、柱子（按天、按月，正负分颜色）；数写在条后面、指上去看 */
function Bars({ b }: { b: Block }) {
  const items: { label: string; value: Num }[] = b.items
  const across = b.type === 'bar'
  const signature = JSON.stringify([b.type, items])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const data = items.map((i) => ({ value: val(i.value), itemStyle: { color: val(i.value) < 0 ? c.down : across ? c.accent : c.up, borderRadius: 3 } }))
    const labels = { type: 'category', data: items.map((i) => i.label), axisLine: { show: false }, axisTick: { show: false }, axisLabel: axisText(c) }
    const values = { type: 'value', axisLabel: { ...axisText(c), formatter: (x: number) => compact(x) }, splitLine: { lineStyle: { color: c.grid } } }
    return {
      ...baseOption(c),
      grid: across ? { left: 8, right: 96, top: 4, bottom: 4, containLabel: true } : { left: 8, right: 8, top: 12, bottom: 4, containLabel: true },
      tooltip: { ...tipBox(c), trigger: 'item', formatter: (p: { dataIndex: number }) => tipHtml(items[p.dataIndex].label, [{ name: b.title || '', value: fmtNum(items[p.dataIndex].value) }]) },
      xAxis: across ? { type: 'value', show: false } : labels,
      yAxis: across ? { ...labels, inverse: true } : values,
      series: [{
        type: 'bar', data, barMaxWidth: across ? 16 : 24,
        label: across ? { show: true, position: 'right', color: c.text2, formatter: (p: { dataIndex: number }) => fmtNum(items[p.dataIndex].value) } : { show: false },
      }],
    }
  }, [signature])
  return <EChart build={build} height={across ? items.length * 28 + 12 : 200} label={b.title || (across ? '横条' : '柱子')} />
}

const seriesColors = (c: ChartColors) => [1, 2, 3, 4].map((k) => c.v(`--series-${k}`) || c.accent)

/** 几条线、几组柱子共用的横轴（照第一次出现的先后）和指上去看到的那一列 */
function shared(series: Series) {
  const xs = [...new Set(series.flatMap((s) => s.points.map((p) => p.x)))]
  const at = (s: Series[number], x: string) => s.points.find((q) => q.x === x)
  const tip = (colors: string[]) => (ps: { dataIndex: number }[]) => tipHtml(xs[ps[0].dataIndex], series.flatMap((s, k) => {
    const p = at(s, xs[ps[0].dataIndex])
    return p ? [{ name: s.name, value: fmtNum(p.y), color: colors[k] }] : []
  }))
  return { xs, at, tip }
}

/** 几组柱子按天、按月一起比（每月的收入和花销）：stack 的叠起来（正的往上、负的往下），不然并排 */
function GroupBars({ b }: { b: Block }) {
  const series: Series = b.series
  const signature = JSON.stringify([b.stack, series])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const colors = seriesColors(c)
    const { xs, at, tip } = shared(series)
    return {
      ...baseOption(c),
      grid: { left: 8, right: 8, top: 12, bottom: 28, containLabel: true },
      legend: { bottom: 0, textStyle: axisText(c), itemWidth: 10, itemHeight: 10 },
      tooltip: { ...tipBox(c), trigger: 'axis', axisPointer: { type: 'shadow' }, formatter: tip(colors) },
      xAxis: { type: 'category', data: xs, axisLine: { lineStyle: { color: c.axis } }, axisTick: { show: false }, axisLabel: axisText(c) },
      yAxis: { type: 'value', axisLabel: { ...axisText(c), formatter: (x: number) => compact(x) }, splitLine: { lineStyle: { color: c.grid } } },
      series: series.map((s, k) => ({
        type: 'bar', name: s.name, stack: b.stack ? 'all' : undefined, barMaxWidth: b.stack ? 24 : 14,
        itemStyle: { color: colors[k], borderRadius: b.stack ? 0 : 2 },
        data: xs.map((x) => { const p = at(s, x); return p ? val(p.y) : null }),
      })),
    }
  }, [signature])
  return <EChart build={build} height={220} label={b.title || '柱子'} />
}

/** 进度条（贷款的本金已还多少）：一行一条，条后面写百分之几，指上去看做了多少、一共多少 */
function Progress({ b }: { b: Block }) {
  const items: { label: string; value: Num; total: Num }[] = b.items
  const share = (i: (typeof items)[number]) => (val(i.total) > 0 ? Math.min(100, Math.max(0, (100 * val(i.value)) / val(i.total))) : 0)
  const signature = JSON.stringify(items)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => ({
    ...baseOption(c),
    grid: { left: 8, right: 48, top: 4, bottom: 4, containLabel: true },
    tooltip: { ...tipBox(c), trigger: 'item', formatter: (p: { dataIndex: number }) => {
      const i = items[p.dataIndex]
      return tipHtml(i.label, [{ name: b.title || '', value: `${fmtNum(i.value)} / ${fmtNum(i.total)}` }])
    } },
    xAxis: { type: 'value', show: false, min: 0, max: 100 },
    yAxis: { type: 'category', data: items.map((i) => i.label), inverse: true, axisLine: { show: false }, axisTick: { show: false }, axisLabel: axisText(c) },
    series: [{
      type: 'bar', barMaxWidth: 16, showBackground: true, backgroundStyle: { color: c.grid, borderRadius: 3 },
      data: items.map((i) => ({ value: share(i), itemStyle: { color: c.accent, borderRadius: 3 } })),
      label: { show: true, position: 'right', color: c.text2, formatter: (p: { value: number }) => `${Math.round(p.value)}%` },
    }],
  }), [signature])
  return <EChart build={build} height={items.length * 28 + 12} label={b.title || '进度条'} />
}

/** 折线：几条线共用横轴（照第一次出现的先后），纵轴不从 0 起 */
function Lines({ b }: { b: Block }) {
  const series: Series = b.series
  const signature = JSON.stringify(series)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const colors = seriesColors(c)
    const { xs, at, tip } = shared(series)
    return {
      ...baseOption(c),
      grid: { left: 8, right: 12, top: 12, bottom: series.length > 1 ? 28 : 4, containLabel: true },
      legend: series.length > 1 ? { bottom: 0, textStyle: axisText(c), itemWidth: 12, itemHeight: 2 } : undefined,
      tooltip: { ...tipBox(c), trigger: 'axis', formatter: tip(colors) },
      xAxis: { type: 'category', data: xs, boundaryGap: false, axisLine: { lineStyle: { color: c.axis } }, axisTick: { show: false }, axisLabel: axisText(c) },
      yAxis: { type: 'value', scale: true, axisLabel: { ...axisText(c), formatter: (x: number) => compact(x) }, splitLine: { lineStyle: { color: c.grid } } },
      series: series.map((s, k) => ({
        type: 'line', name: s.name, showSymbol: xs.length <= 12, symbolSize: 6, lineStyle: { width: 2, color: colors[k] }, itemStyle: { color: colors[k] },
        data: xs.map((x) => { const p = at(s, x); return p ? val(p.y) : null }),
      })),
    }
  }, [signature])
  return <EChart build={build} height={200} label={b.title || '折线'} />
}
