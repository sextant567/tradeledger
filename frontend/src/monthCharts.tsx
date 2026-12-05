// 「每月」「投资」页签的图：每个月一根柱，几块叠起来；往上的从 0 往上叠，往下的从 0 往下叠，有净变化的每个月再画一道短横线
import { useCallback, useState } from 'react'
import { niceTicks, useWidth } from './charts'
import { alpha, axisText, baseOption, type ChartColors, EChart, tipBox, tipHtml } from './echart'
import { cls, compact, money, num, signed } from './fmt'

// down：这一块是负数（往下）时用的颜色，不填和往上一样
export type BarSeries = { key: string; label: string; color: string; down?: string }
// 图例分几行写（比如「涨」一行、「跌」一行），不填就一块一个
export type LegendRow = { label: string; items: { color: string; label: string }[] }

// renderItem 拿到的东西：图上用到的几样
type RenderApi = { value: (i: number) => number; coord: (v: number[]) => number[] }

export function MonthBars(props: {
  months: string[]
  series: BarSeries[]
  values: Record<string, number[]>
  legendRows?: LegendRow[]
  net?: number[]
  netLabel?: string
  totalLabel?: string
  // 没有净变化的图，柱子头上写合计
  showTotals?: boolean
  currency: string
  partialLast?: boolean
  label: string
  // 净的那条线不是涨跌（累计图上是净资产）：头上不写加号、不分红绿
  netPlain?: boolean
  // 累计图：提示框写两列，这个月（比上一根多了多少，第一根就是它自己）和累计，这个月的和「每月」页的数对得上
  cumulative?: boolean
  // 点一个月：挑中的那个月底下铺一层底色
  picked?: number | null
  onPick?: (i: number) => void
  // 不是一个月一根时（按季、按年）：横轴上写什么、提示框的标题，不给的是月份
  axisOf?: (i: number) => string
  titleOf?: (i: number) => string
}) {
  const { months, series, values, net, currency } = props
  const [ref, width] = useWidth()
  const own = net ? 280 : props.showTotals ? 270 : 260
  // 和旁边的卡片等高时图比自己的高度高，头上的数写不写得下要按真实的高度算
  const [drawn, setDrawn] = useState(0)
  const H = Math.max(own, drawn)
  const signature = JSON.stringify([months, series, values, net, props.showTotals, props.netPlain, props.cumulative, props.picked, props.partialLast, width, H, currency,
    months.map((_, i) => [props.axisOf?.(i), props.titleOf?.(i)])])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const m = { l: 56, r: 12, t: 12, b: 28 }
    // 柱子头上写数（净变化或合计）：最上、最下的刻度外面留一点地方放数字；合计都在上面，只留上面
    const padTop = net || props.showTotals ? 18 : 0
    const padBottom = net ? 18 : 0
    const iw = width - m.l - m.r
    const ih = H - m.t - m.b
    const v = (k: string, i: number) => values[k]?.[i] ?? 0
    const ups = months.map((_, i) => series.reduce((a, s) => a + Math.max(0, v(s.key, i)), 0))
    const downs = months.map((_, i) => series.reduce((a, s) => a + Math.min(0, v(s.key, i)), 0))
    const ticks = niceTicks(Math.min(0, ...downs, ...(net ?? [])), Math.max(1, ...ups, ...(net ?? [])), 5)
    const y0 = ticks[0]
    const y1 = ticks[ticks.length - 1]
    const y = (val: number) => m.t + ih - padBottom - ((val - y0) / (y1 - y0)) * (ih - padTop - padBottom)
    const slot = iw / months.length
    const bw = Math.max(4, Math.min(24, slot * 0.6))
    const cx = (i: number) => m.l + slot * (i + 0.5)
    const every = Math.max(1, Math.ceil(months.length / Math.max(2, Math.floor(iw / 56))))
    const last = months.length - 1
    // 放不下每个月都写月份时隔着写，最近一个月总写
    const axisLabeled = (i: number) => (i % every === 0 || i === last) && (Math.abs(cx(i) - cx(last)) > 30 || i === last)
    const fill = (s: BarSeries, x: number) => c.css(x < 0 && s.down ? s.down : s.color)

    // 柱子头上写数：有净变化的写净变化（涨的在往上那摞的上面，跌的在往下那摞的下面，红绿和表里一样），
    // 要写合计的（showTotals）在往上那摞的上面写合计（灰字，合计不是涨跌）。写得下才写：
    // 不压左右两个月的柱子和横线、不压已经写了的数、不出图；从最近一个月往前排，最近一个月总先占位
    type Box = [number, number, number, number] // 左、右、上、下
    const hits = (a: Box, b: Box) => a[0] < b[1] && b[0] < a[1] && a[2] < b[3] && b[2] < a[3]
    const shown = net ?? (props.showTotals ? months.map((_, i) => ups[i] + downs[i]) : null)
    const tick = (j: number) => (net ? net[j] : ups[j])
    const column = (j: number): Box => [cx(j) - bw / 2 - 5, cx(j) + bw / 2 + 5, Math.min(y(ups[j]), y(tick(j))) - 2, Math.max(y(downs[j]), y(tick(j))) + 2]
    const labels: { i: number; text: string; up: boolean }[] = []
    if (shown) {
      const taken: Box[] = []
      for (let i = last; i >= 0; i--) {
        const n = shown[i]
        // 合计只写在有月份的那几个月上，和横轴对齐（净变化大的月份哪个月都要写）
        if (!n || (!net && !axisLabeled(i))) continue
        const text = (net && n > 0 && !props.netPlain ? '+' : '') + (Math.abs(n) >= 1e4 ? compact(n) : num(Math.round(n), 0))
        const w = [...text].reduce((a, ch) => a + (ch > ' ' ? 11 : 6.5), 0)
        const ly = n > 0 ? y(ups[i]) - 8 : y(downs[i]) + 15
        const box: Box = [cx(i) - w / 2, cx(i) + w / 2, ly - 11, ly + 3]
        // 数比一根柱子宽：它盖得到的每个月都要看（月份多的时候一个数盖好几个月）
        const near = months.map((_, j) => j).filter((j) => j !== i && Math.abs(cx(j) - cx(i)) < w / 2 + bw / 2 + 6).map(column)
        // 数和数之间至少隔 6px，挨着写读不清
        const spaced: Box = [box[0] - 6, box[1] + 6, box[2], box[3]]
        if (box[0] < m.l - 4 || box[1] > width - 2 || near.some((b) => hits(box, b)) || taken.some((b) => hits(spaced, b))) continue
        taken.push(box)
        labels.push({ i, text, up: n > 0 })
      }
    }
    return {
      ...baseOption(c),
      grid: { left: m.l, right: m.r, top: m.t + padTop, bottom: m.b + padBottom },
      // 指到的那个月铺的底色画在柱子下面（z 1，柱子是 2）：ECharts 默认 50，不透明的底色盖住柱子，指到哪个月哪个月就没了
      tooltip: {
        ...tipBox(c), trigger: 'axis', axisPointer: { type: 'shadow', z: 1, shadowStyle: { color: c.v('--surface-2'), opacity: 1 } },
        formatter: (ps: { dataIndex: number }[]) => {
          const i = ps[0].dataIndex
          const title = `${props.titleOf ? props.titleOf(i) : months[i]}${props.partialLast && i === last ? '（到今天）' : ''}`
          if (props.cumulative) {
            const step = (now: number, before: number | undefined) => money(now - (i > 0 ? before ?? 0 : 0), currency, 0)
            return tipHtml(title, [
              ...series.filter((s) => v(s.key, i) || (i > 0 && v(s.key, i - 1))).map((s) => ({
                name: s.label, value: step(v(s.key, i), v(s.key, i - 1)), value2: money(v(s.key, i), currency, 0), color: fill(s, v(s.key, i)) })),
              ...(net ? [{ name: props.netLabel ?? '净变化', value: step(net[i], net[i - 1]), value2: money(net[i], currency, 0), bold: true }] : []),
            ], ['这个月', '累计'])
          }
          return tipHtml(title, [
            ...series.filter((s) => v(s.key, i)).map((s) => ({ name: s.label, value: money(v(s.key, i), currency, 0), color: fill(s, v(s.key, i)) })),
            net ? { name: props.netLabel ?? '净变化', value: money(net[i], currency, 0), bold: true }
              : { name: props.totalLabel ?? '合计', value: money(ups[i] + downs[i], currency, 0), bold: true },
          ])
        },
      },
      xAxis: { type: 'category', data: months, axisLine: { show: false }, axisTick: { show: false },
        // 月份写在图的最下面，往下的那摞头上的数不压它
        axisLabel: { ...axisText(c), margin: 10 + padBottom, interval: (i: number) => axisLabeled(i), formatter: (mo: string, i: number) => (props.axisOf ? props.axisOf(i) : props.partialLast && i === last ? '本月' : mo.slice(2)) } },
      yAxis: { type: 'value', min: y0, max: y1, interval: ticks[1] - ticks[0],
        axisLabel: { ...axisText(c), formatter: (val: number) => compact(val) }, splitLine: { lineStyle: { color: c.grid } } },
      series: [
        // 挑中的那个月底下铺一层底色，0 线压在柱子下面
        { type: 'custom', silent: true, z: 0, data: props.picked != null && props.picked >= 0 ? [[props.picked, 0]] : [], encode: { x: 0, y: 1 },
          renderItem: (params: { coordSys: { y: number; height: number } }, api: RenderApi) => {
            const [px] = api.coord([api.value(0), 0])
            return { type: 'rect', shape: { x: px - slot / 2, y: params.coordSys.y, width: slot, height: params.coordSys.height }, style: { fill: c.v('--surface-2') } }
          } },
        ...series.map((s, k) => ({
          type: 'bar', name: s.label, stack: 'm', barWidth: bw, z: 2, emphasis: { disabled: true },
          data: months.map((_, i) => v(s.key, i) || null),
          itemStyle: { color: (p: { value: number }) => fill(s, p.value), borderColor: c.surface, borderWidth: 1, borderRadius: 2 },
          ...(k === 0 ? { markLine: { silent: true, symbol: 'none', label: { show: false }, data: [{ yAxis: 0 }], lineStyle: { color: c.v('--line-strong'), type: 'solid', width: 1 } } } : {}),
        })),
        // 净变化是每个月各算各的，不连成线（连起来像是月和月之间也在变）；横线比柱子宽一点，底下垫一圈底色，压在柱子上也看得清
        ...(net ? [{ type: 'custom', silent: true, z: 3, data: net.map((n, i) => [i, n]), encode: { x: 0, y: 1 },
          renderItem: (_: unknown, api: RenderApi) => {
            const [px, py] = api.coord([api.value(0), api.value(1)])
            const shape = { x1: px - bw / 2 - 5, x2: px + bw / 2 + 5, y1: py, y2: py }
            return { type: 'group', children: [
              { type: 'line', shape, style: { stroke: c.surface, lineWidth: 6, lineCap: 'round' } },
              { type: 'line', shape, style: { stroke: c.text, lineWidth: 2.5, lineCap: 'round' } },
            ] }
          } }] : []),
        // 头上写的数：红绿和表里的数一样
        { type: 'custom', silent: true, z: 4, data: labels.map((l) => [l.i, l.up ? ups[l.i] : downs[l.i]]), encode: { x: 0, y: 1 }, clip: false,
          renderItem: (params: { dataIndex: number }, api: RenderApi) => {
            const l = labels[params.dataIndex]
            const [px, py] = api.coord([api.value(0), api.value(1)])
            return { type: 'text', x: px, y: py + (l.up ? -8 : 15), style: { text: l.text, textAlign: 'center', textVerticalAlign: 'bottom', fontSize: 11, fontWeight: net ? 600 : 400, fontFamily: c.font,
              fill: !net || props.netPlain ? c.text2 : net[l.i] > 0 ? c.v('--good') : c.v('--bad') } }
          } },
      ],
    }
  }, [signature])
  if (!months.length) return <div ref={ref} className="muted">还没有数</div>
  const sq = (color: string, size = 10) => <span style={{ width: size, height: size, borderRadius: 2, background: color, display: 'inline-block' }} />
  const netKey = net && <span className="key"><span className="swatch" style={{ background: 'var(--text)' }} />{props.netLabel ?? '净变化'}</span>
  const rows = props.legendRows
  return (
    <div className="chart" ref={ref}>
      {rows ? rows.map((r, j) => (
        <div className="legend" key={r.label} style={j < rows.length - 1 ? { marginBottom: 4 } : undefined}>
          <span className="key" style={{ color: 'var(--text)' }}>{r.label}</span>
          {r.items.map((it) => <span className="key" key={it.label}>{sq(it.color)}{it.label}</span>)}
          {j === rows.length - 1 && netKey}
        </div>
      )) : (
        <div className="legend">
          {series.map((s) => <span className="key" key={s.key}>{sq(s.color)}{s.label}</span>)}
          {netKey}
        </div>
      )}
      <EChart build={build} height={own} label={props.label} onSize={setDrawn} onPick={props.onPick ? (i) => props.onPick!(Math.round(i)) : undefined} />
    </div>
  )
}

