// 「贷款」页签的图：以后每个月要还多少（按贷款叠起来）
import { useCallback } from 'react'
import { niceTicks, useWidth } from './charts'
import { axisText, baseOption, type ChartColors, EChart, tipBox, tipHtml } from './echart'
import { compact, money } from './fmt'

export type Stack = { key: string; label: string; color: string }

// 按月（或按年）叠起来的柱子，只往上叠。clip：有几根特别高（先息后本到期那个月连本金一起还）的，纵轴按平常的月份画，
// 那几根截在最上面、断开一道缝，头上写多少，不然平常每个月的柱子矮得看不见
export function StackBars(props: {
  keys: string[]
  names: string[]
  series: Stack[]
  values: Record<string, number[]>
  currency: string
  totalLabel: string
  label: string
  clip?: boolean
}) {
  const { keys, names, series, values, currency } = props
  const [ref, width] = useWidth()
  const signature = JSON.stringify([keys, names, series, values, currency, props.clip, width])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const m = { l: 56, r: 12, t: 20, b: 28 }
    const iw = width - m.l - m.r
    const v = (k: string, i: number) => values[k]?.[i] ?? 0
    const totals = keys.map((_, i) => series.reduce((a, s) => a + v(s.key, i), 0))
    const sorted = totals.filter((x) => x > 0).sort((a, b) => a - b)
    const usual = sorted[Math.floor(sorted.length * 0.75)] ?? 0
    const cap = props.clip && usual > 0 && sorted[sorted.length - 1] > usual * 4 ? usual * 2.5 : Infinity
    const ticks = niceTicks(0, Math.max(1, Math.min(cap, Math.max(...totals))), 4)
    const top = ticks[ticks.length - 1]
    const slot = iw / keys.length
    const bw = Math.max(2, Math.min(24, slot * 0.6))
    const every = Math.max(1, Math.ceil(keys.length / Math.max(2, Math.floor(iw / 56))))
    const cuts = totals.flatMap((t, i) => (t > top ? [i] : []))
    return {
      ...baseOption(c),
      grid: { left: m.l, right: m.r, top: m.t, bottom: m.b },
      tooltip: {
        ...tipBox(c), trigger: 'axis', axisPointer: { type: 'shadow', z: 1, shadowStyle: { color: c.v('--surface-2'), opacity: 1 } },
        formatter: (ps: { dataIndex: number }[]) => {
          const i = ps[0].dataIndex
          return tipHtml(keys[i], [
            ...series.filter((s) => v(s.key, i)).map((s) => ({ name: s.label, value: money(v(s.key, i), currency, 0), color: c.css(s.color) })),
            { name: props.totalLabel, value: money(totals[i], currency, 0), bold: true },
          ])
        },
      },
      xAxis: { type: 'category', data: names, axisLine: { lineStyle: { color: c.v('--line-strong') } }, axisTick: { show: false },
        axisLabel: { ...axisText(c), interval: (i: number) => i % every === 0 } },
      yAxis: { type: 'value', min: 0, max: top, interval: ticks[1] - ticks[0],
        axisLabel: { ...axisText(c), formatter: (val: number) => compact(val) }, splitLine: { lineStyle: { color: c.grid } } },
      series: [
        ...series.map((s) => ({
          type: 'bar', name: s.label, stack: 's', barWidth: bw, emphasis: { disabled: true }, data: keys.map((_, i) => (v(s.key, i) > 0 ? v(s.key, i) : null)),
          itemStyle: { color: c.css(s.color), borderColor: c.surface, borderWidth: 1, borderRadius: 2 },
        })),
        // 截断：靠上一道斜的底色缝，头上写这个月一共多少
        { type: 'custom', silent: true, clip: false, z: 5, data: cuts.map((i) => [i, top]), encode: { x: 0, y: 1 },
          renderItem: (params: { dataIndex: number }, api: { coord: (v: number[]) => number[] }) => {
            const i = cuts[params.dataIndex]
            const [px, py] = api.coord([i, top])
            return { type: 'group', children: [
              { type: 'line', shape: { x1: px - bw / 2 - 2, x2: px + bw / 2 + 2, y1: py + 12, y2: py + 7 }, style: { stroke: c.surface, lineWidth: 3 } },
              { type: 'text', x: px, y: py - 6, style: { text: compact(totals[i]), textAlign: 'center', textVerticalAlign: 'bottom', fontSize: 11, fontWeight: 600, fill: c.text, fontFamily: c.font } },
            ] }
          } },
      ],
    }
  }, [signature])
  if (!keys.length) return <div ref={ref} className="muted">暂无数据</div>
  return (
    <div className="chart" ref={ref}>
      <div className="legend">
        {series.map((s) => <span className="key" key={s.key}><span className="sq" style={{ background: s.color, marginRight: 0 }} />{s.label}</span>)}
      </div>
      <EChart build={build} height={260} label={props.label} />
    </div>
  )
}
