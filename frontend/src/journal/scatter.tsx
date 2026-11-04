// 散点图：任选两项。每笔交易一个点，赚的绿、亏的红；横轴、纵轴选什么记在地址里
// （sx、sy）。只是在过去这批交易上看形状，下面写 Spearman 秩相关和它的 95% 区间（按开仓那一周整块重抽，交易之间不独立）。
// 两项是随手选的，换着看几十对总会碰到区间不含 0 的，所以不下「有规律」的结论

import { useMemo } from "react";
import { isNum, num, signed } from "./lib/numbers";
import { moneyTick, pnlText, TradeReadout } from "./bits";
import { ScatterPlot } from "./charts";
import type { Trade } from "./types";

type Metric = { key: string; label: string; value: (t: Trade) => number | null | undefined; tick: (v: number) => string; zero?: boolean };

const pct = (v: number) => `${num(v, Math.abs(v) < 10 ? 1 : 0)}%`;
const plain = (v: number) => num(v, Math.abs(v) < 10 ? 1 : 0);

export const SCATTER_METRICS: Metric[] = [
  { key: "nav_pct", label: "盈亏占开仓时净值（%）", value: (t) => t.nav_pct, tick: pct },
  { key: "return_pct", label: "收益率（%）", value: (t) => t.return_pct, tick: pct },
  { key: "risk", label: "R（没写止损按 2ATR 单位）", value: (t) => (isNum(t.r) ? t.r : t.unit_r), tick: plain },
  { key: "days", label: "持仓天数", value: (t) => t.days, tick: plain },
  { key: "share_pct", label: "最大持仓占净值（%）", value: (t) => t.measures?.share_pct, tick: pct },
  { key: "size_ratio", label: "仓位倍数（相对之前 20 笔同类）", value: (t) => t.size_ratio, tick: plain },
  { key: "day_entries", label: "当天开仓笔数", value: (t) => t.day_entries, tick: plain },
  { key: "entry_move_pct", label: "入场时涨跌（%）", value: (t) => t.entry_move_pct, tick: pct },
  { key: "entry_gap_pct", label: "开盘跳空（%）", value: (t) => t.entry_gap_pct, tick: pct },
  { key: "entry_location", label: "入场位置（0 最低、1 最高）", value: (t) => t.entry_location, tick: plain },
  { key: "rel_volume", label: "入场当天的相对成交量（倍）", value: (t) => t.rel_volume, tick: plain, zero: false },
  { key: "rsi", label: "RSI(14)", value: (t) => t.rsi, tick: plain, zero: false },
  { key: "vs_ma50_atr", label: "离 MA50（几个 ATR）", value: (t) => t.vs_ma50_atr, tick: plain },
  { key: "from_high_pct", label: "离 52 周高点（%）", value: (t) => t.from_high_pct, tick: pct },
  { key: "atr_pct", label: "ATR 占股价（%）", value: (t) => t.atr_pct, tick: pct },
  { key: "vix", label: "入场时 VIX", value: (t) => t.vix, tick: plain, zero: false },
  { key: "beta", label: "Beta", value: (t) => t.beta, tick: plain },
  { key: "mae_pct", label: "最大浮亏 MAE（%）", value: (t) => t.mae_pct, tick: pct },
  { key: "mfe_pct", label: "最大浮盈 MFE（%）", value: (t) => t.mfe_pct, tick: pct },
  { key: "efficiency_pct", label: "出场效率（%）", value: (t) => t.efficiency_pct, tick: pct },
  { key: "giveback_pct", label: "回吐（占首日开仓价 %）", value: (t) => t.giveback_pct, tick: pct },
  { key: "early_atr", label: "走早（卖出后 5 天几个 ATR）", value: (t) => t.early_atr, tick: plain },
  { key: "after5", label: "卖出后 5 天走势（%）", value: (t) => t.after_pct?.["5"], tick: pct },
  { key: "previous_day_pnl", label: "开仓前一个交易日盈亏（美元）", value: (t) => t.previous_day_pnl, tick: moneyTick },
];
export const SCATTER_DEFAULT = { sx: "days", sy: "nav_pct" };
const BY_KEY = new Map(SCATTER_METRICS.map((m) => [m.key, m]));
const RUNS = 500;

/** 平均秩（同值取平均） */
function ranks(values: number[]): number[] {
  const order = values.map((v, i) => [v, i] as const).sort((a, b) => a[0] - b[0]);
  const out = new Array<number>(values.length);
  for (let i = 0; i < order.length;) {
    let j = i;
    while (j + 1 < order.length && order[j + 1][0] === order[i][0]) j++;
    for (let k = i; k <= j; k++) out[order[k][1]] = (i + j) / 2 + 1;
    i = j + 1;
  }
  return out;
}

