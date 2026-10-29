import { useCallback, useEffect, useState } from 'react'
import type { PageProps } from '../App'
import { api } from '../api'
import { syncName, whenBJ } from '../fmt'
import { ConfirmDialog, FormDialog } from '../ui'

type Llm = {
  id: string; name: string; base: string; default_base: string; has_key: boolean; key_tail: string | null
  models: number; fetched_at: string | null; tried_at: string | null; error: string | null
}
type Polaris = { url: string | null; default: string | null; custom: boolean; read_at: string | null; error: string | null; closed: boolean }
type Data = { llm: Llm[]; polaris: Polaris }

// 方案第 20 节：对话用的各家（接口地址、key）和 Polaris 的地址，都存在库里。key 填了以后不再整个给页面，只写最后 4 位；
// 存完自动「试一下」（那家取一次模型列表、Polaris 读一次），填得对不对马上知道
export default function Settings({ s, reload, open }: PageProps) {
  const [data, setData] = useState<Data | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [trying, setTrying] = useState<string | null>(null) // 正在试的：各家的 id，Polaris 是 polaris

  useEffect(() => { api<Data>('GET', '/api/settings').then(setData, (e) => setErr(e.message)) }, [])

  const tryIt = useCallback(async (what: string) => {
    setTrying(what)
    setErr(null)
    try {
      setData(await api<Data>('POST', what === 'polaris' ? '/api/settings/polaris/check' : `/api/settings/llm/${what}/check`))
      if (what === 'polaris') await reload() // 标题下面的「Polaris 取不到」跟着变
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setTrying(null)
    }
  }, [reload])

  if (!data) return err ? <div className="error">{err}</div> : <div className="muted">读设置中…</div>
  const when = (t: string) => whenBJ(t, s.today)
  const sync = syncName(s)

  function editLlm(p: Llm) {
    open(
      <FormDialog title={`${p.name}：接口地址和 key`} initial={{ base: p.base === p.default_base ? '' : p.base }}
        fields={[
          { key: 'base', label: '接口地址', full: true, placeholder: p.default_base, hint: '空着用默认的' },
          { key: 'key', label: 'key', type: 'secret', full: true,
            placeholder: p.has_key ? '不换就空着' : `从${p.name}的控制台复制过来`,
            hint: '只存在这台电脑的库里，存了以后页面上只写最后 4 位' },
        ]}
        onSubmit={async (d) => {
          const next = await api<Data>('PUT', `/api/settings/llm/${p.id}`, d.key ? d : { base: d.base })
          setData(next)
          if (next.llm.find((x) => x.id === p.id)?.has_key) void tryIt(p.id)
        }}
        onClose={() => open(null)}
        side={p.has_key && <button type="button" className="btn danger" onClick={() => clearKey(p)}>清掉 key</button>} />,
    )
  }

  function clearKey(p: Llm) {
    const other = data!.llm.find((x) => x.id !== p.id && x.has_key)
    open(
      <ConfirmDialog title={`清掉${p.name}的 key`} okLabel="清掉"
        text={other ? `清掉以后对话不再用${p.name}，换成${other.name}的模型。` : '清掉以后对话就说不了话了，要用再填。'}
        onOk={async () => setData(await api<Data>('PUT', `/api/settings/llm/${p.id}`, { key: null }))}
        onClose={() => open(null)} />,
    )
  }

  function editPolaris(p: Polaris) {
    open(
      <FormDialog title="Polaris 的地址" initial={{ url: p.custom && p.url ? p.url : '', off: !p.url }}
        fields={[
          { key: 'off', label: `不读 Polaris（${sync}用上次读到的数）`, type: 'check', full: true },
          { key: 'url', label: '地址', full: true, placeholder: p.default ?? '', show: (v) => !v.off,
            hint: 'Polaris 本机的接口，只读、不往 Polaris 写；空着用默认的' },
        ]}
        onSubmit={async (d) => {
          setData(await api<Data>('PUT', '/api/settings/polaris', { url: d.url, off: d.off }))
          void tryIt('polaris')
        }}
        onClose={() => open(null)} />,
    )
  }

  const pol = data.polaris
  return (
    <div className="settings">
      {err && <div className="error" style={{ marginBottom: 16 }}>{err}</div>}
      <div className="card">
        <h2>对话用的模型</h2>
        <div className="legend">「对话」页签把你说的话、账户和贷款的名称发给填了 key 的那家，模型在对话页的输入框里挑</div>
        {data.llm.map((p) => (
          <section className="setting" key={p.id}>
            <div className="setting-head">
              <b>{p.name}</b>
              <span className="tools">
                {p.has_key && <button className="btn small" disabled={trying === p.id} onClick={() => tryIt(p.id)}>试一下</button>}
                <button className="btn small" onClick={() => editLlm(p)}>{p.has_key ? '改' : '填 key'}</button>
              </span>
            </div>
            <dl className="kv">
              <dt>接口地址</dt>
              <dd><span className="url">{p.base}</span>{p.base === p.default_base && <span className="muted nw">（默认）</span>}</dd>
              <dt>key</dt>
              <dd>{p.has_key ? (p.key_tail ? `已填，最后 4 位是 ${p.key_tail}` : '已填') : <span className="muted">没填，对话不用这一家</span>}</dd>
              {p.has_key && (
                <>
                  <dt>能不能用</dt>
                  <dd>
                    {trying === p.id ? <span className="muted">正在试…</span>
                      : p.error ? <><span className="neg">{p.error}</span>{p.tried_at && <span className="muted nw">（{when(p.tried_at)}）</span>}</>
                      : p.fetched_at ? `能用：${when(p.fetched_at)} 取到 ${p.models} 个模型`
                      : <span className="muted">还没试过</span>}
                  </dd>
                </>
              )}
            </dl>
          </section>
        ))}
      </div>

      <div className="card">
        <h2>
          Polaris
          <span className="tools">
            {pol.url && !pol.closed && <button className="btn small" disabled={trying === 'polaris'} onClick={() => tryIt('polaris')}>试一下</button>}
            <button className="btn small" onClick={() => editPolaris(pol)}>改</button>
          </span>
        </h2>
        <div className="legend">每小时读一次{sync}的净值和累计入金，只读、不往 Polaris 写</div>
        <dl className="kv">
          <dt>地址</dt>
          <dd>
            {pol.url ? <><span className="url">{pol.url}</span>{!pol.custom && <span className="muted nw">（默认）</span>}</>
              : <span className="muted">不读，{sync}用上次读到的数</span>}
          </dd>
          {pol.url && (
            <>
              <dt>能不能用</dt>
              <dd>
                {pol.closed ? <span className="muted">{sync}那条账户关掉了，不再读</span>
                  : trying === 'polaris' ? <span className="muted">正在读…</span>
                  : pol.error ? <span className="neg">{pol.error}</span>
                  : pol.read_at ? `能用：${when(pol.read_at)} 读到的`
                  : <span className="muted">还没读到过</span>}
              </dd>
            </>
          )}
        </dl>
      </div>
    </div>
  )
}
