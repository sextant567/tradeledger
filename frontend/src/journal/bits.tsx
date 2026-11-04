// 交易日志页的小零件。只管怎么显示，数字都是后端算好的

import type { ReactNode } from "react";
import { el } from "./lib/dom";
import { direction, isNum, num, rate, signed } from "./lib/numbers";
import { isPrivate, MASK } from "./lib/privacy";
import type { GroupRow, Inf, SignalView, Trade } from "./types";

export const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
const DIRECTION: Record<string, string> = { long: "做多", short: "做空" };
const SECTOR_NAMES: Record<string, string> = {
  "Information Technology": "信息技术", "Communication Services": "通信服务", "Consumer Discretionary": "可选消费",
  "Consumer Staples": "必需消费", "Health Care": "医疗保健", Financials: "金融", Industrials: "工业", Energy: "能源", Materials: "原材料",
  Utilities: "公用事业", "Real Estate": "房地产",
};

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
export const sectorOf = (t: Trade) => (t.sector ? SECTOR_NAMES[t.sector] || t.sector : null);
/** 自动打的错误标签加上笔记里写的 */
/** 违规清单（交易标签 v2，按规则打）加上笔记里自己写的错误 */
export const flagsOf = (t: { violations?: string[]; note?: { mistakes?: string[] } | null }) => [...(t.violations || []), ...(t.note?.mistakes || [])];
export const fmtR = (x: unknown) => (isNum(x) ? `${x > 0 ? "+" : ""}${num(x)}R` : "—");
/** 2×ATR 波动单位（没写止损时代替 R，名字写清楚，不叫 R） */
export const fmtUnit = (x: unknown) => (isNum(x) ? `${x > 0 ? "+" : ""}${num(x)} 个 2ATR` : "—");  // 不折开的空格：数和单位不分两行
/** 图的刻度上只写数，每个刻度都写「个 2ATR」放不下、会叠在一起；单位写在图的标题里 */
export const unitTick = (x: unknown) => (isNum(x) ? `${x > 0 ? "+" : ""}${num(x)}` : "—");

/** 交易标签 v2 的面（tradeledger/journal/trade_tags.py 的 FACETS，改那边要跟着改）：A 为什么做、B 下单时就知道的、C 纪律、D 平仓后 */
export const FACET_GROUPS: [string, [string, string][]][] = [
  ["为什么做", [["setup", "打法"], ["earnings", "和财报"]]],
  ["下单时就知道的", [["market", "大盘环境"], ["instrument", "品种和方向"], ["entry", "入场类型"], ["scaling", "加仓方式"],
    ["size", "仓位（最大持仓占净值）"], ["risk", "开仓风险（到止损亏净值）"], ["drawdown", "账户回撤（开仓前一天）"], ["recent", "近况"]]],
  ["纪律（不看结果）", [["discipline", "违规项数"]]],
  ["平仓后（看结果，只用来复盘）", [["horizon", "持有周期"], ["exit", "出场"], ["stop", "出场纪律"], ["after", "卖出后走势（扣掉 Beta × SPY）"],
    ["outcome", "结果（占开仓时净值）"], ["attribution", "归因"]]],
];
/** 做对的事（页面标绿）：各面的好值 */
export const GOOD_VALUES = new Set(["一次建仓", "顺势加仓", "合规", "止损内", "按计划持有期内", "拿住了", "卖对了", "判断对，执行也对"]);

/** 月历格子、图的刻度：+1.2K、-350 */
export function compactMoney(x: number): string {
  const abs = Math.abs(x);
  const text = isPrivate() ? MASK
    : abs >= 1e6 ? `${num(abs / 1e6, 1)}M` : abs >= 1e3 ? `${num(abs / 1e3, 1)}K` : num(abs, abs < 10 ? 2 : 0);
  return (x > 0 ? "+" : x < 0 ? "-" : "") + text;
}
/** 刻度上不写多余的 0："-3.00R" 写成 "-3R"，"2.50R" 写成 "2.5R"；读数里照样写全 */
export const trimZeros = (text: string) => text.replace(/\.(\d*?)0+(?!\d)/, (_, digits: string) => (digits ? `.${digits}` : ""));
/** 金额的刻度；隐私模式下不写（还按金额画的图只看形状） */
export const moneyTick = (v: number) => (isPrivate() ? "" : trimZeros(compactMoney(v).replace(/^\+/, "")));
/** 百分比的刻度：1.5%、-2% */
export const pctTick = (v: number, step: number) => `${trimZeros(num(v, step < 0.1 ? 2 : step < 1 ? 1 : 0))}%`;

