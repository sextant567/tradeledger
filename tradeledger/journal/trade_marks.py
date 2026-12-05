"""自动标记（docs/tradezella-replace.md 第 4.7 节）：按成交记录打，不调模型，门槛都写在这里。

按持仓期间每天收盘打的六种（由绿转红、由红转绿、大部分时间浮亏、全程没浮亏、回撤大过盈利、平均以上回落）11-27 和按天的盈亏
一起删了（这个账本不做日线分析）。比平均的那几条比的是这个账户隔夜的单子（当天平的是 0 天，算进去平均就没了意思）。标记是复盘用的，
用到了之后的单子：新的成交进来，老单子的标记可能变。现金类（短债 ETF）不打，也不进平均（和 trade_tags 一样）。
"""
from __future__ import annotations

from statistics import mean, quantiles

HELD_LOSER_TIMES = 2    # 亏损单拿得超过盈利单平均的几倍算「亏损持有过久」
LARGE_QUANTILE = 2      # 四分位的第几条线（0 起）以上算大仓位：前 25%；股票和期权分开比

MARKS = ["亏损持有过久", "超过平均持仓", "连续亏损", "分批建仓", "分批平仓", "大仓位"]


def _total(view: dict) -> float:
    return view["pnl"] if "pnl" in view else (view.get("realized") or 0) + (view.get("unrealized") or 0)


def _average(values: list[float]) -> float | None:
    return mean(values) if values else None


def attach(views: list[dict]) -> None:
    """每笔写上 marks（MARKS 里的，按这个顺序）。"""
    real = [v for v in views if not v.get("cash_like")]
    overnight = [v for v in real if "pnl" in v and v["days"] > 0]
    win_days = _average([v["days"] for v in overnight if v["pnl"] > 0])
    avg_days = _average([v["days"] for v in overnight])
    lines = {}
    for asset in ("stock", "option"):
        sizes = [v["quantity"] for v in real if v.get("asset") == asset]
        lines[asset] = quantiles(sizes, n=4, method="inclusive")[LARGE_QUANTILE] if len(sizes) > 1 else None

    def marks_of(v: dict) -> set[str]:
        out, total, days = set(), _total(v), v["days"]
        if days > 0:
            if total < 0 and win_days is not None and days > HELD_LOSER_TIMES * win_days:
                out.add("亏损持有过久")
            if avg_days is not None and days > avg_days:
                out.add("超过平均持仓")
        if total < 0 and (v.get("streak") or 0) < 0:
            out.add("连续亏损")
        if v.get("entry_style") == "分批建仓":
            out.add("分批建仓")
        if v.get("exit_style") == "分批平仓":
            out.add("分批平仓")
        line = lines.get(v.get("asset"))
        if line is not None and v["quantity"] > line:
            out.add("大仓位")
        return out

    for v in views:
        found = set() if v.get("cash_like") else marks_of(v)
        v["marks"] = [m for m in MARKS if m in found]
