"""交易标签 v2：每笔交易在每个面上一个值，「合规」「一次建仓」「轻仓」这些好值也是值，每个面自带对照组；违规清单是多选。
全部按规则算，不用模型。错误标签按事先写下的过程规则定义，和结果分开，不拿「在历史交易上赚不赚」来挑。

四组面（FACETS）：
- A 为什么做：打法、下单前准备、想法来源、和 AI 观点。开始日期以前的交易没有这些记录，是「上线前」（第一版没有计划、名单、AI 观点，这几个面页面上不显示）
- B 下单时就知道的：品种和方向、加仓方式、仓位、开仓风险、账户回撤、近况
- C 纪律（不看结果）：违规项数；违规清单（VIOLATIONS，多选）每一条对应账户规矩、交易策略或下单前检查里的一条，线都取账户规矩
- D 平仓后（复盘用，不拿来证明「这个行为亏钱」；还没平仓的是「持仓中」）：持有周期、结果
笔记里手写的情绪和错误（E）不在这里。

靠日线指标的面（财报、大盘、入场类型、出场、出场纪律、卖出后走势、归因）和追高 11-04 删了，见 docs/tradezella-replace.md 第 3.4 节。

按准确口径定的几处：
- 仓位按占开仓时净值算，仓位倍数（亏损后、连赚后放大仓位）= 开仓当天的仓位占净值 ÷ 之前 20 笔同一类品种的中位数；以前用
  累计开仓金额（含之后的加仓，开仓时还不知道），期权权利金和股票金额放在一起比
- 卖出期权的仓位按担保额（行权价 × 100 × 张数），买入期权按权利金
- 日内反复做 T 只数同一天里的买卖切换；用了保证金看开仓当天收盘账户现金是不是负的
- 开仓风险只在知道风险时算：写了止损的股票、买入期权（权利金）
- 门槛冻结，不再按「在这些交易里是赚的」调
"""
from __future__ import annotations

import math
from bisect import bisect_left
from collections import defaultdict
from datetime import date
from statistics import median

from . import trading_calendar
from .etfs import LEVERAGED  # 杠杆和反向 ETF（ETF 资料里倍数不等于 1 的）
from .policy import DRAWDOWN_KINDS, Policy, drawdown_view

# 仓位倍数：开仓当天的仓位占净值 ÷ 之前 SIZE_LOOKBACK 笔同一类品种的中位数（之前不到 5 笔不算）
SIZE_LOOKBACK, SIZE_UP, SIZE_AFTER_WINS, WIN_STREAK = 20, 1.5, 2.0, 3
OVERTRADING = 3           # 同一标的当天第几笔起算过度交易
SWITCHES = 2              # 同一天里买卖切换几次算日内反复做 T
MIN_EQUITY = 1000         # 开户头几天账户里只有几美元，那时的净值当分母没有意义
PREP = "上线前"

FACETS = [  # (键, 名字, 值的顺序；None 是按笔数排)
    ("setup", "A1 打法", None),
    ("prep", "A2 下单前准备", ["按交易计划", "做过下单前检查", "临时起意", "检查只管做多正股", "检查记录还没有", PREP]),
    ("source", "A3 想法来源", ["在名单里", "名单外", "当时还没有名单", PREP]),
    ("ai", "A4 和 AI 观点", ["顺着 AI", "逆着 AI", "AI 当时中性", "当时没有 AI 结论"]),
    ("instrument", "B1 品种和方向", ["个股", "ETF", "杠杆 ETF", "反向 ETF（看空）", "做空", "买期权", "卖期权"]),
    ("scaling", "B2 加仓方式", ["一次建仓", "顺势加仓", "摊低成本", "摊低又加仓"]),
    ("size", "B3 仓位（最大持仓占净值）", None),
    ("risk", "B4 开仓风险（到止损亏净值）", None),
    ("drawdown", "B5 账户回撤（开仓前一天）", None),
    ("recent", "B6 近况", [f"连亏 {WIN_STREAK} 笔以上", "前一天亏损", f"连赚 {WIN_STREAK} 笔以上", "正常"]),
    ("discipline", "C1 违规项数", ["合规", "1 项", "2 项", "3 项以上"]),
    ("horizon", "D1 持有周期", ["日内", "1–5 个交易日", "6–20 个交易日", "20 个交易日以上", "持仓中"]),
    ("outcome", "D2 结果（占开仓时净值）", ["大赚 ≥1%", "小赚", "持平 ±0.1%", "小亏", "大亏 −3%~−1%", "事故 ≤−3%", "算不出", "持仓中"]),
]
FACET_NAMES = {key: name for key, name, _ in FACETS}
VIOLATIONS = ["摊低成本", "单笔风险超标", "超过单只上限", "总风险超标", "亏损后加大仓位", "连赚后放大仓位", "日内反复做 T",
              "过度交易", "杠杆 ETF 超限", "用了保证金", "回撤期没收手", "没写失效价"]
