// 顶栏的时间范围和筛选弹层（docs/tradezella-replace.md 第 4.2 节）。筛选存在地址里，点「应用」才生效，后端按它现算；已选的在下面列成可以关掉的小标签。

import { useEffect, useState } from "react";
import { Chip, Group, MultiSelect, NumberInput, Popover, Select } from "@mantine/core";
import { DatePicker } from "@mantine/dates";
import type { Filters, TradeStats } from "./types";
import { Period, periodRange } from "../period";
import { todayBJ } from "../fmt";

export const DEFAULT_FILTERS: Filters = {
  range: "all", start: "", end: "", asset: "", direction: "", symbol: "", horizon: "", status: "", outcome: "", weekdays: "", months: "",
  hold_min: "", hold_max: "", entry_min: "", entry_max: "", exit_min: "", exit_max: "", amount_min: "", amount_max: "", qty_min: "", qty_max: "",
  r_min: "", r_max: "", setups: "", mistakes: "", emotions: "", marks: "", reviewed: "", rating_min: "", rating_max: "",
};
const RANGES: [string, string][] = [["all", "全部时间"], ["ytd", "今年"], ["90", "近 90 天"], ["30", "近 30 天"], ["7", "近 7 天"]];
const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const ASSET: [string, string][] = [["", "全部"], ["stock", "股票"], ["option", "期权"]];
const DIRECTION: [string, string][] = [["", "全部"], ["long", "买入开仓"], ["short", "卖出开仓"]];
const HORIZON: [string, string][] = [["", "全部"], ["intraday", "日内平仓"], ["overnight", "隔夜"]];
const STATUS: [string, string][] = [["", "全部"], ["closed", "已平仓"], ["open", "持仓中"]];
const OUTCOME: [string, string][] = [["", "全部"], ["win", "盈利"], ["loss", "亏损"], ["flat", "持平"]];
const REVIEWED: [string, string][] = [["", "全部"], ["yes", "已复盘"], ["no", "未复盘"]];
// 一对数：键、名字、单位
const PAIRS: [keyof Filters, keyof Filters, string][] = [
  ["entry_min", "entry_max", "入场均价"], ["exit_min", "exit_max", "出场均价"], ["amount_min", "amount_max", "开仓金额"],
  ["qty_min", "qty_max", "数量"], ["r_min", "r_max", "R（已设止损）"], ["rating_min", "rating_max", "评分（已评分）"],
];
const HOLD: [keyof Filters, keyof Filters, string] = ["hold_min", "hold_max", "持仓天数"];
const GROUPS: [string, string][] = [["common", "常用"], ["time", "时间"], ["setup", "策略"], ["mark", "标记"]];

const label = (options: [string, string][], value: string) => options.find(([v]) => v === value)?.[1] ?? value;
const list = (x: string, sep: string) => (x ? x.split(sep) : []);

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

/** 时间范围按钮：几个常用的，或者在日历上选一段 */
export function RangeButton({ filters, stats, onFilters }: { filters: Filters; stats?: TradeStats; onFilters: (f: Filters) => void }) {
  const [opened, setOpened] = useState(false);
  const [picked, setPicked] = useState<[string | null, string | null]>([filters.start || null, filters.end || null]);
  useEffect(() => setPicked([filters.start || null, filters.end || null]), [filters.start, filters.end]);
  const text = filters.range === "custom" ? `${filters.start || "最早"} – ${filters.end || "最新"}` : label(RANGES, filters.range);
  return (
    <Popover opened={opened} onChange={setOpened} position="bottom-end" shadow="md" withinPortal>
      <Popover.Target>
        <button type="button" className="btn j-drop" aria-expanded={opened} onClick={() => setOpened((o) => !o)}>{text}</button>
      </Popover.Target>
      <Popover.Dropdown className="j-pop">
        <div className="j-range">
          <div className="j-range-list">
            {RANGES.map(([value, name]) => (
              <button key={value} type="button" className="j-pop-item" aria-pressed={filters.range === value}
                onClick={() => { onFilters({ ...filters, range: value, start: "", end: "" }); setOpened(false); }}>{name}</button>
            ))}
          </div>
          <DatePicker type="range" size="xs" locale="zh-cn" value={picked} defaultDate={stats?.end} maxDate={stats?.end}
            onChange={(value) => {
              const next = value as [string | null, string | null];
              setPicked(next);
              if (next[0] && next[1]) {
                onFilters({ ...filters, range: "custom", start: next[0], end: next[1] });
                setOpened(false);
              }
            }} />
        </div>
      </Popover.Dropdown>
    </Popover>
  );
}

