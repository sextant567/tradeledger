// 仪表盘（docs/tradezella-replace.md 第 4.5 节）：五张卡、综合分、累计和每天的净盈亏、最近交易和持仓中、月历、净值和回撤、持仓天数散点。数字都是
// journal_stats.trade_stats 按当前筛选算好的，这里只显示；显示单位换美元、占净值、R，隐私模式下不写金额，按占开仓时净值画。净值、回撤是整个账户的，只跟时间范围。

import { useCallback, useMemo, useState } from "react";
import { Info } from "../ui";
import { api, useQuery } from "./client";
import { el } from "./lib/dom";
import { alpha, type ChartColors, EChart, baseOption } from "../echart";
import { direction, isNum, num, rate, signed } from "./lib/numbers";
import { isPrivate } from "./lib/privacy";
import { Card, dayLabel, factor, fmtR, Meter, money, moneyTick, Pnl, pnlNode, pctTick, RMultiple, Ring, Tile, TradeReadout, trimZeros, WinGauge } from "./bits";
import { type CalendarCell, MonthCalendar } from "./calendar";
import { ScatterPlot } from "./charts";
import { dailyBars, lineChart, TimeChart } from "./time-chart";
import type { AccountView, DayStats, MacroEvent, Trade, TradeStats, Unit } from "./types";
import { Link } from "./router";
import { Delta } from "./ui";

const R_TICK = (v: number, step: number) => `${trimZeros(num(v, step < 1 ? 1 : 0))}R`;
const RECENT = 10;

export function OverviewTab({ stats, account, trades, opens, unit, openDay, openTrade, tradeUrl, tradesUrl, events = [] }: {
  stats: TradeStats; account?: AccountView | null; trades: Trade[]; opens: Trade[]; unit: Unit;
  openDay: (day: string) => void; openTrade: (id: string) => void; tradeUrl: (id: string) => string; tradesUrl: string; events?: MacroEvent[];
}) {
  const s = stats.summary;
  const hidden = isPrivate();
  const mode: Unit = unit === "pnl" && hidden ? "nav" : unit;
  const value = useCallback((d: DayStats) => (mode === "pnl" ? d.pnl : mode === "nav" ? d.nav ?? 0 : d.r ?? 0), [mode]);
  const curve = useMemo(() => {
    let total = 0;
    const points = stats.days.map((d) => [d.day, (total += value(d))] as [string, number]);
    if (mode === "pnl") {
      return lineChart(points, {
        label: "累计净盈亏曲线", pnl: true,
        describe: (i) => [el("b", {}, dayLabel(stats.days[i].day)), el("span", {}, "累计 "), pnlNode(points[i][1]),
          el("span", {}, " 当天 "), pnlNode(stats.days[i].pnl)],
      });
    }
    const text = (x: number) => (mode === "nav" ? signed(x, 2) : fmtR(x));
    return lineChart(points, {
      label: mode === "nav" ? "累计盈亏占净值曲线" : "累计 R 曲线", tick: mode === "nav" ? pctTick : R_TICK, pnl: true,
      describe: (i) => [el("b", {}, dayLabel(stats.days[i].day)), el("span", {}, `累计 ${text(points[i][1])} · 当天 ${text(value(stats.days[i]))}`)],
    });
  }, [stats, mode, value]);
  const bars = useMemo(() => dailyBars(stats.days, openDay, mode), [stats, openDay, mode]);
  const written = useQuery({ queryKey: ["journal-diary-days"], queryFn: api.diaryDays });
  const diary = useMemo(() => new Set((written.data ?? []).map((d) => d.day)), [written.data]);
  const cells = useMemo(() => new Map<string, CalendarCell>(stats.days.map((d) => [d.day, {
    pnl: d.pnl, pct: mode === "r" ? d.r : d.nav, note: `${d.count} 笔 · ${rate(d.win_rate, 0)}`,
  }])), [stats, mode]);
  const net = mode === "pnl" ? <Pnl value={s.net} />
    : mode === "nav" ? <span className={`num ${direction(s.nav, 2)}`}>{signed(s.nav, 2)}</span>
    : isNum(s.r) ? <RMultiple value={s.r} /> : <span className="muted">—</span>;
  return (
    <div>
      <section>
        <div className="tiles">
          <Tile label="净盈亏" value={net} note={`${s.count} 笔 · 手续费 ${money(s.fees)}`} />
          <Tile label="交易胜率" value={rate(s.win_rate)} extra={<WinGauge win={s.wins} flat={s.flat} loss={s.losses} unit="笔" />} />
          <Tile label="利润因子" value={factor(s.profit_factor)} extra={<Ring gain={s.gross_profit} loss={s.gross_loss} label={`总盈利 ${money(s.gross_profit)}，总亏损 ${money(s.gross_loss)}`} />} />
          <Tile label="日胜率" value={rate(s.day_win_rate)} extra={<WinGauge win={s.green_days} flat={s.flat_days} loss={s.red_days} unit="天" />} />
          <Tile label="盈亏比" value={num(s.payoff)} note={`平均赚 ${money(s.avg_win)} · 平均亏 ${money(s.avg_loss)}`}
            extra={<Meter parts={[[s.avg_win || 0, "--up", "平均盈利"], [-(s.avg_loss || 0), "--down", "平均亏损"]]} />} />
        </div>
        {s.open?.count ? (
          <p className="muted small">{`另有 ${s.open.count} 笔还拿着，按收盘估值 ${money(s.open.pnl)}（${signed(s.open.nav, 2)} 净值），不进上面的统计`}</p>
        ) : null}
      </section>
      <section className="dash-top">
        <ScoreRadar stats={stats} />
        <Card title="累计净盈亏">
          {stats.curve.length > 1 ? <TimeChart options={curve} /> : <p className="muted">只有一个交易日，画不出曲线</p>}
        </Card>
        <Card title="每天的净盈亏"><TimeChart options={bars} /></Card>
      </section>
      <section className="dash-mid">
        <RecentTrades trades={trades} opens={opens} mode={mode} openTrade={openTrade} tradeUrl={tradeUrl} tradesUrl={tradesUrl} />
        <MonthCalendar months={stats.calendar} cells={cells} events={events} onOpen={openDay} countUnit="笔" unit={mode} diary={diary} />
      </section>
      {account ? <AccountCharts view={account} bounds={stats.bounds} /> : null}
      <section>
        <Card title="持仓天数和盈亏">
          <ScatterPlot trades={trades} x={(t) => t.days} y={(t) => (mode === "pnl" ? t.pnl : mode === "nav" ? t.nav_pct : t.r)} xTick={(v) => num(v, v % 1 ? 1 : 0)}
            yTick={mode === "pnl" ? moneyTick : mode === "nav" ? (v) => `${num(v, Math.abs(v) < 10 ? 1 : 0)}%` : (v) => `${num(v, 1)}R`}
            label="每笔一个点：横轴持仓天数，纵轴盈亏" describe={(t) => <TradeReadout t={t} />} zero={{ x: true, y: true }} onPick={(t) => openTrade(t.id)} />
        </Card>
      </section>
    </div>
  );
}

