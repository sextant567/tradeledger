// 行为与纪律：违规清单、加仓方式、亏损之后、仓位和风险、处置效应、择时。数字都是 journal_stats.behavior_part 算好的，
// 一律按占开仓时净值比，带 95% 区间（按开仓那一周整块重抽）

import { isNum, num, rate, signed } from "./lib/numbers";
import { Breakdown, BreakdownTable, fmtR, fmtUnit, money, Tile, TradeReadout } from "./bits";
import { ScatterPlot } from "./charts";
import type { BehaviorPart, Contrast, Trade, TradeStats } from "./types";

/** 两组并排比的一张表：kind 是每一行的显示格式；一组没有交易时是 — */
export function ContrastTable({ data }: { data: Contrast }) {
  const format: Record<string, (x: number | null) => string> = {
    num1: (x) => num(x, 1), money, times: (x) => `${num(x)} 倍`, rate: (x) => rate(x), r: fmtR, unit: fmtUnit,
    pct: (x) => rate(x, 1), pct2: (x) => rate(x, 2), pct3: (x) => signed(x, 3), count: (x) => num(x, 0),
  };
  return (
    <div className="table-wrap">
      <table className="groups">
        <thead><tr><th />{data.columns.map((c) => <th key={c.name} className="r">{`${c.name}（${c.count}）`}</th>)}</tr></thead>
        <tbody>
          {data.rows.map((row) => (
            <tr key={row.label}>
              <td>{row.label}</td>
              {row.values.map((v, i) => <td key={i} className="r num">{data.columns[i].count ? (format[row.kind] ?? num)(v) : "—"}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type Side = { count: number; nav_avg: number | null; nav_low: number | null; nav_high: number | null };
/** 一组每笔平均占净值和它的区间 */
const sideText = (x: Side) => `${signed(x.nav_avg, 3)}${isNum(x.nav_low) ? `（${signed(x.nav_low, 2)} ~ ${signed(x.nav_high, 2)}）` : ""}`;
/** 两组的差站不站得住：按开仓那一周聚类的 t 检验 */
const testText = (test: BehaviorPart["tiles"]["averaged_down"]["test"]) =>
  test && isNum(test.p) ? `差 ${signed(test.diff, 3)}，p = ${num(test.p, 3)}${test.p < 0.05 ? "（站得住）" : "（和 0 分不开）"}` : "差别算不了（不到 5 周）";

export function BehaviorTab({ stats, trades }: { stats: TradeStats; trades: Trade[] }) {
  const b = stats.behavior!, t = b.tiles, g = b.groups;
  return (
    <div>
      <section>
        <div className="tiles">
          <Tile label="有违规的交易" value={signed(t.violated.nav_avg, 3)}
            note={`每笔平均占净值，${t.violated.count} 笔；合规的 ${t.violated.clean.count} 笔 ${sideText(t.violated.clean)}。${testText(t.violated.test)}`} />
          <Tile label="摊低成本" value={signed(t.averaged_down.nav_avg, 3)}
            note={t.averaged_down.count ? `${t.averaged_down.count} 笔；其余 ${t.averaged_down.rest.count} 笔 ${sideText(t.averaged_down.rest)}。${testText(t.averaged_down.test)}` : "没有摊低成本的交易"} />
          <Tile label="前一天亏损后开仓" value={signed(t.after_loss.nav_avg, 3)}
            note={`每笔平均占净值，${t.after_loss.count} 笔；前一天盈利后 ${sideText(t.after_loss.after_win)}`} />
          <Tile label="亏损后马上再进" value={signed(t.reentry.nav_avg, 3)}
            note={`${t.reentry.count} 笔：同一标的亏损平仓 3 天内又进场，每笔平均占净值`} />
          <Tile label="持仓天数中位数" value={`${num(t.days.median, 0)} 天`}
            note={`当天平仓占 ${rate(t.days.same_day)}，持有 14 天以上占 ${rate(t.days.long)}`} />
          <Tile label="仓位占净值（中位数）" value={rate(t.size.median)} note={`盈利单 ${rate(t.size.winners)} · 亏损单 ${rate(t.size.losers)}`} />
        </div>
      </section>
      <section>
        <div className="card">
          <h3 style={{ marginBottom: 4 }}>违规清单</h3>
          <BreakdownTable rows={b.violations} />
          {b.violations.length ? <p className="chart-note">{`只有这一项的：${b.violations.filter((r) => r.alone).map((r) => `${r.name} ${r.alone} 笔`).join("、") || "没有"}`}</p> : null}
        </div>
      </section>
      {b.mistakes.length ? (
        <section>
          <Breakdown title="笔记里自己写的错误" rows={b.mistakes} />
        </section>
      ) : null}
      <section className="grid-2">
        <Disposition d={b.disposition} />
        <Timing timing={b.timing} />
      </section>
      <section>
        <div className="grid-cols groups">
          <Breakdown title="按加仓方式" rows={g.scaling} />
          <Breakdown title="按仓位（最大持仓占净值）" rows={g.size} />
          <Breakdown title="按开仓风险（到止损亏净值）" rows={g.risk} />
          <Breakdown title="按开仓时账户的回撤" rows={g.drawdown} />
          <Breakdown title="按近况" rows={g.recent} />
          <Breakdown title="按仓位倍数" rows={g.size_ratio} />
          <Breakdown title="按平仓方式" rows={g.exit} />
          <Breakdown title="按开仓前一个交易日" rows={g.previous} />
          <Breakdown title="按之前的连胜连亏" rows={g.streak} />
          <Breakdown title="同一标的亏损后再进场" rows={g.reentry} />
        </div>
      </section>
      <section>
        <div className="card">
          <h3 style={{ marginBottom: 4 }}>持仓天数和收益率</h3>
          <ScatterPlot trades={trades} x={(x) => Math.sqrt(x.days)} y={(x) => x.return_pct} xTick={(v) => `${num(v * v, 0)} 天`}
            yTick={(v) => `${num(v, 0)}%`} label="持仓天数和收益率散点图" describe={(x) => <TradeReadout t={x} />} />
        </div>
      </section>
      <section className="grid-2">
        <div className="card">
          <h3 style={{ marginBottom: 8 }}>盈利单和亏损单有什么不同</h3>
          <ContrastTable data={b.trade_contrast} />
        </div>
        <div className="card">
          <h3 style={{ marginBottom: 8 }}>盈利日和亏损日有什么不同</h3>
          <ContrastTable data={b.day_contrast} />
        </div>
      </section>
    </div>
  );
}

/** 处置效应（Odean 1998）：卖过股票的每一天，开盘时还拿着的每笔正股算一次：当天卖了的是兑现的盈利 / 亏损，没卖的按收盘是账面的。
 * PGR 明显高于 PLR，就是赚了急着卖、亏了拿着 */
function Disposition({ d }: { d: BehaviorPart["disposition"] }) {
  return (
    <div className="card">
      <h3 style={{ marginBottom: 4 }}>处置效应</h3>
      {d ? <>
        <div className="tiles quad">
          <Tile label="兑现盈利的比例（PGR）" value={rate(d.pgr)} note={`兑现 ${d.rg} 次、账面 ${d.pg} 次`} />
          <Tile label="兑现亏损的比例（PLR）" value={rate(d.plr)} note={`兑现 ${d.rl} 次、账面 ${d.pl} 次`} />
        </div>
        <p className="chart-note">
          {`${d.days} 个卖过股票的日子。PGR − PLR = ${signed(d.diff, 1, " 个百分点")}${isNum(d.t) ? `，t = ${num(d.t, 1)}` : ""}：`
            + (isNum(d.t) && d.t > 2 ? "赚了的卖得比亏了的勤，有处置效应。" : isNum(d.t) && d.t < -2 ? "亏了的卖得比赚了的勤（止损执行得好，或者拿不住盈利单）。"
              : "差别和 0 分不开。")}
        </p>
      </> : <p className="muted">卖过股票的日子不到 10 个，不算</p>}
    </div>
  );
}

/** 择时：开仓、每一笔加仓之后 5、20 个交易日按交易方向的涨跌，减同一只开仓前一年任意一天买入拿同样天数的平均（基线） */
function Timing({ timing }: { timing: BehaviorPart["timing"] }) {
  if (!timing) return null;
  const cell = (x: { count: number; avg: number | null; low: number | null; high: number | null; verdict?: string | null } | null) =>
    !x || !x.count ? "—" : `${signed(x.avg, 2)}${isNum(x.low) ? `（${signed(x.low, 2)} ~ ${signed(x.high, 2)}，${x.verdict}）` : `（${x.count} 次，太少不给区间）`}`;
  const rows: [string, Record<"5" | "20", Parameters<typeof cell>[0]>][] = [["开仓", timing.entry],
    ...(timing.exit ? [["卖出以后（正数是卖早了）", timing.exit] as [string, Record<"5" | "20", Parameters<typeof cell>[0]>]] : []),
    ...Object.entries(timing.adds).map(([kind, v]) => [`${kind}加仓`, v] as [string, Record<"5" | "20", Parameters<typeof cell>[0]>])];
  return (
    <div className="card">
      <h3 style={{ marginBottom: 4 }}>择时：之后的走势减基线</h3>
      <div className="table-wrap">
        <table className="groups">
          <thead><tr><th />{["5 个交易日", "20 个交易日"].map((h) => <th key={h} className="r">{h}</th>)}</tr></thead>
          <tbody>
            {rows.map(([name, v]) => (
              <tr key={name}><td>{name}</td><td className="r num">{cell(v["5"])}</td><td className="r num">{cell(v["20"])}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
