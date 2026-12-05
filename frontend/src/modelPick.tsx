import { useCallback, useEffect, useState } from 'react'
import { Combobox, useCombobox } from '@mantine/core'
import { api } from './api'

// 挑模型的下拉要的（/api/chat/models，设置页的 llm 里也有）：接口地址和 key 填好了没有、默认模型、那个接口取到的模型
// （服务一天取一次）、没取到的原因
export type Models = {
  ready: boolean; default: string | null; models: string[]; fetched_at: string | null; tried_at: string | null; error: string | null
  vision: string | null; see: string[] // 看图的模型（没挑的是 null，用默认模型看）、看着像能看图的
}

export function useModels() {
  const [models, setModels] = useState<Models | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  // 打开页面取一次，点开下拉再取一次（设置页上刚填了、换了 key 的不用刷新页面）。打开页面就没读到的（服务正在重启之类）
  // 不放下拉，发的时候会说哪里不对；点开时没读到的，原因写在下拉底下
  const load = useCallback((first: boolean) => {
    api<Models>('GET', '/api/chat/models').then((m) => {
      setModels(m)
      setProblem(null)
    }, (e) => (first ? setModels(null) : setProblem(e.message)))
  }, [])
  useEffect(() => { load(true) }, [load])
  const reload = useCallback(() => load(false), [load])
  return { models, problem, reload }
}

// 挑模型照 ChatGPT、Gemini 的样子：点开弹一张圆角卡片（对话页往上弹、靠右，设置页往下弹、靠左），一行一个模型、
// 现在用的打勾，对话页上默认模型后面淡淡写「默认」；多过一屏（千问云有几十个）上面有个搜的框。
// 上下键挑、回车选、Esc 收起，点外面也收起（Mantine 的 Combobox）
const SEARCH_FROM = 13
const NONE = '\u0000none' // 「不挑」那一项的 value，模型名里不会有
const bare = (t: string) => t.toLowerCase().replace(/[^a-z0-9]/g, '') // 搜的时候不管大小写、横杠和点：glm5 搜得到 glm-5.3

// none：最上面多一项「不挑」（看图的模型写「和默认模型一样」），挑了它 pick(null)
export function ModelPick({ models, current, problem, reload, pick, done, down, markDefault, none }: {
  models: Models; current: string | null; problem?: string | null; reload?: () => void; pick: (model: string | null) => void
  done?: () => void; down?: boolean; markDefault?: boolean; none?: string
}) {
  const [q, setQ] = useState('')
  // 取到的列表里没有现在用的、默认的（换了接口地址、还没取到列表），照样列在最上面
  const all = [...new Set([current, models.default].filter((m): m is string => !!m && !models.models.includes(m)))]
    .concat(models.models)
  const many = all.length >= SEARCH_FROM
  const hits = q.trim() ? all.filter((m) => bare(q) !== '' && bare(m).includes(bare(q))) : all
  const tick = (
    <svg className="tick" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3.5 8.5 6.5 11.5 12.5 4.5" />
    </svg>
  )
  const notes = models.error ? [models.error + (models.fetched_at ? '，显示的是上次获取的列表' : '')] : []
  if (problem) notes.push(problem)
  const combobox = useCombobox({
    onDropdownOpen: () => {
      reload?.()
      setQ('')
      combobox.updateSelectedOptionIndex('active')
    },
    onDropdownClose: () => combobox.resetSelectedOption(),
  })
  // 点开时有搜的框进搜的框；点开再取的列表回来多出了搜的框，也挪进去
  useEffect(() => {
    if (combobox.dropdownOpened && many) combobox.focusSearchInput()
  }, [combobox.dropdownOpened, many]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (q) combobox.selectFirstOption() }, [q]) // eslint-disable-line react-hooks/exhaustive-deps

  // 宽度照 .model-menu，不用全站下拉的「至少和框一样宽」（theme.tsx 的 middlewares），所以 middlewares 写回 Mantine 默认的
  return (
    <div className={'model' + (down ? ' down' : '')}>
      <Combobox store={combobox} withinPortal position={down ? 'bottom-start' : 'top-end'} offset={8} width="auto" middlewares={{ flip: true, shift: true }} classNames={{ dropdown: 'model-menu' }}
        onOptionSubmit={(m) => {
          combobox.closeDropdown()
          const next = m === NONE ? null : m
          if (next !== current) pick(next)
          done?.()
        }}>
        <Combobox.Target targetType="button">
          <button type="button" className="model-pick" title="切换模型" aria-expanded={combobox.dropdownOpened} onClick={() => combobox.toggleDropdown()}>
            <span>{current ?? none ?? '选择模型'}</span>
            <svg width="10" height="6" viewBox="0 0 10 6" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M1 1l4 4 4-4" />
            </svg>
          </button>
        </Combobox.Target>
        <Combobox.Dropdown>
          {many && <Combobox.Search value={q} placeholder="搜索模型" aria-label="搜索模型" autoComplete="off" spellCheck={false} onChange={(e) => setQ(e.currentTarget.value)} />}
          <Combobox.Options className="model-list" aria-label="模型列表">
            {none && !q.trim() && (
              <Combobox.Option value={NONE} active={current === null} className="model-item">
                <span className="name">{none}</span>
                {current === null && tick}
              </Combobox.Option>
            )}
            {hits.map((m) => (
              <Combobox.Option key={m} value={m} active={m === current} className="model-item">
                <span className="name">{m}</span>
                {markDefault && m === models.default && <span className="from">默认</span>}
                {m === current && tick}
              </Combobox.Option>
            ))}
          </Combobox.Options>
          {hits.length === 0 && (q.trim() || !none) && <div className="model-none">{all.length ? '无匹配模型' : '未获取到模型列表'}</div>}
          {notes.length > 0 && <div className="model-note">{notes.join('；')}</div>}
        </Combobox.Dropdown>
      </Combobox>
    </div>
  )
}
