import { type FormEvent, type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { BASES, curName, money, rate, whenBJ, ymd } from '../fmt'
import { clearCache, jobNotice, type JournalAccount, useJob } from '../journal/client'
import { TextInput } from '@mantine/core'
import { ModelPick, type Models } from '../modelPick'
import { ConfirmDialog, Dialog, Info, Loading } from '../ui'

type Llm = Models & { base: string | null; has_key: boolean; key_tail: string | null; reasoning: 'low' | 'high' | null }
type Feishu = {
  app_id: string | null; has_secret: boolean; secret_tail: string | null; user: string | null
  push: boolean; pushed: string | null; push_error: string | null; week_next: string | null; holidays_missing: boolean
  running: boolean; state: 'off' | 'connecting' | 'on' | 'retrying' | 'stopped'; since: string | null; error: string | null
  last_error: string | null
}
type Data = { base: string; llm: Llm; feishu: Feishu }

// 想多想少：发 OpenAI 的 reasoning_effort，按模型自己的不发
const THINK: [Llm['reasoning'], string][] = [[null, '模型默认'], ['low', '低'], ['high', '高']]

// 本位币（第 9 节）；方案第 20 节：模型（一个接口地址、一个 key，不分是哪家的；默认模型、想多想少，都存在库里）；
// 飞书（第 26 节）；导入交易记录（第 21 节）
export default function Settings({ s, open, reload }: PageProps) {
  return (
    <div className="settings stack">
      <BaseCard s={s} reload={reload} />
      <ModelCard s={s} open={open} />
      <FeishuCard s={s} open={open} />
      <ImportCard reload={reload} />
      <ChangesCard open={open} reload={reload} />
      <ThemeCard />
    </div>
  )
}

// key 填了以后不再整个给页面，只写最后 4 位；存完自动「试一下」（取一次模型列表），填得对不对马上知道
function ModelCard({ s, open }: Pick<PageProps, 's' | 'open'>) {
  const [data, setData] = useState<Data | null>(null)
  const [base, setBase] = useState('')
  const [key, setKey] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [trying, setTrying] = useState(false)

  const got = useCallback((next: Data) => {
    setData(next)
    setBase(next.llm.base ?? '')
  }, [])

  useEffect(() => { api<Data>('GET', '/api/settings').then(got, (e) => setErr(e.message)) }, [got])

  const tryIt = useCallback(async () => {
    setTrying(true)
    setErr(null)
    try {
      setData(await api<Data>('POST', '/api/settings/llm/check'))
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setTrying(false)
    }
  }, [])

  async function save(e: FormEvent) {
    e.preventDefault()
    setSaving(true)
    setErr(null)
    try {
      const next = await api<Data>('PUT', '/api/settings/llm', key ? { base, key } : { base })
      got(next)
      setKey('')
      if (next.llm.ready) void tryIt()
    } catch (x: any) {
      setErr(x.message)
    } finally {
      setSaving(false)
    }
  }

  function clearKey() {
    open(
      <ConfirmDialog title="清除 API Key" okLabel="清除" text="清除后无法使用对话，需重新填写。"
        onOk={async () => setData(await api<Data>('PUT', '/api/settings/llm', { key: null }))}
        onClose={() => open(null)} />,
    )
  }

  async function put(path: string, body: object) {
    setErr(null)
    try {
      setData(await api<Data>('PUT', path, body))
    } catch (e: any) {
      setErr(e.message)
    }
  }

  const when = (t: string) => whenBJ(t, s.today)
  const llm = data?.llm
  return (
    <div className="card">
      <h2>
        <span className="t">模型</span>
      </h2>
      {!llm ? (err ? <div className="error">{err}</div> : <Loading />) : (
        <>
          <form className="form" autoComplete="off" onSubmit={save}>
            <label>
              <span>接口地址</span>
              <TextInput value={base} onChange={(e) => setBase(e.currentTarget.value)} required placeholder="https://…/v1" spellCheck={false} />
            </label>
            <label>
              <span>API Key</span>
              <TextInput type="password" value={key} onChange={(e) => setKey(e.currentTarget.value)} required={!llm.has_key} autoComplete="new-password" spellCheck={false}
                placeholder={llm.has_key ? (llm.key_tail ? `已填写（尾号 ${llm.key_tail}），留空则不更换` : '已填写，留空则不更换') : ''} />
            </label>
            <div className="full settings-save">
              <button type="submit" className="btn primary" disabled={saving || (!key && base.trim() === (llm.base ?? ''))}>保存</button>
              {llm.ready && <button type="button" className="btn" disabled={trying} onClick={() => void tryIt()}>测试连接</button>}
              {llm.has_key && <button type="button" className="btn danger" onClick={clearKey}>清除 API Key</button>}
              {llm.ready && (
                trying ? <span className="muted">测试中…</span>
                  : llm.error ? <span className="neg">{llm.error}{llm.tried_at && <span className="muted nw">（{when(llm.tried_at)}）</span>}</span>
                  : llm.fetched_at ? <span>连接正常：{when(llm.fetched_at)} 获取到 {llm.models.length} 个模型</span>
                  : <span className="muted">未测试</span>
              )}
            </div>
            {err && <div className="error full">{err}</div>}
          </form>
          {llm.ready && (
            <dl className="kv settings-more">
              <dt>默认模型</dt>
              <dd className="kv-pick">
                <ModelPick models={llm} current={llm.default} pick={(model) => put('/api/settings/llm/model', { model })} down />
                {llm.default && llm.fetched_at && !llm.models.includes(llm.default) && <span className="neg">不在模型列表中，请更换</span>}
              </dd>
              <dt>识图模型</dt>
              <dd className="kv-pick">
                <ModelPick models={{ ...llm, default: null, models: [...llm.see, ...llm.models.filter((m) => !llm.see.includes(m))] }}
                  current={llm.vision} none="同默认模型" pick={(model) => put('/api/settings/llm/vision', { model })} down />
                {llm.vision && llm.fetched_at && !llm.see.includes(llm.vision) && !llm.models.includes(llm.vision) && <span className="neg">不在模型列表中，请更换</span>}
              </dd>
              <dt className="seg-row">思考强度</dt>
              <dd className="kv-pick">
                <span className="seg" role="group" aria-label="思考强度">
                  {THINK.map(([v, label]) => (
                    <button key={label} type="button" className={v === llm.reasoning ? 'on' : ''} aria-pressed={v === llm.reasoning}
                      onClick={() => v !== llm.reasoning && put('/api/settings/llm/reasoning', { value: v })}>{label}</button>
                  ))}
                </span>
              </dd>
            </dl>
          )}
        </>
      )}
    </div>
  )
}

// 飞书（方案第 26 节）：App ID、App Secret（填了以后只写最后 4 位）；连着没有；提醒推给谁、推不推（要换算时折成上面挑的本位币）。
// 不认人：飞书上只有应用「可用范围」里的人找得到账房。连上、有人说话、推提醒都是后台的事，
// 开着这一页时隔几秒再读一次
const FEISHU_STATE: Record<Feishu['state'], string> = { off: '未连接', connecting: '连接中…', on: '已连接', retrying: '已断开，正在重连', stopped: '已停止' }

function FeishuCard({ s, open }: Pick<PageProps, 's' | 'open'>) {
  const [fs, setFs] = useState<Feishu | null>(null)
  const [appId, setAppId] = useState('')
  const [secret, setSecret] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const edited = useRef(false)

  const got = useCallback((next: Data) => {
    setFs(next.feishu)
    if (!edited.current) setAppId(next.feishu.app_id ?? '')
  }, [])

  useEffect(() => {
    const read = () => api<Data>('GET', '/api/settings').then(got, (e) => setErr(e.message))
    void read()
    const t = window.setInterval(() => { if (!document.hidden) void read() }, 5000)
    return () => window.clearInterval(t)
  }, [got])

  async function call(method: string, path: string, body?: object) {
    setErr(null)
    try {
      edited.current = false
      got(await api<Data>(method, path, body))
      return true
    } catch (e: any) {
      setErr(e.message)
      return false
    }
  }

  async function save(e: FormEvent) {
    e.preventDefault()
    setSaving(true)
    if (await call('PUT', '/api/settings/feishu', secret ? { app_id: appId, secret } : { app_id: appId })) setSecret('')
    setSaving(false)
  }

  function clearSecret() {
    open(
      <ConfirmDialog title="清除 App Secret" okLabel="清除" text="清除后断开飞书：账房不再接收消息，也不推送提醒；需重新填写。"
        onOk={async () => { await call('PUT', '/api/settings/feishu', { secret: null }) }} onClose={() => open(null)} />,
    )
  }

  const when = (t: string) => whenBJ(t, s.today)
  const ready = fs && fs.app_id && fs.has_secret
  return (
    <div className="card">
      <h2>
        <span className="t">飞书</span>
      </h2>
      {!fs ? (err ? <div className="error">{err}</div> : <Loading />) : (
        <>
          <form className="form" autoComplete="off" onSubmit={save}>
            <label>
              <span>App ID</span>
              <TextInput value={appId} onChange={(e) => { edited.current = true; setAppId(e.currentTarget.value) }} required spellCheck={false}
                placeholder="飞书开放平台「凭证与基础信息」中获取，以 cli_ 开头" />
            </label>
            <label>
              <span>App Secret</span>
              <TextInput type="password" value={secret} onChange={(e) => setSecret(e.currentTarget.value)} required={!fs.has_secret}
                autoComplete="new-password" spellCheck={false}
                placeholder={fs.has_secret ? (fs.secret_tail ? `已填写（尾号 ${fs.secret_tail}），留空则不更换` : '已填写，留空则不更换') : ''} />
            </label>
            <div className="full settings-save">
              <button type="submit" className="btn primary" disabled={saving || (!secret && appId.trim() === (fs.app_id ?? ''))}>保存</button>
              {fs.has_secret && <button type="button" className="btn danger" onClick={clearSecret}>清除 App Secret</button>}
              {!fs.running ? <span className="muted">当前服务不连接飞书，仅常驻服务连接</span>
                : !ready ? <span className="muted">填写 App ID 和 App Secret 后自动连接</span>
                : fs.state === 'on' ? <span>{FEISHU_STATE.on}{fs.since && <span className="muted nw">（{when(fs.since)} 起）</span>}</span>
                : fs.error ? <span className="neg">{FEISHU_STATE[fs.state]}：{fs.error}{fs.since && <span className="muted nw">（{when(fs.since)} 起）</span>}</span>
                : <span className="muted">{FEISHU_STATE[fs.state]}</span>}
            </div>
            {err && <div className="error full">{err}</div>}
          </form>
          {ready && (
            <dl className="kv settings-more">
              <dt className="seg-row">每日提醒</dt>
              <dd className="kv-pick">
                <span className="seg" role="group" aria-label="每日提醒">
                  {([[true, '每天 9:00 推送'], [false, '不推送']] as [boolean, string][]).map(([v, label]) => (
                    <button key={label} type="button" className={v === fs.push ? 'on' : ''} aria-pressed={v === fs.push}
                      onClick={() => v !== fs.push && void call('PUT', '/api/settings/feishu', { push: v })}>{label}</button>
                  ))}
                </span>
                {fs.push && (fs.user
                  ? <span className="muted">推送给最近与账房对话的用户（{fs.user}…）{fs.pushed === ymd(s.today) && '，今日已推送'}</span>
                  : <span className="muted">需先在飞书上给账房发一条消息，以确定推送对象</span>)}
              </dd>
              {fs.push && fs.user && <>
                <dt>本周账户核对<Info>本周余额都已更新、嘉信也已导入的不推送</Info></dt>
                <dd>
                  {fs.week_next ? <>下次推送 {fs.week_next}</> : <span className="muted">未排期</span>}
                  {fs.holidays_missing && <span className="muted">（未获取到今年的节假日安排，暂按周六、周日计算）</span>}
                </dd>
              </>}
              {fs.last_error && <><dt>消息回复</dt><dd className="neg">{fs.last_error}</dd></>}
              {fs.push_error && <><dt>推送提醒</dt><dd className="neg">{fs.push_error}</dd></>}
            </dl>
          )}
        </>
      )}
    </div>
  )
}

// 导入：能看交易日志的账户一个一块（方案第 21 节），传券商的导出（可以一次几份，时间范围重叠也没关系），下面是传过的
function ImportCard({ reload }: Pick<PageProps, 'reload'>) {
  const [accounts, setAccounts] = useState<JournalAccount[] | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => { api<JournalAccount[]>('GET', '/api/journal/accounts').then(setAccounts, (e) => setErr(e.message)) }, [])
  // 从交易页跳过来的（/settings#import）：滚到这一块
  const card = useRef<HTMLDivElement>(null)
  useEffect(() => { if (accounts && window.location.hash === '#import') card.current?.scrollIntoView({ block: 'start' }) }, [accounts])
  return (
    <div className="card import-card" ref={card}>
      <h2>导入交易记录</h2>
      {err ? <div className="error">{err}</div>
        : !accounts ? <Loading />
        : !accounts.length ? <div className="muted">暂无支持导入交易记录的券商账户</div>
        : <div className="import-list">{accounts.map((a) => <ImportAccount key={a.id} account={a} reload={reload} />)}</div>}
    </div>
  )
}

