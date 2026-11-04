"""AI 复盘：一段时间的交易统计交给模型写复盘。数字全部由代码算好（和交易日志页用同一份数据），模型只解读。

只在点了「AI 复盘」时调用：会把这段时间每笔交易的代码、盈亏、标签和你的笔记发给「设置」页签上填的接口地址（不含账号信息）。
结果存进库里的 trade_reviews（按账户和结束日期一行，连同发给模型的输入，方便核对），交易日志「策略与复盘」页签显示最近几份。
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import mean

from pydantic import BaseModel, Field, ValidationError

from .. import chat
from . import store
from .stats import block_bootstrap_ci
from .trade_tags import FACETS
from .util import div, num

HOLD_BUCKETS = [("当天平仓", 0), ("1–3 天", 3), ("4–14 天", 14), ("15–60 天", 60), ("60 天以上", math.inf)]
SIZE_BUCKETS = [("不到同类中位数的一半", 0.5), ("0.5–1.5 倍", 1.5), ("1.5–3 倍", 3), ("3 倍以上", math.inf)]
LOCATION_BUCKETS = [("当天低位（下 30%）", 0.3), ("中间", 0.7), ("当天高位（上 30%）", math.inf)]
MAX_TRADES = 40  # 逐笔明细最多发几笔（按盈亏占净值的绝对值从大到小）
SHOWN_REVIEWS = 12
MIN_CONCLUDE = 30  # 不到这么多笔不下结论（提示词第 3 条）
NAV_RUNS = 1000


class ReviewPoint(BaseModel):
    title: str = Field(description="一句话说清楚是什么，不超过 20 个字")
    evidence: list[str] = Field(description="证据 1-3 条，每条一句、不超过 50 个字：引用输入里的具体数字（笔数、净盈亏、胜率……）和对照组的比较")
    impact: float | None = Field(description="和这一条直接相关的净盈亏：照抄输入里已有的一个 net 或 pnl（某个分组、错误标签或单笔），不要自己相加；找不到合适的就为 null")
    trades: list[str] = Field(description="主要涉及的交易，写输入 trades 里的 label，最多 4 个；不针对具体交易就为空列表")


class ReviewRule(BaseModel):
    rule: str = Field(description="规则本身，一句话、不超过 30 个字，例如'亏损日的第二天开仓金额不超过最近 20 笔的中位数'")
    check: str = Field(description="下一段怎么检验，用复盘的统计能直接数出来的，例如'「亏损后加大仓位」标签 0 笔'")


class TradeReview(BaseModel):
    headline: str = Field(description="一句话结论：这段时间最主要的问题或变化，不超过 40 个字")
    summary: str = Field(description="补充 1-2 句页面头部数字看不出的背景（例如行情的影响）")
    went_well: list[ReviewPoint] = Field(description="做得好的地方 1-3 条，没有就为空列表")
    problems: list[ReviewPoint] = Field(description="问题 1-4 条，按造成的亏损从大到小")
    rules: list[ReviewRule] = Field(description="下一段可以试的 1-3 条具体、可检验的规则")
    watch: list[str] = Field(description="样本还不够、要继续观察的现象，最多 4 条，每条一句、不超过 60 个字；没有就为空列表")


SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "review.md").read_text(encoding="utf-8").strip()
TOOL_NAME = "write_review"
REVIEW_MAX_TOKENS = 8000
REVIEW_TIMEOUT = 300.0  # 一段时间的复盘写得长，等得也久


def ask_review(payload: dict, llm: chat.LLM, transport=None) -> dict:
    """交给模型写复盘：只照 OpenAI 的写法发（tradeledger.chat.ask_model），接口地址和 key 在设置页上填。payload 是 review_input 算好的统计。
    让模型调 write_review 交结果；调得不对的把原因告诉它再试一次，还不行报错。"""
    tool = {"type": "function", "function": {"name": TOOL_NAME, "description": "交上这段时间的复盘",
                                             "parameters": TradeReview.model_json_schema()}}
    prompt = (f"复盘 {payload['period']['from']} 到 {payload['period']['to']} 平仓的交易，写完调 {TOOL_NAME} 交上来。\n\n"
              f"<journal>\n{json.dumps(payload, ensure_ascii=False, default=str)}\n</journal>")
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
    choice = {"type": "function", "function": {"name": TOOL_NAME}}
    problem = None
    for _ in range(2):
        message = chat.ask_model(messages, [tool], llm, transport, tool_choice=choice, max_tokens=REVIEW_MAX_TOKENS,
                                 timeout=REVIEW_TIMEOUT)
        try:
            return _parse_review(message)
        except (ValueError, ValidationError) as e:
            problem = str(e)[:300]
            messages = [*messages, {"role": "assistant", "content": message.get("content") or ""},
                        {"role": "user", "content": f"交的格式不对：{problem}。照 {TOOL_NAME} 的字段重新交一次。"}]
    raise chat.LLMError(f"模型交的复盘格式不对：{problem}")


def _parse_review(message: dict) -> dict:
    """模型那条消息里的复盘：调了工具的看工具的参数，有的模型直接写在 content 里（JSON）。"""
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        if function.get("name") == TOOL_NAME:
            return TradeReview.model_validate_json(function.get("arguments") or "").model_dump()
    return TradeReview.model_validate_json(message.get("content") or "").model_dump()


def _nav(t: dict) -> float | None:
    return t.get("nav_pct") if isinstance(t.get("nav_pct"), (int, float)) else None


def _week(t: dict) -> str:
    day = date.fromisoformat(t["entry_date"])
    return (day - timedelta(days=day.weekday())).isoformat()


def stats(trades: list[dict]) -> dict:
    """和交易日志页同样口径的整体表现：美元的数，每笔平均占开仓时净值和它的 95% 区间（按开仓那一周整块重抽）、大亏笔数，
    写了止损的平均 R（按首日仓位的初始风险），股票的平均 2×ATR 波动单位。"""
    pnls = [t["pnl"] for t in trades]
    wins, losses = [p for p in pnls if p > 0], [p for p in pnls if p < 0]
    rs = [t["r"] for t in trades if t.get("r") is not None]
    units = [t["unit_r"] for t in trades if t.get("unit_r") is not None]
    navs = [v for v in (_nav(t) for t in trades) if v is not None]
    ci = block_bootstrap_ci([_nav(t) for t in trades], [_week(t) for t in trades], runs=NAV_RUNS) if len(navs) >= 10 else None
    return {
        "count": len(trades), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": num(div(len(wins), len(trades)) * 100, 1) if trades else None,
        "net": num(sum(pnls)), "gross_profit": num(sum(wins)), "gross_loss": num(sum(losses)),
        "profit_factor": num(div(sum(wins), -sum(losses))) if losses else None,
        "payoff_ratio": num(div(mean(wins), -mean(losses))) if wins and losses else None,
        "expectancy": num(mean(pnls)) if pnls else None,
        "nav_avg_pct": num(mean(navs), 3) if navs else None, "nav_total_pct": num(sum(navs), 2) if navs else None,
        "nav_ci_pct": [num(ci[0], 3), num(ci[1], 3)] if ci else None,
        "big_losses": sum(v <= -1 for v in navs),
        "avg_r": num(mean(rs)) if rs else None, "trades_with_r": len(rs),
        "avg_unit": num(mean(units)) if units else None,
        "avg_days_win": num(mean(t["days"] for t in trades if t["pnl"] > 0), 1) if wins else None,
        "avg_days_loss": num(mean(t["days"] for t in trades if t["pnl"] < 0), 1) if losses else None,
        "fees": num(sum(t.get("fees") or 0 for t in trades)),
        "enough": len(trades) >= MIN_CONCLUDE,
    }


def group(trades: list[dict], key) -> list[dict]:
    """按 key(交易) 分组（返回 None 的不算，返回列表的每一项各算一次），按每笔平均占净值从低到高排。"""
    groups: dict[str, list[dict]] = defaultdict(list)
    for t in trades:
        names = key(t)
        for name in names if isinstance(names, list) else [names]:
            if name is not None:
                groups[str(name)].append(t)
    rows = []
    for name, items in groups.items():
        values = [t["pnl"] for t in items]
        navs = [v for v in (_nav(t) for t in items) if v is not None]
        profit, loss = sum(v for v in values if v > 0), -sum(v for v in values if v < 0)
        rows.append({"name": name, "count": len(values),
                     "win_rate_pct": num(sum(v > 0 for v in values) / len(values) * 100, 1),
                     "net": num(profit - loss), "avg": num((profit - loss) / len(values)),
                     "nav_avg_pct": num(mean(navs), 3) if navs else None,
                     "profit_factor": num(profit / loss) if loss else None})
    return sorted(rows, key=lambda r: r["nav_avg_pct"] if r["nav_avg_pct"] is not None else 0)


def bucket(buckets: list[tuple[str, float]], value: float | None, inclusive: bool = True) -> str | None:
    if value is None:
        return None
    return next(name for name, high in buckets if (value <= high if inclusive else value < high))


def review_input(data: dict, start: date, end: date) -> dict:
    """[start, end] 之间平仓的交易的统计，和上一段同样长的时间对比。data 是 journal.build_journal 的结果。"""
    trades = data.get("trades", [])
    inside = lambda t, a, b: a.isoformat() <= t["exit_date"] <= b.isoformat()  # noqa: E731
    window = [t for t in trades if inside(t, start, end)]
    length = (end - start).days + 1
    before_start, before_end = start - timedelta(days=length), start - timedelta(days=1)
    previous = [t for t in trades if inside(t, before_start, before_end)]
    system_start = data.get("system_start")
    note = lambda t: t.get("note") or {}  # noqa: E731
    facet = lambda key: lambda t: (t.get("facets") or {}).get(key)  # noqa: E731
    groups = {
        **{name: group(window, facet(key)) for key, name, _ in FACETS},
        "持仓时长（日历日）": group(window, lambda t: bucket(HOLD_BUCKETS, t["days"])),
        "平仓方式": group(window, lambda t: t.get("exit_style")),
        "品种和方向": group(window, lambda t: t.get("strategy")),
        "开仓前一个交易日": group(window, lambda t: None if t.get("previous_day_pnl") is None
                                  else "前一天亏损" if t["previous_day_pnl"] < 0 else "前一天盈利或持平"),
        "仓位倍数（占净值，相对之前 20 笔同类的中位数）": group(window, lambda t: bucket(SIZE_BUCKETS, t.get("size_ratio"), False)),
        "入场时个股": group(window, lambda t: t.get("stock_trend")),
        "入场位置": group(window, lambda t: bucket(LOCATION_BUCKETS, t.get("entry_location"), False)),
        "入场时的系统名单": group(window, lambda t: None if t.get("lists") is None else (t["lists"] or ["不在名单里"])),
        "情绪": group(window, lambda t: note(t).get("emotion")),
    }
    mistakes = [dict(row, source="违规清单") for row in group(window, lambda t: t.get("violations") or None)]
    mistakes += [dict(row, source="手工") for row in group(window, lambda t: note(t).get("mistakes") or None)]
    clean_trades = [t for t in window if not t.get("violations") and not note(t).get("mistakes")]
    days: dict[str, list[float]] = defaultdict(list)
    for t in window:
        days[t["exit_date"]].append(t["pnl"])
    # 按盈亏占净值的绝对值排；没有净值的（开户头几天、没有账户数据）排在后面，按美元
    detail = sorted(window, key=lambda t: (_nav(t) is None, -abs(_nav(t) or 0), -abs(t["pnl"])))[:MAX_TRADES]
    return {
        "period": {"from": start.isoformat(), "to": end.isoformat()},
        "system_start": system_start,
        "stats": stats(window),
        "previous_period": {"from": before_start.isoformat(), "to": before_end.isoformat(), "stats": stats(previous)},
        "before_system": stats([t for t in trades if system_start and t["exit_date"] < system_start]) if system_start else None,
        "groups": {name: rows for name, rows in groups.items() if rows},
        "mistakes": mistakes,
        "without_mistakes": stats(clean_trades),
        "days": [{"date": d, "trades": len(v), "net": num(sum(v))} for d, v in sorted(days.items())],
        "trades": [_trade_row(t) for t in detail],
        "trades_shown": f"按盈亏占净值的绝对值最大的 {len(detail)} 笔（共 {len(window)} 笔）",
        "open_positions": [{"label": p["label"], "strategy": p["strategy"], "days": p["days"],
                            "unrealized": p["unrealized"], "note": (p.get("note") or {}).get("text")}
                           for p in data.get("positions", [])],
        "definitions": {
            "nav_pct / nav_avg_pct": "盈亏占开仓时账户净值的百分比；比较一律按它，不按美元（账户陆续存钱、规模变化大）。nav_ci_pct 是每笔平均"
                                     "的 95% 区间（按开仓那一周整块重抽），包含 0 就是和 0 分不开",
            "r": "真正的 R：盈亏 ÷ 开仓时写下的风险（首日开仓的数量 × |首日开仓价 − 止损|，止损来自笔记、交易计划或下单前检查）；"
                 "没写止损的没有 R",
            "unit_r / mae_unit / mfe_unit": "2×ATR 波动单位：盈亏、持仓期间最大浮亏、最大浮盈 ÷ 首日仓位按开仓前一天 2 倍 ATR(14) 算的"
                                            "风险。不是 R；当天开当天平的没有 MAE、MFE",
            "efficiency_pct": "平仓均价比首日开仓价赚到的 ÷ 持仓期间最大浮盈",
            "after_pct": "平仓后 1 / 5 / 20 个交易日标的继续朝持仓方向走了多少（正数说明平早了；要扣掉 Beta × SPY 才是卖出后走势那一面）",
            "entry_location": "开仓价在当天高低区间里的位置，0 最低 1 最高（当天的高低点里有成交以后的走势，只作参考）",
            "size_ratio": "开仓当天的仓位占净值 ÷ 之前 20 笔同一类品种（股票和 ETF、杠杆 ETF、买期权、卖期权）的中位数",
            "facets": "交易标签 v2：每个面一个值。A 为什么做（打法、下单前准备、想法来源、和 AI、和财报），B 下单时就知道的（大盘、"
                      "品种、入场类型、加仓方式、仓位占净值、开仓风险占净值、账户回撤、近况），C 违规项数，D 平仓后（持有周期、出场、"
                      "出场纪律、卖出后走势、结果、归因）。D 组是看结果的，只用来复盘，不能拿来证明某个行为亏钱",
            "violations": "违规清单（不看结果，线都取账户规矩）：摊低成本、单笔风险超标、超过单只上限、总风险超标、追高（跳空、盘中"
                          "拉升或下跌趋势里追反弹，成交价比前一天收盘高 max(2%, 0.6 ATR)）、亏损后加大仓位、连赚后放大仓位、日内反复"
                          "做 T、过度交易、杠杆 ETF 超限、用了保证金（开仓当天收盘现金为负）、回撤期没收手、没写失效价",
        },
    }


def _trade_row(t: dict) -> dict:
    note = t.get("note") or {}
    keys = ("label", "strategy", "entry_date", "exit_date", "days", "pnl", "nav_pct", "return_pct", "r", "unit_r", "mae_unit",
            "mfe_unit", "efficiency_pct", "after_pct", "entry_location", "scaling", "size_ratio", "facets", "violations",
            "relation", "cash_like")
    row = {k: t.get(k) for k in keys if t.get(k) not in (None, [], {})}
    row.update({k: v for k, v in {"stop": (t.get("stop") or {}).get("source"), "mistakes": note.get("mistakes"),
                                  "emotion": note.get("emotion"), "note": note.get("text")}.items() if v})
    return row


# ---------- 存档 ----------

def save_review(conn, account_id: int, doc: dict) -> None:
    """存进库里（trade_reviews，含输入），按账户和复盘区间的结束日期；同一天重跑覆盖。Markdown 不存，要看时
    render_markdown 现拼。"""
    store.save_review(conn, account_id, doc)


def drop_unknown_impacts(result: dict, payload: dict) -> dict:
    """impact 要照抄输入里已有的 net 或 pnl（提示词这么要求），对不上的改成 None：页面上只显示代码算出来的数。"""
    known = set(_amounts(payload))
    for point in [*result.get("went_well", []), *result.get("problems", [])]:
        if point.get("impact") is not None and num(point["impact"]) not in known:
            point["impact"] = None
    return result


def _amounts(x):
    if isinstance(x, dict):
        for key, value in x.items():
            if key in ("net", "pnl") and isinstance(value, (int, float)):
                yield num(value)
            else:
                yield from _amounts(value)
    elif isinstance(x, list):
        for value in x:
            yield from _amounts(value)


def load_reviews(conn, account_id: int, limit: int = SHOWN_REVIEWS) -> list[dict]:
    """最近几份复盘（新的在前），放进交易日志页。输入数据不带，只从里面取页面要的两样（_page_extras）。"""
    return [{k: v for k, v in doc.items() if k != "input"} | _page_extras(doc) for doc in store.reviews(conn, account_id, limit)]


COMPARE_KEYS = ("count", "net", "win_rate_pct", "profit_factor", "avg_r")


def _page_extras(doc: dict) -> dict:
    """compare：上一段和系统前基线的整体数字，页面头部和本期并排；trade_refs：复盘点到的交易（label → 笔数、合计盈亏），
    页面上的交易标签显示代码算的盈亏。都从存着的输入里取，以前的复盘也有。"""
    payload = doc.get("input") or {}
    pick = lambda s: {k: s.get(k) for k in COMPARE_KEYS} if s else None  # noqa: E731
    r = doc.get("review") or {}
    wanted = {label for p in [*r.get("went_well", []), *r.get("problems", [])] if isinstance(p, dict) for label in p.get("trades") or []}
    refs: dict[str, dict] = {}
    for t in payload.get("trades", []):
        if t.get("label") in wanted:
            ref = refs.setdefault(t["label"], {"count": 0, "pnl": 0.0})
            ref["count"] += 1
            ref["pnl"] = num(ref["pnl"] + t["pnl"])
    return {"compare": {"previous": pick((payload.get("previous_period") or {}).get("stats")),
                        "baseline": pick(payload.get("before_system"))},
            "trade_refs": refs}


def render_markdown(doc: dict) -> str:
    """新旧两种格式都能写：以前的 evidence 是一段话、rules 是字符串，没有 headline、impact、trades。"""
    r, period = doc["review"], doc["period"]
    lines = [f"# 交易复盘 {period['from']} – {period['to']}", "",
             f"> 生成于 {doc.get('generated_at', '')}，模型 {doc.get('model', '')}，约 ${doc.get('cost_usd') or 0:.2f}。"
             "数字由代码算好，AI 只负责解读。", ""]
    lines += [f"**{r['headline']}**", ""] if r.get("headline") else []
    lines += [r["summary"], ""] if r.get("summary") else []
    for title, items in (("问题（按影响从大到小）", r.get("problems", [])), ("做得好的", r.get("went_well", []))):
        if items:
            lines += [f"## {title}", ""] + [line for p in items for line in _point_lines(p)] + [""]
    if r.get("rules"):
        lines += ["## 下一段可以试的规则", ""]
        lines += [f"- {x['rule']}（检验：{x['check']}）" if isinstance(x, dict) else f"- {x}" for x in r["rules"]] + [""]
    if r.get("watch"):
        lines += ["## 继续观察（样本还不够）", ""] + [f"- {x}" for x in r["watch"]] + [""]
    return "\n".join(lines)


def _point_lines(p: dict) -> list[str]:
    if isinstance(p["evidence"], str):
        return [f"- **{p['title']}**：{p['evidence']}"]
    tags = [f"${p['impact']:,.2f}".replace("$-", "-$")] if p.get("impact") is not None else []
    tags += ["、".join(p["trades"])] if p.get("trades") else []
    return [f"- **{p['title']}**" + (f"（{'，'.join(tags)}）" if tags else "")] + [f"  - {e}" for e in p["evidence"]]
