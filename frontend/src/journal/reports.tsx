// 报表：极值、回撤、盈亏分布、去掉极端值、滚动 30 笔、蒙特卡洛、分组统计、按标的。数字都是 journal_stats.reports_part 算好的

import { useMemo } from "react";
import { el } from "./lib/dom";
import { direction, isNum, num, rate, signed } from "./lib/numbers";
import { Breakdown, BreakdownTable, Card, dayLabel, factor, money, Pnl, pnlNode, Tile } from "./bits";
import { HistogramChart } from "./charts";
import { lineChart, TimeChart } from "./time-chart";
import type { TradeStats } from "./types";

const WITHOUT: Record<number, string> = {
  0: "全部", 1: "去掉最差 1 笔", 5: "去掉最差 5 笔", 10: "去掉最差 10 笔", [-1]: "去掉最好 1 笔", [-5]: "去掉最好 5 笔", [-10]: "去掉最好 10 笔",
};

/** 这组交易值不值：每笔平均占开仓时净值和它的 95% 区间（按开仓那一周整块重抽），区间包含 0 就是和 0 分不开；SQN、大亏笔数 */
function ScoreCard({ stats }: { stats: TradeStats }) {
  const sc = stats.score;
  const span = isNum(sc.low) && isNum(sc.high) ? `${signed(sc.low, 3)} ~ ${signed(sc.high, 3)}` : null;
  return (
    <div className="card">
      <h3>每笔期望（占净值）</h3>
      <div className="score"><span className={`value ${direction(sc.expectancy, 3)}`}>{signed(sc.expectancy, 3)}</span>
        <span className="muted">{sc.verdict ?? (sc.count < 10 ? "笔数太少" : "")}</span></div>
      <div className="score-rows">
        <span>95% 区间</span><span className="num" style={{ textAlign: "right", gridColumn: "span 3" }}>{span ?? "不到 10 笔不给"}</span>
        <span>合计占净值</span><span className="num" style={{ textAlign: "right", gridColumn: "span 3" }}>{signed(sc.total, 2)}</span>
        <span title="每笔期望 ÷ 标准差 × √笔数（笔数封顶 100），按占净值算">SQN</span>
        <span className="num" style={{ textAlign: "right", gridColumn: "span 3" }}>{num(sc.sqn)}</span>
        <span>亏损超过净值 1%</span><span className="num" style={{ textAlign: "right", gridColumn: "span 3" }}>{`${sc.big_losses} 笔`}</span>
      </div>
    </div>
  );
}

export function ReportsTab({ stats }: { stats: TradeStats }) {
  const s = stats.summary, r = stats.reports!;
  const trade = (t: TradeStats["summary"]["largest_win"]) => (t ? `${t.label} · ${t.exit_date}` : "");
  const day = (d: TradeStats["summary"]["best_day"]) => (d ? `${dayLabel(d.day)} · ${d.count} 笔` : "");
  const deepest = s.drawdown_pct_to ? `（${(s.drawdown_pct_from ?? "开头").slice(5)} → ${s.drawdown_pct_to.slice(5)}）` : "";
  const drawdown = useMemo(() => lineChart(stats.drawdown, {
    color: "--down", label: "回撤曲线", pnl: true,
    describe: (i) => [el("b", {}, dayLabel(stats.days[i].day)), el("span", {}, "回撤 "), pnlNode(stats.drawdown[i][1]),
      el("span", {}, " 累计 "), pnlNode(stats.curve[i][1])],
  }), [stats]);
  return (
    <div>
      <section className="grid-2">
        <ScoreCard stats={stats} />
        <Card title="要点">
          {stats.insights.length ? <ul>{stats.insights.map((line, i) => <li key={i}>{line}</li>)}</ul>
            : <p className="muted">样本太少，暂时没有发现</p>}
        </Card>
      </section>
      <section>
        <div className="tiles">
          <Tile label="最长连胜" value={`${s.win_streak} 笔`} note={`连续盈利最多 ${s.green_streak} 个交易日`} />
          <Tile label="最长连亏" value={`${s.loss_streak} 笔`} note={`连续亏损最多 ${s.red_streak} 个交易日`} />
          <Tile label="最好的一天" value={<Pnl value={s.best_day?.pnl} />} note={day(s.best_day)} />
          <Tile label="最差的一天" value={<Pnl value={s.worst_day?.pnl} />} note={day(s.worst_day)} />
          <Tile label="最大单笔盈利" value={<Pnl value={s.largest_win?.pnl} />} note={trade(s.largest_win)} />
          <Tile label="最大单笔亏损" value={<Pnl value={s.largest_loss?.pnl} />} note={trade(s.largest_loss)} />
          <Tile label="最大回撤" value={<Pnl value={s.max_drawdown} />}
            note={(s.drawdown_pct != null ? `占当时账户最深 ${rate(s.drawdown_pct)}${deepest} · ` : "") + `恢复因子 ${factor(s.recovery)}`} />
          <Tile label="平均持仓天数" value={`${num(s.hold_win, 1)} / ${num(s.hold_loss, 1)}`} note="盈利单 / 亏损单" />
          <Tile label="平均每个交易日" value={<Pnl value={s.avg_day} />} note={`平均 ${num(s.trades_per_day, 1)} 笔`} />
          <Tile label="手续费" value={money(s.fees)} note={s.fees_share != null ? `相当于总盈利的 ${rate(s.fees_share)}` : ""} />
        </div>
      </section>
      {stats.drawdown.length > 1 ? (
        <section>
          <div className="card">
            <h3>回撤</h3>
            <TimeChart options={drawdown} />
          </div>
        </section>
      ) : null}
      <Distribution stats={stats} />
      <Rolling stats={stats} />
      <MonteCarlo stats={stats} />
    </div>
  );
}