GOOD = {"一次建仓", "顺势加仓", "合规"}  # 页面标绿的好值
OUTCOMES = [(-3, "事故 ≤−3%"), (-1, "大亏 −3%~−1%"), (-0.1, "小亏"), (0.1, "持平 ±0.1%"), (1, "小赚"), (math.inf, "大赚 ≥1%")]


# ---------- 开仓当天的处境 ----------

def equity_lookup(series: list[list] | None):
    """开仓日 → 账户净值：前一个交易日收盘的净值，加上开仓当天转进来的钱（入金后当天就交易的不少），取整到千位；
    门槛是账户的 1%、50% 这类，用不着精确到个位。series 是 account.account_view 的 series，每行前五列是
    日期、净值、现金、累计净入金、当天出入金。"""
    rows = series or []
    days = [row[0] for row in rows]

    def at(day: str) -> float | None:
        k = bisect_left(days, day)
        if not k:
            return None
        today = rows[k][4] if k < len(rows) and days[k] == day else 0
        value = rows[k - 1][1] + max(0.0, today or 0)
        return round(value, -3) if value >= MIN_EQUITY else None
    return at


def day_context(trades: list, ids: list[str], series: list[list] | None) -> list[dict]:
    """每笔交易开仓当天的处境，和 trades 一一对应：

    - day_entries：账户当天一共开了几笔
    - same_symbol_day：同一标的（股票和它的期权算一起）当天开了几笔（total），这笔是第几笔（nth；嘉信导出没有成交时间，
      同一天的先后按配对出来的顺序，只是大致）
    - account_equity：开仓时的账户净值（equity_lookup），开户头几天、没有账户数据时为 None
    """
    equity = equity_lookup(series)
    per_day: dict[str, int] = defaultdict(int)
    same: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, t in enumerate(trades):
        day = t.entry_date.isoformat()
        per_day[day] += 1
        same[(t.underlying, day)].append(i)
    out = []
    for i, t in enumerate(trades):
        day = t.entry_date.isoformat()
        group = same[(t.underlying, day)]
        out.append({"day_entries": per_day[day], "same_symbol_day": {"total": len(group), "nth": group.index(i) + 1},
                    "account_equity": equity(day)})
    return out


# ---------- 仓位、风险这些要跨交易算的数 ----------

def position_value(t: dict, entry_day_only: bool = False) -> float:
    """按成交顺序的最大持仓（美元）：开仓方向的成交加、反方向按比例减，取过程中的最大值。嘉信导出没有成交时间，同一天里的
    先后只是大致。卖出期权按担保额（行权价 × 100 × 张数，被指派时要接的金额），买入期权按权利金，股票按成本；杠杆 ETF
    不乘倍数（倍数算在杠杆 ETF 超限和开仓风险里）。entry_day_only 只看开仓那天的成交。"""
    opening = "sell" if t.get("direction") == "short" else "buy"
    qty = basis = top = top_qty = 0.0
    for day, side, quantity, price in t.get("fills") or []:
        if entry_day_only and day != t["entry_date"]:
            break
        if side == opening:
            qty, basis = qty + quantity, basis + quantity * price
        elif qty:
            used = min(quantity, qty)
            qty, basis = qty - used, basis * (1 - used / qty)
        if basis > top:
            top, top_qty = basis, qty
    strike = _strike(t)
    if strike is not None and t.get("direction") == "short":
        return strike * 100 * top_qty
    return top * (t.get("multiplier") or 1)


def _strike(t: dict) -> float | None:
    from .journal import parse_option  # journal 导入这个模块，放在这里避免循环导入

    option = parse_option(t["symbol"]) if t.get("asset") == "option" else None
    return option.strike if option else None


def size_class(t: dict) -> str:
    """仓位倍数按哪一类品种比：卖期权、买期权、杠杆 ETF、股票和 ETF。"""
    if t.get("asset") == "option":
        return "卖期权" if t.get("direction") == "short" else "买期权"
    return "杠杆 ETF" if t["symbol"] in LEVERAGED else "股票和 ETF"


def _drawdowns(series: list[list] | None):
    """开仓日 → 开仓前一个交易日收盘时净值指数（扣掉出入金）离之前最高点回撤了百分之几（正数）。"""
    rows = [row for row in series or [] if len(row) > 6 and row[6]]
    days = [row[0] for row in rows]
    marks, high = [], 0.0
    for row in rows:
        high = max(high, row[6])
        marks.append((1 - row[6] / high) * 100)

    def at(day: str) -> float | None:
        k = bisect_left(days, day)
        return marks[k - 1] if k else None
    return at


