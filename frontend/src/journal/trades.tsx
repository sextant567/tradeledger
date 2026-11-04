// 交易表：可排序，点一行展开 K 线、进出场、开仓时的处境、入场环境和成交明细；持仓中的交易平仓列标"持仓中"，盈亏列是浮动和
// 已实现。交易记录页签和每日复盘的每一天都用它。哪些交易在表里由后端按筛选给出（trade_ids、open_ids），这里只排序、分页和显示

import { Fragment, type ReactNode, useEffect, useRef, useState } from "react";
import { api, useQuery } from "./client";
import { useJournal } from "./context";
import { NoteDialog } from "./forms";
import { Delta, Time } from "./ui";
import { klineChart } from "./lib/kline";
import type { Bar } from "./lib/kline";
import { isNum, num, rate, signed } from "./lib/numbers";
import { amount, FACET_GROUPS, FlagCell, flagsOf, fmtR, fmtUnit, GOOD_VALUES, Kv, money, Pnl, RiskUnits, RMultiple, sectorOf, 
  strategy, streakLabel } from "./bits";
import type { Trade, TradeCheck } from "./types";

type Column = [key: string, label: string, cell: (t: Trade) => ReactNode, cls?: string];

const PAGE = 50;  // 一页画多少笔：交易多了以后几千行一次画出来会卡

const COLUMNS: Column[] = [
  ["symbol", "代码", (t) => <b>{t.label || t.symbol}</b>],
  ["strategy", "方向", (t) => strategy(t)],
  ["entry_date", "开仓", (t) => t.entry_date, "num"],
  ["exit_date", "平仓", (t) => (t.open ? <span className="badge open">持仓中</span> : t.exit_date), "num"],
  ["days", "天数", (t) => t.days, "r num"],
  ["quantity", "数量", (t) => (t.open && t.open_quantity !== t.quantity
    ? `${amount(t, t.quantity)} · 剩 ${num(t.open_quantity, (t.open_quantity ?? 0) % 1 ? 4 : 0)}` : amount(t, t.quantity)), "r num"],
  ["avg_entry", "买入 / 卖出均价", (t) => (t.direction === "long" ? `${num(t.avg_entry)} → ${num(t.avg_exit)}` : `${num(t.avg_exit)} ← ${num(t.avg_entry)}`), "r num"],
  ["cost", "开仓金额", (t) => money(t.cost), "r num"],
  ["pnl", "盈亏", (t) => (t.open ? <>
    <div><span className="muted small">浮动 </span><Pnl value={t.unrealized} /></div>
    <div><span className="muted small">已实现 </span><Pnl value={t.realized} /></div>
  </> : <Pnl value={t.pnl} />), "r"],
  ["return_pct", "收益率", (t) => <Delta value={t.return_pct} />, "r"],
  ["nav_pct", "占净值", (t) => <Delta value={t.nav_pct} digits={2} />, "r"],
  ["r", "R / 2ATR", (t) => <RiskUnits t={t} />, "r"],
  ["flags", "违规", (t) => <FlagCell t={t} />],
];

// 持仓中的交易按平仓日排在所有已平仓的前面，按盈亏排时用浮动加已实现
function sortValue(t: Trade, key: string): unknown {
  const v = key === "flags" ? flagsOf(t) : t.open && key === "exit_date" ? "9999"
    : t.open && key === "pnl" ? (t.unrealized || 0) + (t.realized || 0) : (t as Record<string, unknown>)[key];
  return Array.isArray(v) ? v.length : v;
}

