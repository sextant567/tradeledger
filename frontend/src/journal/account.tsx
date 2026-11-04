// 账户页签：净值、收益率、对比基准、风险、回撤、敞口、按月按年、资产构成、资金流水。不受顶部筛选影响，有自己的时间范围。
// 数字都是 journal_stats.account_view 算好的（每档时间范围一份，口径见 tradeledger/journal/performance.py），这里只显示；
// 选中的那组基准的曲线、同样出入金的市值从各组基准每天的指数现截

import { useMemo, useState } from "react";
import { Delta } from "./ui";
import { el } from "./lib/dom";
import { isNum, num, rate, signed } from "./lib/numbers";
import { isPrivate } from "./lib/privacy";
import { amount, Card, money, Pnl, pnlNode, signedMoney, Tile, Warnings, weekday } from "./bits";
import { lineChart, multiLine, TimeChart } from "./time-chart";
import type { AccountRange, AccountView, Benchmark, PeriodRow, Versus } from "./types";

export const ACCOUNT_RANGES: [string, string][] = [["all", "全部"], ["ytd", "今年"], ["365", "近 1 年"], ["90", "近 90 天"], ["30", "近 30 天"]];

/** 一组基准的短名字：一只写代码，几只等权写「SPY+SMH 各半」，别的写权重 */
export function benchLabel(b: Pick<Benchmark, "name" | "weights">): string {
  const symbols = Object.keys(b.weights), weights = Object.values(b.weights);
  if (symbols.length === 1) return symbols[0];
  if (weights.every((w) => Math.abs(w - weights[0]) < 1e-9)) return `${symbols.join("+")} ${symbols.length === 2 ? "各半" : "等权"}`;
  return b.name;
}

/** 一组基准从区间起点起的累计收益（%）：每天的指数 ÷ 起点的指数 − 1 */
export function benchCurve(index: (number | null)[], start: number): (number | null)[] {
  const base = index[start];
  return index.slice(start).map((x) => (isNum(x) && isNum(base) && base ? (x / base - 1) * 100 : null));
}

/** 同样的出入金都买这组基准（tradeledger/journal/performance.same_flows）：起点那天收盘有 value（区间起点的账户净值；「全部」是开户
 * 那天的入金），之后每天收盘按当天的出入金买入、出金卖出。返回起点起每天收盘的市值；某天没有指数的是 null */
export function sameFlows(index: (number | null)[], flows: number[], start: number, value: number): (number | null)[] {
  const base = index[start];
  if (!isNum(base) || !base) return index.slice(start).map(() => null);
  let units = value / base;
  const out: (number | null)[] = [value];
  for (let i = start + 1; i < index.length; i++) {
    const x = index[i];
    if (!isNum(x) || !x) {
      out.push(null);
      continue;
    }
    units += (flows[i] || 0) / x;
    out.push(units * x);
  }
  return out;
}

