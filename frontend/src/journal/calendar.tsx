// 月历：周一到周五加一列周合计（journal_stats.calendar 排好的周），概览（每天平仓的盈亏）和每日盈亏（账户每天的涨跌）共用。
// 格子赚的淡绿、亏的淡红、没数的灰，不分深浅；CPI、FOMC 那天角上标出来（tradeledger/journal/macro_events.py）；点有数的日子打开那天。
// 隐私模式、显示单位是占净值时格子里写百分比，周合计写那几天的和（R 一样）；写了日记的日子角上一个点，没有交易也能点开

import { useEffect, useMemo, useState } from "react";
import { direction, signed } from "./lib/numbers";
import { isPrivate } from "./lib/privacy";
import { Card, compactMoney, fmtR, money, weekday } from "./bits";
import type { MacroEvent, MonthCalendar as Month } from "./types";

/** 一个有数的格子：pnl 定颜色和金额，pct 是不写金额时写的数（占净值或 R），note 是第二行的小字，title 是悬停的说明 */
export type CalendarCell = { pnl: number; pct?: number | null; note?: string; title?: string };

export function MonthCalendar({ months, cells, events = [], onOpen, picked = null, empty = "没有平仓的日子", countUnit, unit, diary }: {
  months: Month[];
  cells: Map<string, CalendarCell>;
  events?: MacroEvent[];
  onOpen: (day: string) => void;
  picked?: string | null;   // 选中的那天（每日盈亏的明细），月历翻到它那个月
  empty?: string;
  countUnit?: string;       // 周合计下面写几笔（仪表盘）；不给就不写
  unit?: "pnl" | "nav" | "r";  // 格子里写什么；不给是隐私模式写百分比、否则写金额
  diary?: Set<string>;      // 写了日记的日子
}) {
  const [shown, setShown] = useState<string | null>(null);
  useEffect(() => {
    if (picked) setShown(picked.slice(0, 7));
  }, [picked]);
  const marks = useMemo(() => {
    const out = new Map<string, MacroEvent[]>();
    for (const e of events) out.set(e.day, [...(out.get(e.day) ?? []), e]);
    return out;
  }, [events]);
  if (!months.length) return <Card title="月历"><p className="muted">{empty}</p></Card>;
  const mode = unit ?? (isPrivate() ? "nav" : "pnl");
  const other = (x: number | null | undefined) => (mode === "r" ? fmtR(x) : signed(x, 2));  // 那天没有 R 的写 —
  // 筛选变了、选过的月份不在里面了，回到最近一个月
  const index = shown && months.some((m) => m.month === shown) ? months.findIndex((m) => m.month === shown) : months.length - 1;
  const month = months[index];
  const [year, m] = month.month.split("-").map(Number);
  const sumPct = (days: (string | null)[]) => days.reduce((total, day) => total + ((day && cells.get(day)?.pct) || 0), 0);
  const monthOther = month.weeks.reduce((total, w) => total + sumPct(w.days), 0);
  return (
    <div className="card">
      <div className="cal-head">
        <button type="button" className="icon-btn" aria-label="上个月" disabled={index === 0} onClick={() => setShown(months[index - 1].month)}>‹</button>
        <b>{`${year} 年 ${m} 月`}</b>
        <button type="button" className="icon-btn" aria-label="下个月" disabled={index === months.length - 1} onClick={() => setShown(months[index + 1].month)}>›</button>
        <span className="small">
          <span className={`num ${direction(mode === "pnl" ? month.pnl : monthOther, 2)}`}>
            {mode !== "pnl" ? other(monthOther) : money(month.pnl)}
          </span>
          <span className="muted">{` · ${month.days} 个交易日，盈利 ${month.green_days} 天`}</span>
        </span>
      </div>
      <div className="cal-grid weeks">
        {["一", "二", "三", "四", "五", "周合计"].map((w) => <div key={w} className="muted small" style={{ textAlign: "center" }}>{w}</div>)}
        {month.weeks.map((week, w) => [
          ...week.days.map((day, i) => {
            if (!day) return <div key={`${w}-${i}`} className="cal-day empty" />;
            const d = cells.get(day), found = marks.get(day) ?? [];
            const badges = found.length ? (
              <span className="cal-events">{found.map((e) => <span key={e.kind} className="cal-event" title={e.text}>{e.kind}</span>)}</span>
            ) : null;
            const wrote = diary?.has(day);
            const top = <span className="cal-top"><span className="muted">{Number(day.slice(8))}{wrote ? <i className="cal-diary" aria-label="写了日记" /> : null}</span>{badges}</span>;
            const about = [`${day} ${weekday(day)}`, ...found.map((e) => e.text), ...(wrote ? ["写了日记"] : [])].join("；");
            if (!d && wrote) {
              return <div key={day} className="cal-day cal-none has-trades" role="link" tabIndex={0} title={`${about}，点击查看`}
                onClick={() => onOpen(day)} onKeyDown={(e) => { if (e.key === "Enter") onOpen(day); }}>{top}</div>;
            }
            if (!d) return <div key={day} className="cal-day cal-none" title={about}>{top}</div>;
            const tone = d.pnl > 0 ? "cal-win" : d.pnl < 0 ? "cal-loss" : "cal-none";
            return (
              <div key={day} className={`cal-day has-trades ${tone}${day === picked ? " picked" : ""}`}
                role="link" tabIndex={0} title={`${about}：${d.title ?? (mode !== "pnl" ? other(d.pct) : money(d.pnl))}，点击查看`}
                onClick={() => onOpen(day)} onKeyDown={(e) => { if (e.key === "Enter") onOpen(day); }}>
                {top}
                <b className="num">{mode !== "pnl" ? other(d.pct) : compactMoney(d.pnl)}</b>
                {d.note ? <span className="muted">{d.note}</span> : null}
              </div>
            );
          }),
          <div key={`${w}-total`} className="cal-day cal-week">
            <span className="muted">合计</span>
            {week.pnl !== null ? <>
              <b className={`num ${direction(mode === "pnl" ? week.pnl : sumPct(week.days), 2)}`}>{mode !== "pnl" ? other(sumPct(week.days)) : compactMoney(week.pnl)}</b>
              {countUnit ? <span className="muted">{`${week.count} ${countUnit}`}</span> : null}
            </> : null}
          </div>,
        ])}
      </div>
    </div>
  );
}