export function TradeTable({ rows }: { rows: Trade[] }) {
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 }>({ key: "exit_date", dir: -1 });
  const [opened, setOpened] = useState<Set<string>>(() => new Set());
  const [filled, setFilled] = useState<Set<string>>(() => new Set());  // 展开过的：收起来以后留着，再展开不用重画
  const [page, setPage] = useState(0);
  const sorted = [...rows].sort((a, b) => {
    const x = sortValue(a, sort.key), y = sortValue(b, sort.key);
    const order = typeof x === "string" ? String(x).localeCompare(String(y)) : ((x as number) ?? -Infinity) - ((y as number) ?? -Infinity);
    return order * sort.dir;
  });
  const pages = Math.max(1, Math.ceil(sorted.length / PAGE));
  const at = Math.min(page, pages - 1);  // 换了筛选、行变少了，停在最后一页
  const shown = sorted.slice(at * PAGE, (at + 1) * PAGE);
  const toggle = (id: string) => {
    setOpened((now) => {
      const next = new Set(now);
      if (!next.delete(id)) next.add(id);
      return next;
    });
    setFilled((now) => (now.has(id) ? now : new Set(now).add(id)));
  };
  return (
    <>
      <div className="table-wrap">
        <table className="trades">
          <thead>
            <tr>
              {COLUMNS.map(([key, label, , cls]) => (
                <th key={key} className={`sortable ${cls?.includes("r") ? "r" : ""} ${key === sort.key ? (sort.dir === 1 ? "sorted-asc" : "sorted-desc") : ""}`}
                  onClick={() => { setSort((s) => ({ key, dir: s.key === key ? (-s.dir as 1 | -1) : -1 })); setPage(0); }}>
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((t) => (
              <Fragment key={t.id}>
                <tr className="clickable" title="点击查看 K 线、进出场和成交明细" onClick={() => toggle(t.id)}>
                  {COLUMNS.map(([key, , cell, cls]) => <td key={key} className={cls || ""}>{cell(t)}</td>)}
                </tr>
                {/* 第一次展开时才画，几百笔交易不用一次全画 */}
                {filled.has(t.id) ? (
                  <tr hidden={!opened.has(t.id)}><td colSpan={COLUMNS.length} className="trade-detail"><TradeDetail t={t} /></td></tr>
                ) : null}
              </Fragment>
            ))}
            {!shown.length ? <tr><td colSpan={COLUMNS.length} className="muted">没有符合条件的交易</td></tr> : null}
          </tbody>
        </table>
      </div>
      {pages > 1 ? (
        <nav className="pager" aria-label="交易分页">
          <button type="button" disabled={at === 0} onClick={() => setPage(at - 1)}>上一页</button>
          <span className="muted small">{`第 ${at + 1} / ${pages} 页 · 第 ${at * PAGE + 1}–${at * PAGE + shown.length} 笔，共 ${sorted.length} 笔`}</span>
          <button type="button" disabled={at === pages - 1} onClick={() => setPage(at + 1)}>下一页</button>
        </nav>
      ) : null}
    </>
  );
}

/** 交易记录页签：全部 / 盈利 / 亏损 / 持仓中 */
export function TradesTab({ trades, opens }: { trades: Trade[]; opens: Trade[] }) {
  const [result, setResult] = useState("");
  const all = [...opens, ...trades];
  const rows = !result ? all : result === "open" ? opens : trades.filter((t) => (result === "win" ? (t.pnl ?? 0) > 0 : (t.pnl ?? 0) < 0));
  const choices: [string, string][] = [["", "全部"], ["win", "盈利"], ["loss", "亏损"], ...(opens.length ? [["open", "持仓中"] as [string, string]] : [])];
  return (
    <section id="trades">
      <h2>{`交易记录（${trades.length} 笔已平仓${opens.length ? ` · ${opens.length} 笔持仓中` : ""}）`}</h2>
      <div className="card">
        <div className="filters">
          <div className="seg" role="group" aria-label="按结果筛选">
            {choices.map(([value, text]) => (
              <button key={value} type="button" aria-pressed={value === result} onClick={() => setResult(value)}>{text}</button>
            ))}
          </div>
        </div>
        <TradeTable rows={rows} />
      </div>
    </section>
  );
}

/** 单笔交易展开：K 线、编号和写笔记的链接、进出场、开仓时的处境、入场环境、成交 */
function TradeDetail({ t }: { t: Trade }) {
  const { open } = useJournal();
  const note = t.note;
  const after = t.after_pct || {};
  const flags = flagsOf(t);
  return (
    <div className="trade-detail-grid">
      <div>
        <TradeChart t={t} />
        <h4>成交明细</h4>
        {t.fills.map(([day, side, quantity, price], i) => (
          <div key={i} className="num small">{`${day} ${side === "buy" ? "买入" : "卖出"} ${amount(t, quantity)} @ ${num(price)}`}</div>
        ))}
        {isNum(t.fees) && t.fees ? <div className="muted small">{`手续费 ${money(t.fees)}`}</div> : null}
      </div>
      <div className="small">
        <div className="controls-row">
          <span>编号 <code>{t.id}</code></span>
          <button type="button" className="btn small" onClick={() => open(<NoteDialog tradeId={t.id} />)}>{note ? "改笔记" : "写笔记"}</button>
        </div>
        {flags.length ? (
          <div style={{ display: "flex", gap: 4, flexWrap: "wrap", margin: "6px 0" }}>
            {flags.map((f) => <span key={f} className="badge flag">{f}</span>)}
          </div>
        ) : null}
        {note ? <>
          <h4>笔记</h4>
          <Kv rows={[["setup", note.setup], ["计划止损", isNum(note.stop) ? num(note.stop) : null], ["计划目标", isNum(note.target) ? num(note.target) : null],
            ["计划风险回报", isNum(note.plan_rr) ? num(note.plan_rr) : null], ["错误", note.mistakes.join("、")], ["情绪", note.emotion]]} />
          {note.text ? <p>{note.text}</p> : null}
          {note.problems.map((p, i) => <p key={i} className="muted">{p}</p>)}
        </> : null}
        {t.open ? <>
          <h4>持仓中</h4>
          <Kv rows={[["还拿着", amount(t, t.open_quantity ?? 0)], ["现价", num(t.last)], ["浮动盈亏", <Pnl value={t.unrealized} />], ["已实现", <Pnl value={t.realized} />]]} />
        </> : null}
        <h4>进出场</h4>
        <Kv rows={[
          ["止损", t.stop ? `${num(t.stop.price)}（${t.stop.source}）` : t.asset === "stock" ? "没写（R 算不了，按 2×ATR 波动单位看）" : null],
          ["R", isNum(t.r) ? <RMultiple value={t.r} /> : null],
          ["2ATR 单位", isNum(t.unit_r) ? fmtUnit(t.unit_r) : null],
          ["占开仓时净值", signed(t.nav_pct, 2)],
          ["最大浮亏（MAE）", isNum(t.mae_pct) ? `${signed(t.mae_pct, 1)} · ${isNum(t.mae_r) ? fmtR(t.mae_r) : fmtUnit(t.mae_unit)}` : null],
          ["最大浮盈（MFE）", isNum(t.mfe_pct) ? `${signed(t.mfe_pct, 1)} · ${isNum(t.mfe_r) ? fmtR(t.mfe_r) : fmtUnit(t.mfe_unit)}` : null],
          ["出场效率", rate(t.efficiency_pct, 0)],
          ["回吐", isNum(t.giveback_pct) ? `最大浮盈回吐了 ${num(t.giveback_pct, 1)}%（每股，占首日开仓价）${isNum(t.giveback_share) && (t.pnl ?? 0) > 0
            ? `，是最大浮盈的 ${num(t.giveback_share, 0)}%` : ""} · ${money(t.giveback_usd)}` : null],
          ["走早", isNum(t.early_pct) ? `卖出后 5 天又朝持仓方向走了 ${num(t.early_pct, 1)}%${isNum(t.early_atr) ? `（${num(t.early_atr, 1)} 个 ATR${isNum(t.early_base_atr)
            ? `，平时 ${num(t.early_base_atr, 1)} 个` : ""}）` : ""} · ${money(t.early_usd)}` : null],
          ["平仓后 1 / 5 / 20 天", ["1", "5", "20"].some((d) => isNum(after[d])) ? ["1", "5", "20"].map((d) => signed(after[d], 1)).join(" / ") : null],
          ["入场位置", isNum(t.entry_location) ? `${num(t.entry_location * 100, 0)}%（0 最低 100 最高）` : null],
          ["入场时涨跌", signed(t.entry_move_pct, 1)],
          ["开盘跳空", signed(t.entry_gap_pct, 1)],
          ["出场位置", isNum(t.exit_location) ? `${num(t.exit_location * 100, 0)}%` : null],
          ["同期 SPY", signed(t.spy_pct, 2)],
          ["相对 SPY", signed(t.excess_pct, 2)],
          ["加仓 / 平仓", `${t.scaling} · ${t.exit_style}`],
        ]} />
        {t.facets && Object.keys(t.facets).length ? <FacetList t={t} /> : null}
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
        <h4>入场环境（前一个交易日收盘）</h4>
        <Kv rows={[
          ["SPY", t.spy_trend], ["VIX", isNum(t.vix) ? num(t.vix, 1) : null], ["个股", t.stock_trend], ["RSI(14)", isNum(t.rsi) ? num(t.rsi, 0) : null],
          ["离 MA50", isNum(t.vs_ma50_atr) ? `${signed(t.vs_ma50_atr, 1, "")} 个 ATR` : null], ["离 52 周高点", signed(t.from_high_pct, 1)],
          ["ATR 占股价", rate(t.atr_pct)],
          ["相对成交量", isNum(t.rel_volume) ? `开仓那天是之前 50 天平均的 ${num(t.rel_volume, 1)} 倍（含成交以后的量）` : null],
          ["行业", sectorOf(t)], ["财报", t.earnings],
          ["系统名单", t.lists == null ? null : t.lists.length ? t.lists.join("、") : "不在名单里"],
        ]} />
      </div>
    </div>
  );
}

/** 交易标签 v2：四组，每个面一个值，好值标绿；违规清单在上面的徽章里 */
function FacetList({ t }: { t: Trade }) {
  const f = t.facets ?? {};
  return <>
    {FACET_GROUPS.map(([group, items]) => (
      <Fragment key={group}>
        <h4>{group}</h4>
        <Kv rows={items.map(([key, name]) => [name, f[key] ? <span style={GOOD_VALUES.has(f[key]) ? { color: "var(--good-text)" } : undefined}>{f[key]}</span> : null])} />
      </Fragment>
    ))}
  </>;
}

/** 开仓前的下单前检查（tradeledger/journal/trade_checks.py）：查过的写哪一次、记下的决定、「要停下来想一想」几条，点开是那次检查（任务）；
 * 不知道查没查过的（检查记录以前开的、期权、做空）这一行不写 */
function CheckCell({ c }: { c: TradeCheck }) {
  if (!c.done) return <span>没做：开仓日当天和前一个交易日收盘以后都没查过这只</span>;
  return (
    <span>
      <Time iso={c.at} /> 查过
      {` · ${c.decision ? `记下「${c.decision}」` : "没记决定"} · 要停下来想一想 ${c.warnings} 条${c.times > 1 ? ` · 一共查了 ${c.times} 次` : ""}`}
    </span>
  );
}

/** 单笔 K 线：后端截好了开仓前后的日线和价位线（journal_stats.trade_chart），交给 lib/kline.ts 画 */
function TradeChart({ t }: { t: Trade }) {
  const box = useRef<HTMLDivElement>(null);
  const { account } = useJournal();
  const chart = useQuery({ queryKey: ["journal-chart", account, t.id], queryFn: () => api.journalChart(account, t.id) });
  const data = chart.data;
  useEffect(() => {
    if (!data?.bars.length || !box.current) return;
        const { node, destroy } = klineChart({
      symbol: t.underlying, chart: { bars: data.bars as unknown as Bar[] }, fills: t.fills, fillsAtPrice: data.fills_at_price, lines: data.lines,
      ranges: null, lastPrice: false, height: 300, shade: data.shade,
      describeFill: (side, quantity, price) => `${side === "buy" ? "买" : "卖"} ${amount(t, quantity)} @ ${num(price)}`,
    });
    box.current.replaceChildren(node);
    return () => {
      destroy();
      node.remove();
    };
  }, [data, t]);
  if (chart.error) return <p className="muted small">{`K 线没取到：${chart.error.message}`}</p>;
  if (!data) return <p className="muted small">K 线加载中…</p>;
  if (!data.bars.length) return <p className="muted small">没有这个标的的日线</p>;
  return <div ref={box} />;
}