/** 综合分：六轴雷达加总分。权重照 TradeZella 公开的，每项怎么打分是我们自己定的（journal_stats.SCORE_AXES） */
function ScoreRadar({ stats }: { stats: TradeStats }) {
  const { total, axes } = stats.composite;
  const signature = JSON.stringify(axes.map((a) => a.score));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    const color = c.v("--series-1");
    return {
      ...baseOption(c),
      radar: { radius: "66%", center: ["50%", "54%"], splitNumber: 4, indicator: axes.map((a) => ({ name: a.name, max: 100 })),
        axisName: { color: c.text2, fontSize: 12 }, splitLine: { lineStyle: { color: c.grid } }, splitArea: { show: false }, axisLine: { lineStyle: { color: c.grid } } },
      series: [{ type: "radar", symbolSize: 4, data: [{ value: axes.map((a) => a.score ?? 0) }], lineStyle: { color, width: 2 }, itemStyle: { color }, areaStyle: { color: alpha(color, 0.18) } }],
    };
  }, [signature]);
  const text = (key: string, x: unknown) => (x === "inf" ? "∞" : !isNum(x) ? "—" : key === "profit_factor" || key === "payoff" || key === "recovery" ? num(x) : `${num(x, 1)}%`);
  return (
    <div className="card dash-score">
      <h3>综合分<Info>
        六项各打 0 到 100 分，按权重加起来；算不出的项不算，权重按剩下的摊。权重照 TradeZella 公开的，怎么打分是我们自己定的，所以数和它的不一样。
        <ul>{axes.map((a) => <li key={a.key}>{`${a.name}（权重 ${a.weight}）：现在 ${text(a.key, a.value)}，${a.score == null ? "算不出" : `${num(a.score, 0)} 分`}；${text(a.key, a.zero)} 是 0 分，${text(a.key, a.full)} 是满分`}</li>)}</ul>
      </Info></h3>
      <EChart build={build} height={210} label={axes.map((a) => `${a.name} ${a.score == null ? "算不出" : `${num(a.score, 0)} 分`}`).join("，")} />
      <div className="dash-total">
        <b className="num">{isNum(total) ? num(total, 1) : "—"}</b>
        <span className="dash-bar" role="img" aria-label={`0 到 100，现在 ${isNum(total) ? num(total, 1) : "算不出"}`}><i style={{ width: `${isNum(total) ? total : 0}%` }} /></span>
      </div>
    </div>
  );
}

