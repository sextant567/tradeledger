// 日记（docs/tradezella-replace.md 第 4.8 节）：一天一张卡片，上面是当天的数和成交（当天平仓的、当天开仓还拿着的），下面一篇日记。当天的笔数、胜率、
// 盈亏只算平仓的（journal_stats.trade_stats 的 days）。没有交易、只写了日记的日子也在里面；只筛了时间时才列，筛了别的是在看某些交易。

import { useEffect, useMemo, useRef, useState } from "react";
import { api, useQuery } from "./client";
import { DiaryEditor } from "./diary";
import { isDay } from "./ui";
import { compact, rate } from "./lib/numbers";
import { money, Pnl, weekday } from "./bits";
import { TradeTable } from "./trades";
import type { DayStats, Filters, Trade, TradeStats } from "./types";

const PAGE = 20;
const TIME_FILTERS = new Set(["range", "start", "end"]);

type Card = { day: string; stats: DayStats | null; trades: Trade[]; opens: Trade[]; wrote: boolean };

export function DaysTab({ stats, byId, focus, openDay }: { stats: TradeStats; byId: Map<string, Trade>; focus: string | null; openDay: (day: string) => void }) {
  const written = useQuery({ queryKey: ["journal-diary-days"], queryFn: api.diaryDays });
  const cards = useMemo<Card[]>(() => {
    const days = new Map(stats.days.map((d) => [d.day, d]));
    const pick = (ids: string[]) => ids.map((id) => byId.get(id)).filter((t): t is Trade => !!t);
    const opens = new Map(stats.day_cards.map((c) => [c.day, c.open_ids]));
    const wrote = new Set((written.data ?? []).map((d) => d.day));
    const [start, stop] = stats.bounds;
    const onlyTime = Object.entries(stats.filters as Filters).every(([k, v]) => TIME_FILTERS.has(k) || !v);
    const list = new Set(stats.day_cards.map((c) => c.day));
    if (onlyTime) for (const day of wrote) if ((!start || day >= start) && (!stop || day <= stop)) list.add(day);
    if (focus && isDay(focus)) list.add(focus);  // 点开哪天就有哪天，没有交易也能写
    return [...list].sort().reverse().map((day) => {
      const d = days.get(day) ?? null;
      return { day, stats: d, trades: pick(d?.ids ?? []), opens: pick(opens.get(day) ?? []), wrote: wrote.has(day) };
    });
  }, [stats, byId, written.data, focus]);
  const focusIndex = focus ? cards.findIndex((c) => c.day === focus) : -1;
  const [shown, setShown] = useState(PAGE);
  const visible = Math.max(shown, focusIndex + 1);
  return (
    <section>
      <h2>
        {`日记（${cards.length} 天）`}
        <button type="button" className="btn small" onClick={() => openDay(stats.end)}>{`写 ${stats.end.slice(5)} 的`}</button>
      </h2>
      {!cards.length ? <div className="card"><p className="muted">这个筛选条件下没有交易，也没有写过日记</p></div> : null}
      <div className="day-list">
        {cards.slice(0, visible).map((c) => <DayCard key={c.day} card={c} focused={c.day === focus} />)}
      </div>
      {visible < cards.length ? (
        <button type="button" className="more" onClick={() => setShown(visible + PAGE)}>
          {`再显示 ${Math.min(PAGE, cards.length - visible)} 天（共 ${cards.length} 天）`}
        </button>
      ) : null}
    </section>
  );
}

function DayCard({ card, focused }: { card: Card; focused: boolean }) {
  const [open, setOpen] = useState(focused);
  const [filled, setFilled] = useState(focused);
  const node = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!focused) return;
    setOpen(true);
    setFilled(true);
    node.current?.scrollIntoView({ block: "start" });
  }, [focused]);
  const d = card.stats;
  const facts = [
    ...(d ? [`${d.count} 笔`, `胜率 ${rate(d.win_rate, 0)}`, `盈利 ${d.wins} / 亏损 ${d.losses}`, `开仓金额 $${compact(d.cost)}`,
      d.fees ? `手续费 ${money(d.fees)}` : null] : []),
    card.opens.length ? `当天开仓还拿着 ${card.opens.length} 笔` : null,
  ].filter(Boolean).join(" · ");
  const rows = [...card.opens, ...card.trades];
  return (
    <article ref={node} className="card day-card" id={`day-${card.day}`}>
      <button type="button" className="day-head" aria-expanded={open} onClick={() => { setOpen(!open); setFilled(true); }}>
        <span className="day-title"><b>{card.day}</b> <span className="muted">{weekday(card.day)}</span></span>
        {card.wrote ? <span className="badge">日记</span> : null}
        <span className="day-facts muted small">{facts}</span>
        <span className="day-pnl">{d ? <Pnl value={d.pnl} /> : rows.length ? <span className="muted small">只开仓</span> : null}</span>
      </button>
      {filled ? (
        <div className="day-body" hidden={!open}>
          {rows.length ? <TradeTable rows={rows} /> : null}
          <DiaryEditor day={card.day} />
        </div>
      ) : null}
    </article>
  );
}
