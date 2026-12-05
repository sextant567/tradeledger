import { Fragment, lazy, ReactNode, Suspense, useCallback, useEffect, useState } from 'react'
import { api, Summary } from './api'
import { curName } from './fmt'
import { ICONS, Logo } from './icons'
import { ErrorBoundary } from './ui'

// 图表库大，每个页签用到才加载
const Overview = lazy(() => import('./pages/Overview'))
const Reports = lazy(() => import('./pages/Reports'))
const Invest = lazy(() => import('./pages/Invest'))
const Loans = lazy(() => import('./pages/Loans'))
const Accounts = lazy(() => import('./pages/Accounts'))
const Moves = lazy(() => import('./pages/Moves'))
const Rates = lazy(() => import('./pages/Rates'))
const Monthly = lazy(() => import('./pages/Monthly'))
const Chat = lazy(() => import('./pages/Chat'))
const Settings = lazy(() => import('./pages/Settings'))
const Journal = lazy(() => import('./pages/Journal'))

// 左边一列导航，分三段：账本、交易、对话；设置贴在最下面。本位币在设置页上挑（12-05 从侧栏挪过去，存在库里，飞书也按它）
const TABS: { path: string; label: string; line?: boolean; end?: boolean }[] = [
  { path: 'overview', label: '总览' },
  { path: 'reports', label: '报表' },
  { path: 'monthly', label: '每月' },
  { path: 'loans', label: '贷款' },
  { path: 'accounts', label: '账户' },
  { path: 'moves', label: '流水' },
  { path: 'rates', label: '汇率' },
  { path: 'invest', label: '投资', line: true },
  { path: 'journal', label: '交易' },
  { path: 'chat', label: '对话', line: true },
  { path: 'settings', label: '设置', end: true },
]
// 汇率、价格服务器在后台一小时取一次；开着页面每 10 分钟重读一次库里的数
const RELOAD_MS = 10 * 60 * 1000

// go('accounts#a3')：换到那个页签，# 后面是页签里要打开的那一条
export type PageProps = { s: Summary; reload: () => Promise<void>; open: (el: ReactNode | null) => void; go: (path: string) => void }

function currentTab(): string {
  const p = window.location.pathname.split('/')[1] ?? '' // 交易日志的页签也在地址里（/journal/behavior）
  return TABS.some((t) => t.path === p) ? p : 'overview'
}

export default function App() {
  const [tab, setTab] = useState(currentTab)
  const [s, setS] = useState<Summary | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [dlg, setDlg] = useState<ReactNode | null>(null)

  // 汇总、折算按设置页上挑的本位币（s.base），各页签取数时带上它
  const reload = useCallback(async () => {
    try {
      setS(await api('GET', '/api/summary'))
      setErr(null)
    } catch (e: any) {
      setErr(e.message)
    }
  }, [])

  // 取汇率、价格：打开页面时问一下（服务器一小时内取过的不再去取）；不想等的话「汇率」页签上能马上取一次
  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      await api('POST', '/api/refresh')
    } catch (e: any) {
      setErr(e.message)
    }
    setRefreshing(false)
    await reload()
  }, [reload])

  // 开着页面每 10 分钟重读一次（设置页换了本位币当场重读）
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
      <main className="page">
        {err && <div className="error" style={{ marginBottom: 'var(--gap)' }}>{err}</div>}
        {s && <MissingRates s={s} refreshing={refreshing} />}
        {!props ? <div className="muted">读数中…</div> : (
          <ErrorBoundary resetKeys={[tab]}>
            <Suspense fallback={<div className="muted">读数中…</div>}>
              {tab === 'overview' && <Overview {...props} />}
              {tab === 'reports' && <Reports {...props} />}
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
      {dlg}
    </div>
  )
}

// 缺汇率的货币按 0 折算，总数会少，每个页签最上面都写。现在的汇率在「汇率」页签最上面，不在每个页签上都写一遍；
// 汇率、价格后台这一次没取全不写（10-25 定的）：用的是上次的，差不了多少。汇率旧了几天的，汇率页签那张卡片上写是哪天的；
// 持仓的价格是哪天的写在账户的持仓表里，一次都没取到的在提醒里写。
// 在「取数中」的时候不写：多半是新加的货币，取完就有了；取完还缺才写（10-26 定的）
function MissingRates({ s, refreshing }: { s: Summary; refreshing: boolean }) {
  const missing: string[] = refreshing ? [] : s.missing_rates ?? []
  if (!missing.length) return null
  return <div className="error" style={{ marginBottom: 'var(--gap)' }}>缺{missing.map(curName).join('、')}的汇率，先按 0 算</div>
}