def _cash(series: list[list] | None):
    """日期 → 那天收盘时的现金（account_view 的 series 第 3 列）；没有那天的数是 None。"""
    found = {row[0]: row[2] for row in series or [] if len(row) > 2}
    return lambda day: found.get(day)


def _switches(t: dict) -> int:
    """同一天里买卖方向切换了几次（取切换最多的那天）：跨天的加减仓不算做 T。"""
    by_day: dict[str, list[str]] = defaultdict(list)
    for day, side, *_ in t.get("fills") or []:
        by_day[day].append(side)
    return max((sum(a != b for a, b in zip(sides, sides[1:])) for sides in by_day.values()), default=0)


def _risk(t: dict, share: float | None) -> tuple[float | None, str | None]:
    """开仓风险占净值（%）和按什么算的：买入期权最多亏掉权利金；股票有写下的止损（stop）按最大持仓 × 首日开仓价到止损的距离；
    别的不知道风险，是 None（卖出期权、没写止损的股票）。"""
    if share is None:
        return None, None
    if t.get("asset") == "option":
        return (share, "权利金") if t.get("direction") == "long" else (None, None)
    stop, first = (t.get("stop") or {}).get("price"), t.get("first_price")
    if _num(stop) and _num(first) and first:
        return share * abs(first - stop) / first, "止损"
    return None, None


def measure(trades: list[dict], series: list[list] | None, policy: Policy) -> None:
    """给每笔交易（journal 拼好的 dict，已平仓和持仓中的都在）加上要跨交易算的数，存在 measures 里，另把 size_ratio 放在
    外层（以前的字段名，口径改成占净值）：

    - share_pct：最大持仓占开仓时净值（position_value）；day_share_pct：开仓那天的
    - levered_pct：杠杆 ETF 的仓位 × |倍数|
    - risk_pct、risk_basis：开仓风险占净值和按什么算的（_risk）；risk_usd 是美元
    - size_ratio：开仓那天的仓位占净值 ÷ 之前 SIZE_LOOKBACK 笔同一类品种（size_class）的中位数，之前不到 5 笔是 None
    - heat_pct：开仓那天还拿着的其他交易的开仓风险加上这笔，占净值（各笔按开仓时的风险加总：持仓中途没记止损）
    - drawdown_pct：开仓前一个交易日收盘账户回撤了多少；cash：开仓当天收盘的现金（负数是用了融资）
    - switches：同一天里的买卖切换次数
    现金类 ETF 不算。"""
    drawdown, cash = _drawdowns(series), _cash(series)
    live = [t for t in trades if not t.get("cash_like")]
    for t in live:
        equity = t.get("account_equity")
        share = position_value(t) / equity * 100 if equity else None
        day_share = position_value(t, entry_day_only=True) / equity * 100 if equity else None
        risk, basis = _risk(t, share)
        leverage = LEVERAGED.get(t["symbol"], (None, 1.0))[1] if t.get("asset") != "option" else 1.0
        t["measures"] = {"share_pct": share, "day_share_pct": day_share, "risk_pct": risk, "risk_basis": basis,
                         "risk_usd": risk * equity / 100 if risk is not None and equity else None,
                         "levered_pct": share * abs(leverage) if share is not None and leverage != 1 else None,
                         "drawdown_pct": drawdown(t["entry_date"]), "cash": cash(t["entry_date"]), "switches": _switches(t)}
    ordered = sorted(live, key=lambda t: (t["entry_date"], t["id"]))
    seen: dict[str, list[float]] = defaultdict(list)
    for t in ordered:
        m, kind = t["measures"], size_class(t)
        earlier = seen[kind][-SIZE_LOOKBACK:]
        base = median(earlier) if len(earlier) >= 5 else None
        m["size_ratio"] = m["day_share_pct"] / base if base and m["day_share_pct"] is not None else None
        t["size_ratio"] = round(m["size_ratio"], 2) if m["size_ratio"] is not None else None
        if m["day_share_pct"] is not None:
            seen[kind].append(m["day_share_pct"])
    for t in live:
        m = t["measures"]
        if m["risk_usd"] is None:
            m["heat_pct"] = None
            continue
        held = sum(o["measures"]["risk_usd"] or 0 for o in live if o is not t and o["entry_date"] < t["entry_date"]
                   and (o.get("exit_date") or "9999") >= t["entry_date"])
        m["heat_pct"] = (held + m["risk_usd"]) / t["account_equity"] * 100


