// 单笔页 /journal/trades/<编号>（docs/tradezella-replace.md 第 4.6 节）：左边数据、策略、成交明细，右边笔记；顶上上一笔、下一笔、
// 已复盘、自动标记。数都是后端算好的；右边滑出的预览（trades.tsx）也用这里的标记和状态。日 K 和按天的盈亏 11-27 删了。

import { useState } from "react";
import { Rating } from "@mantine/core";
import { saveScore } from "./client";
import { useJournal } from "./context";
import { NoteDialog } from "./forms";
import { Link } from "./router";
import { Delta, Time } from "./ui";
import { isNum, num } from "./lib/numbers";
import { amount, FACET_GROUPS, flagsOf, GOOD_VALUES, Kv, money, Pnl, RMultiple, strategy, streakLabel } from "./bits";
import type { JournalHead, Trade, TradeCheck } from "./types";

/** 这笔现在的盈亏：已平的是实际的，持仓中的是已实现加浮动 */
export const totalPnl = (t: Trade) => (t.open ? (t.realized ?? 0) + (t.unrealized ?? 0) : t.pnl ?? 0);

/** 盈、亏、平、持仓中 */
export function StatusBadge({ t }: { t: Trade }) {
  if (t.open) return <span className="badge open">持仓中</span>;
  const pnl = t.pnl ?? 0;
  return <span className={`badge ${pnl > 0 ? "good" : pnl < 0 ? "bad" : ""}`}>{pnl > 0 ? "盈" : pnl < 0 ? "亏" : "平"}</span>;
}

export function MarkBadges({ t }: { t: Trade }) {
  const marks = t.marks ?? [], flags = flagsOf(t);
  if (!marks.length && !flags.length) return null;
  return (
    <div className="tp-marks">
      {marks.map((m) => <span key={m} className="badge">{m}</span>)}
      {flags.map((f) => <span key={f} className="badge flag">{f}</span>)}
    </div>
  );
}

/** 开仓前的下单前检查：查过的写哪一次、记下的决定、「要停下来想一想」几条；不知道查没查过的这一行不写 */
function CheckCell({ c }: { c: TradeCheck }) {
  if (!c.done) return <span>没做：开仓日当天和前一个交易日收盘以后都没查过这只</span>;
  return (
    <span>
      <Time iso={c.at} /> 查过
      {` · ${c.decision ? `记下「${c.decision}」` : "没记决定"} · 要停下来想一想 ${c.warnings} 条${c.times > 1 ? ` · 一共查了 ${c.times} 次` : ""}`}
    </span>
  );
}

function Facts({ t, accountName, onScore }: { t: Trade; accountName: string; onScore: (rating: number | null) => void }) {
  const note = t.note;
  return <>
    <Kv rows={[
      ["方向", strategy(t)],
      ["账户", accountName],
      [t.asset === "option" ? "张数" : "股数", amount(t, t.quantity)],
      ...(t.open ? [["还拿着", amount(t, t.open_quantity ?? 0)], ["现价", num(t.last)], ["浮动盈亏", <Pnl value={t.unrealized} />], ["已实现", <Pnl value={t.realized} />]] as [string, React.ReactNode][] : []),
      ["手续费", money(t.fees)],
      ["收益率", <Delta value={t.return_pct} />],
      ["占开仓时净值", <Delta value={t.nav_pct} digits={2} />],
      ["毛盈亏", <Pnl value={t.gross_pnl} />],
      ["成本", money(t.cost)],
      ["策略", note?.setup ?? null],
      ["止损", t.stop ? `${num(t.stop.price)}（${t.stop.source}）` : null],
      ["目标", isNum(note?.target) ? num(note.target) : null],
      ["计划 R", isNum(note?.plan_rr) ? num(note.plan_rr) : null],
      ["实际 R", isNum(t.r) ? <RMultiple value={t.r} /> : null],
      ["入场均价", num(t.avg_entry)],
      ["出场均价", num(t.avg_exit)],
      ["开仓日", t.entry_date],
      ["平仓日", t.exit_date ?? null],
      ["持仓", `${t.days} 天`],
    ]} />
    {note?.problems.map((p, i) => <p key={i} className="muted small">{p}</p>)}
    {t.stop_problem ? <p className="muted small">{t.stop_problem}</p> : null}
    <div className="tp-rating">
      <span className="muted">评分</span>
      <Rating size="sm" fractions={2} value={t.rating ?? 0} onChange={(v) => onScore(v)} aria-label="评分" />
      {t.rating ? <button type="button" className="tp-clear" onClick={() => onScore(null)}>去掉</button> : null}
    </div>
  </>;
}

