// 概览：六张卡片、累计净盈亏、每笔期望（占净值，带区间）、每天平仓的净盈亏、月历、要点、最近的交易日。数字都是
// journal_stats.trade_stats 按当前筛选算好的，这里只显示；隐私模式下曲线、柱子、月历按占开仓时净值画

import { useMemo } from "react";
import { el } from "./lib/dom";
import { direction, isNum, num, rate, signed } from "./lib/numbers";
import { isPrivate } from "./lib/privacy";
import { Card, dayLabel, factor, Meter, money, Pnl, pnlNode, pctTick, Tile } from "./bits";
import { type CalendarCell, MonthCalendar } from "./calendar";
import { dailyBars, lineChart, TimeChart } from "./time-chart";
import type { MacroEvent, TradeStats } from "./types";

export function OverviewTab({ stats, openDay, events = [] }: {
  stats: TradeStats; openDay: (day: string) => void; events?: MacroEvent[];
}) {
  const s = stats.summary;
  const hidden = isPrivate();
  const curve = useMemo(() => {
    if (!hidden) {
      return lineChart(stats.curve, {
        label: "累计净盈亏曲线",
        describe: (i) => [el("b", {}, dayLabel(stats.days[i].day)), el("span", {}, "累计 "), pnlNode(stats.curve[i][1]),
          el("span", {}, " 当天 "), pnlNode(stats.days[i].pnl)],
      });
    }
    // 隐私模式：每天平仓的盈亏占开仓时净值，按天累加
    let total = 0;
    const points = stats.days.map((d) => [d.day, (total += d.nav ?? 0)] as [string, number]);
    return lineChart(points, {
      label: "累计盈亏占净值曲线", tick: pctTick,
      describe: (i) => [el("b", {}, dayLabel(stats.days[i].day)), el("span", {}, `累计 ${signed(points[i][1], 2)} · 当天 ${signed(stats.days[i].nav, 2)}`)],
    });
  }, [stats, hidden]);
  const bars = useMemo(() => dailyBars(stats.days, openDay, hidden), [stats, openDay, hidden]);
  const cells = useMemo(() => new Map<string, CalendarCell>(stats.days.map((d) => [d.day, {
    pnl: d.pnl, pct: d.nav, note: `${d.count} 笔`, title: `${hidden ? signed(d.nav, 2) : money(d.pnl)}，${d.count} 笔`,
  }])), [stats, hidden]);
  return (
    <div>
      <section>
        <div className="tiles kpi">
          <Tile label="净盈亏" value={hidden ? <span className={`num ${direction(s.nav, 2)}`}>{signed(s.nav, 2)}</span> : <Pnl value={s.net} />}
            note={hidden ? `${s.count} 笔交易，每笔占开仓时净值加起来` : `${s.count} 笔交易 · 手续费 ${money(s.fees)}`} />
          <Tile label="交易胜率" value={rate(s.win_rate)} note={`盈利 ${s.wins} · 持平 ${s.flat} · 亏损 ${s.losses}`}
            extra={<Meter parts={[[s.wins, "--up", "盈利"], [s.flat, "--neutral", "持平"], [s.losses, "--down", "亏损"]]} />} />
          <Tile label="利润因子" value={factor(s.profit_factor)} note={`总盈利 ${money(s.gross_profit)} · 总亏损 ${money(-s.gross_loss)}`}
            extra={<Meter parts={[[s.gross_profit, "--up", "总盈利"], [s.gross_loss, "--down", "总亏损"]]} />} />
          <Tile label="日胜率" value={rate(s.day_win_rate)} note={`盈利 ${s.green_days} 天 · 亏损 ${s.red_days} 天`}
            extra={<Meter parts={[[s.green_days, "--up", "盈利天数"], [s.flat_days, "--neutral", "持平天数"], [s.red_days, "--down", "亏损天数"]]} />} />
          <Tile label="盈亏比" value={num(s.payoff)} note={`平均盈利 ${money(s.avg_win)} · 平均亏损 ${money(s.avg_loss)}`}
            extra={<Meter parts={[[s.avg_win || 0, "--up", "平均盈利"], [-(s.avg_loss || 0), "--down", "平均亏损"]]} />} />
          <Tile label="每笔期望" value={isNum(s.nav_avg) ? signed(s.nav_avg, 3) : <Pnl value={s.expectancy} />}
            note={isNum(s.nav_avg) ? `占开仓时净值；美元 ${money(s.expectancy)}` : "平均每笔的净盈亏"} />
        </div>
        {s.open?.count ? (
          <p className="muted small">{`另有 ${s.open.count} 笔还拿着，按收盘估值 ${money(s.open.pnl)}（${signed(s.open.nav, 2)} 净值），不进上面的统计`}</p>
        ) : null}
      </section>
      <section className="grid-2">
        <Card title="累计净盈亏">
          {stats.curve.length > 1 ? <TimeChart options={curve} /> : <p className="muted">只有一个交易日，画不出曲线</p>}
        </Card>
        <ScoreCard stats={stats} />
      </section>
      <section>
        <Card title="每天平仓的净盈亏">
          <TimeChart options={bars} />
        </Card>
      </section>
      <section className="grid-2">
        <MonthCalendar months={stats.calendar} cells={cells} events={events} onOpen={openDay} countUnit="笔" />
        <div className="stack">
          <Card title="要点">
            {stats.insights.length ? <ul>{stats.insights.map((line, i) => <li key={i}>{line}</li>)}</ul>
              : <p className="muted">样本太少，暂时没有发现</p>}
          </Card>
          <RecentDays stats={stats} openDay={openDay} />
        </div>
      </section>
    </div>
  );
}

/** 这组交易值不值：每笔平均占开仓时净值和它的 95% 区间（按开仓那一周整块重抽），区间包含 0 就是和 0 分不开；SQN、大亏笔数。
 * 胜率、利润因子各打分再平均的「评分」不再算：换个门槛分数就变，也不带不确定性 */
function ScoreCard({ stats }: { stats: TradeStats }) {
  const sc = stats.score;
  const span = isNum(sc.low) && isNum(sc.high) ? `${signed(sc.low, 3)} ~ ${signed(sc.high, 3)}` : null;
  return (
    <div className="card">
      <h3>
        每笔期望（占净值）
      </h3>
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


function RecentDays({ stats, openDay }: { stats: TradeStats; openDay: (day: string) => void }) {
  const days = stats.days.slice(-8).reverse();
  return (
    <Card title="最近的交易日">
      <div className="table-wrap">
        <table>
          <thead><tr>{["日期", "笔数", "胜率", "净盈亏"].map((h, i) => <th key={h} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
          <tbody>
            {days.map((d) => (
              <tr key={d.day} className="clickable" title="查看当天的交易" onClick={() => openDay(d.day)}>
                <td className="num">{dayLabel(d.day)}</td>
                <td className="r num">{d.count}</td>
                <td className="r num">{rate(d.win_rate, 0)}</td>
                <td className="r"><Pnl value={d.pnl} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
