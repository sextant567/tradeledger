import type { ReactNode } from 'react'

// 等数的时候画这一页的样子（骨架，12-05 换掉了 Logo 的三根 K 线：那个画在页面当中，数到了整页一跳，切页签还会先后闪两次）。
// 用的是真的 .tiles、.card、表格这些类，框马上画在最后的位置，里面的灰条晚一点淡出来（styles.css 的 .skel）；数到了原地填进去。
// 页签还没加载完（App 的 Suspense）、整页的数还没到、页签自己的数还没到，画的都是这里同一个样子，换的时候不变形

/** 一根灰条：在字的地方高 1em，跟着那一行的字号；给了 h 是一整块（按钮；高过 100 的是图，颜色浅一档，不压过别的） */
export function Bar({ w, h }: { w?: number | string; h?: number }) {
  return <i className={'skel' + (h ? ' block' : '') + (h && h > 100 ? ' area' : '')} style={{ width: w, height: h }} aria-hidden />
}

/** 卡片里、展开的行里的几行字 */
export function SkelLines({ n = 3 }: { n?: number }) {
  return <div className="skel-lines" role="status" aria-label="加载中">{Array.from({ length: n }, (_, i) => <Bar key={i} />)}</div>
}

/** 一排数字块：标题、数、下面一行小字（打头那块的小字是两行：比期初多少、其中新纳入账户） */
function Tiles({ n, hero = true }: { n: number; hero?: boolean }) {
  return (
    <div className="tiles">
      {Array.from({ length: n }, (_, i) => (
        <div key={i} className={'tile' + (hero && i === 0 ? ' hero' : '')}>
          <div className="label"><Bar w="45%" /></div>
          <div className="value"><Bar w={hero && i === 0 ? '62%' : '58%'} /></div>
          <div className="note"><Bar w="78%" />{hero && i === 0 && <><br /><Bar w="48%" /></>}</div>
        </div>
      ))}
    </div>
  )
}

/** 一张表：表头一行、下面 rows 行；第一列是名称，后面是数，靠右 */
function Rows({ rows, cols }: { rows: number; cols: number }) {
  const cells = (tag: 'th' | 'td', r: number) => Array.from({ length: cols }, (_, c) => {
    const Cell = tag
    return <Cell key={c} className={c ? 'num' : undefined}><Bar w={c ? 56 + ((r + c) % 3) * 14 : 96 + (r % 3) * 24} /></Cell>
  })
  return (
    <div className="scroll">
      <table>
        <thead><tr>{cells('th', 0)}</tr></thead>
        <tbody>{Array.from({ length: rows }, (_, r) => <tr key={r}>{cells('td', r)}</tr>)}</tbody>
      </table>
    </div>
  )
}

/** 一张卡片：标题（右边可以有一排按钮），下面是图（chart 是图的高度）、表或者几行字 */
export function SkelCard({ title = 140, tools, chart, rows, cols = 4, lines, className }: {
  title?: number; tools?: number; chart?: number; rows?: number; cols?: number; lines?: number; className?: string
}) {
  return (
    <div className={'card' + (className ? ` ${className}` : '')} aria-busy="true">
      <h2><span className="t">{title > 0 && <Bar w={title} />}</span>{tools && <span className="tools"><Bar w={tools} h={28} /></span>}</h2>
      {chart && <Bar h={chart} />}
      {rows && <Rows rows={rows} cols={cols} />}
      {lines && <SkelLines n={lines} />}
    </div>
  )
}

/** 页签最上面那一排筛选（每月的时间范围和往年、交易页的账户和筛选）：左边几块和真的一样宽，窄了一样折行 */
function Head({ left, right }: { left: number[]; right?: number }) {
  return (
    <header className="page-head">
      <span className="tools">{left.map((w, i) => <Bar key={i} w={w} h={28} />)}</span>
      {right && <Bar w={right} h={28} />}
    </header>
  )
}

/** 交易页页签下面的内容：一排数，两张图 */
export function JournalBodySkeleton() {
  return (
    <>
      <Tiles n={5} hero={false} />
      <div className="grid2 even"><SkelCard chart={260} /><SkelCard chart={260} /></div>
      <SkelCard rows={6} cols={6} />
    </>
  )
}

/** 对话页的会话还在取：一句问、一段答 */
export function ChatSkeleton() {
  return (
    <div className="msgs" role="status" aria-label="加载中">
      <div className="msg user"><Bar w={220} h={40} /></div>
      <div className="msg bot"><SkelLines n={3} /></div>
    </div>
  )
}

// 每个页签的样子，照 1440 宽时的排法；只有提醒这种有没有说不准的不画
const PAGES: Record<string, () => ReactNode> = {
  overview: () => (
    <>
      <Tiles n={5} />
      <div className="split">
        <SkelCard className="main" title={60} tools={130} chart={308} />
        <SkelCard className="side" title={70} tools={90} rows={5} cols={3} />
        <SkelCard className="main" title={60} rows={4} cols={4} />
        <SkelCard className="side" title={110} rows={4} cols={2} />
      </div>
      <SkelCard title={60} rows={5} cols={6} />
    </>
  ),
  monthly: () => (
    <>
      <Head left={[296, 96]} />
      <Tiles n={5} />
      <SkelCard title={220} chart={240} />
      <div className="grid2 even">
        <SkelCard title={150} chart={360} />
        <SkelCard title={130} tools={300} rows={8} cols={4} />
      </div>
      <SkelCard title={40} rows={12} cols={8} />
    </>
  ),
  loans: () => (
    <div className="stack">
      <SkelCard title={100} rows={4} cols={6} />
      <SkelCard title={40} tools={90} rows={6} cols={8} />
    </div>
  ),
  accounts: () => (
    <>
      <SkelCard title={40} tools={90} rows={12} cols={7} />
      <SkelCard title={80} tools={110} rows={3} cols={6} />
    </>
  ),
  moves: () => (
    <div className="stack">
      <div className="grid2 even"><SkelCard title={70} rows={3} cols={5} /><SkelCard title={90} rows={3} cols={3} /></div>
      <SkelCard title={40} tools={90} rows={12} cols={8} />
    </div>
  ),
  rates: () => (
    <>
      <Tiles n={2} hero={false} />
      <SkelCard title={0} tools={260} chart={290} />
    </>
  ),
  journal: () => (
    <>
      <Head left={[220]} right={300} />
      <div className="skel-nav"><Bar h={38} /></div>
      <JournalBodySkeleton />
    </>
  ),
  chat: () => (
    <div className="chat">
      <aside className="chat-side"><Bar h={34} /><SkelLines n={6} /></aside>
      <section className="chat-main" />
    </div>
  ),
  settings: () => (
    <div className="settings stack">
      <SkelCard title={60} tools={160} />
      <SkelCard title={40} lines={4} />
      <SkelCard title={40} lines={5} />
      <SkelCard title={100} lines={4} />
    </div>
  ),
}

export function PageSkeleton({ tab }: { tab: string }) {
  return <div role="status" aria-label="加载中">{(PAGES[tab] ?? PAGES.overview)()}</div>
}
