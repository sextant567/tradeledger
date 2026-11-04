// 交易日志页里几个深处要用的：现在看哪个账户，开对话框，后台排了任务以后让页面去问。

import { createContext, type ReactNode, useContext } from 'react'

export type JournalContextValue = { account: number; open: (el: ReactNode | null) => void; poke: () => void }

export const JournalContext = createContext<JournalContextValue>({ account: 0, open: () => {}, poke: () => {} })

export const useJournal = () => useContext(JournalContext)
