import { ReactNode, useCallback, useEffect, useState } from 'react'
import { api, Summary } from './api'
import { byCurrency, md, num, ymd } from './fmt'
import { ConfirmDialog, Dialog, FormDialog } from './ui'
import Overview from './pages/Overview'
import Loans from './pages/Loans'
import Accounts from './pages/Accounts'
import Moves from './pages/Moves'
import Rates from './pages/Rates'

const TABS = [
  { path: 'overview', label: '总览' },
  { path: 'loans', label: '贷款' },
  { path: 'accounts', label: '账户' },
  { path: 'moves', label: '流水' },
  { path: 'rates', label: '汇率' },
]
const REFRESH_MS = 5 * 60 * 1000

export type PageProps = { s: Summary; reload: () => Promise<void>; open: (el: ReactNode | null) => void }

function currentTab(): string {
  const p = window.location.pathname.replace(/^\//, '')
  return TABS.some((t) => t.path === p) ? p : 'overview'
}

export default function App() {
  const [tab, setTab] = useState(currentTab)
  const [s, setS] = useState<Summary | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [dlg, setDlg] = useState<ReactNode | null>(null)

  const reload = useCallback(async () => {
    try {
      setS(await api('GET', '/api/summary'))
      setErr(null)
    } catch (e: any) {
      setErr(e.message)
    }
  }, [])

  // 打开页面时先用库里的数，再去取汇率、价格、嘉信，取完再刷一次；开着页面每 5 分钟一次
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

  useEffect(() => {
    reload().then(() => refresh())
    const t = setInterval(() => refresh(), REFRESH_MS)
    const onPop = () => setTab(currentTab())
    window.addEventListener('popstate', onPop)
    return () => {
      clearInterval(t)
      window.removeEventListener('popstate', onPop)
    }
  }, [reload, refresh])

  function go(path: string, e: React.MouseEvent) {
    e.preventDefault()
    window.history.pushState(null, '', '/' + path)
    setTab(path)
  }

  const props: PageProps | null = s ? { s, reload, open: setDlg } : null
  return (
    <div className="app">
      <header className="top">
        <div>
          <h1>ledger</h1>
          {s && <RateLine s={s} />}
        </div>
        <div className="tools">
          <button className="btn" onClick={() => refresh(true)} disabled={refreshing}>{refreshing ? '取数中…' : '刷新汇率'}</button>
          <button className="btn" onClick={() => setDlg(<Changes onClose={() => setDlg(null)} reload={reload} />)}>修改记录</button>
          {s && <BackupButton s={s} open={setDlg} reload={reload} />}
        </div>
      </header>
      <nav className="tabs">
        {TABS.map((t) => (
          <a key={t.path} href={'/' + t.path} className={tab === t.path ? 'on' : ''} onClick={(e) => go(t.path, e)}>{t.label}</a>
        ))}
      </nav>
      {err && <div className="error" style={{ marginBottom: 16 }}>{err}</div>}
      {!props ? <div className="muted">读数中…</div> : (
        <>
          {tab === 'overview' && <Overview {...props} />}
          {tab === 'loans' && <Loans {...props} />}
          {tab === 'accounts' && <Accounts {...props} />}
          {tab === 'moves' && <Moves {...props} />}
          {tab === 'rates' && <Rates {...props} />}
        </>
      )}
      {dlg}
    </div>
  )
}

const NAMES: Record<string, string> = { USD: '美元', HKD: '港币', EUR: '欧元', GBP: '英镑', JPY: '日元', SGD: '新加坡元' }

// 标题下一行：汇率和价格是什么时候的，嘉信截至哪天
function RateLine({ s }: { s: Summary }) {
  const parts = Object.entries(s.rates_now as Record<string, any>)
    .filter(([, v]) => v)
    .sort(([a], [b]) => byCurrency(a, b))
    .map(([c, v]) => `1 ${NAMES[c] ?? c} = ${num(v.rate, 4)}${v.source === 'manual' ? '（手填）' : ''}`)
  const at = s.market_refreshed_at ? `Yahoo 北京 ${s.market_refreshed_at.slice(5)}` : '还没取过 Yahoo'
  return (
    <div className="sub">
      {parts.length ? parts.join('、') + ' 人民币，' + at : at}
      {s.market_error && <span className="tag warn" title={s.market_error}>有的没取到</span>}
      {s.polaris && <> · 嘉信截至 {md(s.polaris.day)}{s.polaris.source === 'manual' ? '（手填）' : ''}</>}
      {s.polaris_error && <span className="tag warn">{s.polaris_error}</span>}
      {s.missing_rates?.length > 0 && <span className="tag red">缺汇率：{s.missing_rates.join(', ')}</span>}
    </div>
  )
}

function BackupButton({ s, open, reload }: { s: Summary; open: (el: ReactNode | null) => void; reload: () => Promise<void> }) {
  const last = s.backup?.last_at
  const close = () => open(null)
  const ask = (msg?: string) => open(
    <FormDialog title="备份到移动硬盘" submitLabel="备份" initial={{ folder: s.backup?.dir ?? '' }}
      fields={[{ key: 'folder', label: '移动硬盘上的文件夹', required: true, full: true, placeholder: '/Volumes/硬盘名/ledger-backup',
        hint: msg ?? '第一次填，之后记住。建议硬盘在磁盘工具里格式化成加密的 APFS' }]}
      onSubmit={async (d) => done(await api('POST', '/api/backup', d))} onClose={close} />,
  )
  const done = (r: any) => {
    reload()
    setTimeout(() => open(<Dialog title="备份好了" onClose={close}><div>拷到了 {r.path}</div>
      <div className="actions"><button className="btn primary" onClick={close}>好</button></div></Dialog>), 0)
  }
  async function run() {
    if (!s.backup?.dir) return ask()
    try {
      done(await api('POST', '/api/backup', {}))
    } catch (e: any) {
      ask(e.message)
    }
  }
  return (
    <button className="btn" onClick={run} title={s.backup?.dir ?? ''}>
      备份{last ? `（上次 ${md(last)}）` : ''}
    </button>
  )
}

const TABLE_NAMES: Record<string, string> = {
  accounts: '账户', loans: '贷款', loan_payments: '还款', balances: '余额', positions: '持仓', dca_plans: '定投计划',
  moves: '流水', foreign_income: '年度收益', rates: '汇率',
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
    const when = r.on_date || r.paid_on ? ` · ${ymd(r.on_date ?? r.paid_on)}` : ''
    if (c.tbl === 'moves') return `${r.from_amount} ${r.from_currency} → ${r.to_amount} ${r.to_currency}${when}`
    if (c.tbl === 'loan_payments') return (r.period ? `第 ${r.period} 期 ` : '提前还 ') + r.amount + when
    if (c.tbl === 'rates') return `${r.currency} ${r.cny}${when}`
    if (c.tbl === 'positions') return `${r.symbol} ${r.quantity} 股${when}`
    if (c.tbl === 'foreign_income') return `${r.year} 年 ${r.currency}`
    return (r.amount ? `${r.amount} ${r.currency ?? ''}` : '') + when
  }
  return (
    <Dialog title="修改记录" wide onClose={onClose}>
      <div className="hint" style={{ marginBottom: 8 }}>每改一行记一条。「放回去」：加的删掉、改的改回去、删的加回来（放回去本身也记一条）</div>
      <div className="scroll" style={{ maxHeight: '60vh' }}>
        <table>
          <thead><tr><th>时间</th><th>哪张表</th><th>操作</th><th>哪一条</th><th /></tr></thead>
          <tbody>
            {rows?.map((c) => (
              <tr key={c.id}>
                <td className="muted">{c.at.slice(5, 16).replace('T', ' ')}</td>
                <td>{TABLE_NAMES[c.tbl] ?? c.tbl} <span className="muted">#{c.pk}</span></td>
                <td>{OP[c.op]}</td>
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
