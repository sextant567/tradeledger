// 交易日志页的小零件。只管怎么显示，数字都是后端算好的

import type { ReactNode } from "react";
import { el } from "./lib/dom";
import { direction, isNum, num } from "./lib/numbers";
import { isPrivate, MASK } from "./lib/privacy";
import type { Inf } from "./types";

export const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
const DIRECTION: Record<string, string> = { long: "做多", short: "做空" };
export const weekday = (day: string) => WEEKDAYS[new Date(`${day}T00:00:00Z`).getUTCDay()];
export const dayLabel = (day: string) => `${day} ${weekday(day)}`;
// 金额：明细带分（默认），页面最上面那一排汇总的数字不带分（digits 传 0），和网站别处的关键数字一样。隐私模式下只留正负号
export const money = (x: unknown, digits = 2) =>
  (isNum(x) ? (x < 0 ? "-$" : "$") + (isPrivate() ? MASK : num(Math.abs(x), digits)) : "—");
export const signedMoney = (x: unknown, digits = 2) => (isNum(x) ? (x > 0 ? "+" : "") + money(x, digits) : "—");
export const pnlText = (x: unknown, digits = 2) => (isNum(x) ? (x > 0 ? "+" : "") + money(x, digits) : "—");
/** 利润因子、恢复因子：没有亏损时是无穷大 */
export const factor = (x: Inf | undefined) => (x === "inf" ? "∞" : num(x));
const unit = (x: { asset?: string | null }) => (x.asset === "option" ? "张" : "股");
export const amount = (x: { asset?: string | null }, quantity: number) => `${num(quantity, quantity % 1 ? 4 : 0)} ${unit(x)}`;
export const strategy = (x: { strategy?: string; direction: string }) => x.strategy || DIRECTION[x.direction];

/** 图的刻度：+1.2K、-350 */
export function compactMoney(x: number): string {
  const abs = Math.abs(x);
  const text = isPrivate() ? MASK
    : abs >= 1e6 ? `${num(abs / 1e6, 1)}M` : abs >= 1e3 ? `${num(abs / 1e3, 1)}K` : num(abs, abs < 10 ? 2 : 0);
  return (x > 0 ? "+" : x < 0 ? "-" : "") + text;
}
/** 刻度上不写多余的 0："-3.00%" 写成 "-3%"，"2.50%" 写成 "2.5%"；读数里照样写全 */
export const trimZeros = (text: string) => text.replace(/\.(\d*?)0+(?!\d)/, (_, digits: string) => (digits ? `.${digits}` : ""));
/** 金额的刻度；隐私模式下不写（还按金额画的图只看形状） */
export const moneyTick = (v: number) => (isPrivate() ? "" : trimZeros(compactMoney(v).replace(/^\+/, "")));
/** 百分比的刻度：1.5%、-2% */
export const pctTick = (v: number, step: number) => `${trimZeros(num(v, step < 0.1 ? 2 : step < 1 ? 1 : 0))}%`;

/** 带涨跌色的盈亏：+$1,234.56 */
export function Pnl({ value, digits = 2 }: { value: unknown; digits?: number }) {
  return <span className={`num ${direction(value, digits)}`}>{pnlText(value, digits)}</span>;
}
/** 图例里用的 DOM 版 */
export const pnlNode = (value: unknown) => el("span", { class: `num ${direction(value, 2)}` }, pnlText(value));

/** 一格数字。note 是这个数旁边的数（区间、比较、几笔） */
export function Tile({ label, value, note, extra }: { label: string; value: ReactNode; note?: ReactNode; extra?: ReactNode }) {
  return (
    <div className="tile">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {extra}
      {note ? <div className="note">{note}</div> : null}
    </div>
  );
}

/** 统计卡片里的细条：各部分按数值占比，颜色只是辅助，数字在下面的说明里。parts: [数值, 颜色变量, 名字] */
export function Meter({ parts }: { parts: [number, string, string][] }) {
  return (
    <div className="meter" role="img" aria-label={parts.map(([value, , label]) => `${label} ${num(value, 0)}`).join("，")}>
      {parts.filter(([value]) => value > 0).map(([value, color], i) => (
        <i key={i} style={{ flex: `${value} 1 0`, background: `var(${color})` }} />
      ))}
    </div>
  );
}

