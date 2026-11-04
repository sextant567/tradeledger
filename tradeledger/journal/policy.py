"""账户规矩：能承受多大的风险、到了怎么办。交易标签 v2 的线都取这里。第一版不做账户规矩的页面，全部用默认值
（Policy() 的各字段）；回撤按扣掉出入金的净值指数算（account.py 的时间加权收益），存取钱不算回撤。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import NamedTuple

from . import trading_calendar
from .util import num

REARM_SESSIONS = 5  # 带天数的回撤规则：回到线以内连续这么多个交易日这一轮才算完，不满就又碰线的算同一轮，不重新停


# 回撤规则的动作：下单前检查的账户闸门按它定这笔的股数系数（grades.account_gate），不再在 action 的文字里找「停」「减半」
DRAWDOWN_KINDS = {"halve_new": "新开仓减半", "stop_new": "停止新开仓", "reduce": "停止新开仓并减现有仓", "note": "只提醒"}
NEW_FACTOR = {"halve_new": 0.5, "stop_new": 0.0, "reduce": 0.0, "note": 1.0}  # 新开仓按平时的几成


class DrawdownRule(NamedTuple):
    """一条回撤规则：回撤到 at% 时按 kind（DRAWDOWN_KINDS）做，action 是写给自己看的那句话。factor 是新开仓的股数系数
    （空着按 kind 的默认，减半是 0.5）；kind 是 reduce 时 factor 另指现有的主动仓减到几成。days 空着是够线就一直按它、
    回到线以内就不按；填了是碰线那天收盘以后的下一个交易日起按它走 days 个交易日（中途回撤变浅也走满），到期以后这一轮
    改按回撤还够得着的下一条（drawdown_view）。"""
    at: float
    action: str
    days: int | None = None
    kind: str = "note"
    factor: float | None = None

    @property
    def new_factor(self) -> float:
        """新开仓按平时的几成：停止新开仓、减现有仓是 0，减半是 factor（默认 0.5），只提醒是 1。"""
        if self.kind == "halve_new" and self.factor is not None:
            return self.factor
        return NEW_FACTOR.get(self.kind, 1.0)


@dataclass(frozen=True)
class Policy:
    goal: str = "主动仓长期跑赢基准，账户回撤不超过 20%"
    wealth_share_pct: float = 0.0
    core: tuple[str, ...] = ("VOO", "SGOV")
    active_max_pct: float = 60.0
    benchmark: dict[str, float] = field(default_factory=lambda: {"SPY": 0.5, "SMH": 0.5})
    limits: dict[str, float] = field(default_factory=lambda: {
        "single_name_pct": 25.0, "theme_pct": 40.0, "beta_net": 1.3, "short_put_pct": 50.0, "leveraged_pct": 10.0,
        "earnings_pct": 30.0})
    drawdown: tuple[DrawdownRule, ...] = (DrawdownRule(10.0, "新开仓的仓位减半", kind="halve_new"),
                                          DrawdownRule(15.0, "停止新开仓，只管现有持仓", 10, kind="stop_new"))
    below_ma10m: float = 0.5
    below_ma200: float = 0.75
    # 单笔开仓风险（到止损亏掉净值的百分之几）：超过 trade_risk_pct 算违规，trade_risk_target_pct 以内是目标；总风险
    # （所有持仓到止损 + 这笔）上限 heat_pct。Elder 的 2% / 6%，交易标签 v2 和下单前检查同一套数
    trade_risk_pct: float = 2.0
    trade_risk_target_pct: float = 1.0
    heat_pct: float = 6.0
    # 账户和主动仓同时和这几组基准比（代码 → 权重，每组加起来是 1），benchmark 是主动仓的主基准
    comparisons: tuple[dict[str, float], ...] = (
        {"SPY": 1.0}, {"QQQ": 1.0}, {"SMH": 1.0}, {"SPY": 0.5, "QQQ": 0.5}, {"SPY": 0.5, "SMH": 0.5})

    @property
    def benchmark_text(self) -> str:
        return mix_text(self.benchmark)


def mix_text(weights: dict[str, float]) -> str:
    """一组基准的名字：只有一只的写代码（SPY），几只的写 SPY 50% + SMH 50%。"""
    if len(weights) == 1:
        return next(iter(weights))
    return " + ".join(f"{s} {w * 100:g}%" for s, w in weights.items())


def drawdown_view(series: list[list], rules: tuple[DrawdownRule, ...], today: date) -> dict | None:
    """净值指数（account_view 的 series 第 7 列，扣掉出入金的时间加权收益）离历史最高点多远，现在按哪条回撤规则。

    不带天数的规则：回撤够线就按它，回到线以内就不按。带天数的按轮算：这一轮第一次碰线的那天是触发日，下一个交易日算
    第 1 天，走满天数（中途回撤变浅也走满）；到期以后这一轮不再按它（spent），改按回撤还够得着的下一条；回到线以内连续
    REARM_SESSIONS 个交易日这一轮才算完，之后再碰线是新的一轮。天数按 today 数（交易日志晚几天导入照样往下数）。
    rule 是现在按的那条（在按的里面线最深的），rules 是每条的状态，next 是再往下会碰到的线（这一轮停过的不算）。"""
    points = [(row[0], row[6]) for row in series or [] if len(row) > 6 and row[6]]
    if not points:
        return None
    depths = []  # (日期, 离当时的最高点回撤了百分之几)
    peak_day, peak = points[0]
    for day, value in points:
        if value >= peak:
            peak_day, peak = day, value
        depths.append((day, round((1 - value / peak) * 100, 1)))  # 按页面上显示的一位小数比，15.0% 就算碰到 15% 那条
    day, depth = depths[-1]
    states = [rule_state(r, depth, depths, today) for r in sorted(rules, key=lambda r: r.at)]
    on = [s for s in states if s["status"] == "on"]
    active = dict(on[-1]) if on else None
    spent = [s for s in states if s["status"] == "spent" and (active is None or s["at"] > active["at"])]
    if active and not active["days"] and spent:
        s = spent[-1]
        active["note"] = f"{s['at']:g}% 那条的 {s['days']} 天 {s['end'][5:]} 走满了；{active['note']}"
        active["text"] = f"{active['action']}（{active['note']}）"
    ahead = [s for s in states if s["status"] == "off" and s["at"] > depth]
    return {"as_of": day, "drawdown_pct": num(depth, 1), "peak_day": peak_day, "rule": active, "rules": states,
            "next": {"at": ahead[0]["at"], "action": ahead[0]["action"], "room_pct": num(ahead[0]["at"] - depth)} if ahead else None}


def rule_state(rule: DrawdownRule, depth: float, depths: list[tuple[str, float]], today: date) -> dict:
    """一条回撤规则现在的状态：status 是 on（在按）、spent（带天数的，这一轮走满了还没完）、off（不按）；note 是在按、
    走满时的说明（什么时候碰的线、第几天、哪天恢复），text 是在按时页面上的那句（怎么做 + note）。带天数的这一轮碰过线时
    另有 trigger_day（触发日）、trigger_pct、start、end（第 1 天、最后一天）、resume（恢复的那天）、day（今天是第几天，0 是
    还没开始）。"""
    state = {**rule._asdict(), "status": "on" if depth >= rule.at else "off", "note": None, "text": None}
    if not rule.days:
        if state["status"] == "on":
            state["note"] = f"回撤回到 {rule.at:g}% 以内恢复"
            state["text"] = f"{rule.action}（{state['note']}）"
        return state
    trigger, over = last_round(depths, rule.at)
    if trigger is None:
        return {**state, "status": "off"}
    hit = date.fromisoformat(depths[trigger][0])
    start = trading_calendar.next_session(hit)
    end = str(trading_calendar.busday_offset(start, rule.days - 1))[:10]
    resume = str(trading_calendar.busday_offset(start, rule.days))[:10]
    n = trading_calendar.sessions_between(hit, today)
    status = "on" if n <= rule.days else "off" if over else "spent"
    if status == "on" and n:
        note = f"{hit:%m-%d} 收盘碰到 {rule.at:g}%，第 {n} 天，共 {rule.days} 天，{resume[5:]} 恢复"
    elif status == "on":
        note = f"{hit:%m-%d} 收盘碰到 {rule.at:g}%，{start:%m-%d} 起 {rule.days} 个交易日，{resume[5:]} 恢复"
    elif status == "spent":
        note = (f"{hit:%m-%d} 收盘碰到 {rule.at:g}%，{start:%m-%d} 到 {end[5:]} 的 {rule.days} 天走满了；回到 {rule.at:g}% 以内"
                f"连续 {REARM_SESSIONS} 个交易日以后再碰到，才重新算")
    else:
        note = None
    return {**state, "status": status, "note": note, "text": f"{rule.action}（{note}）" if status == "on" else None,
            "trigger_day": depths[trigger][0], "trigger_pct": depths[trigger][1], "start": start.isoformat(), "end": end,
            "resume": resume, "day": min(n, rule.days)}


def last_round(depths: list[tuple[str, float]], at: float) -> tuple[int | None, bool]:
    """回撤碰到 at% 的最近一轮：触发日在 depths 里的下标（从没碰过是 None），和这一轮完了没有（回到线以内已经连续
    REARM_SESSIONS 个交易日）。回到线以内不满这么多天又碰线的算同一轮。"""
    trigger, below = None, REARM_SESSIONS
    for i, (_, depth) in enumerate(depths):
        if depth >= at:
            if below >= REARM_SESSIONS:
                trigger = i
            below = 0
        else:
            below += 1
    return trigger, below >= REARM_SESSIONS
