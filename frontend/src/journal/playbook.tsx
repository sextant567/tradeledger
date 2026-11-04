// 策略与复盘：setup（Playbook）、手工错误、情绪、计划 R、AI 复盘。
// 统计是 journal_stats.playbook_part 算好的，复盘是 review 存下来的，这里只显示；一份复盘的卡片在 ai-review.tsx

import { useJournal } from "./context";
import { ReviewDialog, SetupsCard } from "./forms";
import { num, rate, signed } from "./lib/numbers";
import { ReviewCard } from "./ai-review";
import { Breakdown, factor, fmtR, fmtUnit, money, Pnl, RMultiple, Tile, Warnings } from "./bits";
import type { JournalHead, Review, TradeStats } from "./types";

const MIN_SAMPLE = 30;

export function PlaybookTab({ stats, notes, reviews }: { stats: TradeStats; notes: JournalHead["notes"]; reviews: Review[] }) {
  const p = stats.playbook!, setups = notes?.setups || {};
  const count = stats.summary.count;
  return (
    <div>
      <Warnings items={notes?.warnings} />
      <SetupsCard />
      {count ? (
        <section>
          <h2>按 setup（Playbook）</h2>
          <div className="card">
            <div className="table-wrap">
              <table className="groups">
                <thead>
                  <tr>{["打法", "规则", "笔数", "胜率", "每笔占净值", "净盈亏", "利润因子", "平均 R（写了止损的）", "平均 2ATR 单位"].map((h, i) => <th key={h} className={i > 1 ? "r" : ""}>{h}</th>)}</tr>
                </thead>
                <tbody>
                  {p.setups.map((r) => (
                    <tr key={r.name} {...(r.count && r.count < MIN_SAMPLE ? { className: "thin", title: "样本少，差异可能只是碰巧" } : {})}>
                      <td><b>{r.name}</b></td>
                      <td className="small" style={{ whiteSpace: "normal", minWidth: 200 }}>
                        {setups[r.name] || (["没写打法", "上线前"].includes(r.name) ? "" : <span className="muted">没有写规则</span>)}
                      </td>
                      <td className="r num">{r.count}</td>
                      <td className="r num">{r.count ? rate(r.win_rate) : "—"}</td>
                      <td className="r num">{r.count ? signed(r.nav_avg, 3) : "—"}</td>
                      <td className="r">{r.count ? <Pnl value={r.pnl} /> : "—"}</td>
                      <td className="r num">{r.count ? factor(r.profit_factor) : "—"}</td>
                      <td className="r"><RMultiple value={r.avg_r} /></td>
                      <td className="r num">{fmtUnit(r.avg_unit)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>
      ) : null}
      {count ? (
        <section>
          <div className="grid-cols groups">
            <Breakdown title="按手工错误标签" rows={p.mistakes} />
            <Breakdown title="按情绪" rows={p.emotions} />
            {p.plan ? (
              <div className="card">
                <h3 style={{ marginBottom: 8 }}>计划止损执行得怎么样</h3>
                <div className="tiles">
                  <Tile label="平均 R" value={fmtR(p.plan.avg_r)} note={`${p.planned} 笔写了止损，按首日仓位的初始风险`} />
                  <Tile label="亏损超过止损才走" value={`${p.plan.beyond} 笔`} note={`合计 ${money(p.plan.beyond_pnl)}`} />
                  <Tile label="计划的风险回报" value={num(p.plan.avg_rr)} note="（目标 − 开仓价）÷（开仓价 − 止损）的平均" />
                </div>
              </div>
            ) : null}
          </div>
        </section>
      ) : null}
      <section>
        <h2>AI 复盘</h2>
        <Reviews reviews={reviews} asOf={stats.end} />
      </section>
    </div>
  );
}

function Reviews({ reviews, asOf }: { reviews: Review[]; asOf: string }) {
  const { open } = useJournal();
  const how = <div><button type="button" className="btn small" onClick={() => open(<ReviewDialog asOf={asOf} />)}>AI 复盘</button></div>;
  if (!reviews.length) return <div className="card"><p className="muted">还没有复盘</p>{how}</div>;
  return (
    <div className="stack">
      {how}
      {reviews.map((doc, i) => <ReviewCard key={`${doc.period.from}-${doc.period.to}`} doc={doc} open={i === 0} />)}
    </div>
  );
}
