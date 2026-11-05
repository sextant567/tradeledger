// 指标走势（docs/tradezella-replace.md 第 4.4 节）：报表第一个页签。两张图，每张选几个指标（分组、能搜、最多叠三个）、按日周月切，下面一排是整段时间的数。
// 数都是后端 trend.py 算好的，要哪条取哪条；选了什么记在这个浏览器里。

import { useCallback, useMemo, useState } from "react";
import { MultiSelect } from "@mantine/core";
import { Info } from "../ui";
import { api, keepPreviousData, useQuery } from "./client";
import { useJournal } from "./context";
import { DEFAULT_FILTERS } from "./filters";
import { axisText, baseOption, type ChartColors, EChart } from "./lib/echart";
import { isNum, num } from "./lib/numbers";
import { factor, fmtR, money, moneyTick } from "./bits";
import type { Filters, Inf, TrendMetric } from "./types";

const STORE = "tradeledger.journal.trend";
const PERIODS: [string, string][] = [["day", "日"], ["week", "周"], ["month", "月"]];
const MAX_METRICS = 3;
const COLORS = ["--series-1", "--series-2", "--series-3"];
type Chosen = { keys: string[]; period: string };
const DEFAULTS: Chosen[] = [{ keys: ["cum_pnl"], period: "day" }, { keys: ["net_pnl", "win_rate"], period: "week" }];

function load(): Chosen[] {
  try {
    const saved = JSON.parse(localStorage.getItem(STORE) ?? "null");
    return Array.isArray(saved) && saved.length === 2 ? saved : DEFAULTS;
  } catch {
    return DEFAULTS;
  }
}

const show = (unit: TrendMetric["unit"], x: Inf | undefined): string => {
  if (x === "inf") return factor(x);
  if (!isNum(x)) return "—";
  if (unit === "money") return money(x);
  if (unit === "pct") return `${num(x, 2)}%`;
  if (unit === "r") return fmtR(x);
  if (unit === "days") return `${num(x, 1)} 天`;
  return num(x, unit === "count" && x % 1 === 0 ? 0 : 2);
};
const tick = (unit: TrendMetric["unit"], v: number): string => {
  if (unit === "money") return moneyTick(v);
  if (unit === "pct") return `${num(v, Math.abs(v) < 10 && v % 1 ? 1 : 0)}%`;
  if (unit === "r") return `${num(v, v % 1 ? 1 : 0)}R`;
  return num(v, v % 1 ? 1 : 0);
};
const shortLabel = (period: string, label: string) => (period === "month" ? label : label.slice(5));

