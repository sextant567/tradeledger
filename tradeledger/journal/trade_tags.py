"""交易标签 v2：每笔交易在每个面上一个值，「合规」「一次建仓」「轻仓」这些好值也是值，每个面自带对照组；违规清单是多选。
全部按规则算，不用模型。错误标签按事先写下的过程规则定义，和结果分开，不拿「在历史交易上赚不赚」来挑。

四组面（FACETS）：
- A 为什么做：打法、下单前准备、想法来源、和 AI 观点、和财报。开始日期以前的交易没有这些记录，是「上线前」（第一版没有计划、名单、AI 观点，这几个面页面上不显示）
- B 下单时就知道的：大盘环境、品种和方向、入场类型、加仓方式、仓位、开仓风险、账户回撤、近况
- C 纪律（不看结果）：违规项数；违规清单（VIOLATIONS，多选）每一条对应账户规矩、交易策略或下单前检查里的一条，线都取账户规矩
- D 平仓后（复盘用，不拿来证明「这个行为亏钱」；还没平仓的是「持仓中」）：持有周期、出场、出场纪律、卖出后走势、结果、归因
笔记里手写的情绪和错误（E）不在这里。

按准确口径定的几处：
- 追高只用成交时已知的：入场类型是跳空追入、盘中追涨、下跌趋势追反弹（成交价比前一天收盘高 max(2%, 0.6 ATR)）。以前还要
  「买在当天高低区间的上 30%」，当天的高低点里有成交以后的走势
- 突破新高要成交价高过前一天为止的 52 周最高价，放在追涨之前判断；只是离高点近的叫「新高附近」
- 仓位按占开仓时净值算，仓位倍数（亏损后、连赚后放大仓位）= 开仓当天的仓位占净值 ÷ 之前 20 笔同一类品种的中位数；以前用
  累计开仓金额（含之后的加仓，开仓时还不知道），期权权利金和股票金额放在一起比
- 卖出期权的仓位按担保额（行权价 × 100 × 张数），买入期权按权利金
- 日内反复做 T 只数同一天里的买卖切换；用了保证金看开仓当天收盘账户现金是不是负的
- R 只在写了止损时算（journal 按首日仓位的初始风险算 r），没写的用 2×ATR 波动单位（unit_r），出场纪律按它判的写明「无止损」
- 卖出后走势、归因扣掉 Beta × SPY（市场模型的残差），不是直接和 SPY 比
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

TRENDING = "MA50 和 MA200 上方"
BELOW_MA200 = "MA200 下方"
# 入场类型：「大幅」是 2% 和 0.6 倍 ATR 里取大的，低波动的 ETF 涨不到 2% 不算追涨
BIG_MOVE_PCT, BIG_MOVE_ATR = 2.0, 0.6
FAR_FROM_HIGH = -30.0     # 离 52 周高点跌了这么多（%）、又不在两条均线上方，算下跌趋势
CRASH_PCT = -10.0         # 单日跌这么多去接，不管趋势都算逆势抄底
EXTENDED_ATR, EXTENDED_RSI = 5.0, 75.0  # 当天平稳时，离 MA50 这么多个 ATR 或 RSI 这么高算高位接力
NEAR_HIGH = -5.0          # 离 52 周高点这么近（%）、又没突破，算新高附近
CHASE_TYPES = ("跳空追入", "盘中追涨", "下跌趋势追反弹")
# 仓位倍数：开仓当天的仓位占净值 ÷ 之前 SIZE_LOOKBACK 笔同一类品种的中位数（之前不到 5 笔不算）
SIZE_LOOKBACK, SIZE_UP, SIZE_AFTER_WINS, WIN_STREAK = 20, 1.5, 2.0, 3
OVERTRADING = 3           # 同一标的当天第几笔起算过度交易
SWITCHES = 2              # 同一天里买卖切换几次算日内反复做 T
FLAT_R = 0.15             # |R| 不到这个算保本
INTRADAY_FLAT_R, INTRADAY_FLAT_LOSS = 0.3, 0.004  # 当天开平，|R| 不到 0.3、亏损不到账户 0.4% 算日内平手
AFTER_DAYS, AFTER_ATR = "5", 2.0  # 卖出后 5 个交易日，扣掉 Beta × SPY 以后又走了 2 倍 ATR 以上才算
MIN_EQUITY = 1000         # 开户头几天账户里只有几美元，那时的净值当分母没有意义
PREP = "上线前"

FACETS = [  # (键, 名字, 值的顺序；None 是按笔数排)
    ("setup", "A1 打法", None),
    ("prep", "A2 下单前准备", ["按交易计划", "做过下单前检查", "临时起意", "检查只管做多正股", "检查记录还没有", PREP]),
    ("source", "A3 想法来源", ["在名单里", "名单外", "当时还没有名单", PREP]),
    ("ai", "A4 和 AI 观点", ["顺着 AI", "逆着 AI", "AI 当时中性", "当时没有 AI 结论"]),
    ("earnings", "A5 财报", ["持有跨财报", "财报后两周内入场", "离财报较远", "不知道（没有财报日）", "不适用（ETF）"]),
    ("market", "B1 大盘环境", ["上升", "回调", "下跌", "看不出"]),
    ("instrument", "B2 品种和方向", ["个股", "ETF", "杠杆 ETF", "反向 ETF（看空）", "做空", "买期权", "卖期权"]),
    ("entry", "B3 入场类型", ["突破新高", "跳空追入", "盘中追涨", "下跌趋势追反弹", "趋势回调", "逆势抄底", "高位接力", "新高附近",
                              "做空", "卖期权收租", "看不出"]),
    ("scaling", "B4 加仓方式", ["一次建仓", "顺势加仓", "摊低成本", "摊低又加仓"]),
    ("size", "B5 仓位（最大持仓占净值）", None),
    ("risk", "B6 开仓风险（到止损亏净值）", None),
    ("drawdown", "B7 账户回撤（开仓前一天）", None),
    ("recent", "B8 近况", [f"连亏 {WIN_STREAK} 笔以上", "前一天亏损", f"连赚 {WIN_STREAK} 笔以上", "正常"]),
    ("discipline", "C1 违规项数", ["合规", "1 项", "2 项", "3 项以上"]),
    ("horizon", "D1 持有周期", ["日内", "1–5 个交易日", "6–20 个交易日", "20 个交易日以上", "持仓中"]),
    ("exit", "D2 出场", ["拿住了", "小赚离场", "盈利回吐", "保本离场", "日内平手", "小亏快走", "按止损离场", "扛单后割肉", "看不出",
                         "持仓中"]),
    ("stop", "D3 出场纪律", ["止损内", "越过止损没走，后来收窄", "亏损超过止损才走", "按计划持有期内", "超过计划持有期",
                             "无止损·2ATR 内", "无止损·越过 2ATR 没走，后来收窄", "无止损·亏损超过 2ATR 才走", "不适用（期权）",
                             "看不出", "持仓中"]),
    ("after", "D4 卖出后走势（扣掉 Beta × SPY）", ["卖对了", "平稳", "卖早了", "割在低点", "看不出", "持仓中"]),
    ("outcome", "D5 结果（占开仓时净值）", ["大赚 ≥1%", "小赚", "持平 ±0.1%", "小亏", "大亏 −3%~−1%", "事故 ≤−3%", "算不出", "持仓中"]),
    ("attribution", "D6 归因", ["判断对，执行也对", "判断对，执行差", "大盘带的", "判断错，止损及时", "判断错，执行也差", "日内，不归因",
                                "看不出", "持仓中"]),
]
FACET_NAMES = {key: name for key, name, _ in FACETS}
VIOLATIONS = ["摊低成本", "单笔风险超标", "超过单只上限", "总风险超标", "追高", "亏损后加大仓位", "连赚后放大仓位", "日内反复做 T",
              "过度交易", "杠杆 ETF 超限", "用了保证金", "回撤期没收手", "没写失效价"]
GOOD = {"一次建仓", "顺势加仓", "合规", "止损内", "按计划持有期内", "拿住了", "卖对了", "判断对，执行也对"}  # 页面标绿的好值
OUTCOMES = [(-3, "事故 ≤−3%"), (-1, "大亏 −3%~−1%"), (-0.1, "小亏"), (0.1, "持平 ±0.1%"), (1, "小赚"), (math.inf, "大赚 ≥1%")]
TRENDS = {TRENDING: "上升", "MA200 上方、MA50 下方": "回调", BELOW_MA200: "下跌"}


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
    """开仓风险占净值（%）和按什么算的：买入期权最多亏掉权利金；卖出期权按担保额 × 标的的 2×ATR%（标的跌一个波动单位时接股票
    那部分亏多少，偏保守）；股票有写下的止损（stop）按最大持仓 × 首日开仓价到止损的距离，没有按 2×ATR 波动单位。"""
    if share is None:
        return None, None
    if t.get("asset") == "option":
        if t.get("direction") == "long":
            return share, "权利金"
        atr = t.get("atr_pct")
        return (share * min(1.0, 2 * atr / 100), "担保额 × 2ATR%") if _num(atr) else (None, None)
    stop, first = (t.get("stop") or {}).get("price"), t.get("first_price")
    if _num(stop) and _num(first) and first:
        return share * abs(first - stop) / first, "止损"
    atr = t.get("atr_pct")
    return (share * 2 * atr / 100, "2×ATR 波动单位") if _num(atr) else (None, None)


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

def _big_move(t: dict) -> float | None:
    return max(BIG_MOVE_PCT, BIG_MOVE_ATR * t["atr_pct"]) if _num(t.get("atr_pct")) else None


def _downtrend(t: dict) -> bool:
    """个股在 MA200 下方，或离 52 周高点跌了 30% 以上、又不在两条均线上方（杠杆 ETF 的 52 周高点常常对不上）。"""
    far = _num(t.get("from_high_pct")) and t["from_high_pct"] <= FAR_FROM_HIGH
    return t.get("stock_trend") == BELOW_MA200 or (far and t.get("stock_trend") != TRENDING)


def _from_open(t: dict) -> float | None:
    """第一笔买入价相对开仓当天开盘价的涨跌（%）。"""
    move, gap = t.get("entry_move_pct"), t.get("entry_gap_pct")
    return ((1 + move / 100) / (1 + gap / 100) - 1) * 100 if _num(move) and _num(gap) else None


def entry_type(t: dict) -> str:
    """B3 入场类型：先看是不是真突破（成交价高过前一天为止的 52 周最高价），再看开仓当天怎么买的（往上买、往下买、平稳），
    最后看趋势。都按成交时已经知道的数。"""
    if t.get("strategy") in ("卖出看跌", "卖出看涨"):
        return "卖期权收租"
    if t.get("direction") == "short" or t.get("strategy") == "买入看跌":
        return "做空"
    move, gap, step = t.get("entry_move_pct"), t.get("entry_gap_pct"), _big_move(t)
    if not _num(move) or step is None:
        return "看不出"
    if _num(t.get("entry_vs_high_pct")) and t["entry_vs_high_pct"] > 0:
        return "突破新高"
    # 低开、盘中拉起来才买的，相对前一天收盘涨得不多，相对开盘已经拉了一大段，也算往上买
    if move >= step or (move > 0 and (_from_open(t) or 0) >= step):
        if _downtrend(t):
            return "下跌趋势追反弹"
        return "跳空追入" if _num(gap) and gap >= step else "盘中追涨"
    if move <= -step:
        return "逆势抄底" if _downtrend(t) or move <= CRASH_PCT else "趋势回调"
    if _downtrend(t):
        return "逆势抄底"
    if (t.get("vs_ma50_atr") or 0) >= EXTENDED_ATR or (t.get("rsi") or 0) >= EXTENDED_RSI:
        return "高位接力"
    if _num(t.get("from_high_pct")) and t["from_high_pct"] >= NEAR_HIGH:
        return "新高附近"
    if t.get("stock_trend") and t["stock_trend"] != BELOW_MA200:
        return "趋势回调"
    return "看不出"


def instrument(t: dict) -> str:
    """B2：卖期权、买期权、做空、反向 ETF（买它等于看空跟踪的标的）、杠杆 ETF、普通 ETF、个股，按这个先后。"""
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
    """B7：开仓前一天收盘账户回撤在账户规矩的哪一档（按回撤线深浅，不看带天数的规则走没走满）。"""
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


def _units(t: dict) -> float | None:
    """出场按什么量：有写下的止损按 R，没有按 2×ATR 波动单位。"""
    return t.get("r") if _num(t.get("r")) else t.get("unit_r")


def _loses(t: dict, share: float) -> bool:
    equity = t.get("account_equity")
    return _num(equity) and _num(t.get("pnl")) and t["pnl"] <= -share * equity


def exit_type(t: dict) -> str:
    """D2 出场：按 R（没写止损的按 2×ATR 波动单位）看怎么走的。日内平手还要看亏了账户多少：仓位很大时 R 小也可能亏很多钱。"""
    r = _units(t)
    if t.get("asset") == "option" or not _num(r):
        return "看不出"
    if t["days"] == 0 and abs(r) < INTRADAY_FLAT_R and not _loses(t, INTRADAY_FLAT_LOSS):
        return "日内平手"
    mae = t.get("mae_r") if _num(t.get("r")) else t.get("mae_unit")
    mfe = t.get("mfe_r") if _num(t.get("r")) else t.get("mfe_unit")
    if r < 0:
        # 开仓、平仓当天的高低点可能在成交前后，至少持有 2 天才看 MAE
        if r <= -1.2 or (t["days"] >= 2 and (mae or 0) <= -1):
            return "扛单后割肉"
        if r <= -0.6:
            return "按止损离场"
        if r <= -FLAT_R:
            return "小亏快走"
    efficiency = t.get("efficiency_pct")
    if t["days"] >= 1 and (mfe or 0) >= 1 and (efficiency if _num(efficiency) else 100) <= 30:
        return "盈利回吐"
    if abs(r) < FLAT_R:
        return "保本离场"
    if r >= 0.8 or ((efficiency or 0) >= 60 and r > 0):
        return "拿住了"
    return "小赚离场" if r > 0 else "看不出"


def stop_discipline(t: dict, setups: dict) -> str:
    """D3 出场纪律。有写下的止损：亏损超过止损才走（R ≤ −1）；持有 2 天以上、中途越过过止损（MAE ≤ −1R）还拿着、最后亏得
    不到 1R 或赚了；其余在止损内。打法写明不设止损、按时间出场的，看有没有超过打法的持有天数。没写止损的按 2×ATR 波动单位
    同样判，写明「无止损」。期权不判。"""
    if t.get("asset") == "option":
        return "不适用（期权）"
    spec = setups.get(setup_of(t) or "") or {}
    if spec.get("stop") == "none" and spec.get("hold_days"):
        held = trading_calendar.sessions_between(date.fromisoformat(t["entry_date"]), date.fromisoformat(t["exit_date"]))
        return "超过计划持有期" if held > spec["hold_days"] else "按计划持有期内"
    real = _num(t.get("r"))
    r = t.get("r") if real else t.get("unit_r")
    mae = t.get("mae_r") if real else t.get("mae_unit")
    if not _num(r):
        return "看不出"
    beyond, crossed = r <= -1, t["days"] >= 2 and _num(mae) and mae <= -1
    if real:
        return "亏损超过止损才走" if beyond else "越过止损没走，后来收窄" if crossed else "止损内"
    return "无止损·亏损超过 2ATR 才走" if beyond else "无止损·越过 2ATR 没走，后来收窄" if crossed else "无止损·2ATR 内"


def residual_after(t: dict) -> float | None:
    """卖出后 5 个交易日按交易方向的涨跌，扣掉 Beta × 同期 SPY（做空的 SPY 反过来算）：市场模型的残差。没有 Beta 的按 1。"""
    mine, market = (t.get("after_pct") or {}).get(AFTER_DAYS), (t.get("spy_after_pct") or {}).get(AFTER_DAYS)
    if not _num(mine):
        return None
    if not _num(market):
        return mine
    sign = 1 if t.get("direction") == "long" else -1
    beta = t["beta"] if _num(t.get("beta")) else 1.0
    return mine - sign * beta * market


def after_exit(t: dict) -> str:
    """D4 卖出后走势：卖出后 5 个交易日，扣掉 Beta × SPY 以后按交易方向又走了 2 倍 ATR 以上：亏损离场的是割在低点，其余是
    卖早了；反方向走了 2 倍 ATR 以上是卖对了；别的是平稳。单笔分不出运气和能力，要看比例。"""
    move, atr = residual_after(t), t.get("atr_pct")
    if move is None or not _num(atr):
        return "看不出"
    step = AFTER_ATR * atr
    if move >= step:
        r = _units(t)
        loss = r <= -FLAT_R if _num(r) else t["pnl"] < 0
        return "割在低点" if loss else "卖早了"
    if move <= -step:
        return "卖对了"
    return "平稳"


def residual_return(t: dict) -> float | None:
    """持有期间这笔的收益扣掉 Beta × 同期 SPY（%）。"""
    ret, spy = t.get("return_pct"), t.get("spy_pct")
    if not _num(ret) or not _num(spy):
        return None
    sign = 1 if t.get("direction") == "long" else -1
    return ret - sign * (t["beta"] if _num(t.get("beta")) else 1.0) * spy


def attribution(t: dict, leave: str, after: str, policy: Policy) -> str:
    """D6 盈亏主要来自判断还是执行。亏了又扛单、摊低、仓位或风险超了规矩的是「判断错，执行也差」；日内的分不出；卖早了、
    盈利回吐、浮盈到过 0.8 个单位还没赚到是「判断对，执行差」；亏了、卖出以后继续往不利方向走的是「判断错，止损及时」；
    扣掉 Beta × SPY 以后几乎没有超额、盈亏方向跟大盘一样的是「大盘带的」。"""
    loss, m = t["pnl"] < 0, t.get("measures") or {}
    oversized = (m.get("share_pct") or 0) > (policy.limits.get("single_name_pct") or math.inf) \
        or (m.get("risk_pct") or 0) > policy.trade_risk_pct or _loses(t, 0.01)
    if loss and (leave == "扛单后割肉" or t.get("scaling") in ("摊低成本", "摊低又加仓") or oversized):
        return "判断错，执行也差"
    if t["days"] == 0:
        return "日内，不归因"
    if leave == "看不出" and after == "看不出":
        return "看不出"
    mfe = t.get("mfe_r") if _num(t.get("r")) else t.get("mfe_unit")
    if after == "卖早了" or leave == "盈利回吐" or ((loss or leave == "小赚离场") and (mfe or 0) >= 0.8):
        return "判断对，执行差"
    if loss and after == "卖对了":
        return "判断错，止损及时"
    excess, spy = residual_return(t), t.get("spy_pct")
    if _num(excess) and _num(spy) and abs(excess) < 1 and (spy > 0) == (t["pnl"] > 0):
        return "大盘带的"
    if not loss and (excess or 0) > 0:
        return "判断对，执行也对"
    return "看不出"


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
        "追高": t["facets"]["entry"] in CHASE_TYPES,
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
    kind = t.get("kind")
    facets = {
        "setup": setup_of(t) or (PREP if early else "没写打法"),
        "prep": prep(t, system_start),
        "source": "在名单里" if lists else "名单外" if lists is not None else PREP if early else "当时还没有名单",
        "ai": t.get("relation") or "当时没有 AI 结论",
        "earnings": t.get("earnings") or ("不适用（ETF）" if kind == "ETF" or t["symbol"] in LEVERAGED
                                         else "不知道（没有财报日）"),
        "market": TRENDS.get(t.get("spy_trend"), "看不出"),
        "instrument": instrument(t),
        "entry": entry_type(t),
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
        leave, after = exit_type(t), after_exit(t)
        held = trading_calendar.sessions_between(date.fromisoformat(t["entry_date"]), date.fromisoformat(t["exit_date"]))
        equity = t.get("account_equity")
        facets.update({
            "horizon": "日内" if held == 0 else "1–5 个交易日" if held <= 5 else "6–20 个交易日" if held <= 20 else "20 个交易日以上",
            "exit": leave, "stop": stop_discipline(t, setups), "after": after,
            "outcome": _bucket(t["pnl"] / equity * 100 if equity else None, OUTCOMES),
            "attribution": attribution(t, leave, after, policy),
        })
    else:
        facets.update({key: "持仓中" for key in ("horizon", "exit", "stop", "after", "outcome", "attribution")})
    return {"facets": facets, "violations": found, "leveraged": t["symbol"] in LEVERAGED}


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x
