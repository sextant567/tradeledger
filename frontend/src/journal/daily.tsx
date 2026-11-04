// 每日盈亏：账户每天的涨跌（净值的变化扣掉出入金，拿着没卖的仓位当天涨跌也算），每天拆成赚钱的仓位、亏钱的仓位、分红利息。
// 数字都是 journal_stats.daily_part 按顶部的筛选和这里的仓位范围算好的，这里只显示；隐私模式下金额换成占当天本钱的百分比

import { type ReactNode, useMemo } from "react";
import { Link } from "./router";
import { el } from "./lib/dom";
import { direction, isNum, num, rate, signed } from "./lib/numbers";
import { isPrivate } from "./lib/privacy";
import { Card, dayLabel, factor, Meter, money, moneyTick, pctTick, Tile } from "./bits";
import { type CalendarCell, MonthCalendar } from "./calendar";
import { TimeChart } from "./time-chart";
import { TradeTable } from "./trades";
import type { DailyDay, DailyDetail, DailyPart, DailySymbol, MacroEvent, Trade } from "./types";

const INCOME_NAMES: Record<string, string> = { dividend: "分红", interest: "利息", margin_interest: "融资利息", tax: "税", other: "其他" };
export const SCOPES: [string, string][] = [["all", "全部仓位"], ["active", "只看主动仓"]];

/** 金额；隐私模式下换成百分比（没有百分比时是 •••） */
function amount(usd: number | null | undefined, pct: number | null | undefined, digits = 2): string {
  return isPrivate() ? (isNum(pct) ? signed(pct, 2) : money(usd)) : money(usd, digits);
}
/** 带正负号的金额（赚的写 +）；隐私模式下是带正负号的百分比 */
function signedAmount(usd: number | null | undefined, pct: number | null | undefined, digits = 2): string {
  return isPrivate() && isNum(pct) ? signed(pct, 2) : (isNum(usd) && usd > 0 ? "+" : "") + money(usd, digits);
}
function Amount({ usd, pct, digits = 2 }: { usd: number | null | undefined; pct?: number | null; digits?: number }) {
  return <span className={`num ${direction(usd, 2)}`}>{signedAmount(usd, pct, digits)}</span>;
}
const share = (usd: number, base: number | null) => (base ? (usd / base) * 100 : null);

