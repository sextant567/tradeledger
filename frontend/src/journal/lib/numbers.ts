// 数字格式化，规则从老页面的 common.js 搬过来（老页面 2026-10-22 删了）。
// 输入的百分比字段已经是百分数：12.3 表示 12.3%

export const isNum = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
const rounded = (x: number, digits: number) => Number(x.toFixed(digits)) + 0; // + 0 把 -0 变成 0

// 格式器按小数位数缓存：toLocaleString 每次都新建一个，K 线图例一次要格式化几千个数，慢一个数量级
const FORMATS: Record<number, Intl.NumberFormat> = {};

/** 1,234.56；不是数字时是 — */
export function num(x: unknown, digits = 2): string {
  if (!isNum(x)) return "—";
  FORMATS[digits] ??= new Intl.NumberFormat("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return FORMATS[digits].format(rounded(x, digits));
}

/** +1.2%；四舍五入以后是 0 的不带正负号 */
export function signed(x: unknown, digits = 1, suffix = "%"): string {
  if (!isNum(x)) return "—";
  const value = rounded(x, digits);
  return (value > 0 ? "+" : "") + num(value, digits) + suffix;
}

/** 12.3% */
export function rate(x: unknown, digits = 1): string {
  return isNum(x) ? `${num(x, digits)}%` : "—";
}

/** $1,234、-$1,234；sign 时正数带 + ；四舍五入以后是 0 的不带正负号（不写成 -$0）。汇总的金额不带分，明细里要分的传 digits */
export function money(x: unknown, sign = false, digits = 0): string {
  if (!isNum(x)) return "—";
  const value = Number(x.toFixed(digits));
  const text = `$${num(Math.abs(value), digits)}`;
  return value < 0 ? `-${text}` : sign && value > 0 ? `+${text}` : text;
}

/** 盈亏的颜色：涨色、跌色（设置里可以换成红涨绿跌） */
export const tone = (x: unknown) => (!isNum(x) || Math.abs(x) < 0.005 ? "" : x > 0 ? "text-up" : "text-down");

/** $1.23B、-$0.50B */
export function billions(x: unknown): string {
  if (!isNum(x)) return "—";
  return `${x < 0 ? `-$${num(-x)}` : `$${num(x)}`}B`;
}

/** 1.2K、3.4M、5.6B */
export function compact(x: unknown): string {
  if (!isNum(x)) return "—";
  const abs = Math.abs(x);
  if (abs >= 1e9) return `${num(x / 1e9, 1)}B`;
  if (abs >= 1e6) return `${num(x / 1e6, 1)}M`;
  if (abs >= 1e3) return `${num(x / 1e3, 1)}K`;
  return num(x, 0);
}

/** 涨跌的样式名：up / down；四舍五入以后是 0 或者不是数字时是空 */
export function direction(x: unknown, digits = 1): "" | "up" | "down" {
  if (!isNum(x)) return "";
  const value = rounded(x, digits);
  return value > 0 ? "up" : value < 0 ? "down" : "";
}

/** 10-21 周二 */
export function shortDay(day: string): string {
  return `${day.slice(5)} 周${"日一二三四五六"[new Date(`${day}T12:00:00`).getDay()]}`;
}
