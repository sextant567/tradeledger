// 交易日志页的地址：/journal/<页签>/<哪天>?筛选。整个网站没有路由库，这里按 History API 写几个小函数，
// 和外面 App.tsx 的页签一起听 popstate；换地址时发一个 popstate，两边都跟着变。

import { createElement, type MouseEvent, type ReactNode, useCallback, useEffect, useState } from 'react'

export function goTo(url: string, replace = false) {
  if (replace) window.history.replaceState(null, '', url)
  else window.history.pushState(null, '', url)
  window.dispatchEvent(new PopStateEvent('popstate'))
}

/** 现在的地址，变了重画 */
function useLocation(): string {
  const [href, setHref] = useState(() => window.location.pathname + window.location.search)
  useEffect(() => {
    const on = () => setHref(window.location.pathname + window.location.search)
    window.addEventListener('popstate', on)
    return () => window.removeEventListener('popstate', on)
  }, [])
  return href
}

export function useNavigate() {
  return useCallback((url: string, options?: { replace?: boolean }) => goTo(url, options?.replace), [])
}

/** /journal/<tab>/<focus> */
export function useParams(): { tab?: string; focus?: string } {
  const href = useLocation()
  const [, , tab, focus] = href.split('?')[0].split('/')
  return { tab: tab || undefined, focus: focus ? decodeURIComponent(focus) : undefined }
}

type ParamsInit = URLSearchParams | Record<string, string>

export function useSearchParams(): [URLSearchParams, (next: ParamsInit, options?: { replace?: boolean }) => void] {
  const href = useLocation()
  const params = new URLSearchParams(href.split('?')[1] ?? '')
  const set = useCallback((next: ParamsInit, options?: { replace?: boolean }) => {
    const text = new URLSearchParams(next as Record<string, string>).toString()
    goTo(window.location.pathname + (text ? `?${text}` : ''), options?.replace)
  }, [])
  return [params, set]
}

export function Link({ to, children, className, title, style, ...rest }: {
  to: string; children: ReactNode; className?: string; title?: string; style?: React.CSSProperties; 'aria-current'?: 'page' | undefined
}) {
  const onClick = (e: MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return
    e.preventDefault()
    goTo(to)
    window.scrollTo(0, 0)
  }
  return createElement('a', { href: to, onClick, className, title, style, ...rest }, children)
}
