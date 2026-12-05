// 「投资」页签的图：赚亏排名（往右赚、往左亏）、持仓分布（方块大小是占多少钱，同一类挨在一起）
import { useCallback } from 'react'
import { CLASS_COLOR, useWidth } from './charts'
import { baseOption, blend, type ChartColors, EChart, tipBox, tipHtml } from './echart'
import { cls, money, pct, signed } from './fmt'
import { Tag } from './ui'

// note：名字后面括号里的小字（投资页写资产类别）；tag：名字后面的标签（账户页写归档、中转、销户）；sub：数下面再写一行小字（账户页写开了多久、年化）
export type GainRow = { key: string; label: string; note?: string; tag?: string; value: number; sub?: React.ReactNode }

// 一只一行，都从同一根 0 线出发；数写在最右边，红绿和表里的数一样
export function GainBars(props: { rows: GainRow[]; total: number; totalLabel: string; totalSub?: React.ReactNode; currency: string; label: string }) {
  const { rows, total, totalLabel, currency } = props
  const up = Math.max(0, ...rows.map((r) => r.value))
  const down = Math.max(0, ...rows.map((r) => -r.value))
  const span = up + down || 1
  const zero = (down / span) * 100
  return (
    <div className="hbars gain-bars" role="img" aria-label={props.label} style={{ '--rows': rows.length } as React.CSSProperties}>
      {rows.map((r) => {
        const w = (Math.abs(r.value) / span) * 100
        return (
          <div className="hbar" key={r.key}>
            <span className="name" title={r.note ? `${r.label}（${r.note}）` : r.label}>{r.label}{r.note && <span className="muted">（{r.note}）</span>}{r.tag && <Tag>{r.tag}</Tag>}</span>
            <span className="track" style={{ '--zero': `${zero}%` } as React.CSSProperties}>
              <span className={r.value >= 0 ? 'up' : 'down'} style={{ left: `${r.value >= 0 ? zero : zero - w}%`, width: `${w}%` }} />
            </span>
            <span className={'val ' + cls(r.value)}>{signed(r.value, currency, 0)}{r.sub && <div className="hint">{r.sub}</div>}</span>
          </div>
        )
      })}
      <div className="hbar total">
        <span className="name">{totalLabel}</span>
        <span className={'val ' + cls(total)}>{signed(total, currency, 0)}{props.totalSub && <div className="hint">{props.totalSub}</div>}</span>
      </div>
    </div>
  )
}

export type MapItem = { key: string; label: string; cls: string; value: number; share: number | null; rows: [string, string][] }

// 持仓分布：方块大小是折本位币的市值，颜色是资产类别，同一类挨在一起。负数（卖出的期权、欠款）占不了面积，写在图下面
export function HoldingMap(props: { items: MapItem[]; classes: Record<string, string>; currency: string; label: string }) {
  const { items, classes, currency } = props
  const [ref, width] = useWidth()
  const H = width < 560 ? 260 : 320
  const shown = items.filter((x) => x.value > 0.5)
  const negative = items.filter((x) => x.value < -0.5)
  const groups = Object.entries(shown.reduce<Record<string, MapItem[]>>((a, x) => ({ ...a, [x.cls]: [...(a[x.cls] ?? []), x] }), {}))
    .map(([key, list]) => ({ key, value: list.reduce((a, x) => a + x.value, 0), list: [...list].sort((p, q) => q.value - p.value) }))
    .sort((p, q) => q.value - p.value)
  const signature = JSON.stringify([groups, width, H])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => ({
    ...baseOption(c),
    tooltip: { ...tipBox(c), formatter: (p: { data: { rows?: [string, string][]; name: string } }) => (p.data.rows ? tipHtml(p.data.name, p.data.rows.map(([name, value]) => ({ name, value }))) : '') },
    series: [{
      type: 'treemap', left: 0, top: 0, width: '100%', height: '100%', roam: false, nodeClick: false, breadcrumb: { show: false }, visibleMin: 0, childrenVisibleMin: 0,
      // 同一类的方块之间 2px，类和类之间 4px；方块淡一点，字看得清
      levels: [{ itemStyle: { gapWidth: 4, borderWidth: 0, borderColor: c.surface } }, { itemStyle: { gapWidth: 2, borderWidth: 0, borderRadius: 4, borderColor: c.surface } }],
      label: { show: true, position: 'insideTopLeft', padding: [6, 8], color: c.text, fontSize: 12, lineHeight: 16, overflow: 'truncate',
        formatter: (p: { data: { name: string; pc?: string } }) => `{nm|${p.data.name}}${p.data.pc ? `\n${p.data.pc}` : ''}`,
        rich: { nm: { color: c.text, fontSize: 13, fontWeight: 600 } } },
      data: groups.map((g) => {
        const color = c.css(CLASS_COLOR[g.key] ?? 'var(--text-3)')
        return { name: classes[g.key] ?? g.key, value: g.value, children: g.list.map((x) => ({
          name: x.label, value: x.value, rows: x.rows, pc: x.share !== null ? pct(x.share) : undefined, itemStyle: { color: blend(color, c.surface, 0.42) },
        })) }
      }),
    }],
  }), [signature])
  return (
    <div className="chart hmap-chart" ref={ref}>
      <div className="legend">
        {groups.map((g) => <span className="key" key={g.key}><span className="sq" style={{ background: CLASS_COLOR[g.key] ?? 'var(--text-3)', marginRight: 0 }} />{classes[g.key] ?? g.key}</span>)}
      </div>
      {groups.length === 0 ? <div className="muted">还没有持仓</div> : <EChart key={H} build={build} height={H} label={props.label} />}
      {negative.length > 0 && (
        <div className="legend hmap-neg">
          <span className="key muted">负数没画</span>
          {negative.map((x) => <span className="key" key={x.key}>{x.label} <span className="neg">{money(x.value, currency, 0)}</span></span>)}
        </div>
      )}
    </div>
  )
}