/** 胜率的半圆：盈、平、亏按个数占比，段与段之间留 2px 缝，两头是圆的；数写在下面的小标签里（平是 0 不写）。放在 Tile 的 extra */
export function WinGauge({ win, flat, loss, unit }: { win: number; flat: number; loss: number; unit: "笔" | "天" }) {
  const R = 34, STROKE = 8, CENTER = R + STROKE / 2, GAP = 2 / (Math.PI * R);  // GAP：2px 占半圈的多少
  const total = win + flat + loss;
  const parts: [number, string][] = total
    ? ([[win, "--up"], [flat, "--neutral"], [loss, "--down"]] as [number, string][]).filter(([n]) => n > 0)
    : [[1, "--surface-3"]];  // 一个都没有：只画灰的底
  const room = 1 - GAP * (parts.length - 1), sum = total || 1;
  const at = (share: number): [number, number] => {
    const angle = Math.PI * (1 - share);
    return [CENTER + R * Math.cos(angle), CENTER - R * Math.sin(angle)];
  };
  let from = 0;
  const arcs = parts.map(([n, color]) => {
    const to = from + (n / sum) * room;
    const d = `M ${at(from).join(" ")} A ${R} ${R} 0 0 1 ${at(to).join(" ")}`;
    from = to + GAP;
    return <path key={color} d={d} stroke={`var(${color})`} />;
  });
  const caps: [number, string][] = [[0, parts[0][1]], [1, parts[parts.length - 1][1]]];
  return <>
    <svg className="win-gauge" viewBox={`0 0 ${2 * CENTER} ${CENTER + STROKE / 2}`} fill="none" strokeWidth={STROKE} role="img"
      aria-label={`盈利 ${win} ${unit}，持平 ${flat} ${unit}，亏损 ${loss} ${unit}`}>
      {arcs}
      {caps.map(([share, color]) => <circle key={share} cx={at(share)[0]} cy={at(share)[1]} r={STROKE / 2} fill={`var(${color})`} stroke="none" />)}
    </svg>
    <div className="win-counts">
      <span className="count-win" title={`盈利 ${win} ${unit}`}>{`盈 ${win}`}</span>
      {flat ? <span className="count-flat" title={`持平 ${flat} ${unit}`}>{`平 ${flat}`}</span> : null}
      <span className="count-loss" title={`亏损 ${loss} ${unit}`}>{`亏 ${loss}`}</span>
    </div>
  </>;
}

/** 圆环：两部分按数值占比（利润因子的总盈利、总亏损），放在卡片右边，和半圆同一个位置 */
export function Ring({ gain, loss, label }: { gain: number; loss: number; label: string }) {
  const R = 26, length = 2 * Math.PI * R, whole = gain + loss;
  const share = whole > 0 ? gain / whole : 0;
  const arc = (from: number, part: number, color: string) => (
    <circle cx="36" cy="36" r={R} stroke={`var(${color})`} strokeDasharray={`${part * length} ${length}`} strokeDashoffset={-from * length} transform="rotate(-90 36 36)" />
  );
  return (
    <svg className="win-gauge win-ring" viewBox="0 0 72 72" fill="none" strokeWidth="9" role="img" aria-label={label}>
      <circle cx="36" cy="36" r={R} stroke="var(--surface-3)" />
      {whole > 0 ? <>{arc(0, share, "--up")}{arc(share, 1 - share, "--down")}</> : null}
    </svg>
  );
}

/** 一组键值：[名称, 值]，值是空的那一行不显示 */
export function Kv({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="kv tight">
      {rows.filter(([, v]) => v != null && v !== "" && v !== "—").map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

/** 一张图或一张表。图表下面只留一句结论或提醒（note） */
export function Card({ title, children, note }: { title?: string; children: ReactNode; note?: ReactNode }) {
  return (
    <div className="card">
      {title ? <h3>{title}</h3> : null}
      {children}
      {note ? <p className="chart-note">{note}</p> : null}
    </div>
  );
}

export function Warnings({ items }: { items?: string[] | null }) {
  if (!items?.length) return null;
  return (
    <section>
      <div className="card warn">
        {items.map((w, i) => (
          <p key={i}>{w}</p>
        ))}
      </div>
    </section>
  );
}