export function AccountTab({ view, range, onRange }: { view: AccountView | null; range: string; onRange: (range: string) => void }) {
  const [picked, setPicked] = useState<string | null>(null);
  if (!view) {
    return <div className="card"><p className="muted">还没有账户数据：需要嘉信导出的交易历史里有出入金和成交记录。</p></div>;
  }
  const period = view.ranges[range] || view.ranges.all;
  const { last } = view;
  const benches = view.benchmarks || [];
  const chosen = benches.find((b) => b.key === picked) ?? benches.find((b) => b.key === view.benchmark) ?? benches[0];
  const versus = period.versus?.find((v) => v.key === chosen?.key);
  const bench = chosen ? benchLabel(chosen) : view.benchmark;
  return (
    <div>
      <Warnings items={view.notices.warnings} />
      {view.notices.notes.length ? <p className="muted small">{view.notices.notes.join(" ")}</p> : null}
      <div className="filterbar">
        <div className="seg" role="group" aria-label="账户时间范围">
          {ACCOUNT_RANGES.map(([value, text]) => (
            <button key={value} type="button" aria-pressed={value === range} onClick={() => onRange(value)}>{text}</button>
          ))}
        </div>
        {benches.length > 1 ? (
          <div className="seg" role="group" aria-label="对比基准">
            {benches.map((b) => (
              <button key={b.key} type="button" aria-pressed={b.key === chosen?.key} onClick={() => setPicked(b.key)}
                title={b.key === view.primary ? `${b.name}：主动仓的主基准（账户规矩）` : b.name}>{benchLabel(b)}</button>
            ))}
          </div>
        ) : null}
        <span className="muted small">{`${period.from} – ${period.to}，${period.trading_days} 个交易日`}</span>
      </div>
      <section>
        <div className="tiles kpi">
          <Tile label="账户净值" value={money(last.equity, 0)} note={`现金 ${money(last.cash, 0)} · 持仓 ${money(last.invested, 0)}`} />
          <Tile label={period.all ? "累计盈亏" : "区间盈亏"} value={<Pnl value={period.pnl} digits={0} />}
            note={period.all ? `净入金 ${money(last.deposits, 0)}` : `期间出入金 ${signedMoney(period.flow, 0)}`} />
          <Tile label="收益率" value={<Delta value={period.ret} />} note={`资金加权 ${signed(period.mwr, 1)}`} />
          <Tile label={`${bench} 同期`} value={<Delta value={versus?.ret} />}
            note={isNum(versus?.excess) ? `账户相对${versus.excess >= 0 ? "多" : "少"} ${num(Math.abs(versus.excess), 1)}%（几何超额）` : "含分红"} />
          <Tile label={`同样出入金买 ${bench}`} value={money(versus?.shadow_end, 0)}
            note={isNum(versus?.gap) ? `账户${versus.gap >= 0 ? "多" : "少"} ${money(Math.abs(versus.gap), 0)}；它的资金加权 ${signed(versus.shadow_mwr, 1)}` : undefined} />
          <Tile label="最大回撤" value={<Delta value={period.drawdown} />}
            note={period.drawdown_from ? `${period.drawdown_from} 高点 → ${period.drawdown_to}` : "区间内没有回撤"} />
          <Tile label="最近一个交易日" value={<Pnl value={last.pnl} digits={0} />} note={`${last.day} ${weekday(last.day)} · ${signed(last.change, 2)}`} />
        </div>
      </section>
      <Curves view={view} period={period} chosen={chosen} />
      {period.versus?.length ? (
        <section>
          <h2>对比基准</h2>
          <VersusTable rows={period.versus} benches={benches} primary={view.primary} chosen={chosen?.key} />
        </section>
      ) : null}
      <section>
        <h2>风险指标</h2>
        <Risk period={period} />
      </section>
      <Drawdowns period={period} />
      <Exposure view={view} period={period} />
      <section><PeriodTable title="按月" unit="month" rows={view.months} bench={chosen} /></section>
      <section className="grid-2">
        <PeriodTable title="按年" unit="year" rows={view.years} bench={chosen} />
        <Holdings view={view} />
      </section>
      <Flows period={period} />
    </div>
  );
}

/** 区间里的逐日数据：series 从 period.start 起截 */
function slice<T>(values: T[], period: AccountRange): T[] {
  return values.slice(period.start);
}

function Curves({ view, period, chosen }: { view: AccountView; period: AccountRange; chosen?: Benchmark }) {
  const bench = chosen ? benchLabel(chosen) : view.benchmark;
  const [worth, returns] = useMemo(() => {
    const days = slice(view.series.day, period), pnl = slice(view.series.pnl, period);
    const flows = view.series.flow || [];
    const start = period.all ? (flows[0] || 0) : view.series.equity[period.start];
    const shadow = chosen ? sameFlows(chosen.index, flows, period.start, start) : slice(view.series.shadow, period);
    return [
      multiLine(days, [
        { name: "账户净值", color: "--accent", values: slice(view.series.equity, period) },
        { name: `同样的出入金买 ${bench}`, color: "--bench", values: shadow },
        { name: "累计净入金", color: "--text-2", dashed: true, values: slice(view.series.deposits, period) },
      ], { label: "账户净值、同样出入金买基准的市值和累计净入金", format: money, extra: (i) => ["当天盈亏 ", pnlNode(pnl[i])] }),
      multiLine(days, [
        { name: "账户", color: "--accent", values: period.account_curve },
        { name: bench, color: "--bench", values: chosen ? benchCurve(chosen.index, period.start) : days.map(() => null) },
      ], { label: `账户和 ${bench} 的累计收益率`, format: (x) => signed(x, 2), tick: (v, step) => `${num(v, step < 1 ? 1 : 0)}%` }),
    ];
  }, [view, period, chosen, bench]);
  return (
    <section className="grid-2">
      {isPrivate() ? (
        <Card title="净值和净入金"><p className="muted">隐私模式下不画金额的图，看旁边的累计收益率。</p></Card>
      ) : (
        <Card title="净值和净入金">
          <TimeChart options={worth} />
        </Card>
      )}
      <Card title="累计收益率">
        <TimeChart options={returns} />
      </Card>
    </section>
  );
}

/** 每组基准一行：它自己的收益和回撤、账户相对它多少（几何超额）、按日收益回归的 Beta 和 Alpha、跟踪误差、信息比率、捕获率，
 * 同样的出入金都买它期末值多少。主基准（账户规矩里主动仓对照的）标出来，选中的那组加粗 */