function Distribution({ stats }: { stats: TradeStats }) {
  const d = stats.reports!.distribution;
  return (
    <section className="grid-2">
      <Card title="每笔盈亏的分布（占开仓时净值）" note={`中位数 ${signed(d.median, 3)}，平均 ${signed(d.mean, 3)}。最好的 10 笔占总盈利 ${rate(d.top10)}，`
        + `最差的 10 笔占总亏损 ${rate(d.bottom10)}`}>
        <HistogramChart data={d.histogram} format={(x) => signed(x, 2)} label="每笔盈亏占净值的分布" />
      </Card>
      <Card title="去掉极端值以后" note={`最好的一天占总盈利 ${rate(d.best_day)}，`
        + `最好的 3 个标的占净盈亏 ${rate(d.top3_symbols)}`}>
        <div className="table-wrap">
          <table className="groups">
            <thead><tr>{["", "合计占净值", "利润因子"].map((h, i) => <th key={i} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
            <tbody>
              {d.without.map((w) => (
                <tr key={w.drop}><td>{WITHOUT[w.drop]}</td><td className="r num">{signed(w.nav, 2)}</td><td className="r num">{factor(w.profit_factor)}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </section>
  );
}

function Rolling({ stats }: { stats: TradeStats }) {
  const rolling = stats.reports!.rolling;
  const charts = useMemo(() => {
    if (!rolling) return null;
    const describe = (points: [string, number][], format: (x: number) => string) => (i: number) =>
      [el("b", {}, `${points[i][0]} 为止的 ${rolling.n} 笔`), el("span", {}, format(points[i][1]))];
    return [
      lineChart(rolling.win_rate, { label: `滚动 ${rolling.n} 笔胜率`, describe: describe(rolling.win_rate, (x) => rate(x)), tick: (v) => `${num(v, 0)}%` }),
      lineChart(rolling.expectancy, { label: `滚动 ${rolling.n} 笔每笔平均占净值`, describe: describe(rolling.expectancy, (x) => signed(x, 3)),
        tick: (v) => `${num(v, 2)}%`, pnl: true }),
    ];
  }, [rolling]);
  if (!rolling || !charts) return null;
  return (
    <section className="grid-2">
      <Card title={`滚动 ${rolling.n} 笔的胜率`}><TimeChart options={charts[0]} /></Card>
      <Card title={`滚动 ${rolling.n} 笔的每笔平均（占净值）`}>
        <TimeChart options={charts[1]} />
      </Card>
    </section>
  );
}

function MonteCarlo({ stats }: { stats: TradeStats }) {
  const mc = stats.reports!.monte_carlo, s = stats.summary;
  if (!mc) return null;
  return (
    <section>
      <div className="card">
        <h3>蒙特卡洛：回撤有多少是运气</h3>
        <div className="tiles">
          <Tile label="实际最大回撤" value={signed(mc.actual, 1)} note={`重抽里 ${rate(mc.worse, 0)} 比这更差`} />
          <Tile label="回撤中位数" value={signed(mc.median, 1)} note="一半的重抽比这好" />
          <Tile label="95% 不超过" value={signed(mc.p05, 1)} note="最坏 5% 的情况" />
          <Tile label="最长连亏" value={`${s.red_streak} 天`} note={`重抽后中位数 ${num(mc.streak_median, 0)} 天，95% 不超过 ${num(mc.streak_p95, 0)} 天`} />
        </div>
      </div>
    </section>
  );
}