# ---------- 各面的规则 ----------


def instrument(t: dict) -> str:
    """B1：卖期权、买期权、做空、反向 ETF（买它等于看空跟踪的标的）、杠杆 ETF、普通 ETF、个股，按这个先后。"""
    strategy = t.get("strategy") or ""
    if strategy.startswith("卖出"):
        return "卖期权"
    if strategy.startswith("买入"):
        return "买期权"
    if t.get("direction") == "short":
        return "做空"
    leverage = LEVERAGED.get(t["symbol"], (None, 1.0))[1]
    if leverage < 0:
        return "反向 ETF（看空）"
    if leverage != 1:
        return "杠杆 ETF"
    return "ETF" if t.get("kind") == "ETF" else "个股"


def _bucket(value: float | None, edges: list[tuple[float, str]], missing: str = "算不出") -> str:
    if value is None:
        return missing
    return next((name for edge, name in edges if value <= edge), edges[-1][1])


def size_edges(policy: Policy) -> list[tuple[float, str]]:
    single = policy.limits.get("single_name_pct") or 25.0
    return [(10, "轻仓 ≤10%"), (single, f"标准 10–{single:g}%"), (50, f"偏重 {single:g}–50%"), (100, "重仓 50–100%"),
            (math.inf, "超过净值 >100%")]


def risk_edges(policy: Policy) -> list[tuple[float, str]]:
    line, target = policy.trade_risk_pct, policy.trade_risk_target_pct
    return [(0.5, "≤0.5%"), (target, f"0.5–{target:g}%"), (line, f"{target:g}–{line:g}%"), (math.inf, f">{line:g}%")]


def drawdown_zone(depth: float | None, policy: Policy) -> str:
    """B5：开仓前一天收盘账户回撤在账户规矩的哪一档（按回撤线深浅，不看带天数的规则走没走满）。"""
    if depth is None:
        return "看不出"
    rules = sorted(policy.drawdown, key=lambda r: r.at)
    hit = [r for r in rules if depth >= r.at]
    if not hit:
        return f"正常（<{rules[0].at:g}%）" if rules else "正常"
    rule = hit[-1]
    deeper = next((r.at for r in rules if r.at > rule.at), None)
    span = f"{rule.at:g}–{deeper:g}%" if deeper else f"≥{rule.at:g}%"
    return f"{DRAWDOWN_KINDS.get(rule.kind, rule.action)}（{span}）"


def recent(t: dict) -> str:
    streak = t.get("streak") or 0
    if streak <= -WIN_STREAK:
        return f"连亏 {WIN_STREAK} 笔以上"
    if (t.get("previous_day_pnl") or 0) < 0:
        return "前一天亏损"
    if streak >= WIN_STREAK:
        return f"连赚 {WIN_STREAK} 笔以上"
    return "正常"


def prep(t: dict, system_start: str | None) -> str:
    """A2：按交易计划（开仓时有这只同方向、在有效期里的交易计划）、做过下单前检查（开仓前一个交易日收盘以后查过这只）、
    临时起意。下单前检查只查做多正股，期权和做空写明；检查记录从 trade_checks.SINCE 起才有。"""
    if system_start and t["entry_date"] < system_start:
        return PREP
    if t.get("plan"):
        return "按交易计划"
    check = t.get("check")
    if check is None:
        if t.get("asset") == "option" or t.get("direction") == "short":
            return "检查只管做多正股"
        return "检查记录还没有"
    return "做过下单前检查" if check["done"] else "临时起意"


def setup_of(t: dict) -> str | None:
    """这笔按的打法：笔记里写的，再看交易计划、下单前检查记的决定。"""
    return (t.get("note") or {}).get("setup") or (t.get("plan") or {}).get("setup") or (t.get("check") or {}).get("setup")