export function previousDay(t: Trade): string {
  if (!isNum(t.previous_day_pnl)) return "前几天没有平仓";
  return t.previous_day_pnl < 0 ? "前一个交易日亏损" : t.previous_day_pnl > 0 ? "前一个交易日盈利" : "前一个交易日持平";
}
export function streakLabel(t: Trade): string {
  const n = t.streak || 0;
  return n <= -3 ? "之前连亏 3 笔以上" : n < 0 ? "之前连亏 1–2 笔" : n === 0 ? "之前没有交易或持平" : n < 3 ? "之前连赚 1–2 笔" : "之前连赚 3 笔以上";
}

/** 带涨跌色的盈亏：+$1,234.56 */
export function Pnl({ value, digits = 2 }: { value: unknown; digits?: number }) {
  return <span className={`num ${direction(value, digits)}`}>{pnlText(value, digits)}</span>;
}
/** 图例里用的 DOM 版 */
export const pnlNode = (value: unknown) => el("span", { class: `num ${direction(value, 2)}` }, pnlText(value));

export function RMultiple({ value }: { value: unknown }) {
  return <span className={`num ${direction(value, 2)}`}>{fmtR(value)}</span>;
}

/** 写了止损的写 R，没写的写 2ATR 单位（灰色、名字写全） */
export function RiskUnits({ t }: { t: Pick<Trade, "r" | "unit_r"> }) {
  if (isNum(t.r)) return <RMultiple value={t.r} />;
  if (isNum(t.unit_r)) return <span className={`num muted ${direction(t.unit_r, 2)}`} title="没写止损：盈亏 ÷ 首日仓位按 2 倍 ATR 算的风险，不是 R">{fmtUnit(t.unit_r)}</span>;
  return <span className="muted">—</span>;
}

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

export function FlagCell({ t }: { t: Trade }) {
  const flags = flagsOf(t);
  if (!flags.length) return <span className="muted">—</span>;
  return <span className="badge flag" title={flags.join("、")}>{flags.length === 1 ? flags[0] : `${flags[0]} +${flags.length - 1}`}</span>;
}