/** 策略和开仓时的处境：交易标签 v2 的面（好值标绿）、账户当时的样子 */
function Setup({ t, head }: { t: Trade; head: JournalHead }) {
  const { open } = useJournal();
  const note = t.note;
  const rules = note?.setup ? head.notes?.setups?.[note.setup] : null;
  const f = t.facets ?? {};
  return <>
    <div className="tp-side-row">
      <b>{note?.setup ?? "没写策略"}</b>
      <button type="button" className="btn small" onClick={() => open(<NoteDialog tradeId={t.id} />)}>{note ? "改" : "写"}</button>
    </div>
    {rules ? <p className="small">{rules}</p> : null}
    <Kv rows={[["错误", note?.mistakes.join("、") ?? null], ["情绪", note?.emotion ?? null], ["加仓 / 平仓", `${t.scaling} · ${t.exit_style}`]]} />
    {Object.keys(f).length ? FACET_GROUPS.map(([group, items]) => (
      <div key={group}>
        <h4>{group}</h4>
        <Kv rows={items.map(([key, name]): [string, React.ReactNode] => [name, f[key] && f[key] !== "算不出"
          ? <span style={GOOD_VALUES.has(f[key]) ? { color: "var(--good-text)" } : undefined}>{f[key]}</span> : null])} />
      </div>
    )) : null}
    <h4>开仓时</h4>
    <Kv rows={[
      ["账户净值", isNum(t.account_equity) ? `约 ${money(t.account_equity)}（前一个交易日收盘）` : null],
      ["当天开仓", isNum(t.day_entries) ? `账户 ${t.day_entries} 笔${t.same_symbol_day && t.same_symbol_day.total > 1 ? `，${t.underlying} ${t.same_symbol_day.total} 笔` : ""}` : null],
      ["前一个交易日", isNum(t.previous_day_pnl) ? `${t.previous_day} ${money(t.previous_day_pnl)}` : "前几天没有平仓"],
      ["连胜连亏", streakLabel(t)],
      ["仓位", isNum(t.measures?.share_pct) ? `最多占净值 ${num(t.measures.share_pct, 1)}%${isNum(t.size_ratio) ? `；开仓当天是之前 20 笔同类中位数的 ${num(t.size_ratio)} 倍` : ""}` : null],
      ["开仓风险", isNum(t.measures?.risk_pct) ? `净值的 ${num(t.measures.risk_pct, 2)}%（按${t.measures.risk_basis}）` : null],
      ["总风险", isNum(t.measures?.heat_pct) ? `开仓那天所有持仓加这笔，净值的 ${num(t.measures.heat_pct, 1)}%` : null],
      ["交易计划", t.plan ? `${t.plan.id}（${t.plan.since} 写的，失效价 ${num(t.plan.stop)}${t.plan.setup ? `，打法 ${t.plan.setup}` : ""}）` : null],
      ["连成的仓位", t.assignment ? <span>{`${t.assignment.kind}：${t.assignment.option_id ? `期权 ${t.assignment.option_id}` : `股票 ${t.assignment.stock_id}`}，两笔合计 `}
        <Pnl value={t.assignment.combined_pnl} />{t.assignment.open ? <span className="muted">（还有一笔拿着，按收盘估值）</span> : null}
        <span className="muted">。期权按那天标的收盘价的内在价值平掉、股票按收盘价成交，两边分账，合计不变</span></span> : null],
      ["同一标的", t.reentry_days != null ? `亏损平仓 ${t.reentry_days} 天后再进` : null],
      ["下单前检查", t.check ? <CheckCell c={t.check} /> : null],
    ]} />
  </>;
}

