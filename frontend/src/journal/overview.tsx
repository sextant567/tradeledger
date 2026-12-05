// 概览（docs/tradezella-replace.md 第 4.5 节）：四张卡、累计净盈亏、最近交易和持仓中、净值和回撤。数字都是
// journal_stats.trade_stats 按当前筛选算好的，这里只显示；显示单位换美元、占净值，隐私模式下不写金额，按占开仓时净值画。净值、回撤是整个账户的，只跟时间范围。

import { useCallback, useMemo, useState } from "react";
import { el } from "./lib/dom";
import { direction, isNum, num, rate, signed } from "./lib/numbers";
import { isPrivate } from "./lib/privacy";
import { Card, dayLabel, factor, Meter, money, moneyTick, Pnl, pnlNode, pctTick, Ring, signedMoney, Tile, WinGauge } from "./bits";
import { lineChart, TimeChart } from "./time-chart";
import type { AccountView, DayStats, Trade, TradeStats, Unit } from "./types";
import { Link } from "./router";
import { Delta } from "./ui";

const RECENT = 10;

export function OverviewTab({ stats, account, trades, opens, unit, openTrade, tradeUrl, tradesUrl }: {
  stats: TradeStats; account?: AccountView | null; trades: Trade[]; opens: Trade[]; unit: Unit;
  openTrade: (id: string) => void; tradeUrl: (id: string) => string; tradesUrl: string;
}) {
  const s = stats.summary;
  const hidden = isPrivate();
  const mode: Unit = unit === "pnl" && hidden ? "nav" : unit;
  const value = useCallback((d: DayStats) => (mode === "pnl" ? d.pnl : d.nav ?? 0), [mode]);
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
    return lineChart(points, {
      label: "累计盈亏占净值曲线", tick: pctTick, pnl: true,
      describe: (i) => [el("b", {}, dayLabel(stats.days[i].day)), el("span", {}, `累计 ${signed(points[i][1], 2)} · 当天 ${signed(value(stats.days[i]), 2)}`)],
    });
  }, [stats, mode, value]);
  const net = mode === "pnl" ? <Pnl value={s.net} /> : <span className={`num ${direction(s.nav, 2)}`}>{signed(s.nav, 2)}</span>;
  return (
    <div>
      <section>
        <div className="tiles">
          <Tile label="净盈亏" value={net} note={`${s.count} 笔 · 手续费 ${money(s.fees)}`} />
          <Tile label="胜率" value={rate(s.win_rate)} extra={<WinGauge win={s.wins} flat={s.flat} loss={s.losses} unit="笔" />} />
          <Tile label="利润因子" value={factor(s.profit_factor)} extra={<Ring gain={s.gross_profit} loss={s.gross_loss} label={`总盈利 ${money(s.gross_profit)}，总亏损 ${money(s.gross_loss)}`} />} />
          <Tile label="盈亏比" value={num(s.payoff)} note={`平均盈利 ${money(s.avg_win)} · 平均亏损 ${money(s.avg_loss)}`}
            extra={<Meter parts={[[s.avg_win || 0, "--up", "平均盈利"], [-(s.avg_loss || 0), "--down", "平均亏损"]]} />} />
        </div>
        {s.open?.count ? (
          <p className="muted small">{`未平仓 ${s.open.count} 笔 · 浮动盈亏 ${signedMoney(s.open.pnl)} · 不计入`}</p>
        ) : null}
      </section>
      <section className="dash-mid">
        <Card title="累计净盈亏">
          {stats.curve.length > 1 ? <TimeChart options={curve} /> : <p className="muted">数据不足，无法绘图</p>}
        </Card>
        <RecentTrades trades={trades} opens={opens} mode={mode} openTrade={openTrade} tradeUrl={tradeUrl} tradesUrl={tradesUrl} />
      </section>
      {account ? <AccountCharts view={account} bounds={stats.bounds} /> : null}
    </div>
  );
}

/** 最近交易、持仓中两个页签，点一行进单笔页 */
function RecentTrades({ trades, opens, mode, openTrade, tradeUrl, tradesUrl }: { trades: Trade[]; opens: Trade[]; mode: Unit; openTrade: (id: string) => void; tradeUrl: (id: string) => string; tradesUrl: string }) {
  const [tab, setTab] = useState("recent");
  const showing = tab === "open";
  const rows = (showing ? opens : trades).slice(0, RECENT);
  const result = (t: Trade) => (mode === "nav" ? <Delta value={t.nav_pct} digits={2} />
    : <Pnl value={showing ? (t.realized ?? 0) + (t.unrealized ?? 0) : t.pnl} />);
  return (
    <div className="card dash-recent">
      <div className="dash-recent-head">
        <div className="seg" role="group" aria-label="交易范围">
          <button type="button" aria-pressed={!showing} onClick={() => setTab("recent")}>最近交易</button>
          <button type="button" aria-pressed={showing} onClick={() => setTab("open")}>{`持仓中 ${opens.length}`}</button>
        </div>
        <Link to={tradesUrl} className="small">全部</Link>
      </div>
      <div className="table-wrap">
        <table>
          <thead><tr><th>{showing ? "开仓日" : "平仓日"}</th><th>代码</th><th className="r">{mode === "nav" ? "占净值" : showing ? "已实现 + 浮动盈亏" : "净盈亏"}</th></tr></thead>
          <tbody>
            {rows.map((t) => (
              <tr key={t.id} className="clickable" tabIndex={0} onClick={() => openTrade(t.id)} onKeyDown={(e) => { if (e.key === "Enter") openTrade(t.id); }}>
                <td className="num">{showing ? t.entry_date : t.exit_date}</td>
                <td><a href={tradeUrl(t.id)} onClick={(e) => e.preventDefault()}><b>{t.label || t.symbol}</b></a></td>
                <td className="r">{result(t)}</td>
              </tr>
            ))}
            {!rows.length ? <tr><td colSpan={3} className="muted">{showing ? "暂无持仓中的交易" : "暂无已平仓的交易"}</td></tr> : null}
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
      <Card title="净值">{worth.days.length > 1 ? <TimeChart options={worth} /> : <p className="muted">数据不足，无法绘图</p>}</Card>
      <Card title="回撤">{under.days.length > 1 ? <TimeChart options={under} /> : <p className="muted">数据不足，无法绘图</p>}</Card>
    </section>
  );
}
