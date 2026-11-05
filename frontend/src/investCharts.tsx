// 「投资」页签的图：赚亏排名（往右赚、往左亏）、持仓分布（方块大小是占多少钱，同一类挨在一起）
import { useState } from 'react'
import { CLASS_COLOR, tipAt, useWidth } from './charts'
import { cls, money, pct, signed } from './fmt'

export type GainRow = { key: string; label: string; note?: string; value: number }

// 一只一行，都从同一根 0 线出发；数写在最右边，红绿和表里的数一样
export function GainBars(props: { rows: GainRow[]; total: number; totalLabel: string; currency: string; label: string }) {
  const { rows, total, totalLabel, currency } = props
  const up = Math.max(0, ...rows.map((r) => r.value))
  const down = Math.max(0, ...rows.map((r) => -r.value))
  const span = up + down || 1
  const zero = (down / span) * 100
  return (
    <div className="hbars gain-bars" role="img" aria-label={props.label}>
      {rows.map((r) => {
        const w = (Math.abs(r.value) / span) * 100
        return (
          <div className="hbar" key={r.key}>
            <span className="name" title={r.note ? `${r.label}（${r.note}）` : r.label}>{r.label}{r.note && <span className="muted">（{r.note}）</span>}</span>
            <span className="track" style={{ '--zero': `${zero}%` } as React.CSSProperties}>
              <span className={r.value >= 0 ? 'up' : 'down'} style={{ left: `${r.value >= 0 ? zero : zero - w}%`, width: `${w}%` }} />
            </span>
            <span className={'val ' + cls(r.value)}>{signed(r.value, currency, 0)}</span>
          </div>
        )
      })}
      <div className="hbar total">
        <span className="name">{totalLabel}</span>
        <span className={'val ' + cls(total)}>{signed(total, currency, 0)}</span>
      </div>
    </div>
  )
}

type Box = { x: number; y: number; w: number; h: number }

// 方块图的切法（Bruls 等 2000 的 squarified）：从大到小，沿短边排一行，再多放一块方块变得更扁就换下一行。items 要先从大到小排好
function squarify<T extends { value: number }>(items: T[], box: Box): (T & Box)[] {
  const out: (T & Box)[] = []
  const total = items.reduce((a, x) => a + x.value, 0)
  if (!total) return out
  const scale = (box.w * box.h) / total
  let { x, y, w, h } = box
  let i = 0
  while (i < items.length) {
    const side = Math.min(w, h)
    const flatness = (sum: number, big: number, small: number) => Math.max((side * side * big) / (sum * sum), (sum * sum) / (side * side * small))
    const big = items[i].value * scale
    let sum = big
    let small = big
    let j = i + 1
    while (j < items.length) {
      const a = items[j].value * scale
      if (flatness(sum + a, big, a) > flatness(sum, big, small)) break
      sum += a
      small = a
      j++
    }
    const thick = sum / side
    let at = 0
    for (const it of items.slice(i, j)) {
      const len = (it.value * scale) / thick
      out.push({ ...it, ...(w >= h ? { x, y: y + at, w: thick, h: len } : { x: x + at, y, w: len, h: thick }) })
      at += len
    }
    if (w >= h) {
      x += thick
      w -= thick
    } else {
      y += thick
      h -= thick
    }
    i = j
  }
  return out
}

export type MapItem = { key: string; label: string; cls: string; value: number; share: number | null; rows: [string, string][] }

// 持仓分布：方块大小是折本位币的市值，颜色是资产类别，同一类挨在一起。负数（卖出的期权、欠款）占不了面积，写在图下面
export function HoldingMap(props: { items: MapItem[]; classes: Record<string, string>; currency: string; label: string }) {
  const { items, classes, currency } = props
  const [ref, width] = useWidth()
  const [hover, setHover] = useState<string | null>(null)
  const H = width < 560 ? 260 : 320
  const shown = items.filter((x) => x.value > 0.5)
  const negative = items.filter((x) => x.value < -0.5)
  const groups = Object.entries(shown.reduce<Record<string, MapItem[]>>((a, x) => ({ ...a, [x.cls]: [...(a[x.cls] ?? []), x] }), {}))
    .map(([key, list]) => ({ key, value: list.reduce((a, x) => a + x.value, 0), list: [...list].sort((p, q) => q.value - p.value) }))
    .sort((p, q) => q.value - p.value)
  // 同一类的方块之间 2px，类和类之间 4px
  const cells = squarify(groups, { x: 0, y: 0, w: width, h: H }).flatMap((g) =>
    squarify(g.list, { x: g.x + 1, y: g.y + 1, w: Math.max(0, g.w - 2), h: Math.max(0, g.h - 2) }))
  const on = cells.find((c) => c.key === hover)
  return (
    <div className="chart hmap-chart" ref={ref}>
      <div className="legend">
        {groups.map((g) => <span className="key" key={g.key}><span className="sq" style={{ background: CLASS_COLOR[g.key] ?? 'var(--text-3)', marginRight: 0 }} />{classes[g.key] ?? g.key}</span>)}
      </div>
      {cells.length === 0 ? <div className="muted">还没有持仓</div> : (
        <div className="hmap" style={{ height: H }} role="img" aria-label={props.label}>
          {cells.map((c) => {
            const w = c.w - 2
            const h = c.h - 2
            return (
              <div key={c.key} className="hmap-cell" onMouseEnter={() => setHover(c.key)} onMouseLeave={() => setHover(null)}
                style={{ left: c.x + 1, top: c.y + 1, width: Math.max(0, w), height: Math.max(0, h), '--c': CLASS_COLOR[c.cls] ?? 'var(--text-3)' } as React.CSSProperties}>
                {w >= 52 && h >= 28 && <span className="nm">{c.label}</span>}
                {w >= 52 && h >= 48 && c.share !== null && <span className="pc">{pct(c.share)}</span>}
              </div>
            )
          })}
        </div>
      )}
      {negative.length > 0 && (
        <div className="legend hmap-neg">
          <span className="key muted">负数没画</span>
          {negative.map((x) => <span className="key" key={x.key}>{x.label} <span className="neg">{money(x.value, currency, 0)}</span></span>)}
        </div>
      )}
      {on && (
        <div className="tip" style={tipAt(on.x + on.w / 2, width, Math.min(on.y + on.h / 2, H - 80) + 30)}>
          <div style={{ marginBottom: 4, fontWeight: 600 }}>{on.label}</div>
          {on.rows.map(([k, v]) => <div className="row" key={k}><span>{k}</span><span>{v}</span></div>)}
        </div>
      )}
    </div>
  )
}