const STANCE_CLASS: Record<string, string> = { 偏多: "bull", 偏空: "bear", 中性: "neutral" };
export function StancePill({ stance, confidence }: { stance?: string | null; confidence?: number | null }) {
  if (!stance) return <span className="muted">—</span>;
  return <span className={`pill ${STANCE_CLASS[stance] || ""}`}>{confidence ? `${stance} ${confidence}/5` : stance}</span>;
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

export function AiCell({ signal }: { signal: SignalView | null | undefined }) {
  if (!signal) return <span className="muted">—</span>;
  return (
    <span style={{ display: "inline-flex", gap: 4, alignItems: "center", flexWrap: "wrap" }}>
      <StancePill stance={signal.swing_stance} confidence={signal.swing_confidence} />
      <StancePill stance={signal.position_stance} confidence={signal.position_confidence} />
      <span className="muted small">{signal.as_of}</span>
    </span>
  );
}

const MIN_SAMPLE = 30;  // 分组少于这么多笔（按天分的少于 5 天）时灰显：样本太少，差异多半只是碰巧（journal_stats.MIN_SAMPLE）

/** 分组表：净盈亏旁边的横条以 0 为中线，向右是赚、向左是亏，长度按这张表里绝对值最大的一组 */
export function BreakdownTable({ rows, unit = "笔" }: { rows: GroupRow[]; unit?: "笔" | "天" }) {
  const days = unit === "天";
  // 交易分组带占净值的数（journal_stats.group_trades）：每笔平均和 95% 区间、合计、和其余的差（BH 校正后的 q 值）、大亏
  const nav = !days && rows.some((r) => r.nav_avg !== undefined);
  const size = (r: GroupRow) => Math.abs((nav ? r.nav : r.pnl) ?? 0);
  const maxAbs = Math.max(...rows.map(size), 1e-9);
  const heads = nav
    ? ["分组", "笔数", "胜率", "每笔占净值", "", "合计占净值", "净盈亏", "和其余的差", "大亏"]
    : ["分组", days ? "天数" : "笔数", days ? "日胜率" : "胜率", "净盈亏", "", days ? "平均每天" : "平均每笔", "利润因子"];
  return (
    <div className="table-wrap">
      <table className="groups">
        <thead><tr>{heads.map((h, i) => <th key={i} className={i && i !== 4 ? "r" : ""}>{h}</th>)}</tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.name} {...(r.count < (days ? 5 : MIN_SAMPLE) ? { className: "thin", title: "不到 30 笔：差异多半只是碰巧" } : {})}>
              <td className={r.name.length > 10 ? "long-name" : undefined}>{r.name}</td>
              <td className="r num">{r.count}</td>
              <td className="r num">{rate(r.win_rate)}</td>
              {nav ? <>
                <td className="r num" style={{ whiteSpace: "nowrap" }}>
                  <span className={direction(r.nav_avg, 3)}>{signed(r.nav_avg, 3)}</span>
                  {isNum(r.nav_low) && isNum(r.nav_high)
                    ? <div className="muted small">{`${signed(r.nav_low, 2)} ~ ${signed(r.nav_high, 2)}`}</div> : null}
                </td>
                <td className="bar-cell" aria-hidden="true">
                  <div className="bar-track"><div className={`bar-fill ${(r.nav ?? 0) >= 0 ? "pos" : "neg"}`} style={{ width: `${(50 * size(r)) / maxAbs}%` }} /></div>
                </td>
                <td className="r num">{signed(r.nav, 2)}</td>
                <td className="r"><Pnl value={r.pnl} digits={0} /></td>
                <td className="r num" style={{ whiteSpace: "nowrap" }}
                  title={isNum(r.q) ? `按开仓那一周聚类的 t 检验，同一张表一起按 Benjamini–Hochberg 校正：q = ${num(r.q, 3)}` : undefined}>
                  {isNum(r.diff) ? <span className={isNum(r.q) && r.q < 0.05 ? direction(r.diff, 3) : "muted"}>{signed(r.diff, 3)}</span> : "—"}
                  {isNum(r.q) && r.q < 0.05 ? <span className="small"> 显著</span> : null}
                </td>
                <td className="r num">{r.big || ""}</td>
              </> : <>
                <td className="r"><Pnl value={r.pnl} /></td>
                <td className="bar-cell" aria-hidden="true">
                  <div className="bar-track"><div className={`bar-fill ${(r.pnl ?? 0) >= 0 ? "pos" : "neg"}`} style={{ width: `${(50 * size(r)) / maxAbs}%` }} /></div>
                </td>
                <td className="r"><Pnl value={r.avg} /></td>
                <td className="r num">{factor(r.profit_factor)}</td>
              </>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Breakdown({ title, rows, unit = "笔" }: { title: string; rows: GroupRow[]; unit?: "笔" | "天" }) {
  return (
    <div className="card">
      <h3>{title}</h3>
      {rows.length ? <BreakdownTable rows={rows} unit={unit} /> : <p className="muted">没有数据</p>}
    </div>
  );
}

/** 散点图里一笔交易的读数 */
export function TradeReadout({ t }: { t: Trade }) {
  const flags = flagsOf(t);
  return <>
    <b>{t.label}</b>
    <span>{`${t.entry_date} → ${t.exit_date} · ${t.days} 天`}</span>
    <Pnl value={t.pnl} />
    <span className={`num ${direction(t.return_pct, 1)}`}>{signed(t.return_pct)}</span>
    {isNum(t.r) ? <span>{fmtR(t.r)}</span> : isNum(t.unit_r) ? <span className="muted">{fmtUnit(t.unit_r)}</span> : null}
    {flags.length ? <span className="muted">{flags.join("、")}</span> : null}
  </>;
}