export function spearman(xs: number[], ys: number[]): number | null {
  const n = xs.length;
  if (n < 3) return null;
  const rx = ranks(xs), ry = ranks(ys), mean = (n + 1) / 2;
  let sxy = 0, sxx = 0, syy = 0;
  for (let i = 0; i < n; i++) {
    const dx = rx[i] - mean, dy = ry[i] - mean;
    sxy += dx * dy;
    sxx += dx * dx;
    syy += dy * dy;
  }
  return sxx && syy ? sxy / Math.sqrt(sxx * syy) : null;
}

/** 固定种子的随机数（mulberry32），区间每次打开都一样 */
function random(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** 按组（开仓那一周）整块有放回地重抽，秩相关的 2.5%、97.5% 分位；不到 5 组时是 null */
export function spearmanInterval(points: { x: number; y: number; group: string }[], runs = RUNS): [number, number] | null {
  const groups = new Map<string, { x: number; y: number }[]>();
  for (const p of points) groups.set(p.group, [...(groups.get(p.group) ?? []), p]);
  const blocks = [...groups.values()];
  if (blocks.length < 5) return null;
  const next = random(20261024), found: number[] = [];
  for (let r = 0; r < runs; r++) {
    const xs: number[] = [], ys: number[] = [];
    for (let k = 0; k < blocks.length; k++) {
      for (const p of blocks[Math.floor(next() * blocks.length)]) {
        xs.push(p.x);
        ys.push(p.y);
      }
    }
    const rho = spearman(xs, ys);
    if (rho != null) found.push(rho);
  }
  if (found.length < runs / 2) return null;
  found.sort((a, b) => a - b);
  return [found[Math.floor(found.length * 0.025)], found[Math.min(found.length - 1, Math.floor(found.length * 0.975))]];
}

const mondayOf = (day: string) => {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7));
  return d.toISOString().slice(0, 10);
};

export function FreeScatter({ trades, sx, sy, onChange }: {
  trades: Trade[]; sx: string; sy: string; onChange: (patch: { sx?: string; sy?: string }) => void;
}) {
  const x = BY_KEY.get(sx) ?? BY_KEY.get(SCATTER_DEFAULT.sx)!, y = BY_KEY.get(sy) ?? BY_KEY.get(SCATTER_DEFAULT.sy)!;
  const found = useMemo(() => {
    const points = trades.map((t) => ({ x: x.value(t), y: y.value(t), group: mondayOf(t.entry_date) }))
      .filter((p): p is { x: number; y: number; group: string } => isNum(p.x) && isNum(p.y));
    return { n: points.length, rho: spearman(points.map((p) => p.x), points.map((p) => p.y)), interval: spearmanInterval(points) };
  }, [trades, x, y]);
  const select = (value: string, label: string, onPick: (key: string) => void) => (
    <select aria-label={label} value={value} onChange={(e) => onPick(e.target.value)}>
      {SCATTER_METRICS.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
    </select>
  );
  const [low, high] = found.interval ?? [null, null];
  const verdict = !isNum(low) || !isNum(high) ? "交易太少（不到 5 周），不给区间"
    : low <= 0 && high >= 0 ? "区间包含 0：这两项在这批交易里看不出单调关系"
    : `区间不含 0：这批交易里${low > 0 ? "一项大另一项也偏大" : "一项大另一项反而偏小"}`;
  return (
    <div className="card">
      <h3 style={{ marginBottom: 8 }}>散点图：任选两项</h3>
      <div className="controls-row">
        <span className="muted small">横轴</span>{select(x.key, "横轴", (key) => onChange({ sx: key }))}
        <span className="muted small">纵轴</span>{select(y.key, "纵轴", (key) => onChange({ sy: key }))}
        <button type="button" className="link-btn small" onClick={() => onChange({ sx: y.key, sy: x.key })}>对调</button>
      </div>
      <ScatterPlot trades={trades} x={x.value} y={y.value} xTick={x.tick} yTick={y.tick} zero={{ x: x.zero !== false, y: y.zero !== false }}
        label={`${y.label}对${x.label}的散点图`} describe={(t) => <>
          <TradeReadout t={t} />
          <span className="muted">{`${x.label} ${axisText(x, t)} · ${y.label} ${axisText(y, t)}`}</span>
        </>} />
      <p className="chart-note">
        {`${found.n} 笔两项都有。Spearman 秩相关 ${isNum(found.rho) ? signed(found.rho, 2, "") : "—"}`
          + (isNum(low) && isNum(high) ? `，95% 区间 ${signed(low, 2, "")} ~ ${signed(high, 2, "")}（按开仓那一周整块重抽）` : "")
          + `：${verdict}`}
      </p>
    </div>
  );
}

function axisText(m: Metric, t: Trade): string {
  const v = m.value(t);
  if (!isNum(v)) return "—";
  return m.key === "previous_day_pnl" ? pnlText(v) : m.tick(v);
}