export function DailyTab({ part, events, scope, onScope, byId, focus, pickDay, tabUrl }: {
  part: DailyPart;
  events: MacroEvent[];
  scope: string;
  onScope: (scope: string) => void;
  byId: Map<string, Trade>;
  focus: string | null;
  pickDay: (day: string) => void;
  tabUrl: (tab: string, focus?: string) => string;
}) {
  const s = part.summary;
  const hidden = isPrivate();
  const days = part.days;
  const picked = focus && part.details[focus] ? focus : days.at(-1)?.day ?? null;
  const chart = useMemo(() => ({
    days: days.map((d) => d.day),
    series: [{ name: "每天赚的和亏的", columns: true, values: days.map((d) => (hidden ? d.up_pct : d.up)),
      split: days.map((d) => (hidden ? d.down_pct : d.down)), marks: days.map((d) => (hidden ? d.pct : d.pnl)) }],
    label: "每天赚的和亏的柱状图", tick: hidden ? pctTick : moneyTick, height: 220, zero: true,
    onOpen: (i: number) => pickDay(days[i].day),
    legend: (i: number) => legend(days[i]),
  }), [days, hidden, pickDay]);
  const cells = useMemo(() => new Map<string, CalendarCell>(days.map((d) => [d.day, {
    pnl: d.pnl, pct: d.pct, note: hidden ? undefined : signed(d.pct, 2),
    title: `${amount(d.pnl, d.pct)}；赚钱的仓位 ${d.wins} 个、亏钱的 ${d.losses} 个`,
  }])), [days, hidden]);
  const sum = (key: "up_pct" | "down_pct" | "pct") => days.reduce((total, d) => total + (d[key] ?? 0), 0);
  // 最大盈利日、亏损日：卡片按金额挑（后端的 best、worst），按占本钱挑的不是同一天时下面另写；隐私模式下只按占本钱挑。
  // 账户前后大小差得多，金额最大的那天不一定是百分比最大的那天
  const ranked = days.filter((d) => isNum(d.pct));
  const bestPct = ranked.length ? ranked.reduce((a, b) => (b.pct! > a.pct! ? b : a)) : null;
  const worstPct = ranked.length ? ranked.reduce((a, b) => (b.pct! < a.pct! ? b : a)) : null;
  const best = hidden ? bestPct : s.best, worst = hidden ? worstPct : s.worst;
  const dayButton = (d: { day: string; pct: number | null } | null) => (d
    ? <button type="button" className="link-btn" onClick={() => pickDay(d.day)}>{`${d.day} ${signed(d.pct, 2)}`}</button> : null);

  return (
    <div>
      <div className="scope-row">
        <div className="seg" role="group" aria-label="仓位范围">
          {SCOPES.map(([value, text]) => (
            <button key={value} type="button" aria-pressed={scope === value} onClick={() => onScope(value)}>{text}</button>
          ))}
        </div>
        <span className="muted small">
          {part.income_shown ? "" : "不含分红利息"}
        </span>
      </div>
      {!days.length ? <div className="card"><p className="muted">这个筛选条件下没有有盈亏的日子</p></div> : <>
        <section>
          <div className="tiles kpi">
            <Tile label="净盈亏" value={hidden ? <span className={`num ${direction(s.compound ?? sum("pct"), 2)}`}>{signed(s.compound ?? sum("pct"), 2)}</span>
              : <Amount usd={s.net} digits={0} />}
              note={<>
                {hidden ? `赚的 ${signed(sum("up_pct"), 1)} · 亏的 ${signed(sum("down_pct"), 1)}`
                  : `赚钱的仓位 ${money(s.up, 0)} · 亏钱的 ${money(s.down, 0)}${part.income_shown ? ` · 分红利息 ${money(s.income, 0)}` : ""}`}
                <br />
                {isNum(s.compound) ? `这 ${s.days} 天账户的时间加权收益 ${signed(s.compound, 2)}`
                  + (!hidden && Math.sign(s.compound) !== Math.sign(s.net) ? "（和金额方向相反：账户前后大小不同，同样的百分比金额不一样）" : "") + "；" : ""}
                {hidden ? "" : `按平仓算 ${money(s.realized, 0)}`}
              </>} />
            <Tile label="日胜率" value={rate(s.win_rate)} note={`盈利 ${s.green} 天 · 亏损 ${s.red} 天${s.flat ? ` · 持平 ${s.flat} 天` : ""}`}
              extra={<Meter parts={[[s.green, "--up", "盈利天数"], [s.flat, "--neutral", "持平天数"], [s.red, "--down", "亏损天数"]]} />} />
            <Tile label="按天的利润因子" value={factor(s.profit_factor)}
              note={`盈利日合计 ${money(s.green_sum, 0)} · 亏损日合计 ${money(s.red_sum, 0)}`}
              extra={<Meter parts={[[s.green_sum, "--up", "盈利日合计"], [-s.red_sum, "--down", "亏损日合计"]]} />} />
            <Tile label="平均盈利日 / 亏损日" value={<><Amount usd={s.avg_green} pct={s.avg_green_pct} digits={0} />
              <span className="muted"> / </span><Amount usd={s.avg_red} pct={s.avg_red_pct} digits={0} /></>}
              note={`占本钱 ${signed(s.avg_green_pct, 2)} / ${signed(s.avg_red_pct, 2)} · 两者之比 ${num(s.payoff)}`} />
            <Tile label={hidden ? "最大盈利日 / 亏损日（占本钱）" : "最大盈利日 / 亏损日"} value={<><Amount usd={best?.pnl} pct={best?.pct} digits={0} />
              <span className="muted"> / </span><Amount usd={worst?.pnl} pct={worst?.pct} digits={0} /></>}
              note={<>
                {dayButton(best)}{" · "}{dayButton(worst)}
                {!hidden && (bestPct?.day !== s.best?.day || worstPct?.day !== s.worst?.day) ? <>
                  <br />{"按占本钱："}{dayButton(bestPct)}{" · "}{dayButton(worstPct)}
                </> : null}
              </>} />
            <Tile label="最长连续盈利 / 亏损" value={`${s.green_streak} 天 / ${s.red_streak} 天`}
              note={s.current > 0 ? `到最近一天连续盈利 ${s.current} 天` : s.current < 0 ? `到最近一天连续亏损 ${-s.current} 天` : "最近一天持平"} />
          </div>
        </section>
        <section>
          <Card title="每天赚的和亏的">
            <TimeChart options={chart} />
          </Card>
        </section>
        <section className="grid-2">
          <MonthCalendar months={part.calendar} cells={cells} events={events} onOpen={pickDay} picked={picked} empty="没有有盈亏的日子" />
          {picked ? <DayDetailCard day={picked} detail={part.details[picked]} stats={days.find((d) => d.day === picked)!}
            events={events.filter((e) => e.day === picked)} tabUrl={tabUrl} /> : null}
        </section>
        {picked ? <DayTrades detail={part.details[picked]} byId={byId} day={picked} /> : null}
        <section className="grid-2">
          <SymbolTable title="这段时间赚得最多的" rows={part.symbols.gains} empty="没有赚钱的标的" pickDay={pickDay} side="best" />
          <SymbolTable title="亏得最多的" rows={part.symbols.losses} empty="没有亏钱的标的" pickDay={pickDay} side="worst" />
        </section>
        {part.estimated.length ? (
          <p className="muted small">{`这些代码有的日子拿不到收盘价，按最近一次成交价估算（多是已经过期的期权）：${part.estimated.slice(0, 8).join("、")}`
            + (part.estimated.length > 8 ? ` 等 ${part.estimated.length} 个` : "")}</p>
        ) : null}
      </>}
    </div>
  );
}

