// AI 复盘的一份：先结论和头部数字，再问题（每条一张小卡，关联盈亏、点到的交易、几条短证据）、下一段的规则（规则和检验分开）、
// 做得好的，样本不够的「继续观察」默认收起。复盘是 review.py 存下来的；compare、trade_refs 是 load_reviews 从存着的输入里取的，
// 数字都是代码算的。以前的复盘没有 headline、impact、trades，evidence 是一段话、rules 是带「检验：」的字符串，也照样显示

import type { ReactNode } from "react";
import { Link } from "./router";
import { isNum, num, rate } from "./lib/numbers";
import { factor, money, Pnl, pnlText, RMultiple } from "./bits";
import type { Review, ReviewPoint, ReviewStats } from "./types";

export function ReviewCard({ doc, open }: { doc: Review; open: boolean }) {
  const r = doc.review || {}, st = doc.stats || {}, refs = doc.trade_refs || {};
  const { from, to } = doc.period;
  // 交易记录按这段时间和标的筛选；期权的 label 第一段是标的
  const tradesUrl = (label: string) => `/journal/trades?${new URLSearchParams({ range: "custom", start: from, end: to, symbol: label.split(" ")[0] })}`;
  const problems = r.problems || [], wentWell = r.went_well || [], rules = r.rules || [], watch = r.watch || [];
  return (
    <details className="card" open={open}>
      <summary>
        {`${from} – ${to}`}
        <span className="muted small">{` · ${st.count} 笔，净 ${money(st.net)} · ${doc.model || ""}`}</span>
      </summary>
      <div className="review-body reading">
        {r.headline ? <p className="review-headline">{r.headline}</p> : null}
        {r.summary ? <p className={r.headline ? "muted" : ""}>{r.summary}</p> : null}
        <Numbers doc={doc} />
        {problems.length ? <>
          <h4>问题 · 按影响从大到小</h4>
          {problems.map((p, i) => <ProblemCard key={i} rank={i + 1} p={p} net={st.net} refs={refs} tradesUrl={tradesUrl} />)}
        </> : null}
        {rules.length ? <>
          <h4>下一段可以试的规则</h4>
          <ol className="review-rules">
            {rules.map((x, i) => {
              const { rule, check } = typeof x === "string" ? splitRule(x) : x;
              return <li key={i}>{rule}{check ? <div className="muted small">{`检验：${check}`}</div> : null}</li>;
            })}
          </ol>
        </> : null}
        {wentWell.length ? <>
          <h4>做得好的</h4>
          <ul className="review-good">
            {wentWell.map((p, i) => (typeof p === "string" ? <li key={i}>{p}</li> : (
              <li key={i}>
                <b>{p.title}</b>{isNum(p.impact) ? <> <Pnl value={p.impact} /></> : null}
                <span className="muted">{`：${typeof p.evidence === "string" ? p.evidence : p.evidence.join("；")}`}</span>
              </li>
            )))}
          </ul>
        </> : null}
        {watch.length ? (
          <details className="review-watch">
            <summary>{`继续观察 ${watch.length} 条`}</summary>
            <ul>{watch.map((x, i) => <li key={i}>{x}</li>)}</ul>
          </details>
        ) : null}
      </div>
    </details>
  );
}

/** 头部四个数：本期，和上一段、系统前基线比（以前的复盘页面数据里没有 compare 时只有本期）。格子窄，笔数只在净盈亏那格写；
 * 净盈亏不和系统前比：那是全部历史的合计 */
function Numbers({ doc }: { doc: Review }) {
  const st = doc.stats || {}, prev = doc.compare?.previous, base = doc.compare?.baseline;
  const against = (show: (s: ReviewStats) => string) => [
    prev?.count ? `上一段 ${show(prev)}` : null,
    base?.count ? `系统前 ${show(base)}` : null,
  ].filter(Boolean).join(" · ") || null;
  const cells: [string, ReactNode, string | null][] = [
    [`净盈亏 · ${st.count ?? "—"} 笔`, <Pnl value={st.net} />, prev?.count ? `上一段 ${pnlText(prev.net)}（${prev.count} 笔）` : null],
    ["胜率", rate(st.win_rate_pct), against((s) => rate(s.win_rate_pct))],
    ["利润因子", profitFactor(st), against(profitFactor)],
    ["平均 R", <RMultiple value={st.avg_r} />, against((s) => (isNum(s.avg_r) ? num(s.avg_r) : "—"))],
  ];
  return (
    <div className="tiles quad review-numbers">
      {cells.map(([label, value, note]) => (
        <div key={label} className="tile">
          <div className="label">{label}</div>
          <div className="value">{value}</div>
          {note ? <div className="note">{note}</div> : null}
        </div>
      ))}
    </div>
  );
}

function ProblemCard({ rank, p, net, refs, tradesUrl }: {
  rank: number; p: string | ReviewPoint; net?: number; refs: NonNullable<Review["trade_refs"]>; tradesUrl: (label: string) => string;
}) {
  if (typeof p === "string") return <div className="review-point"><p className="m-0">{p}</p></div>;
  // 关联亏损占本期净亏多少：都是亏的才算；比净亏还多（别的交易是赚的）时条画满，数照写
  const share = isNum(p.impact) && isNum(net) && p.impact < 0 && net < 0 ? p.impact / net : null;
  return (
    <div className="review-point">
      <div className="review-point-head">
        <span className="rank">{rank}</span>
        <b>{p.title}</b>
        {isNum(p.impact) ? <Pnl value={p.impact} /> : null}
      </div>
      {share !== null ? (
        <div className="review-share">
          <span className="bar"><i style={{ width: `${Math.min(share, 1) * 100}%` }} /></span>
          <span className="muted small">{`占本期净亏 ${num(share * 100, 0)}%`}</span>
        </div>
      ) : null}
      {p.trades?.length ? (
        <div className="review-trades">
          {p.trades.map((label) => (
            <Link key={label} className="badge" to={tradesUrl(label)} title="看这段时间这个标的的交易">
              {label}{refs[label] ? <> <Pnl value={refs[label].pnl} />{refs[label].count > 1 ? ` · ${refs[label].count} 笔` : ""}</> : null}
            </Link>
          ))}
        </div>
      ) : null}
      {typeof p.evidence === "string"
        ? <p className="review-evidence">{p.evidence}</p>
        : <ul className="review-evidence">{p.evidence.map((e, i) => <li key={i}>{e}</li>)}</ul>}
    </div>
  );
}

const profitFactor = (s: ReviewStats) => (s.losses === 0 && s.wins ? "∞" : factor(s.profit_factor));

/** 以前的规则是一句话后面跟「检验：……」，拆成规则和检验 */
export function splitRule(text: string): { rule: string; check: string | null } {
  const at = text.search(/检验[:：]/);
  if (at < 0) return { rule: text, check: null };
  return { rule: text.slice(0, at).replace(/[。；;，,\s]+$/, ""), check: text.slice(at).replace(/^检验[:：]\s*/, "") };
}
