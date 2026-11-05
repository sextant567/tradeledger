import { Fragment, lazy, ReactNode, Suspense, useCallback, useEffect, useState } from 'react'
import { api, Summary } from './api'
import { BASES, clockAt, curName, money, rate, ymd } from './fmt'
import { ICONS, IconMoon, IconSun, Logo } from './icons'
import { ConfirmDialog, Dialog, ErrorBoundary } from './ui'

// 图表库大，每个页签用到才加载
const Overview = lazy(() => import('./pages/Overview'))
const Invest = lazy(() => import('./pages/Invest'))
const Loans = lazy(() => import('./pages/Loans'))
const Accounts = lazy(() => import('./pages/Accounts'))
const Moves = lazy(() => import('./pages/Moves'))
const Rates = lazy(() => import('./pages/Rates'))
const Monthly = lazy(() => import('./pages/Monthly'))
const Chat = lazy(() => import('./pages/Chat'))
const Settings = lazy(() => import('./pages/Settings'))
const Journal = lazy(() => import('./pages/Journal'))

// 左边一列导航，分三段：账本、交易、对话；设置贴在最下面。title 是页头上写的（不写就是 label）
const TABS: { path: string; label: string; title?: string; line?: boolean; end?: boolean }[] = [
  { path: 'overview', label: '总览' },
  { path: 'monthly', label: '每月' },
  { path: 'loans', label: '贷款' },
  { path: 'accounts', label: '账户' },
  { path: 'moves', label: '流水' },
  { path: 'rates', label: '汇率' },
  { path: 'invest', label: '投资', line: true },
  { path: 'journal', label: '交易', title: '交易日志' },
  { path: 'chat', label: '对话', line: true },
  { path: 'settings', label: '设置', end: true },
]
// 汇率、价格服务器在后台一小时取一次；开着页面每 10 分钟重读一次库里的数
const RELOAD_MS = 10 * 60 * 1000
const CLOCK_MS = 10 * 60 * 1000

// go('accounts#a3')：换到那个页签，# 后面是页签里要打开的那一条
export type PageProps = { s: Summary; reload: () => Promise<void>; open: (el: ReactNode | null) => void; go: (path: string) => void }

// 本位币记在这个浏览器里（只是看的偏好，不进库）
function savedBase(): string {
  try {
    const b = localStorage.getItem('tradeledger.base')
    return b && BASES.includes(b) ? b : 'CNY'
  } catch {
    return 'CNY'
  }
}

function currentTab(): string {
  const p = window.location.pathname.split('/')[1] ?? '' // 交易日志的页签也在地址里（/journal/behavior）
  return TABS.some((t) => t.path === p) ? p : 'overview'
}

// 浅色是默认的，深色只是看的偏好，记在这个浏览器里（第一屏的那一下在 index.html）；图表读 data-theme 跟着换
function useTheme(): [boolean, () => void] {
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === 'dark')
  const toggle = () => {
    const next = !dark
    setDark(next)
    if (next) document.documentElement.dataset.theme = 'dark'
    else delete document.documentElement.dataset.theme
    try {
      localStorage.setItem('tradeledger.appearance', next ? 'dark' : 'light')
    } catch {
      /* 存不了就只管这一次 */
    }
  }
  return [dark, toggle]
}

