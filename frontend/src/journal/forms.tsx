// 交易日志的三个对话框：写笔记、改交易策略、AI 复盘。存在库里（trade_notes、setups，有修改记录），存完后台重算。

import { useEffect, useState } from 'react'
import { api as call } from '../api'
import { Dialog, Field, FormDialog } from '../ui'
import { useJournal } from './context'

type Setup = { name: string; rules: string; hold_days: number | null; stop: string | null; risk_pct: number | null; entry: string | null; exit: string | null }
type NoteRow = { setup: string | null; stop: number | null; target: number | null; mistakes: string[]; emotion: string | null; note: string | null }
type NotesForm = { setups: Setup[]; notes: Record<string, NoteRow> }

const notesUrl = (account: number) => `/api/journal/notes?account=${account}`

export function NoteDialog({ tradeId }: { tradeId: string }) {
  const { account, open, poke } = useJournal()
  const [form, setForm] = useState<NotesForm | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => { call<NotesForm>('GET', notesUrl(account)).then(setForm, (e) => setErr(e.message)) }, [account])
  if (err) return <Dialog title="笔记" onClose={() => open(null)}><div className="error">{err}</div><div className="actions"><button className="btn" onClick={() => open(null)}>关</button></div></Dialog>
  if (!form) return null
  const row = form.notes[tradeId]
  const fields: Field[] = [
    { key: 'setup', label: '交易策略', type: 'text', suggest: form.setups.map((s) => s.name) },
    { key: 'emotion', label: '情绪', type: 'text' },
    { key: 'stop', label: '计划止损（每股，期权是每股权利金）', type: 'money' },
    { key: 'target', label: '计划目标价', type: 'money' },
    { key: 'mistakes', label: '自己认定的错误（几条用顿号隔开）', type: 'text', full: true },
    { key: 'note', label: '笔记', type: 'note', full: true },
  ]
  const initial = row ? { ...row, mistakes: row.mistakes.join('、') } : null
  return (
    <FormDialog title={`${row ? '改' : '写'}笔记 · ${tradeId}`} fields={fields} initial={initial}
      onSubmit={(d) => call('PUT', `/api/journal/notes/${encodeURIComponent(tradeId)}`, {
        account, setup: d.setup, stop: d.stop, target: d.target, emotion: d.emotion, note: d.note,
        mistakes: String(d.mistakes ?? '').split(/[、，,]/).map((m) => m.trim()).filter(Boolean),
      })}
      onDone={poke} onClose={() => open(null)} />
  )
}

const STOP_OPTIONS: [string, string][] = [['none', '不设，按时间出场'], ['atr:2', '2 倍 ATR'], ['atr:3', '3 倍 ATR']]

export function SetupDialog({ setup, onSaved }: { setup: Setup | null; onSaved: () => void }) {
  const { open } = useJournal()
  const fields: Field[] = [
    { key: 'name', label: '名字', required: true, full: true },
    { key: 'rules', label: '规则', type: 'note', full: true },
    { key: 'hold_days', label: '拿几个交易日', type: 'int' },
    { key: 'stop', label: '止损怎么定', type: 'select', options: STOP_OPTIONS },
    { key: 'risk_pct', label: '单笔亏到止损时亏账户的百分之几', type: 'money' },
    { key: 'entry', label: '怎么进', full: true },
    { key: 'exit', label: '怎么出', full: true },
  ]
  return (
    <FormDialog title={setup ? `改策略 · ${setup.name}` : '加一条策略'} fields={fields} initial={setup}
      side={setup ? <button type="button" className="btn danger" onClick={() => call('DELETE', `/api/journal/setups/${encodeURIComponent(setup.name)}`).then(() => { onSaved(); open(null) })}>删掉</button> : undefined}
      onSubmit={(d) => call('PUT', `/api/journal/setups/${encodeURIComponent(d.name)}`, { ...d, previous: setup?.name ?? null })}
      onDone={onSaved} onClose={() => open(null)} />
  )
}

/** 交易策略：一条一行，点「改」 */
export function SetupsCard() {
  const { account, open, poke } = useJournal()
  const [setups, setSetups] = useState<Setup[] | null>(null)
  const load = () => call<NotesForm>('GET', notesUrl(account)).then((f) => setSetups(f.setups))
  useEffect(() => { void load() }, [account]) // eslint-disable-line react-hooks/exhaustive-deps
  const saved = () => { void load(); poke() }
  return (
    <section>
      <h2 className="j-title">交易策略<button className="btn small" onClick={() => open(<SetupDialog setup={null} onSaved={saved} />)}>加一条</button></h2>
      {setups && setups.length > 0 && (
        <div className="card">
          <div className="table-wrap">
            <table>
              <thead><tr><th>名字</th><th>规则</th><th className="r">拿几天</th><th /></tr></thead>
              <tbody>
                {setups.map((s) => (
                  <tr key={s.name}>
                    <td><b>{s.name}</b></td>
                    <td className="small" style={{ whiteSpace: 'normal', minWidth: 200 }}>{s.rules}</td>
                    <td className="r num">{s.hold_days ?? '—'}</td>
                    <td className="r"><button className="btn small" onClick={() => open(<SetupDialog setup={s} onSaved={saved} />)}>改</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  )
}

export function ReviewDialog({ asOf }: { asOf: string }) {
  const { account, open, poke } = useJournal()
  const end = new Date(`${asOf}T00:00:00Z`)
  const start = new Date(end.getTime() - 6 * 86400_000).toISOString().slice(0, 10)
  return (
    <FormDialog title="AI 复盘" submitLabel="发给模型" initial={{ start, end: asOf }}
      fields={[{ key: 'start', label: '从（平仓日）', type: 'date', required: true }, { key: 'end', label: '到', type: 'date', required: true }]}
      extra={<span className="hint">这段时间每笔交易的代码、盈亏、标签和笔记会发给「设置」页签上填的接口</span>}
      onSubmit={(d) => call('POST', '/api/journal/reviews', { account, start: d.start, end: d.end })}
      onDone={poke} onClose={() => open(null)} />
  )
}
