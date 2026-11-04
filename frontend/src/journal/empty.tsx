// 交易页没有数据时显示的。哪个账户都没传过：引导，不落在某一个账户上，也不列账户。切到一个没数据的账户：这个账户现在怎么了、能做什么。
// 导入在设置页（方案第 20 节），这里只带过去。

import type { ReactNode } from 'react'
import { ICONS } from '../icons'
import type { JournalAccount } from './client'

const STEPS: [string, string][] = [
  ['导出', '在账户的网站上导出交易历史，JSON 或 CSV 都行。第一次要从开户起连续导出'],
  ['导入', '传到对应的账户下，一次可以传几份，时间重叠也没关系'],
  ['复盘', '自动配成一笔笔交易，看盈亏、每日复盘和行为分析'],
]

export function JournalGuide({ go }: { go: (path: string) => void }) {
  return (
    <div className="report journal">
      <div className="card j-guide">
        <span className="j-guide-icon">{ICONS.journal}</span>
        <h2>还没有交易记录</h2>
        <p className="muted">每个账户分开导入、分开统计，导入后在这里切换账户</p>
        <ol className="j-steps">
          {STEPS.map(([title, text], i) => (
            <li key={title}>
              <div className="h"><span className="n">{i + 1}</span>{title}</div>
              <p>{text}</p>
            </li>
          ))}
        </ol>
        <div className="tools">
          <button className="btn primary" onClick={() => go('settings#import')}>导入交易记录</button>
          <button className="btn" onClick={() => go('accounts#new')}>加一个账户</button>
        </div>
      </div>
    </div>
  )
}

/** 这个账户没有算好的数据：还在算、传了没算出来、不能导入、还没传 */
export function AccountEmpty({ account, running, rebuild, go }: {
  account: JournalAccount; running: boolean; rebuild: () => void; go: (path: string) => void
}) {
  const shown = (title: string, action?: ReactNode) => (
    <div className="card j-guide short">
      <h2>{title}</h2>
      {action}
    </div>
  )
  if (running) return shown(`${account.name}正在算…`)
  if (account.files) return shown(`${account.name}还没算出来`, <button className="btn primary" onClick={rebuild}>重算</button>)
  if (!account.can_import) return shown(`${account.name}的导出还不能导入`)
  return shown(`${account.name}还没有交易记录`, <button className="btn primary" onClick={() => go('settings#import')}>导入交易记录</button>)
}