type FileRow = { id: number; name: string; uploaded_at: string; from: string | null; to: string | null; executions: number | null; cash_flows: number | null }

function ImportAccount({ account, reload }: { account: JournalAccount; reload: PageProps['reload'] }) {
  const input = useRef<HTMLInputElement>(null)
  const [rows, setRows] = useState<FileRow[] | null>(null)
  const [results, setResults] = useState<{ name: string; ok: boolean; text: string }[]>([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const load = useCallback(() => api<FileRow[]>('GET', `/api/journal/files?account=${account.id}`).then(setRows, (e) => setErr(e.message)), [account.id])
  useEffect(() => { void load() }, [load])

  // 重算完了：交易页取过的都不算了，嘉信的净值跟着变
  const finished = useCallback(() => {
    clearCache()
    void reload()
  }, [reload])
  const [job, poke] = useJob(account.id, finished)
  const changed = () => {
    clearCache() // 重算完以前走开了的，回到交易页也不拿改之前的数
    poke()
  }

  async function send(files: FileList | null) {
    if (!files?.length) return
    setBusy(true)
    setErr(null)
    const out: typeof results = []
    for (const file of Array.from(files)) {
      try {
        const got = await api<{ new: boolean; executions: number; cash_flows: number; added: number; flows_added: number }>(
          'POST', '/api/journal/files', { account: account.id, name: file.name, text: await file.text() })
        out.push({ name: file.name, ok: true, text: got.new ? `${got.executions} 笔成交、${got.cash_flows} 条资金流水，新增 ${got.added} 笔、${got.flows_added} 条` : '已导入过' })
      } catch (e: any) {
        out.push({ name: file.name, ok: false, text: e.message })
      }
    }
    setResults(out)
    setBusy(false)
    if (input.current) input.current.value = ''
    await load()
    changed()
  }

  async function remove(row: FileRow) {
    setErr(null)
    try {
      await api('DELETE', `/api/journal/files/${row.id}?account=${account.id}`)
    } catch (e: any) {
      setErr(e.message)
      return
    }
    await load()
    changed()
  }

  // AI 复盘没成的写在交易页，和导入没关系
  const notice = job?.last?.kind === 'review' ? null : jobNotice(job)
  return (
    <section className="import-account">
      <div className="import-head">
        <span className="t">
          <b>{account.name}</b>
          <span className="muted">{account.can_import ? `${account.broker}网站导出的交易历史（JSON 或 CSV）` : '暂不支持导入'}</span>
        </span>
        <span className="tools">
          {job?.running && <span className="muted">{job.running === 'review' ? 'AI 复盘中…' : '计算中…'}</span>}
          {account.can_import && (
            <>
              <input ref={input} type="file" accept=".json,.csv" multiple hidden onChange={(e) => void send(e.target.files)} />
              <button className="btn small primary" disabled={busy} onClick={() => input.current?.click()}>{busy ? '导入中…' : '选择文件'}</button>
            </>
          )}
        </span>
      </div>
      {results.map((r) => <div key={r.name} className={r.ok ? 'import-result' : 'error'}>{r.name}：{r.text}</div>)}
      {err && <div className="error">{err}</div>}
      {notice && <div className={notice.tone === 'bad' ? 'error' : 'warn-box'}>{notice.text}</div>}
      {rows && rows.length > 0 && (
        <div className="scroll">
          <table>
            <thead><tr><th>文件</th><th>起止日期</th><th className="num">成交</th><th className="num">流水</th><th>上传时间</th><th /></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td className="file">{r.name}</td>
                  <td className="nw">{r.from ? `${r.from} – ${r.to}` : '—'}</td>
                  <td className="num">{r.executions ?? '—'}</td>
                  <td className="num">{r.cash_flows ?? '—'}</td>
                  <td className="muted nw">{r.uploaded_at.slice(0, 16).replace('T', ' ')}</td>
                  <td className="num"><button className="btn small danger" onClick={() => void remove(r)}>删除</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function ChangesCard({ open, reload }: Pick<PageProps, 'open' | 'reload'>) {
  return (
    <div className="card">
      <h2>
        <span className="t">修改记录</span>
        <button className="btn" onClick={() => open(<Changes onClose={() => open(null)} reload={reload} />)}>查看</button>
      </h2>
    </div>
  )
}

const TABLE_NAMES: Record<string, string> = {
  accounts: '账户', loans: '贷款', loan_payments: '还款', balances: '余额', positions: '持仓', trades: '买卖',
  dca_plans: '定投计划', moves: '流水', rates: '汇率', trade_notes: '交易笔记', setups: '交易策略', journal_days: '日记',
}
const OP = { insert: '新增', update: '修改', delete: '删除' } as Record<string, string>

function Changes({ onClose, reload }: { onClose: () => void; reload: () => Promise<void> }) {
  const [rows, setRows] = useState<any[] | null>(null)
  const [confirm, setConfirm] = useState<ReactNode | null>(null)
  const load = useCallback(() => api<any[]>('GET', '/api/changes?limit=200').then(setRows), [])
  useEffect(() => { load() }, [load])
  const desc = (c: any) => {
    const r = c.after ?? c.before ?? {}
    if (r.name) return r.name
    if (c.tbl === 'trade_notes') return r.trade_id
    if (c.tbl === 'journal_days') return r.day
    const when = r.on_date || r.paid_on ? ` · ${ymd(r.on_date ?? r.paid_on)}` : ''
    if (c.tbl === 'moves') return `${money(Number(r.from_amount), r.from_currency)} → ${money(Number(r.to_amount), r.to_currency)}${when}`
    if (c.tbl === 'loan_payments') return (r.period ? `第 ${r.period} 期 ` : '提前还款 ') + r.amount + when
    if (c.tbl === 'rates') return `1 ${curName(r.currency)} = ${rate(Number(r.cny))} 人民币${when}`
    if (c.tbl === 'positions') return `${r.symbol} ${r.quantity} 股${when}`
    if (c.tbl === 'trades') return `${r.side === 'sell' ? '卖出' : '买入'} ${r.symbol} ${r.quantity} 股 ${money(Number(r.amount), r.currency)}${when}`
    return (r.amount ? (r.currency ? money(Number(r.amount), r.currency) : r.amount) : '') + when
  }
  return (
    <Dialog title="修改记录" wide onClose={onClose}>
      <div className="hint" style={{ marginBottom: 'var(--pad)' }}>每改一行记一条。「还原」：新增的删除、修改的改回、删除的恢复（还原本身也记一条）</div>
      <div className="scroll" style={{ maxHeight: '60vh' }}>
        <table>
          <thead><tr><th>时间</th><th>表</th><th>操作</th><th>记录</th><th /></tr></thead>
          <tbody>
            {rows?.map((c) => (
              <tr key={c.id}>
                <td className="muted nw">{c.at.slice(5, 16).replace('T', ' ')}</td>
                <td className="nw">{TABLE_NAMES[c.tbl] ?? c.tbl} <span className="muted">#{c.pk}</span></td>
                <td className="nw">{OP[c.op]}</td>
                <td>{desc(c)}</td>
                <td className="num"><button className="btn small" onClick={() => setConfirm(
                  <ConfirmDialog title="还原" okLabel="还原" text={`还原这条「${OP[c.op]}${TABLE_NAMES[c.tbl] ?? c.tbl}」？`}
                    onOk={() => api('POST', `/api/changes/${c.id}/revert`)} onDone={() => { load(); reload() }} onClose={() => setConfirm(null)} />,
                )}>还原</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows?.length === 0 && <div className="muted">暂无修改记录</div>}
      </div>
      <div className="actions"><button className="btn" onClick={onClose}>关闭</button></div>
      {confirm}
    </Dialog>
  )
}

// 浅色是默认的，深色只是看的偏好，记在这个浏览器里（第一屏的那一下在 index.html）；图表读 data-theme 跟着换
// 本位币（第 9 节，12-05 从侧栏挪过来）：总览、每月、投资的汇总和折算按它，飞书问数要换算、推的提醒也按它；存在库里，
// 换了马上重读整页的数
function BaseCard({ s, reload }: Pick<PageProps, 's' | 'reload'>) {
  const [saving, setSaving] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  async function pick(base: string) {
    if (base === s.base || saving) return
    setSaving(base)
    setErr(null)
    try {
      await api('PUT', '/api/settings/base', { base })
      await reload()
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setSaving(null)
    }
  }
  return (
    <div className="card">
      <h2>
        <span className="t">本位币</span>
        <span className="seg" role="group" aria-label="本位币">
          {BASES.map((b) => <button key={b} aria-pressed={b === (saving ?? s.base)} disabled={!!saving} onClick={() => void pick(b)}>{curName(b)}</button>)}
        </span>
      </h2>
      {err && <div className="error">{err}</div>}
    </div>
  )
}

function ThemeCard() {
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === 'dark')
  const pick = (next: boolean) => {
    setDark(next)
    if (next) document.documentElement.dataset.theme = 'dark'
    else delete document.documentElement.dataset.theme
    try {
      localStorage.setItem('tradeledger.appearance', next ? 'dark' : 'light')
    } catch {
      /* 存不了就只管这一次 */
    }
  }
  return (
    <div className="card">
      <h2>
        <span className="t">外观</span>
        <span className="seg" role="group" aria-label="外观">
          <button aria-pressed={!dark} onClick={() => pick(false)}>浅色</button>
          <button aria-pressed={dark} onClick={() => pick(true)}>深色</button>
        </span>
      </h2>
    </div>
  )
}
