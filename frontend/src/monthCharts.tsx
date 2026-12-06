// 「报表」的归因图：一期一根柱，按类别叠起来：往上的从 0 往上叠，往下的从 0 往下叠，一类一个分类色（docs/ui.md 第 6.3 节），调淡了当底；
// 色块中间嵌一根窄的实心柱，从 0 到净资产变动，涨绿跌红，叠完剩下多少一眼看得出。
// 12-05 改的：以前净资产变动是压在色块上的一道横线，最要看的数画得最细，看不出涨跌
import { useCallback, useState } from 'react'
import { niceTicks, useWidth } from './charts'
import { axisText, baseOption, type ChartColors, EChart, tipBox, tipHtml } from './echart'
import { cls, compact, money, num, signed } from './fmt'

// down：这一块是负数（往下）时用的颜色，不填和往上一样
export type BarSeries = { key: string; label: string; color: string; down?: string }

// renderItem 拿到的东西：图上用到的几样
type RenderApi = { value: (i: number) => number; coord: (v: number[]) => number[] }

export function MonthBars(props: {
  months: string[]
  series: BarSeries[]
  values: Record<string, number[]>
  net: number[]
  netLabel: string
  currency: string
  partialLast?: boolean
  label: string
  // 点一期：挑中的那一期底下铺一层底色
  picked?: number | null
  onPick?: (i: number) => void
  // 不是一个月一根时（按季、按年）：横轴上写什么、提示框的标题，不给的是月份
  axisOf?: (i: number) => string
  titleOf?: (i: number) => string
}) {
  const { months, series, values, net, currency } = props
  const [ref, width] = useWidth()
  const own = 280
  // 和旁边的卡片等高时图比自己的高度高，头上的数写不写得下要按真实的高度算
  const [drawn, setDrawn] = useState(0)
  const H = Math.max(own, drawn)
  const signature = JSON.stringify([months, series, values, net, props.picked, props.partialLast, width, H, currency,
    months.map((_, i) => [props.axisOf?.(i), props.titleOf?.(i)])])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const m = { l: 56, r: 12, t: 12, b: 28 }
    const pad = 18 // 最上、最下的刻度外面留一点地方写数
    const iw = width - m.l - m.r
    const ih = H - m.t - m.b
    const v = (k: string, i: number) => values[k]?.[i] ?? 0
    const ups = months.map((_, i) => series.reduce((a, s) => a + Math.max(0, v(s.key, i)), 0))
    const downs = months.map((_, i) => series.reduce((a, s) => a + Math.min(0, v(s.key, i)), 0))
    const ticks = niceTicks(Math.min(0, ...downs), Math.max(1, ...ups), 5)
    const y0 = ticks[0]
    const y1 = ticks[ticks.length - 1]
    const y = (val: number) => m.t + ih - pad - ((val - y0) / (y1 - y0)) * (ih - pad * 2)
    const slot = iw / months.length
    const bw = Math.max(4, Math.min(24, slot * 0.6))
    // 净额柱是色块的四成宽，最窄 3px；色块够宽（12px 以上）才在净额柱外面描一圈底色，窄了描边会把色块盖没
    const nw = Math.max(3, Math.round(bw * 0.42))
    const ring = bw >= 12
    const cx = (i: number) => m.l + slot * (i + 0.5)
    const every = Math.max(1, Math.ceil(months.length / Math.max(2, Math.floor(iw / 56))))
    const last = months.length - 1
    // 放不下每个月都写月份时隔着写，最近一个月总写
    const axisLabeled = (i: number) => (i % every === 0 || i === last) && (Math.abs(cx(i) - cx(last)) > 30 || i === last)
    const fill = (s: BarSeries, x: number) => c.css(x < 0 && s.down ? s.down : s.color)
    const tiny = (x: number) => Math.abs(x) < 0.5
    // 色块调淡当底，净额柱压在上面看得清、类别还认得出；深色底上少调一点（styles.css 的 --ghost）
    const ghost = Number(c.v('--ghost')) || 0.5

    // 柱子头上写净资产变动：涨的在往上那摞的上面，跌的在往下那摞的下面，红绿和表里一样。写得下才写：
    // 不压左右两个月的柱子、不压已经写了的数、不出图；从最近一个月往前排，最近一个月总先占位
    type Box = [number, number, number, number] // 左、右、上、下
    const hits = (a: Box, b: Box) => a[0] < b[1] && b[0] < a[1] && a[2] < b[3] && b[2] < a[3]
    const column = (j: number): Box => [cx(j) - bw / 2 - 5, cx(j) + bw / 2 + 5, y(ups[j]) - 2, y(downs[j]) + 2]
    const labels: { i: number; text: string }[] = []
    const taken: Box[] = []
    for (let i = last; i >= 0; i--) {
      const n = net[i]
      if (tiny(n)) continue
      const text = (n > 0 ? '+' : '') + (Math.abs(n) >= 1e4 ? compact(n) : num(Math.round(n), 0))
      const w = [...text].reduce((a, ch) => a + (ch > ' ' ? 11 : 6.5), 0)
      const ly = n > 0 ? y(ups[i]) - 8 : y(downs[i]) + 15
      const box: Box = [cx(i) - w / 2, cx(i) + w / 2, ly - 11, ly + 3]
      // 数比一根柱子宽：它盖得到的每个月都要看（月份多的时候一个数盖好几个月）
      const near = months.map((_, j) => j).filter((j) => j !== i && Math.abs(cx(j) - cx(i)) < w / 2 + bw / 2 + 6).map(column)
      // 数和数之间至少隔 6px，挨着写读不清
      const spaced: Box = [box[0] - 6, box[1] + 6, box[2], box[3]]
      if (box[0] < m.l - 4 || box[1] > width - 2 || near.some((b) => hits(box, b)) || taken.some((b) => hits(spaced, b))) continue
      taken.push(box)
      labels.push({ i, text })
    }
    return {
      ...baseOption(c),
      grid: { left: m.l, right: m.r, top: m.t + pad, bottom: m.b + pad },
      // 指到的那个月铺的底色画在柱子下面（z 1，柱子是 2）：ECharts 默认 50，不透明的底色盖住柱子，指到哪个月哪个月就没了
      tooltip: {
        ...tipBox(c), trigger: 'axis', axisPointer: { type: 'shadow', z: 1, shadowStyle: { color: c.v('--surface-2'), opacity: 1 } },
        formatter: (ps: { dataIndex: number }[]) => {
          const i = ps[0].dataIndex
          const title = `${props.titleOf ? props.titleOf(i) : months[i]}${props.partialLast && i === last ? '（截至今日）' : ''}`
          return tipHtml(title, [
            ...series.filter((s) => v(s.key, i)).map((s) => ({ name: s.label, value: money(v(s.key, i), currency, 0), color: fill(s, v(s.key, i)) })),
            { name: props.netLabel, value: money(net[i], currency, 0), bold: true },
          ])
        },
      },
      xAxis: { type: 'category', data: months, axisLine: { show: false }, axisTick: { show: false },
        // 月份写在图的最下面，往下的那摞头上的数不压它
        axisLabel: { ...axisText(c), margin: 10 + pad, interval: (i: number) => axisLabeled(i), formatter: (mo: string, i: number) => (props.axisOf ? props.axisOf(i) : props.partialLast && i === last ? '本月' : mo.slice(2)) } },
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
          itemStyle: { color: (p: { value: number }) => fill(s, p.value), opacity: ghost, borderColor: c.surface, borderWidth: 1, borderRadius: 2 },
          ...(k === 0 ? { markLine: { silent: true, symbol: 'none', label: { show: false }, data: [{ yAxis: 0 }], lineStyle: { color: c.v('--line-strong'), type: 'solid', width: 1 } } } : {}),
        })),
        // 净额柱：从 0 到净资产变动，压在色块中间
        { type: 'custom', silent: true, z: 3, data: net.map((n, i) => [i, tiny(n) ? 0 : n]), encode: { x: 0, y: 1 },
          renderItem: (params: { dataIndex: number }, api: RenderApi) => {
            const n = net[params.dataIndex]
            if (tiny(n)) return null
            const [px, a] = api.coord([api.value(0), 0])
            const [, z] = api.coord([api.value(0), n])
            return { type: 'rect', shape: { x: px - nw / 2, y: Math.min(a, z), width: nw, height: Math.max(1, Math.abs(a - z)), r: nw >= 6 ? 2 : 1 },
              style: { fill: n > 0 ? c.up : c.down, ...(ring ? { stroke: c.surface, lineWidth: 2 } : {}) } }
          } },
        // 头上写的数：红绿和表里的数一样
        { type: 'custom', silent: true, z: 4, data: labels.map((l) => [l.i, net[l.i] > 0 ? ups[l.i] : downs[l.i]]), encode: { x: 0, y: 1 }, clip: false,
          renderItem: (params: { dataIndex: number }, api: RenderApi) => {
            const l = labels[params.dataIndex]
            const [px, py] = api.coord([api.value(0), api.value(1)])
            const up = net[l.i] > 0
            return { type: 'text', x: px, y: py + (up ? -8 : 15), style: { text: l.text, textAlign: 'center', textVerticalAlign: 'bottom', fontSize: 11, fontWeight: 600, fontFamily: c.font,
              fill: up ? c.v('--good') : c.v('--bad') } }
          } },
      ],
    }
  }, [signature])
  if (!months.length) return <div ref={ref} className="muted">暂无数据</div>
  const sq = (background: string, opacity: number | string = 1) => <span style={{ width: 10, height: 10, borderRadius: 2, background, opacity, display: 'inline-block' }} />
  return (
    <div className="chart" ref={ref}>
      <div className="legend">
        {series.map((s) => <span className="key" key={s.key}>{sq(s.color, 'var(--ghost)')}{s.label}</span>)}
        {/* 净额柱：涨的绿、跌的红，方块左绿右红 */}
        <span className="key">{sq('linear-gradient(90deg, var(--up-fill) 50%, var(--down-fill) 50%)')}{props.netLabel}</span>
      </div>
      <EChart build={build} height={own} label={props.label} onSize={setDrawn} onPick={props.onPick ? (i) => props.onPick!(Math.round(i)) : undefined} />
    </div>
  )
}

// 瀑布：「每月」页净资产从期初一类一类加减到期末。合计的柱子从 0 起，别的柱子接着上一步
export function Waterfall(props: { steps: { label: string; value: number; total?: boolean; color?: string }[]; currency: string; label: string }) {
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
    const fill = (b: (typeof bars)[number]) => c.css(b.total ? 'var(--text-3)' : b.color ?? 'var(--text-3)')  // 每一步用它那一类的颜色，增减看柱子往上还是往下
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
  if (!steps.length) return <div ref={ref} className="muted">暂无数据</div>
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