// 两条线比谁走得高（都从 1 起）：投资页的合起来和基准。一根轴，线 2px，指到哪个月写两边多少。
// area：第一条线和 1 那根线之间铺一层底色（回撤图：水面以下）
export function IndexLines(props: { points: { month: string; values: (number | null)[] }[]; series: { label: string; color: string }[]; label: string; area?: boolean }) {
  const { points, series } = props
  const [ref, width] = useWidth()
  const signature = JSON.stringify([points, series, props.area, width])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const m = { l: 48, r: 14, t: 10, b: 26 }
    const all = points.flatMap((p) => p.values).filter((v): v is number => v !== null)
    const ticks = niceTicks(Math.min(1, ...all), Math.max(1, ...all), 4)
    const iw = width - m.l - m.r
    const last = points.length - 1
    const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(iw / 64))))
    const pct = (v: number) => (Math.abs(v - 1) < 1e-9 ? '0%' : `${v > 1 ? '+' : ''}${((v - 1) * 100).toFixed(1)}%`)
    return {
      ...baseOption(c),
      grid: { left: m.l, right: m.r, top: m.t, bottom: m.b },
      tooltip: {
        ...tipBox(c), trigger: 'axis', axisPointer: { type: 'line', lineStyle: { color: c.v('--line-strong'), type: 'solid' } },
        formatter: (ps: { dataIndex: number }[]) => {
          const p = points[ps[0].dataIndex]
          return tipHtml(p.month, series.flatMap((s, k) => (p.values[k] === null ? [] : [{ name: s.label, value: pct(p.values[k] as number) }])))
        },
      },
      xAxis: { type: 'category', data: points.map((p) => p.month), boundaryGap: false, axisLine: { show: false }, axisTick: { show: false },
        // 隔着写月份，最后一个月总写；前一个离它太近就不写，不然叠在一起
        axisLabel: { ...axisText(c), interval: (i: number) => (i % every === 0 && ((last - i) / last) * iw > 44) || i === last, formatter: (mo: string) => mo.slice(2) } },
      yAxis: { type: 'value', min: ticks[0], max: ticks[ticks.length - 1], interval: ticks[1] - ticks[0],
        axisLabel: { ...axisText(c), formatter: pct }, splitLine: { lineStyle: { color: c.grid } } },
      series: series.map((s, k) => {
        const color = c.css(s.color)
        return {
          type: 'line', name: s.label, data: points.map((p) => p.values[k]), connectNulls: true, showSymbol: false, symbol: 'circle', symbolSize: 9,
          lineStyle: { color, width: 2 }, itemStyle: { color, borderColor: c.surface, borderWidth: 2 },
          ...(props.area && k === 0 ? { areaStyle: { origin: 1, color: alpha(c.down, 0.28) } } : {}),
          ...(k === 0 ? { markLine: { silent: true, symbol: 'none', label: { show: false }, data: [{ yAxis: 1 }], lineStyle: { color: c.v('--line-strong'), type: 'solid', width: 1 } } } : {}),
        }
      }),
    }
  }, [signature])
  if (points.length < 2) return <div ref={ref} className="muted">还不够画图</div>
  return (
    <div className="chart" ref={ref}>
      <div className="legend">{series.map((s) => <span className="key" key={s.label}><span className="swatch" style={{ background: s.color }} />{s.label}</span>)}</div>
      <EChart build={build} height={240} label={props.label} />
    </div>
  )
}

