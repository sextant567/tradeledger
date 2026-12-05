// 顶栏的期间和筛选弹层（docs/tradezella-replace.md 第 4.2 节）。筛选存在地址里，点「应用」才生效，后端按它现算；已选的在下面列成可以关掉的小标签。

import { type ReactNode, useState } from "react";
import { NumberInput, Popover, Select } from "@mantine/core";
import type { Filters, TradeStats } from "./types";
import { Period, periodRange } from "../period";
import { todayBJ } from "../fmt";

export const DEFAULT_FILTERS: Filters = {
  range: "all", start: "", end: "", asset: "", direction: "", symbol: "", status: "", outcome: "", hold_min: "", hold_max: "",
};
const ASSET: [string, string][] = [["", "全部"], ["stock", "股票"], ["option", "期权"]];
const DIRECTION: [string, string][] = [["", "全部"], ["long", "买入开仓"], ["short", "卖出开仓"]];
const STATUS: [string, string][] = [["", "全部"], ["closed", "已平仓"], ["open", "持仓中"]];
const OUTCOME: [string, string][] = [["", "全部"], ["win", "盈利"], ["loss", "亏损"], ["flat", "持平"]];
const HOLD: [keyof Filters, keyof Filters, string] = ["hold_min", "hold_max", "持仓天数"];

const label = (options: [string, string][], value: string) => options.find(([v]) => v === value)?.[1] ?? value;

/** 期间：全站同一个选择器（period.tsx，docs/ui.md 第 8.2 节），交易日志自己记、默认全部。
 *  后端认的是 range（all、ytd、7、30、90、custom）加 start、end：本月、上月、近 12 个月、往年都换成 custom 的起止 */
const RANGE_KEY: Record<string, string> = { all: "all", ytd: "ytd", "7": "7d", "30": "30d", "90": "90d" };
export function RangePeriod({ filters, stats, onFilters }: { filters: Filters; stats?: TradeStats; onFilters: (f: Filters) => void }) {
  const value = filters.range === "custom" ? `${filters.start}~${filters.end}` : RANGE_KEY[filters.range] ?? "all";
  const today = todayBJ();
  const choose = (k: string) => {
    const back = Object.entries(RANGE_KEY).find(([, v]) => v === k)?.[0];
    if (back) return onFilters({ ...filters, range: back, start: "", end: "" });
    const [start, end] = periodRange(k, today);
    onFilters({ ...filters, range: "custom", start, end });
  };
  const first = stats?.first ? stats.first.slice(0, 4) : today.slice(0, 4);
  const years: string[] = [];
  for (let y = Number(today.slice(0, 4)) - 1; y >= Number(first); y--) years.push(String(y));
  return <Period value={value} onChange={choose} years={years} max={stats?.end ?? today} />;
}

/** 筛选了几项（期间不算，它有自己的选择器） */
export function activeFilters(f: Filters, clear: (keys: (keyof Filters)[]) => Filters): { key: string; text: string; next: Filters }[] {
  const out: { key: string; text: string; next: Filters }[] = [];
  const add = (keys: (keyof Filters)[], text: string) => out.push({ key: keys.join(), text, next: clear(keys) });
  if (f.asset) add(["asset"], label(ASSET, f.asset));
  if (f.direction) add(["direction"], label(DIRECTION, f.direction));
  if (f.symbol) add(["symbol"], f.symbol);
  if (f.status) add(["status"], label(STATUS, f.status));
  if (f.outcome) add(["outcome"], label(OUTCOME, f.outcome));
  const [low, high, name] = HOLD;
  if (f[low] || f[high]) add([low, high], `${name} ${f[low] || "…"} ~ ${f[high] || "…"}`);
  return out;
}

function Pair({ draft, set, pair }: { draft: Filters; set: (p: Partial<Filters>) => void; pair: [keyof Filters, keyof Filters, string] }) {
  const [low, high, name] = pair;
  const field = (key: keyof Filters, placeholder: string) => (
    <NumberInput size="xs" hideControls placeholder={placeholder} aria-label={`${name}${placeholder}`} value={draft[key]} allowNegative={false}
      onChange={(v) => set({ [key]: v === "" ? "" : String(v) })} />
  );
  return (
    <div className="j-field">
      <span className="j-field-name">{name}</span>
      <div className="j-pair">{field(low, "最小")}<span className="muted">~</span>{field(high, "最大")}</div>
    </div>
  );
}

