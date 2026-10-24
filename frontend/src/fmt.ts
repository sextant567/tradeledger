// 金额、百分比、日期的写法

const SYMBOLS: Record<string, string> = {
  CNY: '¥', USD: '$', HKD: 'HK$', EUR: '€', GBP: '£', JPY: 'JP¥', SGD: 'S$', AUD: 'A$', CAD: 'C$',
}

export const CURRENCIES = ['CNY', 'HKD', 'USD', 'EUR', 'GBP', 'JPY', 'SGD', 'AUD', 'CAD']

export function money(x: number | null | undefined, cur = 'CNY', digits = 2): string {
  if (x === null || x === undefined || Number.isNaN(x)) return '—'
  const sym = SYMBOLS[cur] ?? cur + ' '
  const s = Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  return (x < 0 ? '-' : '') + sym + s
}

export const yuan = (x: number | null | undefined) => money(x, 'CNY', 0)

export function signed(x: number | null | undefined, cur = 'CNY', digits = 2): string {
  if (x === null || x === undefined) return '—'
  return (x > 0 ? '+' : '') + money(x, cur, digits)
}

export function pct(x: number | null | undefined, digits = 1): string {
  if (x === null || x === undefined) return '—'
  return x.toFixed(digits) + '%'
}

export function num(x: number | null | undefined, digits = 4): string {
  if (x === null || x === undefined) return '—'
  return x.toLocaleString('en-US', { maximumFractionDigits: digits })
}

export const md = (d: string | null | undefined) => (d ? d.slice(5, 10) : '—')
export const ymd = (d: string | null | undefined) => (d ? d.slice(0, 10) : '—')

// 坐标轴：1 万以上写「万」
export function compact(x: number): string {
  const a = Math.abs(x)
  if (a >= 1e8) return (x / 1e8).toFixed(a >= 1e9 ? 0 : 1) + '亿'
  if (a >= 1e4) return (x / 1e4).toFixed(a >= 1e5 ? 0 : 1) + '万'
  return x.toFixed(0)
}

export const cls = (x: number | null | undefined) => (x === null || x === undefined || x === 0 ? '' : x > 0 ? 'pos' : 'neg')

export const REGION: Record<string, string> = { cn: '内地', hk: '香港', us: '美国', other: '其他' }
export const ACCOUNT_KIND: Record<string, string> = { bank: '银行', broker: '券商', fund: '基金平台', wealth: '理财 / 保险', other: '其他' }
export const METHOD: Record<string, string> = { polaris: '嘉信（读 Polaris）', holdings: '按持仓', balance: '按余额' }
export const LOAN_METHOD: Record<string, string> = { annuity: '等额本息', linear: '等额本金', interest_only: '先息后本' }
export const FREQ: Record<string, string> = { monthly: '每月', weekly: '每周', biweekly: '每两周' }
export const WEEKDAY = ['', '周一', '周二', '周三', '周四', '周五', '周六', '周日']

export function moveKind(m: { kind: string; with_fx: boolean }): string {
  const base: Record<string, string> = {
    opening: '期初', dca: '定投', deposit: '存入', withdraw: '取出', exchange: '换汇', transfer: '转账', remit: '跨境汇款', invalid: '？',
  }
  const s = base[m.kind] ?? m.kind
  return m.with_fx && ['transfer', 'remit', 'deposit', 'withdraw'].includes(m.kind) ? s + '带换汇' : s
}

// 北京时间的今天（电脑的时钟是美东）
export function todayBJ(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date())
}

// 币种的先后：人民币、美元、港币，别的按字母
const RANK: Record<string, number> = { CNY: 0, USD: 1, HKD: 2 }
export const byCurrency = (a: string, b: string) => (RANK[a] ?? 9) - (RANK[b] ?? 9) || a.localeCompare(b)
