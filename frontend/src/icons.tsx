// 导航用的图标：一套线稿，线宽一样，颜色跟着文字走
import { type ReactNode, useId } from 'react'

function Icon({ size = 20, children }: { size?: number; children: ReactNode }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      {children}
    </svg>
  )
}

export const ICONS: Record<string, ReactNode> = {
  overview: <Icon><rect x="3.5" y="3.5" width="7.5" height="9.5" rx="1.5" /><rect x="13" y="3.5" width="7.5" height="5.5" rx="1.5" /><rect x="13" y="11" width="7.5" height="9.5" rx="1.5" /><rect x="3.5" y="15" width="7.5" height="5.5" rx="1.5" /></Icon>,
  monthly: <Icon><rect x="3.5" y="5" width="17" height="15.5" rx="2" /><path d="M3.5 10h17M8 3v4M16 3v4M8 16.5v-2.5M12 16.5v-4M16 16.5v-1.5" /></Icon>,
  loans: <Icon><path d="M3.5 9.5 12 4l8.5 5.5" /><path d="M5.5 9.5h13M7 13v4M12 13v4M17 13v4M4 20.5h16" /></Icon>,
  accounts: <Icon><path d="M4 8V6.5A2.5 2.5 0 0 1 6.5 4H17v4" /><rect x="3.5" y="8" width="17" height="12.5" rx="2" /><path d="M20.5 12.5H16a1.75 1.75 0 0 0 0 3.5h4.5" /></Icon>,
  moves: <Icon><path d="M4 8.5h15M15.5 5l3.5 3.5-3.5 3.5" /><path d="M20 15.5H5M8.5 12 5 15.5 8.5 19" /></Icon>,
  rates: <Icon><path d="M3.5 17.5 9 12l4 4 7.5-8" /><path d="M15.5 8h5v5" /></Icon>,
  invest: <Icon><path d="M12 3.5a8.5 8.5 0 1 0 8.5 8.5H12Z" /><path d="M15.5 3.8a8.5 8.5 0 0 1 4.7 4.7h-4.7Z" /></Icon>,
  journal: <Icon><path d="M7.5 3.5V7M7.5 15.5v5" /><rect x="5" y="7" width="5" height="8.5" rx="1" /><path d="M16.5 3.5v5M16.5 17v3.5" /><rect x="14" y="8.5" width="5" height="8.5" rx="1" /></Icon>,
  chat: <Icon><path d="M20.5 11.5a8 8 0 0 1-8 8H4l2.2-2.9a8 8 0 1 1 14.3-5.1Z" /><path d="M8.5 11.5h.01M12.5 11.5h.01M16.5 11.5h.01" /></Icon>,
  settings: <Icon><path d="M4 7.5h9M18.5 7.5H20M4 16.5h1.5M11 16.5h9" /><circle cx="15.5" cy="7.5" r="2.5" /><circle cx="8" cy="16.5" r="2.5" /></Icon>,
}

export const IconClose = () => <Icon size={16}><path d="m6 6 12 12M18 6 6 18" /></Icon>
export const IconInfo = () => <Icon size={14}><circle cx="12" cy="12" r="9" /><path d="M12 11v5.5M12 7.5h.01" /></Icon>

// 左上角的标：三根 K 线往上走，放在紫色的方块里，和浏览器标签页上的图标一个样子（favicon.svg）
export function Logo() {
  return (
    <svg width="36" height="36" viewBox="0 0 32 32" role="img" aria-label="TradeLedger">
      <defs>
        <linearGradient id="logo-fill" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="var(--logo-1)" />
          <stop offset="1" stopColor="var(--logo-2)" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill="url(#logo-fill)" />
      <g fill="#ffffff">
        <rect x="7" y="16" width="4" height="7" rx="1" />
        <rect x="8.25" y="13.5" width="1.5" height="11.5" rx="0.75" />
        <rect x="14" y="11" width="4" height="9" rx="1" />
        <rect x="15.25" y="8.5" width="1.5" height="13.5" rx="0.75" />
        <rect x="21" y="7" width="4" height="10" rx="1" />
        <rect x="22.25" y="5" width="1.5" height="14" rx="0.75" />
      </g>
    </svg>
  )
}

// 等数的时候放的标（ui.tsx 的 Loading）：还是那个紫色方块，三根 K 线站在一条底上轮流长高，动画在 styles.css 的 .wait-mark
export function WaitMark({ size }: { size: number }) {
  const fill = 'wait-' + useId().replace(/[^\w-]/g, '') // 一页上可能有几个，渐变的 id 不能撞
  return (
    <svg className="wait-mark" width={size} height={size} viewBox="0 0 32 32" aria-hidden>
      <defs>
        <linearGradient id={fill} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="var(--logo-1)" />
          <stop offset="1" stopColor="var(--logo-2)" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill={`url(#${fill})`} />
      <g fill="#ffffff">
        <rect x="7" y="11" width="4" height="12" rx="1" />
        <rect x="14" y="8" width="4" height="15" rx="1" />
        <rect x="21" y="5" width="4" height="18" rx="1" />
      </g>
    </svg>
  )
}