export function Segment({ name, value, options, onChange }: { name: string; value: string; options: [string, string][]; onChange: (v: string) => void }) {
  return (
    <div className="j-field">
      <span className="j-field-name">{name}</span>
      <div className="seg" role="group" aria-label={name}>
        {options.map(([v, text]) => <button key={v} type="button" aria-pressed={value === v} onClick={() => onChange(v)}>{text}</button>)}
      </div>
    </div>
  );
}

/** 筛选按钮和弹层（股票、期货共用）：几项排两列，打开时从现在的筛选起草，点「应用」才生效；cleared 是点「清空」以后的草稿 */
export function FilterPop<T extends object>({ value, count, cleared, onApply, children }: {
  value: T; count: number; cleared: (draft: T) => T; onApply: (next: T) => void;
  children: (draft: T, set: (patch: Partial<T>) => void) => ReactNode;
}) {
  const [opened, setOpened] = useState(false);
  const [draft, setDraft] = useState(value);
  const set = (patch: Partial<T>) => setDraft((d) => ({ ...d, ...patch }));
  return (
    <Popover opened={opened} onChange={setOpened} position="bottom-end" shadow="md" withinPortal width="min(480px, calc(100vw - 24px))" trapFocus={false}>
      <Popover.Target>
        <button type="button" className={"btn j-drop" + (count ? " on" : "")} aria-expanded={opened}
          onClick={() => { if (!opened) setDraft(value); setOpened(!opened); }}>{count ? `筛选 · ${count}` : "筛选"}</button>
      </Popover.Target>
      <Popover.Dropdown className="j-pop">
        <div className="j-filter-body">{children(draft, set)}</div>
        <div className="j-filter-foot">
          <button type="button" className="btn" onClick={() => setDraft(cleared(draft))}>清空</button>
          <span className="j-filter-gap" />
          <button type="button" className="btn" onClick={() => setOpened(false)}>取消</button>
          <button type="button" className="btn primary" onClick={() => { onApply(draft); setOpened(false); }}>应用</button>
        </div>
      </Popover.Dropdown>
    </Popover>
  );
}

/** 股票的筛选 */
export function FilterButton({ filters, stats, onFilters }: { filters: Filters; stats?: TradeStats; onFilters: (f: Filters) => void }) {
  return (
    <FilterPop value={filters} count={activeFilters(filters, () => filters).length} onApply={onFilters}
      cleared={(d) => ({ ...DEFAULT_FILTERS, range: d.range, start: d.start, end: d.end })}>
      {(draft, set) => <>
        <Segment name="品种" value={draft.asset} options={ASSET} onChange={(asset) => set({ asset })} />
        <Segment name="开仓方向" value={draft.direction} options={DIRECTION} onChange={(direction) => set({ direction })} />
        <Segment name="状态" value={draft.status} options={STATUS} onChange={(status) => set({ status })} />
        <Segment name="盈亏" value={draft.outcome} options={OUTCOME} onChange={(outcome) => set({ outcome })} />
        <div className="j-field">
          <span className="j-field-name">标的</span>
          <Select size="xs" searchable clearable comboboxProps={{ withinPortal: false }} placeholder="全部" data={stats?.underlyings ?? []} value={draft.symbol || null}
            onChange={(v) => set({ symbol: v ?? "" })} aria-label="标的" />
        </div>
        <Pair draft={draft} set={set} pair={HOLD} />
      </>}
    </FilterPop>
  );
}

/** 已选的筛选排成一行小标签，点一个去掉这一项，「全部清除」去掉全部（期间不在这里，它有自己的选择器） */
export function ChipRow({ items, onClearAll }: { items: { key: string; text: string; clear: () => void }[]; onClearAll: () => void }) {
  if (!items.length) return null;
  return (
    <div className="j-chips">
      {items.map((item) => (
        <button key={item.key} type="button" className="j-chip" title="清除此项" onClick={item.clear}>{item.text}<span aria-hidden> ×</span></button>
      ))}
      <button type="button" className="j-chip-clear" onClick={onClearAll}>全部清除</button>
    </div>
  );
}

/** 股票已选的筛选 */
export function FilterChips({ filters, onFilters }: { filters: Filters; onFilters: (f: Filters) => void }) {
  const items = activeFilters(filters, (keys) => ({ ...filters, ...Object.fromEntries(keys.map((k) => [k, DEFAULT_FILTERS[k]])) }));
  return <ChipRow items={items.map(({ key, text, next }) => ({ key, text, clear: () => onFilters(next) }))}
    onClearAll={() => onFilters({ ...DEFAULT_FILTERS, range: filters.range, start: filters.start, end: filters.end })} />;
}