/** 筛选了几项（时间范围不算，它有自己的按钮） */
export function activeFilters(f: Filters, clear: (keys: (keyof Filters)[]) => Filters): { key: string; text: string; next: Filters }[] {
  const out: { key: string; text: string; next: Filters }[] = [];
  const add = (keys: (keyof Filters)[], text: string) => out.push({ key: keys.join(), text, next: clear(keys) });
  if (f.asset) add(["asset"], label(ASSET, f.asset));
  if (f.direction) add(["direction"], label(DIRECTION, f.direction));
  if (f.symbol) add(["symbol"], f.symbol);
  if (f.horizon) add(["horizon"], label(HORIZON, f.horizon));
  if (f.status) add(["status"], label(STATUS, f.status));
  if (f.outcome) add(["outcome"], label(OUTCOME, f.outcome));
  if (f.reviewed) add(["reviewed"], label(REVIEWED, f.reviewed));
  if (f.weekdays) add(["weekdays"], list(f.weekdays, ",").map((d) => WEEKDAYS[Number(d)]).join("、"));
  if (f.months) add(["months"], `${list(f.months, ",").join("、")} 月`);
  for (const [low, high, name] of [HOLD, ...PAIRS]) {
    if (f[low] || f[high]) add([low, high], `${name} ${f[low] || "…"} ~ ${f[high] || "…"}`);
  }
  if (f.setups) add(["setups"], `策略：${list(f.setups, "|").join("、")}`);
  if (f.mistakes) add(["mistakes"], `错误：${list(f.mistakes, "|").join("、")}`);
  if (f.emotions) add(["emotions"], `情绪：${list(f.emotions, "|").join("、")}`);
  if (f.marks) add(["marks"], `标记：${list(f.marks, "|").join("、")}`);
  return out;
}

function Pair({ draft, set, pair }: { draft: Filters; set: (p: Partial<Filters>) => void; pair: [keyof Filters, keyof Filters, string] }) {
  const [low, high, name] = pair;
  const field = (key: keyof Filters, placeholder: string) => (
    <NumberInput size="xs" hideControls placeholder={placeholder} aria-label={`${name}${placeholder}`} value={draft[key]} allowNegative={key.startsWith("r_")}
      onChange={(v) => set({ [key]: v === "" ? "" : String(v) })} />
  );
  return (
    <div className="j-field">
      <span className="j-field-name">{name}</span>
      <div className="j-pair">{field(low, "最小")}<span className="muted">~</span>{field(high, "最大")}</div>
    </div>
  );
}

function Segment({ name, value, options, onChange }: { name: string; value: string; options: [string, string][]; onChange: (v: string) => void }) {
  return (
    <div className="j-field">
      <span className="j-field-name">{name}</span>
      <div className="seg" role="group" aria-label={name}>
        {options.map(([v, text]) => <button key={v} type="button" aria-pressed={value === v} onClick={() => onChange(v)}>{text}</button>)}
      </div>
    </div>
  );
}

function Multi({ name, options, value, sep, empty, onChange }: { name: string; options: string[]; value: string; sep: string; empty: string; onChange: (v: string) => void }) {
  if (!options.length) return <div className="j-field"><span className="j-field-name">{name}</span><span className="muted small">{empty}</span></div>;
  return (
    <div className="j-field">
      <span className="j-field-name">{name}</span>
      <MultiSelect size="xs" searchable clearable comboboxProps={{ withinPortal: false }} data={options} value={list(value, sep)} onChange={(v) => onChange(v.join(sep))} aria-label={name} />
    </div>
  );
}

