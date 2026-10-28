// 金额、百分比、日期的写法

const SYMBOLS: Record<string, string> = {
  CNY: '¥', USD: '$', HKD: 'HK$', EUR: '€', GBP: '£', JPY: 'JP¥', SGD: 'S$', AUD: 'A$', CAD: 'C$', MOP: 'MOP$',
}

export const CURRENCIES = ['CNY', 'USD', 'HKD', 'EUR', 'GBP', 'JPY', 'SGD', 'AUD', 'CAD', 'MOP']

export function money(x: number | null | undefined, cur = 'CNY', digits = 2): string {
  if (x === null || x === undefined || Number.isNaN(x)) return '—'
  const sym = SYMBOLS[cur] ?? cur + ' '
  const s = Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  return (x < 0 ? '-' : '') + sym + s
}

// 本位币：汇总、折算用哪种货币，页面右上角切换，接口按它算好（s.base）
export const BASES = ['CNY', 'USD', 'HKD']
const NAMES: Record<string, string> = {
  CNY: '人民币', USD: '美元', HKD: '港币', EUR: '欧元', GBP: '英镑', JPY: '日元', SGD: '新加坡元', AUD: '澳元', CAD: '加元', MOP: '澳门元',
}
export const curName = (c: string) => NAMES[c] ?? c
// 折成本位币的数，不带小数
export const inBase = (s: { base: string }) => (x: number | null | undefined) => money(x, s.base, 0)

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

// 汇率、平均成本：一律写 4 位小数，一列上下对得齐（6.6920，不写成 6.692）；不到 0.1 的（日元）写 6 位
export function rate(x: number | null | undefined): string {
  if (x === null || x === undefined) return '—'
  const d = Math.abs(x) < 0.1 ? 6 : 4
  return x.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}

// 写汇率时哪种在前，照习惯的写法：1 美元 = 7.84 港币、1 港币 = 0.849 人民币
const QUOTE_ORDER = ['EUR', 'GBP', 'AUD', 'USD', 'CAD', 'SGD', 'HKD', 'MOP', 'CNY', 'JPY']
export const quoteRank = (c: string) => (QUOTE_ORDER.includes(c) ? QUOTE_ORDER.indexOf(c) : 5.5)