function TrendCard({ chosen, onChange, filters }: { chosen: Chosen; onChange: (next: Chosen) => void; filters: Filters }) {
  const { account } = useJournal();
  const query = useMemo(() => {
    const changed = (Object.keys(DEFAULT_FILTERS) as (keyof Filters)[]).filter((k) => filters[k] !== DEFAULT_FILTERS[k]).map((k) => [k, filters[k]]);
    return { ...Object.fromEntries(changed), period: chosen.period, keys: chosen.keys.join(",") };
  }, [filters, chosen]);
  const got = useQuery({ queryKey: ["journal-trend", account, query], queryFn: () => api.journalTrend(account, query), placeholderData: keepPreviousData });
  const data = got.data;
  const metrics = useMemo(() => (data ? chosen.keys.map((k) => data.catalog.find((m) => m.key === k)).filter((m): m is TrendMetric => !!m) : []), [data, chosen.keys]);
  const groups = useMemo(() => {
    const out: { group: string; items: { value: string; label: string }[] }[] = [];
    for (const m of data?.catalog ?? []) {
      let g = out.find((x) => x.group === m.group);
      if (!g) out.push(g = { group: m.group, items: [] });
      g.items.push({ value: m.key, label: m.name });
    }
    return out;
  }, [data?.catalog]);
  const shown = useMemo(() => metrics.filter((m) => data?.series[m.key]), [metrics, data]);
  const signature = JSON.stringify([data?.labels, shown.map((m) => [m.key, data?.series[m.key]]), data?.period]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const build = useCallback((c: ChartColors) => {
    if (!data) return {};
    const units = [...new Set(shown.map((m) => m.unit))];
    const alone = shown.length === 1;
    return {
      ...baseOption(c),
      grid: { left: 6, right: 6, top: 14, bottom: 2, containLabel: true },
      tooltip: {
        trigger: "axis", confine: true, backgroundColor: c.surface, borderColor: c.grid, textStyle: { color: c.text, fontSize: 12 },
        formatter: (ps: { dataIndex: number }[]) => {
          const i = ps[0]?.dataIndex ?? 0;
          return [`<b>${data.labels[i]}</b>`, ...shown.map((m) => `${m.name} ${show(m.unit, data.series[m.key][i])}`)].join("<br/>");
        },
      },
      xAxis: { type: "category", data: data.labels, axisLine: { lineStyle: { color: c.grid } }, axisTick: { show: false },
        axisLabel: { ...axisText(c), hideOverlap: true, formatter: (l: string) => shortLabel(data.period, l) } },
      // 第一种单位在左边，第二种在右边；第三种不画轴，读数在悬停里
      yAxis: units.map((u, i) => ({ type: "value", position: i === 1 ? "right" : "left", show: i < 2,
        axisLabel: { ...axisText(c), formatter: (v: number) => tick(u, v) }, splitLine: { show: i === 0, lineStyle: { color: c.grid } } })),
      series: shown.map((m, i) => {
        const color = c.v(COLORS[i]);
        const values = data.series[m.key];
        const yAxisIndex = units.indexOf(m.unit);
        return m.kind === "bar"
          ? { type: "bar", name: m.name, yAxisIndex, barMaxWidth: 26, data: values,
            itemStyle: { color: alone && m.unit === "money" ? (p: { value: number }) => (p.value >= 0 ? c.up : c.down) : color, borderRadius: 2 } }
          : { type: "line", name: m.name, yAxisIndex, data: values, connectNulls: true, showSymbol: data.labels.length <= 40, symbolSize: 5, lineStyle: { width: 2, color }, itemStyle: { color } };
      }),
    };
  }, [signature]);
  return (
    <div className="card trend-card">
      <div className="trend-controls">
        <MultiSelect size="xs" searchable data={groups} value={chosen.keys} maxValues={MAX_METRICS} aria-label="图上的指标" comboboxProps={{ withinPortal: true }}
          onChange={(keys) => { if (keys.length) onChange({ ...chosen, keys }); }} />
        <div className="seg" role="group" aria-label="按什么分段">
          {PERIODS.map(([key, text]) => <button key={key} type="button" aria-pressed={chosen.period === key} onClick={() => onChange({ ...chosen, period: key })}>{text}</button>)}
        </div>
      </div>
      {got.error ? <p className="error small">{got.error.message}</p> : null}
      {!data ? <p className="muted">加载中…</p> : !data.labels.length ? <p className="muted">这段时间没有这些指标的数</p>
        : <EChart build={build} height={280} label={shown.map((m) => m.name).join("、")} />}
      {data ? (
        <dl className="trend-totals">
          {shown.map((m) => <div key={m.key}><dt>{m.name}</dt><dd className="num">{show(m.unit, data.totals[m.key])}</dd></div>)}
        </dl>
      ) : null}
    </div>
  );
}

export function TrendTab({ filters }: { filters: Filters }) {
  const [chosen, setChosen] = useState<Chosen[]>(load);
  const update = (at: number, next: Chosen) => {
    const all = chosen.map((c, i) => (i === at ? next : c));
    setChosen(all);
    try {
      localStorage.setItem(STORE, JSON.stringify(all));
    } catch {
      /* 存不了下次回到默认的指标 */
    }
  };
  return (
    <section>
      <h2 className="trend-title">
        <span>指标走势<Info>
          交易的数按平仓日归到那一段，跟着筛选。回撤、净值、夏普、索提诺是整个账户按市值逐日算的，只跟时间范围，取那一段最后一天的值。累计、最长连胜连亏、最大回撤、平均回撤、夏普、索提诺是到这一段为止的；夏普、索提诺不满 20 个交易日不算。下面一排是整段时间当成一段算的数。
        </Info></span>
      </h2>
      <div className="trend-grid">
        {chosen.map((c, i) => <TrendCard key={i} chosen={c} onChange={(next) => update(i, next)} filters={filters} />)}
      </div>
    </section>
  );
}
