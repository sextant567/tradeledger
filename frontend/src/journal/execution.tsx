// 进出场质量：2×ATR 波动单位（写了止损的另有 R）、MAE/MFE、出场效率、平仓之后、入场位置（只算股票）；入场时的环境。数字都是
// journal_stats 的 execution_part、context_part 算好的

import { Delta } from "./ui";
import { direction, isNum, num, rate, signed } from "./lib/numbers";
import { Breakdown, Card, fmtR, fmtUnit, money, Tile, TradeReadout } from "./bits";
import { HistogramChart, ScatterPlot } from "./charts";
import type { Leftover, Trade, TradeStats } from "./types";

const DAYS = ["1", "5", "20"] as const;

export function ExecutionTab({ stats, trades, contextNote }: { stats: TradeStats; trades: Trade[]; contextNote: string | null }) {
  const e = stats.execution!;
  const head = contextNote ? <p className="muted small">{contextNote}</p> : null;
  if (!e.measured || !e.tiles) {
    return <div>{head}<div className="card"><p className="muted">这个筛选条件下没有算出波动单位的股票交易（需要标的的日线）</p></div></div>;
  }
  const t = e.tiles, g = e.groups!;
  // 散点图：拿过夜、有 MAE / MFE 的股票交易，按 2ATR 单位
  const measured = trades.filter((x) => x.asset === "stock" && isNum(x.unit_r));
  return (
    <div>
      {head}
      <section>
        <div className="tiles">
          <Tile label="每笔平均（2ATR 单位）" value={fmtUnit(t.avg_unit)} note={`${e.measured} 笔股票交易 · 中位数 ${fmtUnit(t.median_unit)}`} />
          <Tile label="SQN（按 2ATR 单位）" value={num(t.sqn)} note="平均 ÷ 标准差 × √笔数（笔数超过 100 按 100 算）" />
          <Tile label="写了止损的平均 R" value={isNum(t.avg_r) ? fmtR(t.avg_r) : "—"} note={`${e.with_stop} 笔写了止损`} />
          <Tile label="出场效率（盈利单）" value={rate(t.efficiency, 0)} note="平仓均价比首日开仓价赚到的 ÷ 持仓期间最大浮盈" />
          <Tile label="亏损超过一个 2ATR" value={`${t.beyond.count} 笔`} note={`合计 ${money(t.beyond.pnl)}，占全部亏损的 ${rate(t.beyond.share)}`} />
          <Tile label="扣掉 Beta × SPY" value={isNum(t.residual) ? signed(t.residual, 2) : "—"}
            note={`每笔收益率减 Beta × 同期 SPY（做空反过来），平均；${t.residual_count} 笔。单笔分不出运气和能力`} />
        </div>
      </section>
      {e.insights?.length ? (
        <section><Card title="要点"><ul>{e.insights.map((line, i) => <li key={i}>{line}</li>)}</ul></Card></section>
      ) : null}
      <section className="grid-2">
        <Card title="2ATR 单位的分布">
          <HistogramChart data={e.histogram!} format={fmtUnit} label="每笔交易 2ATR 单位的分布" />
        </Card>
        <Card title="平仓之后标的怎么走">
          <div className="table-wrap">
            <table className="groups">
              <thead><tr>{["", "1 个交易日", "5 个交易日", "20 个交易日"].map((h, i) => <th key={i} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
              <tbody>
                {e.after!.map((row) => (
                  <tr key={row.name}>
                    <td>{`${row.name}（${row.count}）`}</td>
                    {DAYS.map((d) => {
                      const cell = row.days[d];
                      return <td key={d} className="r">{cell ? <><Delta value={cell.avg} /><span className="muted small">{` · ${rate(cell.continued, 0)} 继续`}</span></> : "—"}</td>;
                    })}
                  </tr>
                ))}
                <tr className="muted">
                  <td>同期 SPY（参照）</td>
                  {DAYS.map((d) => <td key={d} className="r">{signed(e.spy_after![d], 1)}</td>)}
                </tr>
              </tbody>
            </table>
          </div>
        </Card>
      </section>
      {e.leftover ? <section><LeftoverCard found={e.leftover} /></section> : null}
      <section className="grid-2">
        <div className="card">
          <h3 style={{ marginBottom: 4 }}>最大浮亏（MAE）和最终结果</h3>
          <ScatterPlot trades={measured.filter((x) => isNum(x.mae_unit))} x={(x) => x.mae_unit} y={(x) => x.unit_r} xTick={fmtUnit} yTick={fmtUnit}
            label="MAE 和最终结果的散点图" describe={(x) => <TradeReadout t={x} />} guides={{ x: -1, y: 0 }} />
        </div>
        <div className="card">
          <h3 style={{ marginBottom: 4 }}>最大浮盈（MFE）和最终结果</h3>
          <ScatterPlot trades={measured.filter((x) => isNum(x.mfe_unit))} x={(x) => x.mfe_unit} y={(x) => x.unit_r} xTick={fmtUnit} yTick={fmtUnit}
            label="MFE 和最终结果的散点图" describe={(x) => <TradeReadout t={x} />} guides={{ y: 0, diagonal: true }} />
        </div>
      </section>
      <section>
        <div className="grid-cols groups">
          <Breakdown title="按出场" rows={g.exit} />
          <Breakdown title="按出场纪律" rows={g.stop} />
          <Breakdown title="按卖出后走势" rows={g.after} />
          <Breakdown title="按入场位置" rows={g.location} />
          <Breakdown title="按入场时涨跌" rows={g.move} />
          <Breakdown title="按开盘跳空" rows={g.gap} />
          <Breakdown title="按出场位置" rows={g.exit_location} />
          <Breakdown title="按出场效率" rows={g.efficiency} />
        </div>
      </section>
    </div>
  );
}

/** 没拿到的钱：持仓期间回吐了多少、卖出后又走了多少（journal_stats.leftover_part）。都是事后看的上限，按每笔平均的百分比看；
 * 走早按 ATR 折算后和同一只平时任意一天卖出比，多出来的才算卖早 */
function LeftoverCard({ found }: { found: Leftover }) {
  const total = found.rows.find((r) => r.name === "全部")!;
  const excess = total.early_excess;
  const verdict = found.verdict === "显著为正" ? "卖出后比平时多走的这一截站得住：整体上卖早了"
    : found.verdict === "显著为负" ? "卖出后比平时走得还少：整体上没有卖早"
    : found.verdict ? "和平时任意一天卖出分不开：看不出系统性地卖早" : "交易太少，不给区间";
  return (
    <Card title="没拿到的钱：持仓期间回吐了多少、卖出后又走了多少">
      <p style={{ margin: "0 0 10px" }}>
        {isNum(excess) ? <>
          {`卖出后 5 天平均又走 ${num(total.early_atr, 2)} 个 ATR，平时任意一天卖出是 ${num(total.early_base, 2)} 个，多出 `}
          <b className={direction(excess, 2)}>{signed(excess, 2, " 个 ATR")}</b>
          {isNum(found.excess_low) && isNum(found.excess_high)
            ? `（95% 区间 ${signed(found.excess_low, 2, "")} ~ ${signed(found.excess_high, 2, "")}，按平仓那一周整块重抽）` : ""}
          {`：${verdict}。`}
        </> : "卖出后的日线还不够 5 天，算不了走早。"}
        {isNum(total.giveback_share) ? ` 盈利单的回吐是最大浮盈的 ${num(total.giveback_share, 0)}%（中位数），${rate(total.giveback_half, 0)} 回吐过半。` : ""}
      </p>
      <div className="table-wrap">
        <table className="groups">
          <thead>
            <tr>{["", "笔数", "每笔占净值", "最大浮盈", "回吐", "回吐占最大浮盈", "回吐过半", "卖出后 5 天又走", "折成 ATR", "平时", "多出",
              `走出 ${found.atr} 个 ATR 以上`].map((h, i) => <th key={i} className={i ? "r" : ""}>{h}</th>)}</tr>
          </thead>
          <tbody>
            {found.rows.map((r) => (
              <tr key={r.name}>
                <td>{r.name}</td>
                <td className="r num">{r.count}</td>
                <td className={`r num ${direction(r.nav_avg, 3)}`}>{signed(r.nav_avg, 3)}</td>
                <td className="r num">{signed(r.mfe_avg, 1)}</td>
                <td className="r num">{isNum(r.giveback_avg) ? `${num(r.giveback_avg, 1)}%` : "—"}</td>
                <td className="r num">{isNum(r.giveback_share) ? `${num(r.giveback_share, 0)}%` : "—"}</td>
                <td className="r num">{rate(r.giveback_half, 0)}</td>
                <td className="r num">{isNum(r.early_avg) ? `${num(r.early_avg, 1)}%` : "—"}</td>
                <td className="r num">{num(r.early_atr, 2)}</td>
                <td className="r num">{num(r.early_base, 2)}</td>
                <td className={`r num ${direction(r.early_excess, 2)}`}>{signed(r.early_excess, 2, "")}</td>
                <td className="r num">{rate(r.early_far, 0)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

/** 入场时的环境：大盘、个股、行业、财报、名单（都用开仓前一个交易日收盘的数据） */
export function ContextTab({ stats, contextNote }: { stats: TradeStats; contextNote: string | null }) {
  const c = stats.context!, g = c.groups;
  return (
    <div>
      <p className="muted small">
        {`${stats.summary.count} 笔里 ${c.covered} 笔有标的的行情（大盘的每笔都有）。`
          + (contextNote ? ` ${contextNote}` : "")}
      </p>
      <section>
        <h2>大盘</h2>
        <div className="grid-cols groups">
          <Breakdown title="按入场时 SPY 的趋势" rows={g.spy} />
          <Breakdown title="按入场时 VIX" rows={g.vix} />
        </div>
      </section>
      <section>
        <h2>个股</h2>
        <div className="grid-cols groups">
          <Breakdown title="按个股趋势" rows={g.stock} />
          <Breakdown title="按 RSI(14)" rows={g.rsi} />
          <Breakdown title="按离 MA50 的距离" rows={g.ma50} />
          <Breakdown title="按离 52 周高点" rows={g.from_high} />
          <Breakdown title="按波动大小" rows={g.atr} />
          {g.volume ? <Breakdown title="按入场当天的相对成交量" rows={g.volume} /> : null}
          <Breakdown title="按和财报的关系" rows={g.earnings} />
        </div>
      </section>
      <section>
        <h2>行业</h2>
        <div className="grid-cols groups">
          <Breakdown title="按行业" rows={g.sector} />
        </div>
      </section>
    </div>
  );
}