function VersusTable({ rows, benches, primary, chosen }: { rows: Versus[]; benches: Benchmark[]; primary: string | null; chosen?: string }) {
  const label = (key: string) => {
    const b = benches.find((x) => x.key === key);
    return b ? benchLabel(b) : key;
  };
  const t = (x: number | null) => (isNum(x) ? <span className="muted small">{` t ${num(x, 1)}`}</span> : null);
  const heads = ["基准", "区间收益", "账户相对", "Beta", "Alpha（每天）", "相关", "跟踪误差", "信息比率", "上行 / 下行捕获", "最大回撤",
    "同样出入金买它", "账户多 / 少"];
  return (
    <Card>
      <div className="table-wrap">
        <table>
          <thead><tr>{heads.map((h, i) => <th key={h} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((v) => (
              <tr key={v.key} style={v.key === chosen ? { fontWeight: 600 } : undefined}>
                <td style={{ whiteSpace: "nowrap" }}>
                  {label(v.key)}{v.key === primary ? <span className="muted small"> 主基准</span> : null}
                </td>
                <td className="r"><Delta value={v.ret} /></td>
                <td className="r"><Delta value={v.excess} /></td>
                <td className="r num">{num(v.beta)}</td>
                <td className="r num" style={{ whiteSpace: "nowrap" }}>
                  {isNum(v.alpha_bp) ? `${signed(v.alpha_bp, 1, "")} bp` : "—"}{t(v.alpha_t)}
                  {isNum(v.alpha_annual) ? <span className="muted small">{` 年化 ${signed(v.alpha_annual, 1)}`}</span> : null}
                </td>
                <td className="r num">{num(v.correlation)}</td>
                <td className="r num">{rate(v.tracking_error)}</td>
                <td className="r num" style={{ whiteSpace: "nowrap" }}>{num(v.info_ratio)}{t(v.active_t)}</td>
                <td className="r num" style={{ whiteSpace: "nowrap" }}>{`${rate(v.up_capture, 0)} / ${rate(v.down_capture, 0)}`}</td>
                <td className="r"><Delta value={v.drawdown} /></td>
                <td className="r num">{money(v.shadow_end, 0)}</td>
                <td className="r"><Pnl value={v.gap} digits={0} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Risk({ period }: { period: AccountRange }) {
  const r = period.risk;
  if (!r) return <p className="muted small">交易日不到 20 天，不算风险指标</p>;
  return (
    <div>
      <div className="tiles quad">
        <Tile label="年化收益率" value={isNum(r.annual) ? signed(r.annual, 1) : "—"}
          note={isNum(r.annual) ? `${r.days} 个交易日折算，时间加权` : `只有 ${r.days} 个交易日，不满一年不年化（看上面的区间收益）`} />
        <Tile label="年化波动" value={rate(r.volatility)} />
        <Tile label="夏普比率" value={num(r.sharpe)} note={isNum(r.sharpe_low) ? `95% 区间 ${num(r.sharpe_low)} ~ ${num(r.sharpe_high)}` : undefined} />
        <Tile label="索提诺比率" value={num(r.sortino)} />
        <Tile label="卡玛比率" value={num(r.calmar)} note={isNum(r.calmar) ? undefined : "不满一年不算（要用年化收益）"} />
        <Tile label="最差的一天" value={signed(r.worst_day, 2)} note={`每 20 天有一天跌得比 ${signed(r.worst_5pct, 2)} 多（5% 分位）`} />
      </div>
    </div>
  );
}

function Drawdowns({ period }: { period: AccountRange }) {
  const underwater = useMemo(() => lineChart(period.underwater, {
    color: "--down", label: "账户离前高的距离", tick: (v) => `${num(v, 0)}%`, pnl: true,
    describe: (i) => [el("b", {}, period.underwater[i][0]), el("span", {}, `离前高 ${signed(period.underwater[i][1], 2)}`)],
  }), [period]);
  return (
    <section className="grid-2">
      <Card title="水下曲线">
        <TimeChart options={underwater} />
      </Card>
      <Card title="最深的几次回撤">
        {period.worst.length ? (
          <div className="table-wrap">
            <table>
              {/* 和水下曲线并排只有半栏宽：恢复日和恢复用了几天并成一列，不用横着滚 */}
              <thead><tr>{["高点", "最低点", "深度", "跌了", "恢复"].map((h, i) => <th key={h} className={[2, 3].includes(i) ? "r" : ""}>{h}</th>)}</tr></thead>
              <tbody>
                {period.worst.map((e) => (
                  <tr key={e.peak}>
                    <td className="num">{e.peak}</td>
                    <td className="num">{e.trough}</td>
                    <td className="r"><Delta value={e.depth} /></td>
                    <td className="r num">{`${e.down_days} 天`}</td>
                    <td className="num">{e.recovered ? <>{e.recovered}<span className="muted">{` · ${e.recover_days} 天`}</span></> : <span className="muted">还没恢复</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="muted">这段时间没有回撤</p>}
      </Card>
    </section>
  );
}

function Exposure({ view, period }: { view: AccountView; period: AccountRange }) {
  const options = useMemo(() => {
    // 敞口从有持仓市值的那天起画
    const rows = slice(view.series.day, period).map((day, k) => ({ day, i: period.start + k })).filter(({ i }) => isNum(view.series.long[i]));
    if (rows.length < 2) return null;
    const pick = (values: (number | null)[]) => rows.map(({ i }) => values[i]);
    const exposure = pick(view.series.exposure), count = pick(view.series.count);
    return multiLine(rows.map((r) => r.day), [
      { name: "多头市值", color: "--accent", values: pick(view.series.long) },
      { name: "空头市值", color: "--down", values: pick(view.series.short) },
      { name: "净值", color: "--text-2", dashed: true, values: pick(view.series.equity) },
    ], { label: "每天收盘的多头、空头市值和净值", format: money, extra: (i) => [`持仓 ÷ 净值 ${rate(exposure[i], 0)} · ${count[i]} 个持仓`] });
  }, [view, period]);
  if (!options) return null;
  return (
    <section>
      <Card title="敞口">
        <TimeChart options={options} />
      </Card>
    </section>
  );
}

function PeriodTable({ title, unit, rows, bench }: { title: string; unit: "month" | "year"; rows: PeriodRow[]; bench?: Benchmark }) {
  const name = bench ? benchLabel(bench) : "基准";
  const heads = [unit === "month" ? "月份" : "年份", "盈亏", "收益率", name, "账户相对", "出入金", unit === "month" ? "月末净值" : "年末净值"];
  return (
    <Card title={title}>
      <div className="table-wrap">
        <table>
          <thead><tr>{heads.map((h, i) => <th key={h} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.name}>
                <td className="num" style={{ whiteSpace: "nowrap" }}>{r.name}</td>
                <td className="r"><Pnl value={r.pnl} /></td>
                <td className="r"><Delta value={r.ret} /></td>
                <td className="r"><Delta value={bench ? r.versus?.[bench.key]?.ret : null} /></td>
                <td className="r"><Delta value={bench ? r.versus?.[bench.key]?.excess : null} /></td>
                <td className="r num">{r.flow ? signedMoney(r.flow) : "—"}</td>
                <td className="r num">{money(r.equity)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Holdings({ view }: { view: AccountView }) {
  return (
    <Card title={`资产构成（${view.last.day} 收盘）`}>
      <div className="table-wrap">
        <table>
          <thead><tr>{["", "数量", "价格", "市值", "占净值"].map((h, i) => <th key={i} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
          <tbody>
            {view.holdings.map((h) => (
              <tr key={h.name}>
                <td>
                  <b>{h.name}</b>
                  {h.estimated ? <span className="muted small" title="拿不到收盘价，按最近一次成交价估算"> 估算</span> : null}
                </td>
                <td className="r num">{h.quantity == null ? "" : amount(h, h.quantity)}</td>
                <td className="r num">{h.price == null ? "" : num(h.price)}</td>
                <td className="r num">{money(h.value)}</td>
                <td className="r num">{rate(h.share)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

/** 资金流水：区间内各类合计，展开看逐笔；手续费已经算在每笔成交里，这里只是汇总出来看 */
function Flows({ period }: { period: AccountRange }) {
  const { totals, items } = period.flows;
  return (
    <section>
      <h2>资金流水</h2>
      <div className="tiles">
        {totals.map((t) => (
          <Tile key={t.kind} label={t.name} value={["deposit", "withdrawal"].includes(t.kind) ? money(t.total) : <Pnl value={t.total} />}
            note={t.kind === "fees" ? `${t.count} 个交易日，已算在每笔交易的盈亏里` : `${t.count} 笔`} />
        ))}
      </div>
      {items.length ? (
        <details className="card" style={{ marginTop: 12 }}>
          <summary>{`逐笔明细（${items.length} 条，不含手续费）`}</summary>
          <div className="table-wrap" style={{ marginTop: 10 }}>
            <table>
              <thead><tr>{["日期", "类别", "记录", "代码", "金额"].map((h, i) => <th key={h} className={i === 4 ? "r" : ""}>{h}</th>)}</tr></thead>
              <tbody>
                {items.map((f, i) => (
                  <tr key={i}>
                    <td className="num">{f.day}</td>
                    <td>{f.name}</td>
                    <td className="muted">{f.action}</td>
                    <td>{f.symbol || ""}</td>
                    <td className="r"><Pnl value={f.value} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : <p className="muted">这段时间没有出入金、分红或利息</p>}
    </section>
  );
}

