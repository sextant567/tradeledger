import { Fragment, lazy, ReactNode, Suspense, useCallback, useEffect, useState, useTransition } from 'react'
import { api, Summary } from './api'
import { ICONS, Logo } from './icons'
import { PageSkeleton } from './skeleton'
import { ErrorBoundary } from './ui'

// 图表库大，每个页签用到才加载；打开的页签画好了，空下来再把别的页签也取回来，换页签不用再等（12-05 加的）
const PAGES = {
  overview: () => import('./pages/Overview'),
  loans: () => import('./pages/Loans'),
  accounts: () => import('./pages/Accounts'),
  moves: () => import('./pages/Moves'),
  rates: () => import('./pages/Rates'),
  monthly: () => import('./pages/Monthly'),
  chat: () => import('./pages/Chat'),
  settings: () => import('./pages/Settings'),
  journal: () => import('./pages/Journal'),
}
const Overview = lazy(PAGES.overview)
const Loans = lazy(PAGES.loans)
const Accounts = lazy(PAGES.accounts)
const Moves = lazy(PAGES.moves)
const Rates = lazy(PAGES.rates)
const Monthly = lazy(PAGES.monthly)
const Chat = lazy(PAGES.chat)
const Settings = lazy(PAGES.settings)
const Journal = lazy(PAGES.journal)
const preload = () => Object.values(PAGES).forEach((load) => void load().catch(() => {}))

// 左边一列导航，分三段：账本、交易、对话；设置贴在最下面。本位币在设置页上挑（12-05 从侧栏挪过去，存在库里，飞书也按它）
const TABS: { path: string; label: string; line?: boolean; end?: boolean }[] = [
  { path: 'overview', label: '总览' },
  { path: 'monthly', label: '每月' },
  { path: 'loans', label: '贷款' },
  { path: 'accounts', label: '账户' },
  { path: 'moves', label: '流水' },
  { path: 'rates', label: '汇率' },
  { path: 'journal', label: '交易', line: true },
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
  // 侧栏点了马上亮；内容换页签放在 transition 里：新页签的代码还没到时先留着旧的，不先闪一下骨架（12-05 加的）
  const [tab, setTab] = useState(currentTab)
  const [shown, setShown] = useState(currentTab)
  const [, startTransition] = useTransition()
  const [s, setS] = useState<Summary | null>(null)
  const [err, setErr] = useState<string | null>(null)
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

  // 取汇率、价格：打开页面时问一下（服务器一小时内取过的不再去取，回 cached，这时不用再读一遍）；不想等的话「汇率」页签上能马上取一次
  const refresh = useCallback(async () => {
    try {
      if ((await api('POST', '/api/refresh')).cached) return
    } catch (e: any) {
      setErr(e.message)
    }
    await reload()
  }, [reload])

  // 开着页面每 10 分钟重读一次（设置页换了本位币当场重读）。打开页面先读数，读到了再问汇率、价格：
  // 两个一起发的话服务器同时算，页面出来得更慢
  useEffect(() => {
    reload().then(() => {
      setTimeout(preload, 1000)
      return refresh()
    })
    const t = setInterval(reload, RELOAD_MS)
    return () => clearInterval(t)
  }, [reload]) // eslint-disable-line react-hooks/exhaustive-deps -- refresh 只在打开页面时问一次

  useEffect(() => {
    const onPop = () => {
      const t = currentTab()
      setTab(t)
      startTransition(() => setShown(t))
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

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
        {/* 最上面只写出错（取不到数这种）；缺哪种货币的汇率不写（12-05 去掉的：按 0 算，问数的卡片上会说折的数不全） */}
        {err && <div className="error" style={{ marginBottom: 'var(--gap)' }}>{err}</div>}
        {/* 等数、等页签的代码都画这个页签的骨架：和页签自己等数时画的一个样子，换的时候不跳 */}
        {!props ? <PageSkeleton tab={shown} /> : (
          <ErrorBoundary resetKeys={[shown]}>
            <Suspense fallback={<PageSkeleton tab={shown} />}>
              {shown === 'overview' && <Overview {...props} />}
              {shown === 'monthly' && <Monthly {...props} />}
              {shown === 'loans' && <Loans {...props} />}
              {shown === 'accounts' && <Accounts {...props} />}
              {shown === 'moves' && <Moves {...props} />}
              {shown === 'rates' && <Rates {...props} />}
              {shown === 'journal' && <Journal {...props} />}
              {shown === 'chat' && <Chat {...props} />}
              {shown === 'settings' && <Settings {...props} />}
            </Suspense>
          </ErrorBoundary>
        )}
      </main>
      {dlg}
    </div>
  )
}