/** 筛选按钮和弹层：左边分组，右边这一组的几项，点「应用」才生效 */
export function FilterButton({ filters, stats, onFilters }: { filters: Filters; stats?: TradeStats; onFilters: (f: Filters) => void }) {
  const [opened, setOpened] = useState(false);
  const [group, setGroup] = useState("common");
  const [draft, setDraft] = useState(filters);
  useEffect(() => { if (opened) setDraft(filters); }, [opened, filters]);
  const set = (patch: Partial<Filters>) => setDraft((d) => ({ ...d, ...patch }));
  const count = activeFilters(filters, () => filters).length;
  const reset = { ...DEFAULT_FILTERS, range: draft.range, start: draft.start, end: draft.end };
  const options = stats?.options;
  return (
    <Popover opened={opened} onChange={setOpened} position="bottom-end" shadow="md" withinPortal width="min(620px, calc(100vw - 24px))" trapFocus={false}>
      <Popover.Target>
        <button type="button" className={"btn j-drop" + (count ? " on" : "")} aria-expanded={opened} onClick={() => setOpened((o) => !o)}>{count ? `筛选 · ${count}` : "筛选"}</button>
      </Popover.Target>
      <Popover.Dropdown className="j-pop">
        <div className="j-filter">
          <nav className="j-filter-groups" aria-label="筛选的分组">
            {GROUPS.map(([key, name]) => <button key={key} type="button" className="j-pop-item" aria-pressed={group === key} onClick={() => setGroup(key)}>{name}</button>)}
          </nav>
          <div className="j-filter-body">
            {group === "common" ? <>
              <Segment name="品种" value={draft.asset} options={ASSET} onChange={(asset) => set({ asset })} />
              <Segment name="开仓方向" value={draft.direction} options={DIRECTION} onChange={(direction) => set({ direction })} />
              <Segment name="持有周期" value={draft.horizon} options={HORIZON} onChange={(horizon) => set({ horizon })} />
              <Segment name="状态" value={draft.status} options={STATUS} onChange={(status) => set({ status })} />
              <Segment name="盈亏" value={draft.outcome} options={OUTCOME} onChange={(outcome) => set({ outcome })} />
              <Segment name="复盘" value={draft.reviewed} options={REVIEWED} onChange={(reviewed) => set({ reviewed })} />
              <div className="j-field">
                <span className="j-field-name">标的</span>
                <Select size="xs" searchable clearable comboboxProps={{ withinPortal: false }} placeholder="全部" data={stats?.underlyings ?? []} value={draft.symbol || null}
                  onChange={(v) => set({ symbol: v ?? "" })} aria-label="标的" />
              </div>
              {PAIRS.map((pair) => <Pair key={pair[2]} draft={draft} set={set} pair={pair} />)}
            </> : null}
            {group === "time" ? <>
              <div className="j-field wide">
                <span className="j-field-name">星期（按平仓日）</span>
                <Chip.Group multiple value={list(draft.weekdays, ",")} onChange={(v) => set({ weekdays: [...v].sort().join(",") })}>
                  <Group gap={6}>{WEEKDAYS.map((d, i) => <Chip key={d} size="xs" value={String(i)}>{d}</Chip>)}</Group>
                </Chip.Group>
              </div>
              <div className="j-field wide">
                <span className="j-field-name">月份（按平仓日）</span>
                <Chip.Group multiple value={list(draft.months, ",")} onChange={(v) => set({ months: [...v].sort((a, b) => Number(a) - Number(b)).join(",") })}>
                  <Group gap={6}>{Array.from({ length: 12 }, (_, i) => <Chip key={i} size="xs" value={String(i + 1)}>{`${i + 1} 月`}</Chip>)}</Group>
                </Chip.Group>
              </div>
              <Pair draft={draft} set={set} pair={HOLD} />
            </> : null}
            {group === "setup" ? (
              <Multi name="策略" options={options?.setups ?? []} value={draft.setups} sep="|" empty="暂无策略" onChange={(setups) => set({ setups })} />
            ) : null}
            {group === "mark" ? <>
              <Multi name="自动标记" options={options?.marks ?? []} value={draft.marks} sep="|" empty="重算后才有" onChange={(marks) => set({ marks })} />
              <Multi name="笔记中的错误" options={options?.mistakes ?? []} value={draft.mistakes} sep="|" empty="笔记中暂无错误" onChange={(mistakes) => set({ mistakes })} />
              <Multi name="情绪" options={options?.emotions ?? []} value={draft.emotions} sep="|" empty="笔记中暂无情绪" onChange={(emotions) => set({ emotions })} />
            </> : null}
          </div>
        </div>
        <div className="j-filter-foot">
          <button type="button" className="btn" onClick={() => setDraft(reset)}>清空</button>
          <span className="j-filter-gap" />
          <button type="button" className="btn" onClick={() => setOpened(false)}>取消</button>
          <button type="button" className="btn primary" onClick={() => { onFilters(draft); setOpened(false); }}>应用</button>
        </div>
      </Popover.Dropdown>
    </Popover>
  );
}

/** 已选的筛选，点叉去掉这一项 */
export function FilterChips({ filters, onFilters }: { filters: Filters; onFilters: (f: Filters) => void }) {
  const items = activeFilters(filters, (keys) => ({ ...filters, ...Object.fromEntries(keys.map((k) => [k, DEFAULT_FILTERS[k]])) }));
  if (!items.length) return null;
  return (
    <div className="j-chips">
      {items.map((item) => (
        <button key={item.key} type="button" className="j-chip" title="清除此项" onClick={() => onFilters(item.next)}>{item.text}<span aria-hidden> ×</span></button>
      ))}
      <button type="button" className="j-chip-clear" onClick={() => onFilters({ ...DEFAULT_FILTERS, range: filters.range, start: filters.start, end: filters.end })}>全部清除</button>
    </div>
  );
}