// 瀑布：从毛收益一步步减到净收益，再加上拆不开的到投资涨跌。合计的柱子从 0 起，别的柱子接着上一步
export function Waterfall(props: { steps: { label: string; value: number; total?: boolean }[]; currency: string; label: string }) {
  const { currency } = props
  const steps = props.steps.filter((s) => s.total || s.value !== 0)
  const [ref, width] = useWidth()
  const m = { l: 56, r: 10, t: 22, b: 40 }
  let run = 0
  const bars = steps.map((s) => {
    const from = s.total ? 0 : run
    const to = s.total ? s.value : run + s.value
    run = to
    return { ...s, from, to }
  })
  const slot = (width - m.l - m.r) / Math.max(1, bars.length)
  // 窄的时候放不下每一根的字：图上只写合计那几根，每一步列在图下面（手机上也没有提示框）。
  // 横轴的名字 12px 一个字，挨着的两个名字各占一半，加起来比一格宽就压在一起了
  const nameW = (label: string) => [...label].length * 12
  const narrow = slot < 52 || bars.some((x, i) => i > 0 && (nameW(x.label) + nameW(bars[i - 1].label)) / 2 + 6 > slot)
  const signature = JSON.stringify([bars, currency, width])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const ticks = niceTicks(Math.min(0, ...bars.flatMap((b) => [b.from, b.to])), Math.max(1, ...bars.flatMap((b) => [b.from, b.to])), 4)
    const bw = Math.max(8, Math.min(36, slot * 0.55))
    const fill = (b: (typeof bars)[number]) => c.css(b.total ? 'var(--asset-2)' : b.value >= 0 ? 'var(--up-2)' : 'var(--down-2)')
    return {
      ...baseOption(c),
      grid: { left: m.l, right: m.r, top: m.t, bottom: m.b },
      tooltip: { ...tipBox(c), trigger: 'axis', axisPointer: { type: 'shadow', z: 1, shadowStyle: { color: c.v('--surface-2'), opacity: 1 } },
        formatter: (ps: { dataIndex: number }[]) => tipHtml('', [{ name: bars[ps[0].dataIndex].label, value: money(bars[ps[0].dataIndex].value, currency, 0) }]) },
      xAxis: { type: 'category', data: bars.map((b) => b.label), axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { ...axisText(c), interval: 0, margin: 22, formatter: (name: string, i: number) => (!narrow || bars[i].total ? name : '') } },
      yAxis: { type: 'value', min: ticks[0], max: ticks[ticks.length - 1], interval: ticks[1] - ticks[0],
        axisLabel: { ...axisText(c), formatter: (v: number) => compact(v) }, splitLine: { lineStyle: { color: c.grid } } },
      series: [{
        type: 'custom', clip: false, data: bars.map((b, i) => [i, b.from, b.to]), encode: { x: 0, y: [1, 2] },
        markLine: { silent: true, symbol: 'none', label: { show: false }, data: [{ yAxis: 0 }], lineStyle: { color: c.v('--line-strong'), type: 'solid', width: 1 } },
        renderItem: (params: { dataIndex: number }, api: RenderApi) => {
          const i = params.dataIndex
          const b = bars[i]
          const [px, a] = api.coord([i, b.from])
          const [, z] = api.coord([i, b.to])
          const top = Math.min(a, z)
          const children: object[] = [{ type: 'rect', shape: { x: px - bw / 2, y: top, width: bw, height: Math.max(1, Math.abs(a - z)), r: 3 }, style: { fill: fill(b) } }]
          if (i < bars.length - 1) children.push({ type: 'line', shape: { x1: px + bw / 2, x2: px + slot - bw / 2, y1: z, y2: z }, style: { stroke: c.v('--line-strong'), lineWidth: 1 } })
          if (!narrow || b.total) children.push({ type: 'text', x: px, y: top - 6, style: { text: compact(b.value), textAlign: 'center', textVerticalAlign: 'bottom', fontSize: 11, fill: c.text2, fontFamily: c.font } })
          return { type: 'group', children }
        },
      }],
    }
  }, [signature])
  if (!steps.length) return <div ref={ref} className="muted">还没有数</div>
  return (
    <div className="chart" ref={ref}>
      <EChart build={build} height={240} label={props.label} />
      {narrow && (
        <table>
          <tbody>
            {bars.map((b) => (
              <tr key={b.label} className={b.total ? 'total' : undefined}><td>{b.label}</td><td className={b.total ? 'num' : 'num ' + cls(b.value)}>{b.total ? money(b.value, currency, 0) : signed(b.value, currency, 0)}</td></tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