def violations(t: dict, policy: Policy, setups: dict, series: list[list] | None, system_start: str | None) -> list[str]:
    """C2 违规清单（多选，按 VIOLATIONS 排），不看结果，线都取账户规矩。回撤期没收手、没写失效价是上线以后才有的规矩，只查
    上线以后开的；核心仓和现金类不查这两条，也不算超过单只上限（规矩里核心仓不算单只）。"""
    m = t.get("measures") or {}
    limits = policy.limits
    core = t.get("underlying") in policy.core or t["symbol"] in policy.core
    after_start = bool(system_start) and t["entry_date"] >= system_start
    share, risk, ratio = m.get("share_pct"), m.get("risk_pct"), t.get("size_ratio")
    checks = {
        "摊低成本": t.get("scaling") in ("摊低成本", "摊低又加仓"),
        "单笔风险超标": _num(risk) and risk > policy.trade_risk_pct,
        "超过单只上限": not core and _num(share) and share > (limits.get("single_name_pct") or math.inf),
        "总风险超标": _num(m.get("heat_pct")) and m["heat_pct"] > policy.heat_pct,
        "亏损后加大仓位": (t.get("previous_day_pnl") or 0) < 0 and _num(ratio) and ratio >= SIZE_UP,
        "连赚后放大仓位": (t.get("streak") or 0) >= WIN_STREAK and _num(ratio) and ratio >= SIZE_AFTER_WINS,
        "日内反复做 T": (m.get("switches") or 0) >= SWITCHES,
        "过度交易": (t.get("same_symbol_day") or {}).get("nth", 1) >= OVERTRADING,
        "杠杆 ETF 超限": _num(m.get("levered_pct")) and m["levered_pct"] > (limits.get("leveraged_pct") or math.inf),
        "用了保证金": _num(m.get("cash")) and m["cash"] < 0,
        "回撤期没收手": after_start and not core and _drawdown_breach(t, policy, series),
        "没写失效价": after_start and not core and not (t.get("stop") or {}).get("price")
        and (setups.get(setup_of(t) or "") or {}).get("stop") != "none",
    }
    return [name for name in VIOLATIONS if checks[name]]


def _drawdown_breach(t: dict, policy: Policy, series: list[list] | None) -> bool:
    """开仓那天按账户规矩的回撤规则（policy.drawdown_view，带天数的按轮算）不该开或者开大了：停止新开仓、减现有仓的时候开新仓；
    新开仓减半（系数 factor）的时候仓位超过单只上限 × 系数、或开仓风险超过单笔风险线 × 系数。"""
    day = date.fromisoformat(t["entry_date"])
    view = drawdown_view([row for row in series or [] if row[0] < t["entry_date"]], policy.drawdown, day)
    rule = (view or {}).get("rule")
    if not rule:
        return False
    if rule["kind"] in ("stop_new", "reduce"):
        return True
    if rule["kind"] != "halve_new":
        return False
    factor = rule["factor"] if rule.get("factor") is not None else 0.5
    m = t.get("measures") or {}
    return (m.get("share_pct") or 0) > (policy.limits.get("single_name_pct") or math.inf) * factor \
        or (m.get("risk_pct") or 0) > policy.trade_risk_pct * factor


def tag(t: dict, policy: Policy, *, setups: dict | None = None, series: list[list] | None = None,
        system_start: str | None = None) -> dict:
    """一笔交易的全部标签：facets（面 → 值，FACETS 的每一个）、violations（C2，多选）、leveraged。要先跑过 measure。
    还没平仓的 D 组是「持仓中」；当现金用的短债 ETF 不打标签（facets 是空的）。"""
    if t.get("cash_like"):
        return {"facets": {}, "violations": [], "leveraged": False}
    setups = setups or {}
    m = t.get("measures") or {}
    closed = "pnl" in t and not t.get("open")
    early = bool(system_start) and t["entry_date"] < system_start
    lists = t.get("lists")
    facets = {
        "setup": setup_of(t) or (PREP if early else "没写打法"),
        "prep": prep(t, system_start),
        "source": "在名单里" if lists else "名单外" if lists is not None else PREP if early else "当时还没有名单",
        "ai": t.get("relation") or "当时没有 AI 结论",
        "instrument": instrument(t),
        "scaling": t.get("scaling"),
        "size": _bucket(m.get("share_pct"), size_edges(policy)),
        "risk": _bucket(m.get("risk_pct"), risk_edges(policy)),
        "drawdown": drawdown_zone(m.get("drawdown_pct"), policy),
        "recent": recent(t),
    }
    t["facets"] = facets
    found = violations(t, policy, setups, series, system_start)
    facets["discipline"] = "合规" if not found else f"{len(found)} 项" if len(found) < 3 else "3 项以上"
    if closed:
        held = trading_calendar.sessions_between(date.fromisoformat(t["entry_date"]), date.fromisoformat(t["exit_date"]))
        equity = t.get("account_equity")
        facets.update({
            "horizon": "日内" if held == 0 else "1–5 个交易日" if held <= 5 else "6–20 个交易日" if held <= 20 else "20 个交易日以上",
            "outcome": _bucket(t["pnl"] / equity * 100 if equity else None, OUTCOMES),
        })
    else:
        facets.update({key: "持仓中" for key in ("horizon", "outcome")})
    return {"facets": facets, "violations": found, "leveraged": t["symbol"] in LEVERAGED}


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x