export default function App() {
  const [tab, setTab] = useState(currentTab)
  const [s, setS] = useState<Summary | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [dlg, setDlg] = useState<ReactNode | null>(null)
  const [base, setBase] = useState(savedBase)
  const [dark, toggleTheme] = useTheme()

  const reload = useCallback(async () => {
    try {
      setS(await api('GET', `/api/summary?base=${base}`))
      setErr(null)
    } catch (e: any) {
      setErr(e.message)
    }
  }, [base])

  function pickBase(b: string) {
    setBase(b)
    try {
      localStorage.setItem('tradeledger.base', b)
    } catch {
      /* 存不了就只管这一次 */
    }
  }

  // 取汇率、价格、嘉信：打开页面时问一下（服务器一小时内取过的不再去取），点「刷新汇率」是 force
  const refresh = useCallback(async (force = false) => {
    setRefreshing(true)
    try {
      await api('POST', '/api/refresh' + (force ? '?force=true' : ''))
    } catch (e: any) {
      setErr(e.message)
    }
    setRefreshing(false)
    await reload()
  }, [reload])

  // 换了本位币、开着页面每 10 分钟，重读一次
  useEffect(() => {
    reload()
    const t = setInterval(reload, RELOAD_MS)
    return () => clearInterval(t)
  }, [reload])

  useEffect(() => {
    refresh()
    const onPop = () => setTab(currentTab())
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps -- 只在打开页面时问一次

  // 窄屏导航横着一行放不下、横着拖：换了页签把它拖到中间看得见的地方（只横着拖导航那一行，不动整页）
  useEffect(() => {
    const bar = document.querySelector('nav.rail')
    const on = bar?.querySelector<HTMLElement>('a.on')
    if (bar && on) bar.scrollLeft += on.getBoundingClientRect().left - bar.getBoundingClientRect().left - (bar.clientWidth - on.offsetWidth) / 2
  }, [tab])

  const nav = useCallback((path: string) => {
    window.history.pushState(null, '', '/' + path)
    window.dispatchEvent(new PopStateEvent('popstate')) // 这里和交易页（journal/router.ts）都听它：已经在交易页时再点侧栏，页面也跟着地址变
    window.scrollTo(0, 0)
  }, [])

  function go(path: string, e: React.MouseEvent) {
    e.preventDefault()
    nav(path)
  }

  const props: PageProps | null = s ? { s, reload, open: setDlg, go: nav } : null
  const current = TABS.find((t) => t.path === tab)
  return (
    <div className="shell">
      <nav className="rail" aria-label="页签">
        <a className="logo" href="/overview" title="TradeLedger" onClick={(e) => go('overview', e)}><Logo /></a>
        {TABS.map((t) => (
          <Fragment key={t.path}>
            {t.line && <hr />}
            <a href={'/' + t.path} className={'item' + (tab === t.path ? ' on' : '') + (t.end ? ' end' : '')} aria-current={tab === t.path ? 'page' : undefined} onClick={(e) => go(t.path, e)}>
              {ICONS[t.path]}
              <span>{t.label}</span>
            </a>
          </Fragment>
        ))}
      </nav>
      <div className="main">
        <header className="topbar">
          <div className="crumb">
            <span className="brand">TradeLedger</span>
            <h1>{current?.title ?? current?.label}</h1>
            {s && <Status s={s} refreshing={refreshing} />}
          </div>
          <div className="tools">
            <Clock />
            <span className="seg" role="group" aria-label="本位币" title="汇总、折算用哪种货币">
              {BASES.map((b) => <button key={b} className={b === base ? 'on' : ''} aria-pressed={b === base} onClick={() => pickBase(b)}>{curName(b)}</button>)}
            </span>
            <button className="btn" onClick={() => refresh(true)} disabled={refreshing}>{refreshing ? '取数中…' : '刷新汇率'}</button>
            <button className="btn" onClick={() => setDlg(<Changes onClose={() => setDlg(null)} reload={reload} />)}>修改记录</button>
            <button className="btn icon" title={dark ? '换成浅色' : '换成深色'} aria-label={dark ? '换成浅色' : '换成深色'} onClick={toggleTheme}>{dark ? <IconSun /> : <IconMoon />}</button>
          </div>
        </header>
        <main className="page">
          {err && <div className="error" style={{ marginBottom: 'var(--gap)' }}>{err}</div>}
          {!props ? <div className="muted">读数中…</div> : (
            <ErrorBoundary resetKeys={[tab]}>
              <Suspense fallback={<div className="muted">读数中…</div>}>
                {tab === 'overview' && <Overview {...props} />}
                {tab === 'monthly' && <Monthly {...props} />}
                {tab === 'loans' && <Loans {...props} />}
                {tab === 'accounts' && <Accounts {...props} />}
                {tab === 'moves' && <Moves {...props} />}
                {tab === 'rates' && <Rates {...props} />}
                {tab === 'invest' && <Invest {...props} />}
                {tab === 'journal' && <Journal {...props} />}
                {tab === 'chat' && <Chat {...props} />}
                {tab === 'settings' && <Settings {...props} />}
              </Suspense>
            </ErrorBoundary>
          )}
        </main>
      </div>
      {dlg}
    </div>
  )
}

// 标题下面只在出了岔子时写一行：缺汇率。现在的汇率在「汇率」页签最上面，不在每个页签的标题下面都写一遍；
// 汇率、价格这一次没取全不写（10-25 定的）：用的是上次的，差不了多少。汇率旧了几天的，汇率页签那张卡片上写是哪天的；
// 持仓的价格是哪天的写在账户的持仓表里，一次都没取到的在提醒里写。
// 缺汇率在「取数中」的时候不写：多半是新加的货币，取完就有了；取完还缺才写（10-26 定的）
function Status({ s, refreshing }: { s: Summary; refreshing: boolean }) {
  const missing: string[] = refreshing ? [] : s.missing_rates ?? []
  if (!missing.length) return null
  return (
    <div className="status">
      {missing.length > 0 && <span className="tag red">缺{missing.map(curName).join('、')}的汇率，先按 0 算</span>}
    </div>
  )
}

// 右上角的北京时间：电脑的时钟按授时服务器校过（后端去问），每秒跳一下，十分钟再对一次；没对上就按电脑的时钟走
function Clock() {
  const [offset, setOffset] = useState(0)
  const [now, setNow] = useState(Date.now)

  useEffect(() => {
    const ask = () => api<{ offset_ms?: number }>('GET', '/api/clock')
      .then((r) => r.offset_ms !== undefined && setOffset(r.offset_ms), () => {})
    ask()
    const t = setInterval(ask, CLOCK_MS)
    return () => clearInterval(t)
  }, [])

  useEffect(() => {
    let t = 0
    const tick = () => {
      const n = Date.now() + offset
      setNow(n)
      t = window.setTimeout(tick, 1000 - (n % 1000) + 5) // 对准整秒跳
    }
    tick()
    return () => clearTimeout(t)
  }, [offset])

  const bj = clockAt(now)
  const et = clockAt(now, 'America/New_York')
  return (
    <span className="clock" title={`美东 ${et.day} ${et.time}`}>
      北京 {bj.day} <b>{bj.time}</b>
    </span>
  )
}

const TABLE_NAMES: Record<string, string> = {
  accounts: '账户', loans: '贷款', loan_payments: '还款', balances: '余额', positions: '持仓', trades: '买卖',
  dca_plans: '定投计划', moves: '流水', rates: '汇率', trade_notes: '交易笔记', setups: '交易策略', journal_days: '日记',
}
const OP = { insert: '加', update: '改', delete: '删' } as Record<string, string>

function Changes({ onClose, reload }: { onClose: () => void; reload: () => Promise<void> }) {
  const [rows, setRows] = useState<any[] | null>(null)
  const [confirm, setConfirm] = useState<ReactNode | null>(null)
  const load = useCallback(() => api('GET', '/api/changes?limit=200').then(setRows), [])
  useEffect(() => { load() }, [load])
  const desc = (c: any) => {
    const r = c.after ?? c.before ?? {}
    if (r.name) return r.name
    if (c.tbl === 'trade_notes') return r.trade_id
    if (c.tbl === 'journal_days') return r.day
    const when = r.on_date || r.paid_on ? ` · ${ymd(r.on_date ?? r.paid_on)}` : ''
    if (c.tbl === 'moves') return `${money(Number(r.from_amount), r.from_currency)} → ${money(Number(r.to_amount), r.to_currency)}${when}`
    if (c.tbl === 'loan_payments') return (r.period ? `第 ${r.period} 期 ` : '提前还 ') + r.amount + when
    if (c.tbl === 'rates') return `1 ${curName(r.currency)} = ${rate(Number(r.cny))} 人民币${when}`
    if (c.tbl === 'positions') return `${r.symbol} ${r.quantity} 股${when}`
    if (c.tbl === 'trades') return `${r.side === 'sell' ? '卖' : '买'} ${r.symbol} ${r.quantity} 股 ${money(Number(r.amount), r.currency)}${when}`
    return (r.amount ? (r.currency ? money(Number(r.amount), r.currency) : r.amount) : '') + when
  }
  return (
    <Dialog title="修改记录" wide onClose={onClose}>
      <div className="hint" style={{ marginBottom: 'var(--pad)' }}>每改一行记一条。「放回去」：加的删掉、改的改回去、删的加回来（放回去本身也记一条）</div>
      <div className="scroll" style={{ maxHeight: '60vh' }}>
        <table>
          <thead><tr><th>时间</th><th>哪张表</th><th>操作</th><th>哪一条</th><th /></tr></thead>
          <tbody>
            {rows?.map((c) => (
              <tr key={c.id}>
                <td className="muted nw">{c.at.slice(5, 16).replace('T', ' ')}</td>
                <td className="nw">{TABLE_NAMES[c.tbl] ?? c.tbl} <span className="muted">#{c.pk}</span></td>
                <td className="nw">{OP[c.op]}</td>
                <td>{desc(c)}</td>
                <td className="num"><button className="btn small" onClick={() => setConfirm(
                  <ConfirmDialog title="放回去" text={`把这条「${OP[c.op]}${TABLE_NAMES[c.tbl] ?? c.tbl}」放回去？`}
                    onOk={() => api('POST', `/api/changes/${c.id}/revert`)} onDone={() => { load(); reload() }} onClose={() => setConfirm(null)} />,
                )}>放回去</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows?.length === 0 && <div className="muted">还没有修改</div>}
      </div>
      <div className="actions"><button className="btn" onClick={onClose}>关</button></div>
      {confirm}
    </Dialog>
  )
}
