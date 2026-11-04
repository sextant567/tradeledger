// 每日复盘：每个交易日一张卡片，点开是当天平仓的交易，和当天开仓、现在还拿着的交易。当天的笔数、胜率、盈亏只算平仓的
// （journal_stats.trade_stats 的 days），当天开仓还拿着的按开仓日放在 day_cards 里，盈亏等平仓那天再算

import { useEffect, useMemo, useRef, useState } from "react";
import { compact, rate } from "./lib/numbers";
import { money, Pnl, weekday } from "./bits";
import { TradeTable } from "./trades";
import type { DayStats, Trade, TradeStats } from "./types";

const PAGE = 20;

type Card = { day: string; stats: DayStats | null; trades: Trade[]; opens: Trade[] };

export function DaysTab({ stats, byId, focus }: { stats: TradeStats; byId: Map<string, Trade>; focus: string | null }) {
  const cards = useMemo<Card[]>(() => {
    const days = new Map(stats.days.map((d) => [d.day, d]));
    const pick = (ids: string[]) => ids.map((id) => byId.get(id)).filter((t): t is Trade => !!t);
    return stats.day_cards.map(({ day, open_ids }) => {
      const d = days.get(day) ?? null;
      return { day, stats: d, trades: pick(d?.ids ?? []), opens: pick(open_ids) };
    });
  }, [stats, byId]);
  const focusIndex = focus ? cards.findIndex((c) => c.day === focus) : -1;
  const [shown, setShown] = useState(PAGE);
  const visible = Math.max(shown, focusIndex + 1);
  return (
    <section>
      <h2>{`每日复盘（${cards.length} 个交易日）`}</h2>
      {focus && focusIndex < 0 ? <div className="card warn"><p>{`${focus} 在当前筛选条件下没有平仓或持仓中的交易`}</p></div> : null}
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
  return (
    <article ref={node} className="card day-card" id={`day-${card.day}`}>
      <button type="button" className="day-head" aria-expanded={open} onClick={() => { setOpen(!open); setFilled(true); }}>
        <span className="day-title"><b>{card.day}</b> <span className="muted">{weekday(card.day)}</span></span>
        <span className="day-facts muted small">{facts}</span>
        <span className="day-pnl">{d ? <Pnl value={d.pnl} /> : <span className="muted small">只开仓</span>}</span>
      </button>
      {filled ? <div className="day-body" hidden={!open}><TradeTable rows={[...card.opens, ...card.trades]} /></div> : null}
    </article>
  );
}