// 本位币和别的每种货币之间现在的汇率：库里存的是对人民币的，别的两两相除；date 是两种里旧的那个
export type RatePair = { from: string; to: string; rate: number; date: string | null }
export function ratePairs(s: { base: string; rates_now: Record<string, { rate: number; date: string } | null> }): RatePair[] {
  const toCny = (c: string) => (c === 'CNY' ? { rate: 1, date: null } : s.rates_now[c])
  const b = s.base
  if (!toCny(b)) return []
  return [...new Set(['CNY', ...Object.keys(s.rates_now)])]
    .filter((c) => c !== b && toCny(c))
    .sort(byCurrency)
    .map((c) => {
      const [x, y] = quoteRank(c) <= quoteRank(b) ? [c, b] : [b, c]
      const dates = [toCny(x)!.date, toCny(y)!.date].filter(Boolean) as string[]
      return { from: x, to: y, rate: toCny(x)!.rate / toCny(y)!.rate, date: dates.sort()[0] ?? null }
    })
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

export const REGION: Record<string, string> = { cn: '内地', hk: '香港', us: '美国', sg: '新加坡', other: '其他' }
// 账户还没有余额时，填余额先给的币种（挑了机构的先用机构常用的）
export const REGION_CURRENCY: Record<string, string> = { cn: 'CNY', hk: 'HKD', us: 'USD', sg: 'SGD' }
export const ACCOUNT_KIND: Record<string, string> = { bank: '银行', broker: '券商', fund: '基金', wealth: '理财 / 保险', other: '其他' }
// 自动同步（读 Polaris）的那条账户叫什么：现在是嘉信，换了账户在「自动同步」里改了名称就跟着变
export const syncName = (s: any): string => s.accounts.find((a: any) => a.method === 'polaris')?.name ?? '嘉信'
export const LOAN_METHOD: Record<string, string> = { annuity: '等额本息', linear: '等额本金', interest_only: '先息后本' }
export const INTEREST_BASIS: Record<string, string> = { monthly: '按月计息', daily: '按天计息' }
export const FREQ: Record<string, string> = { monthly: '每月', weekly: '每周', biweekly: '每两周', daily: '每个交易日' }
export const WEEKDAY = ['', '周一', '周二', '周三', '周四', '周五', '周六', '周日']
export const weekdayOf = (d: string) => WEEKDAY[new Date(d.slice(0, 10) + 'T00:00:00Z').getUTCDay() || 7]

// 每个交易日扣的定投一天一条流水：列表里同一个计划、同一个月、同样从哪到哪的折成一行，点开看每天。
// rows 已经按日期排好；moveOf 取出那一行的流水（还款那种没有流水的给 undefined），keyOf 是不折的那一行的 key
export type Fold<T> = { key: string; items: T[]; plan: any | null }
export function foldDaily<T>(rows: T[], moveOf: (r: T) => any, keyOf: (r: T) => string, plans: any[]): Fold<T>[] {
  const daily = new Map(plans.filter((p) => p.freq === 'daily').map((p) => [p.id, p]))
  const out: Fold<T>[] = []
  const at = new Map<string, Fold<T>>()
  for (const r of rows) {
    const m = moveOf(r)
    const plan = m ? daily.get(m.dca_plan_id) : undefined
    if (!plan) {
      out.push({ key: keyOf(r), items: [r], plan: null })
      continue
    }
    const key = `d${plan.id}-${m.on_date.slice(0, 7)}-${m.from_account}-${m.to_account}`
    const f = at.get(key)
    if (f) f.items.push(r)
    else {
      const g = { key, items: [r], plan }
      at.set(key, g)
      out.push(g)
    }
  }
  return out
}

// 几天的日期写成「2026-10-26 至 10-30」；只有一天就是那天
export function span(dates: string[]): string {
  const s = [...dates].sort()
  return s[0] === s[s.length - 1] ? s[0] : `${s[0]} 至 ${md(s[s.length - 1])}`
}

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

// 库里存的北京时间（2026-10-24T05:12:00+08:00）写成「今天 05:12」「昨天 05:12」「10-24 05:12」；today 是北京时间的今天
export function whenBJ(t: string, today: string): string {
  const day = t.slice(0, 10)
  const yesterday = new Date(Date.parse(today + 'T00:00:00Z') - 86_400_000).toISOString().slice(0, 10)
  return `${day === today ? '今天' : day === yesterday ? '昨天' : md(day)} ${t.slice(11, 16)}`
}

// 右上角的时钟：某个时区的「10-24 周六」和「21:35:07」
const CLOCKS: Record<string, Intl.DateTimeFormat> = {}
export function clockAt(t: number, timeZone = 'Asia/Shanghai'): { day: string; time: string } {
  CLOCKS[timeZone] ??= new Intl.DateTimeFormat('zh-CN', {
    timeZone, month: '2-digit', day: '2-digit', weekday: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  })
  const p = Object.fromEntries(CLOCKS[timeZone].formatToParts(t).map((x) => [x.type, x.value]))
  return { day: `${p.month}-${p.day} ${p.weekday}`, time: `${p.hour}:${p.minute}:${p.second}` }
}

// 股票代码存成 Yahoo 的写法（和 calc.normalize_symbol 一样）：港股 00700.HK、0700.HK 都是 0700.HK，上海的 .SH 是 .SS
export function normSymbol(s: string): string {
  const t = s.replace(/\s+/g, '').toUpperCase()
  const m = /^(\d+)\.HK$/.exec(t)
  if (m) return String(parseInt(m[1], 10)).padStart(4, '0') + '.HK'
  return t.endsWith('.SH') && t.length > 3 ? t.slice(0, -3) + '.SS' : t
}

// 还没取到价格时按代码猜用什么货币买卖（和 calc.symbol_currency 一样）
export function symbolCurrency(sym: string): string {
  for (const [suffix, cur] of [['.HK', 'HKD'], ['.SS', 'CNY'], ['.SZ', 'CNY'], ['.SI', 'SGD'], ['.T', 'JPY']]) if (sym.endsWith(suffix)) return cur
  return 'USD'
}

// 币种的先后：人民币、美元、港币，别的按字母
const RANK: Record<string, number> = { CNY: 0, USD: 1, HKD: 2 }
export const byCurrency = (a: string, b: string) => (RANK[a] ?? 9) - (RANK[b] ?? 9) || a.localeCompare(b)
