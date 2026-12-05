// 单笔页 /journal/trades/<编号>（docs/tradezella-replace.md 第 4.6 节）：左边数据，右边成交明细；顶上上一笔、下一笔。
// 数都是后端算好的；右边滑出的预览（trades.tsx）也用这里的状态。

import { Link } from "./router";
import { Delta } from "./ui";
import { isNum, num } from "./lib/numbers";
import { amount, Kv, money, Pnl, strategy } from "./bits";
import type { Trade } from "./types";

/** 这笔现在的盈亏：已平的是实际的，持仓中的是已实现加浮动 */
export const totalPnl = (t: Trade) => (t.open ? (t.realized ?? 0) + (t.unrealized ?? 0) : t.pnl ?? 0);

/** 盈、亏、平、持仓中 */
export function StatusBadge({ t }: { t: Trade }) {
  if (t.open) return <span className="badge open">持仓中</span>;
  const pnl = t.pnl ?? 0;
  return <span className={`badge ${pnl > 0 ? "good" : pnl < 0 ? "bad" : ""}`}>{pnl > 0 ? "盈" : pnl < 0 ? "亏" : "平"}</span>;
}

function Facts({ t, accountName }: { t: Trade; accountName: string }) {
  const share = t.measures?.share_pct;
  const link = t.assignment;
  return (
    <Kv rows={[
      ["方向", strategy(t)],
      ["账户", accountName],
      [t.asset === "option" ? "张数" : "股数", amount(t, t.quantity)],
      ...(t.open ? [["持仓数量", amount(t, t.open_quantity ?? 0)], ["现价", num(t.last)], ["浮动盈亏", <Pnl value={t.unrealized} />], ["已实现盈亏", <Pnl value={t.realized} />]] as [string, React.ReactNode][] : []),
      ["手续费", money(t.fees)],
      ["收益率", <Delta value={t.return_pct} />],
      ["占开仓时净值", <Delta value={t.nav_pct} digits={2} />],
      ["毛盈亏", <Pnl value={t.gross_pnl} />],
      ["成本", money(t.cost)],
      ["仓位占净值", isNum(share) ? `${num(share, 1)}%` : null],
      ["入场均价", num(t.avg_entry)],
      ["出场均价", num(t.avg_exit)],
      ["开仓日", t.entry_date],
      ["平仓日", t.exit_date ?? null],
      ["持仓天数", `${t.days} 天`],
      ["关联仓位", link ? <span>{`${link.kind}：${link.option_id ? `期权 ${link.option_id}` : `股票 ${link.stock_id}`}，两笔合计 `}
        <Pnl value={link.combined_pnl} />{link.open ? <span className="muted">（另一笔持仓中，按收盘估值）</span> : null}
      </span> : null],
    ]} />
  );
}

function Fills({ t }: { t: Trade }) {
  return <>
    <div className="table-wrap">
      <table className="tp-fills">
        <thead><tr><th>日期</th><th>方向</th><th className="r">数量</th><th className="r">价格</th></tr></thead>
        <tbody>
          {t.fills.map(([day, side, quantity, price], i) => (
            <tr key={i}>
              <td className="num">{day}</td>
              <td>{side === "buy" ? "买入" : "卖出"}</td>
              <td className="r num">{amount(t, quantity)}</td>
              <td className="r num">{num(price)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    {isNum(t.fees) && t.fees ? <p className="muted small">{`手续费合计 ${money(t.fees)}`}</p> : null}
  </>;
}

/** order 是列表里的先后（新的在前，筛选以内的）：上一笔是更早的那笔 */
export function TradePage({ id, byId, order, accountName, tabUrl }: {
  id: string; byId: Map<string, Trade>; order: Trade[]; accountName: string; tabUrl: (tab: string, focus?: string) => string;
}) {
  const t = byId.get(id);
  const back = <Link to={tabUrl("trades")} className="tp-back">← 交易记录</Link>;
  if (!t) return <div className="card"><p className="muted">交易记录中没有这笔交易</p>{back}</div>;
  const at = order.findIndex((x) => x.id === t.id);
  const older = at >= 0 ? order[at + 1] : undefined, newer = at > 0 ? order[at - 1] : undefined;
  const step = (other: Trade | undefined, text: string) => (other
    ? <Link to={tabUrl("trades", encodeURIComponent(other.id))} className="btn" title={other.label}>{text}</Link>
    : <button type="button" className="btn" disabled>{text}</button>);
  return (
    <div className="trade-page">
      <div className="tp-head">
        {back}
        <div className="tp-title">
          <h2>{t.label || t.symbol}</h2>
          <StatusBadge t={t} />
          <span className="muted">{strategy(t)}</span>
          <span className="tp-pnl"><Pnl value={totalPnl(t)} /></span>
        </div>
        <div className="tp-actions">
          {step(older, "上一笔")}
          {step(newer, "下一笔")}
        </div>
      </div>
      <section className="grid-2">
        <div className="card">
          <h3>数据</h3>
          <Facts t={t} accountName={accountName} />
        </div>
        <div className="card">
          <h3>成交明细</h3>
          <Fills t={t} />
        </div>
      </section>
    </div>
  );
}
