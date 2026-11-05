"""自动标记（docs/tradezella-replace.md 第 4.7 节）：按每天收盘的盈亏和成交记录打，不调模型，门槛都写在这里。

要看「持仓期间每天收盘」的（running）只给隔夜的单子：当天开当天平的日线看不出当天怎么走，不猜，只有最后三种。比平均的那几条
比的是这个账户隔夜的单子（当天平的是 0 天，算进去平均就没了意思）。标记是复盘用的，用到了之后的单子：新的成交进来，老单子的标记可能变。
持仓中的按最新收盘算，第二天可能就不一样了。现金类（短债 ETF）不打，也不进平均（和 trade_tags 一样）。期权取不到合约的日线时没有按收盘算的那几条。
"""
from __future__ import annotations

from statistics import mean, quantiles

UNDERWATER_SHARE = 0.8  # 持仓期间几成的收盘是浮亏算「大部分时间」
HELD_LOSER_TIMES = 2    # 亏损单拿得超过盈利单平均的几倍算「拿着亏的」
LARGE_QUANTILE = 2      # 四分位的第几条线（0 起）以上算大仓位：前 25%；股票和期权分开比

MARKS = ["由绿转红", "由红转绿", "大部分时间浮亏", "全程没浮亏", "回撤大过盈利", "平均以上回落", "拿着亏的", "超过平均持仓",
         "连续亏损", "分批进", "分批出", "大仓位"]


def _total(view: dict) -> float:
    return view["pnl"] if "pnl" in view else (view.get("realized") or 0) + (view.get("unrealized") or 0)


def _average(values: list[float]) -> float | None:
    return mean(values) if values else None


def attach(views: list[dict], running: dict[str, list]) -> None:
    """每笔写上 marks（MARKS 里的，按这个顺序）。"""
    real = [v for v in views if not v.get("cash_like")]
    overnight = [v for v in real if "pnl" in v and v["days"] > 0]
    wins = [v for v in overnight if v["pnl"] > 0]
    avg_win, win_days = _average([v["pnl"] for v in wins]), _average([v["days"] for v in wins])
    avg_days = _average([v["days"] for v in overnight])
    lines = {}
    for asset in ("stock", "option"):
        sizes = [v["quantity"] for v in real if v.get("asset") == asset]
        lines[asset] = quantiles(sizes, n=4, method="inclusive")[LARGE_QUANTILE] if len(sizes) > 1 else None

    def marks_of(v: dict) -> set[str]:
        out, total, days = set(), _total(v), v["days"]
        points = [p[1] for p in running.get(v["id"]) or []]
        if "pnl" not in v and v.get("unrealized") is None and points:  # 持仓中、现价没取到：按最新的收盘算
            total = points[-1]
        if days > 0 and points:
            # 持仓期间的收盘：已平仓的最后一天已经不算持仓；转没转看的是之前的日子和现在
            during, earlier = points[:-1] if "pnl" in v else points, points[:-1]
            if total < 0 and any(x > 0 for x in earlier):
                out.add("由绿转红")
            if total > 0 and any(x < 0 for x in earlier):
                out.add("由红转绿")
            if during:
                if sum(x < 0 for x in during) / len(during) >= UNDERWATER_SHARE:
                    out.add("大部分时间浮亏")
                if min(during) >= 0:
                    out.add("全程没浮亏")
                if total > 0 and -min(during) > total:
                    out.add("回撤大过盈利")
                if avg_win is not None and max(during) > avg_win and total < avg_win:
                    out.add("平均以上回落")
        if days > 0:
            if total < 0 and win_days is not None and days > HELD_LOSER_TIMES * win_days:
                out.add("拿着亏的")
            if avg_days is not None and days > avg_days:
                out.add("超过平均持仓")
        if total < 0 and (v.get("streak") or 0) < 0:
            out.add("连续亏损")
        if v.get("entry_style") == "分批建仓":
            out.add("分批进")
        if v.get("exit_style") == "分批平仓":
            out.add("分批出")
        line = lines.get(v.get("asset"))
        if line is not None and v["quantity"] > line:
            out.add("大仓位")
        return out

    for v in views:
        found = set() if v.get("cash_like") else marks_of(v)
        v["marks"] = [m for m in MARKS if m in found]