function legend(d: DailyDay): (Node | null)[] {
  const tone = (v: number) => `num ${direction(v, 2)}`;
  return [
    el("b", {}, dayLabel(d.day)),
    el("span", { class: tone(d.pnl) }, signedAmount(d.pnl, d.pct)),
    isPrivate() ? null : el("span", { class: "muted" }, signed(d.pct, 2)),
    el("span", {}, `赚钱的 ${d.wins} 个 `, el("span", { class: tone(d.up) }, signedAmount(d.up, d.up_pct))),
    el("span", {}, `亏钱的 ${d.losses} 个 `, el("span", { class: tone(d.down) }, signedAmount(d.down, d.down_pct))),
    d.income ? el("span", {}, `分红利息 ${money(d.income)}`) : null,
    d.realized ? el("span", { class: "muted" }, `当天平仓 ${money(d.realized)}`) : null,
  ];
}

/** 某一天：赚钱的仓位、亏钱的仓位两栏，下面是分红利息和当天平仓的已实现 */
function DayDetailCard({ day, detail, stats, events, tabUrl }: {
  day: string; detail: DailyDetail; stats: DailyDay; events: MacroEvent[]; tabUrl: (tab: string, focus?: string) => string;
}) {
  const gains = detail.moves.filter((m) => m[2] > 0).sort((a, b) => b[2] - a[2]);
  const losses = detail.moves.filter((m) => m[2] < 0).sort((a, b) => a[2] - b[2]);
  const realized = detail.realized.reduce((total, [, , v]) => total + v, 0);
  const list = (items: DailyDetail["moves"], empty: string): ReactNode => (items.length ? (
    <ul className="move-list">
      {items.map(([symbol, label, pnl, pct, quantity, , estimated]) => (
        <li key={symbol}>
          <span className="name" title={symbol}>
            {label}
            <span className="muted small">{!quantity ? " 当天平仓" : isPrivate() ? ` 收盘还拿着${quantity < 0 ? "（空）" : ""}`
              : ` 收盘拿着 ${num(Math.abs(quantity), Math.abs(quantity) % 1 ? 2 : 0)}${quantity < 0 ? "（空）" : ""}`}
              {estimated ? " · 价格估算" : ""}</span>
          </span>
          <span className="amount"><Amount usd={pnl} pct={pct} />{isPrivate() ? null : <span className="muted small">{` ${signed(pct, 2)}`}</span>}</span>
        </li>
      ))}
    </ul>
  ) : <p className="muted small">{empty}</p>);
  return (
    <div className="card">
      <div className="cal-head">
        <b>{dayLabel(day)}</b>
        <span className="small"><Amount usd={stats.pnl} pct={stats.pct} />{isPrivate() ? null : <span className="muted">{` · ${signed(stats.pct, 2)}`}</span>}</span>
      </div>
      {events.map((e) => <p key={e.kind} className="muted small" style={{ marginTop: -4 }}>{e.text}</p>)}
      <h4 className="day-part">{`赚钱的仓位（${gains.length}）`}</h4>
      {list(gains, "没有")}
      <h4 className="day-part">{`亏钱的仓位（${losses.length}）`}</h4>
      {list(losses, "没有")}
      {detail.income.length ? <>
        <h4 className="day-part">分红利息</h4>
        <ul className="move-list">
          {detail.income.map(([kind, symbol, value], i) => (
            <li key={i}><span className="name">{`${INCOME_NAMES[kind] ?? kind}${symbol ? ` · ${symbol}` : ""}`}</span>
              <span className="amount"><Amount usd={value} pct={share(value, detail.base)} /></span></li>
          ))}
        </ul>
      </> : null}
      <h4 className="day-part">
        当天平仓（已实现）
      </h4>
      {detail.realized.length ? (
        <ul className="move-list">
          {detail.realized.map(([id, label, value]) => (
            <li key={id}><span className="name" title={id}>{label}</span><span className="amount"><Amount usd={value} pct={share(value, detail.base)} /></span></li>
          ))}
          <li><span className="name muted">合计</span><span className="amount"><Amount usd={realized} pct={share(realized, detail.base)} /></span></li>
        </ul>
      ) : <p className="muted small">这天没有卖出平仓</p>}
      <p className="chart-note"><Link to={tabUrl("days", day)}>看这天的每日复盘</Link></p>
    </div>
  );
}