function Fills({ t }: { t: Trade }) {
  return <>
    <div className="table-wrap">
      <table className="tp-fills">
        <thead><tr><th>日期</th><th>方向</th><th className="r">数量</th><th className="r">价格</th></tr></thead>
        <tbody>
          {t.fills.map(([day, side, quantity, price], i) => (
            <tr key={i}>
              <td className="num">{day}</td>
              <td>{side === "buy" ? "买入" : "卖出"}</td>
              <td className="r num">{amount(t, quantity)}</td>
              <td className="r num">{num(price)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    {isNum(t.fees) && t.fees ? <p className="muted small">{`手续费合计 ${money(t.fees)}`}</p> : null}
  </>;
}

const SIDE_TABS: [string, string][] = [["facts", "数据"], ["setup", "策略"], ["fills", "成交明细"]];

/** order 是列表里的先后（新的在前，筛选以内的）：上一笔是更早的那笔 */
export function TradePage({ id, byId, order, head, accountName, tabUrl }: {
  id: string; byId: Map<string, Trade>; order: Trade[]; head: JournalHead; accountName: string; tabUrl: (tab: string, focus?: string) => string;
}) {
  const t = byId.get(id);
  const back = <Link to={tabUrl("trades")} className="tp-back">← 交易记录</Link>;
  if (!t) return <div className="card"><p className="muted">交易记录里没有这笔</p>{back}</div>;
  return <TradeBody key={id} t={t} order={order} head={head} accountName={accountName} tabUrl={tabUrl} back={back} />;
}

function TradeBody({ t, order, head, accountName, tabUrl, back }: {
  t: Trade; order: Trade[]; head: JournalHead; accountName: string; tabUrl: (tab: string, focus?: string) => string; back: React.ReactNode;
}) {
  const { account, open } = useJournal();
  const [side, setSide] = useState("facts");
  const [saveError, setSaveError] = useState<string | null>(null);
  const at = order.findIndex((x) => x.id === t.id);
  const older = at >= 0 ? order[at + 1] : undefined, newer = at > 0 ? order[at - 1] : undefined;
  const score = (patch: { rating?: number | null; reviewed?: boolean }) => {
    setSaveError(null);
    saveScore(account, t.id, patch).catch((e: Error) => setSaveError(e.message));
  };
  const step = (other: Trade | undefined, text: string) => (other
    ? <Link to={tabUrl("trades", encodeURIComponent(other.id))} className="btn" title={other.label}>{text}</Link>
    : <button type="button" className="btn" disabled>{text}</button>);
  return (
    <div className="trade-page">
      <div className="tp-head">
        {back}
        <div className="tp-title">
          <h2>{t.label || t.symbol}</h2>
          <StatusBadge t={t} />
          <span className="muted">{strategy(t)}</span>
          <span className="tp-pnl"><Pnl value={totalPnl(t)} /></span>
        </div>
        <div className="tp-actions">
          {step(older, "上一笔")}
          {step(newer, "下一笔")}
          <button type="button" className={"btn" + (t.reviewed ? " primary" : "")} aria-pressed={!!t.reviewed} onClick={() => score({ reviewed: !t.reviewed })}>
            {t.reviewed ? "已复盘" : "标记已复盘"}
          </button>
        </div>
      </div>
      {saveError ? <p className="error small">{saveError}</p> : null}
      <MarkBadges t={t} />
      <div className="tp-grid">
        <aside className="card tp-side">
          <div className="seg" role="group" aria-label="左边看什么">
            {SIDE_TABS.map(([key, text]) => <button key={key} type="button" aria-pressed={side === key} onClick={() => setSide(key)}>{text}</button>)}
          </div>
          {side === "facts" ? <Facts t={t} accountName={accountName} onScore={(rating) => score({ rating })} /> : null}
          {side === "setup" ? <Setup t={t} head={head} /> : null}
          {side === "fills" ? <Fills t={t} /> : null}
        </aside>
        <div className="tp-main">
          <div className="card">
            <div className="tp-side-row">
              <h3>笔记</h3>
              <button type="button" className="btn small" onClick={() => open(<NoteDialog tradeId={t.id} />)}>{t.note ? "改笔记" : "写笔记"}</button>
            </div>
            {t.note?.text ? <p className="tp-note">{t.note.text}</p> : <p className="muted small">还没写</p>}
          </div>
        </div>
      </div>
    </div>
  );
}