/** 最近交易、持仓中两个页签，点一行进单笔页 */
function RecentTrades({ trades, opens, mode, openTrade, tradeUrl, tradesUrl }: { trades: Trade[]; opens: Trade[]; mode: Unit; openTrade: (id: string) => void; tradeUrl: (id: string) => string; tradesUrl: string }) {
  const [tab, setTab] = useState("recent");
  const showing = tab === "open";
  const rows = (showing ? opens : trades).slice(0, RECENT);
  const result = (t: Trade) => (mode === "nav" ? <Delta value={t.nav_pct} digits={2} />
    : mode === "r" ? (isNum(t.r) ? <RMultiple value={t.r} /> : <span className="muted">—</span>)
    : <Pnl value={showing ? (t.realized ?? 0) + (t.unrealized ?? 0) : t.pnl} />);
  return (
    <div className="card dash-recent">
      <div className="dash-recent-head">
        <div className="seg" role="group" aria-label="看哪些交易">
          <button type="button" aria-pressed={!showing} onClick={() => setTab("recent")}>最近交易</button>
          <button type="button" aria-pressed={showing} onClick={() => setTab("open")}>{`持仓中 ${opens.length}`}</button>
        </div>
        <Link to={tradesUrl} className="small">全部</Link>
      </div>
      <div className="table-wrap">
        <table>
          <thead><tr><th>{showing ? "开仓日" : "平仓日"}</th><th>代码</th><th className="r">{mode === "r" ? "R" : mode === "nav" ? "占净值" : showing ? "已实现 + 浮动" : "净盈亏"}</th></tr></thead>
          <tbody>
            {rows.map((t) => (
              <tr key={t.id} className="clickable" tabIndex={0} onClick={() => openTrade(t.id)} onKeyDown={(e) => { if (e.key === "Enter") openTrade(t.id); }}>
                <td className="num">{showing ? t.entry_date : t.exit_date}</td>
                <td><a href={tradeUrl(t.id)} onClick={(e) => e.preventDefault()}><b>{t.label || t.symbol}</b></a></td>
                <td className="r">{result(t)}</td>
              </tr>
            ))}
            {!rows.length ? <tr><td colSpan={3} className="muted">{showing ? "没有持仓中的交易" : "没有已平仓的交易"}</td></tr> : null}
            {/* 不够十行用空行占着，切页签、换筛选时这一排的高度不跳 */}
            {Array.from({ length: RECENT - Math.max(rows.length, 1) }, (_, i) => <tr key={i} className="filler" aria-hidden="true"><td colSpan={3}>&nbsp;</td></tr>)}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** 净值、回撤：按市值逐日，只跟时间范围。隐私模式下净值换成累计收益率 */
function AccountCharts({ view, bounds }: { view: AccountView; bounds: [string, string] }) {
  const hidden = isPrivate();
  const whole = view.ranges.all;
  const [start, stop] = bounds;
  const within = useCallback((day: string) => (!start || day >= start) && (!stop || day <= stop), [start, stop]);
  const worth = useMemo(() => {
    const days = view.series.day.slice(whole.start);
    const values = hidden ? whole.account_curve : view.series.equity.slice(whole.start);
    const points = days.map((d, i) => [d, values[i]] as [string, number | null]).filter((p): p is [string, number] => isNum(p[1]) && within(p[0]));
    return lineChart(points, {
      label: hidden ? "累计收益率曲线" : "净值曲线", tick: hidden ? pctTick : moneyTick,
      describe: (i) => [el("b", {}, dayLabel(points[i][0])), el("span", { class: "num" }, hidden ? signed(points[i][1], 2) : money(points[i][1]))],
    });
  }, [view, whole, hidden, within]);
  const under = useMemo(() => {
    const points = whole.underwater.filter((p) => within(p[0]));
    return lineChart(points, {
      color: "--down", label: "回撤曲线", tick: pctTick, pnl: true,
      describe: (i) => [el("b", {}, dayLabel(points[i][0])), el("span", { class: `num ${direction(points[i][1], 2)}` }, signed(points[i][1], 2))],
    });
  }, [whole, within]);
  return (
    <section className="dash-account">
      <Card title="净值">{worth.days.length > 1 ? <TimeChart options={worth} /> : <p className="muted">这段时间不够画</p>}</Card>
      <Card title="回撤">{under.days.length > 1 ? <TimeChart options={under} /> : <p className="muted">这段时间不够画</p>}</Card>
    </section>
  );
}