/** 这天涉及的交易（有盈亏的仓位和当天平仓的），点开看 K 线和进出场 */
function DayTrades({ detail, byId, day }: { detail: DailyDetail; byId: Map<string, Trade>; day: string }) {
  const ids = [...new Set([...detail.moves.map((m) => m[5]), ...detail.realized.map((r) => r[0])].filter((id): id is string => !!id))];
  const rows = ids.map((id) => byId.get(id)).filter((t): t is Trade => !!t);
  if (!rows.length) return null;
  return (
    <section>
      <Card title={`${day} 涉及的交易（${rows.length} 笔）`}>
        <TradeTable rows={rows} />
      </Card>
    </section>
  );
}

function SymbolTable({ title, rows, empty, pickDay, side }: {
  title: string; rows: DailySymbol[]; empty: string; pickDay: (day: string) => void; side: "best" | "worst";
}) {
  const hidden = isPrivate();
  return (
    <Card title={title}>
      {rows.length ? (
        <div className="table-wrap">
          <table className="groups">
            <thead><tr>{["标的", hidden ? "" : "合计", "占比", "赚 / 亏天数", side === "best" ? "最好的一天" : "最差的一天"]
              .map((h, i) => <th key={i} className={i ? "r" : ""}>{h}</th>)}</tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.name}>
                  <td><b>{r.name}</b></td>
                  <td className="r">{hidden ? null : <Amount usd={r.pnl} digits={0} />}</td>
                  <td className="r num">{rate(r.share, 0)}</td>
                  <td className="r num">{`${r.up_days} / ${r.down_days}`}</td>
                  <td className="r" style={{ whiteSpace: "nowrap" }}>
                    <button type="button" className="link-btn" onClick={() => pickDay(r[side].day)}>{r[side].day.slice(5)}</button>
                    {hidden ? null : <> <Amount usd={r[side].pnl} digits={0} /></>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="muted">{empty}</p>}
    </Card>
  );
}
