import { useCallback, useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { whenBJ } from '../fmt'
import { ModelPick, type Models } from '../modelPick'
import { ConfirmDialog, FormDialog } from '../ui'

type Llm = Models & { base: string | null; has_key: boolean; key_tail: string | null; reasoning: 'low' | 'high' | null }
type Data = { llm: Llm }

// 想多想少：发 OpenAI 的 reasoning_effort，按模型自己的不发
const THINK: [Llm['reasoning'], string][] = [[null, '按模型自己的'], ['low', '少想'], ['high', '多想']]

// 方案第 20 节：对话用的模型（一个接口地址、一个 key，不分是哪家的；默认模型、想多想少），都存在库里。
// key 填了以后不再整个给页面，只写最后 4 位；存完自动「试一下」（取一次模型列表），填得对不对马上知道
export default function Settings({ s, open }: PageProps) {
  const [data, setData] = useState<Data | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [trying, setTrying] = useState(false)

  useEffect(() => { api<Data>('GET', '/api/settings').then(setData, (e) => setErr(e.message)) }, [])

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

  if (!data) return err ? <div className="error">{err}</div> : <div className="muted">读设置中…</div>
  const when = (t: string) => whenBJ(t, s.today)

  function editLlm(p: Llm) {
    open(
      <FormDialog title="对话用的模型：接口地址和 key" initial={{ base: p.base ?? '' }}
        fields={[
          { key: 'base', label: '接口地址', full: true, required: true, placeholder: 'https://…/v1',
            hint: '平台文档里兼容 OpenAI 的那个，贴整个 …/chat/completions 的也行' },
          { key: 'key', label: 'key', type: 'secret', full: true, required: !p.has_key,
            placeholder: p.has_key ? '不换就空着' : '从平台的控制台复制过来',
            hint: '只存在这台电脑的库里，存了以后页面上只写最后 4 位；换了网站要重新填' },
        ]}
        onSubmit={async (d) => {
          const next = await api<Data>('PUT', '/api/settings/llm', d.key ? d : { base: d.base })
          setData(next)
          if (next.llm.ready) void tryIt()
        }}
        onClose={() => open(null)}
        side={p.has_key && <button type="button" className="btn danger" onClick={clearKey}>清掉 key</button>} />,
    )
  }

  function clearKey() {
    open(
      <ConfirmDialog title="清掉 key" okLabel="清掉" text="清掉以后对话就说不了话了，要用再填。"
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

  const llm = data.llm
  return (
    <div className="settings">
      {err && <div className="error" style={{ marginBottom: 16 }}>{err}</div>}
      <div className="card">
        <h2>
          对话用的模型
          <span className="tools">
            {llm.ready && <button className="btn small" disabled={trying} onClick={() => tryIt()}>试一下</button>}
            <button className="btn small" onClick={() => editLlm(llm)}>{llm.base || llm.has_key ? '改' : '填'}</button>
          </span>
        </h2>
        <div className="legend">「对话」页签把你说的话、账户和贷款的名称发给这个接口地址，兼容 OpenAI 的都行；「交易」页签点了 AI 复盘才发那段时间的交易和笔记</div>
        <dl className="kv">
          <dt>接口地址</dt>
          <dd>{llm.base ? <span className="url">{llm.base}</span> : <span className="muted">没填</span>}</dd>
          <dt>key</dt>
          <dd>{llm.has_key ? (llm.key_tail ? `已填，最后 4 位是 ${llm.key_tail}` : '已填') : <span className="muted">没填</span>}</dd>
          {llm.ready && (
            <>
              <dt>能不能用</dt>
              <dd>
                {trying ? <span className="muted">正在试…</span>
                  : llm.error ? <><span className="neg">{llm.error}</span>{llm.tried_at && <span className="muted nw">（{when(llm.tried_at)}）</span>}</>
                  : llm.fetched_at ? `能用：${when(llm.fetched_at)} 取到 ${llm.models.length} 个模型`
                  : <span className="muted">还没试过</span>}
              </dd>
              <dt>默认模型</dt>
              <dd className="kv-pick">
                <ModelPick models={llm} current={llm.default} pick={(model) => put('/api/settings/llm/model', { model })} down />
                {llm.default && llm.fetched_at && !llm.models.includes(llm.default)
                  ? <span className="neg">取到的模型里没有它，换一个</span>
                  : <span className="muted">新开的对话用它，对话页的输入框里能给一个对话换别的</span>}
              </dd>
              <dt className="seg-row">思考</dt>
              <dd className="kv-pick">
                <span className="seg" role="group" aria-label="思考">
                  {THINK.map(([v, label]) => (
                    <button key={label} className={v === llm.reasoning ? 'on' : ''} aria-pressed={v === llm.reasoning}
                      onClick={() => v !== llm.reasoning && put('/api/settings/llm/reasoning', { value: v })}>{label}</button>
                  ))}
                </span>
                <span className="muted">少想快一些，多想慢一些；模型不认的按它自己的</span>
              </dd>
            </>
          )}
        </dl>
      </div>
    </div>
  )
}
