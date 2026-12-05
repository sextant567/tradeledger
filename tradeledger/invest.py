"""所有投资账户合起来（方案第 22 节）：总览的「今年投资收益率」，对话、飞书问投资收益、持仓。投资页 12-05 删了。

算哪些钱和每月的「投资涨跌」一样：所有股票，加上非银行账户的余额（monthly.py 就是这么分的），所以这里的总收益等于每月投资涨跌的合计。
手填账户只有月度真数，合起来的都按月算，不插值。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from . import assets, monthly
from .calc import ONE, ZERO, Converter, D, Market, add_months, assets_as_of, index
from .journal.journal import parse_option

PERIODS = {"ytd": "今年", "12m": "近 12 个月", "all": "全部"}


def in_range(acct: dict, it: dict) -> bool:
    """银行的现金不算投资，别的都算。"""
    return acct["kind"] != "bank" or "symbol" in it


def holdings(data: dict, today: date, base: str, account_id: int | None = None, states: dict[int, dict] | None = None) -> dict:
    """持仓（对话里问的）：同一标的跨账户合起来，期权挂到标的下面；账户的余额（券商的现金、基金、理财、期货权益）一个账户一行。
    account_id：只算这一个账户的。states：今天的账户算好了的（ledger.load_states）。"""
    ix = index(data)
    market = Market(data["rates"], data["prices"])
    conv = Converter(market, base)
    now = assets_as_of(ix, market, today, base, states=states)
    tags = assets.Tags(data)
    opened: dict[int, dict[str, list]] = {aid: {r[0]: r for r in (body.get("open") or [])} for aid, body in (data.get("journal_ledger") or {}).items()}
    rows: dict[str, dict] = {}
    balances: list[dict] = []
    for aid, acct in ix["accounts"].items():
        if account_id is not None and aid != account_id:
            continue
        for it in assets.account_items(acct, now["states"][aid], ix, tags, today):
            if not in_range(acct, it):
                continue
            v = conv(it["value"], it["currency"], today)
            if "symbol" not in it:
                if it["value"]:
                    balances.append({"account_id": aid, "name": acct["name"], "class": it["class"], "place": it["place"], "currency": it["currency"],
                                     "value": it["value"], "value_base": v})
                continue
            option = parse_option(it["symbol"])
            r = rows.setdefault(it["key"], {"key": it["key"], "name": tags.profile(it["key"]).get("name"), "class": it["class"], "places": [],
                                            "currency": it["currency"], "quantity": ZERO, "value": ZERO, "value_base": ZERO, "cost": ZERO, "cost_known": True,
                                            "accounts": [], "options": []})
            r["value_base"] += v
            r["value"] += it["value"] if it["currency"] == r["currency"] else ZERO
            if acct["name"] not in r["accounts"]:
                r["accounts"].append(acct["name"])
            if it["place"] not in r["places"]:  # 没标的跟账户走：同一只放在几个地区的账户里就有几个
                r["places"].append(it["place"])
            held = opened.get(aid, {}).get(it["symbol"])
            cost = it.get("cost") if acct["method"] != "journal" else (D(held[2]) if held else None)
            if option:
                r["options"].append({"symbol": it["symbol"], "quantity": it["quantity"], "value_base": v, "account": acct["name"]})
            else:
                r["class"] = it["class"]  # 只有期权的是期权，有正股的算正股
                r["quantity"] += it["quantity"]
            if cost is None:
                r["cost_known"] = False
            else:
                r["cost"] += cost
    total = sum((r["value_base"] for r in rows.values()), ZERO) + sum((b["value_base"] for b in balances), ZERO)
    out = sorted(rows.values(), key=lambda r: -abs(r["value_base"]))
    for r in out:
        r["share"] = r["value_base"] / total * 100 if total else None
        r["gain"] = r["value"] - r["cost"] if r["cost_known"] else None
    risky = [r for r in out if r["class"] != "cash"]
    return {"rows": out, "balances": sorted(balances, key=lambda b: -abs(b["value_base"])), "total": total,
            "top1": risky[0]["share"] if risky and total else None,
            "top5": sum((r["share"] for r in risky[:5]), ZERO) if risky and total else None}


def _month_return(m: dict) -> Decimal | None:
    """Modified Dietz：这个月投资涨跌 ÷（月初投资范围的现值 + 净投入的一半）。分母不是正数（空账户）的不算。"""
    denom = m["range_base"] + m["range_flow"] / 2
    return m["components"]["invest"] / denom if denom > 0 else None


def _benchmark(data: dict) -> tuple[str | None, list[tuple[str, Decimal]]]:
    for body in (data.get("journal_ledger") or {}).values():
        rows = [(d, D(v)) for d, v in body.get("benchmark") or [] if v]
        if rows:  # 取不到基准时每天都是空的
            return body.get("benchmark_name"), rows
    return None, []


def _bench_at(series: list[tuple[str, Decimal]], d: str) -> Decimal | None:
    got = None
    for when, v in series:
        if when > d:
            break
        got = v
    return got if got is not None else (series[0][1] if series else None)


def _range_end(m: dict) -> Decimal:
    """这个月底投资范围值多少，按这个月底的汇率。"""
    return m["range_base"] + m["range_flow"] + m["components"]["invest"]


def period(months: list[dict], key: str, today: date, bench: list[tuple[str, Decimal]]) -> dict:
    if key == "ytd":
        picked = [m for m in months if m["month"].startswith(str(today.year))]
    elif key == "12m":
        cut = add_months(today.replace(day=1), -11).strftime("%Y-%m")
        picked = [m for m in months if m["month"] >= cut]
    else:
        picked = months
    by_class: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_account: dict[tuple, dict] = {}
    gained = ZERO
    # 从这段开始的那一天起算：两条都从 1 出发
    series = [{"month": picked[0]["from"].strftime("%Y-%m"), "index": ONE, "bench": ONE if bench else None, "drawdown": ZERO,
               "bench_drawdown": ZERO if bench else None}] if picked else []
    index_ = peak = bench_peak = ONE
    bench_start = _bench_at(bench, picked[0]["from"].isoformat()) if picked and bench else None
    for m in picked:
        for it in m["invest_items"].values():
            by_class[it["class"]] += it["value"]
        for r in m["accounts"]:
            if r["invest_base"]:
                a = by_account.setdefault(r["account_id"], {"account_id": r["account_id"], "name": r["name"], "value": ZERO})
                a["value"] += r["invest_base"]
        ret = _month_return(m)
        if ret is not None:
            index_ *= ONE + ret
        peak = max(peak, index_)
        b = _bench_at(bench, m["to"].isoformat()) if bench else None
        b_index = b / bench_start if b and bench_start else None
        bench_peak = max(bench_peak, b_index) if b_index else bench_peak
        gained += m["components"]["invest"]
        series.append({"month": m["month"], "index": index_, "bench": b_index, "drawdown": index_ / peak - 1,
                       "bench_drawdown": b_index / bench_peak - 1 if b_index else None, "partial": m["partial"]})
    deepest = min(series, key=lambda x: x["drawdown"], default=None)
    bench_dd = [x["bench_drawdown"] for x in series if x["bench_drawdown"] is not None]
    return {"key": key, "label": PERIODS[key], "gain": gained, "return_pct": (index_ - 1) * 100 if picked else None,
            "max_drawdown": deepest["drawdown"] * 100 if deepest else None, "bench_max_drawdown": min(bench_dd) * 100 if bench_dd else None,
            "by_class": [{"key": k, "label": assets.CLASSES.get(k, k), "value": by_class[k]} for k in assets.CLASSES if by_class.get(k)],
            "by_account": sorted(by_account.values(), key=lambda a: -abs(a["value"])), "series": series}


def build(data: dict, today: date, base: str = "CNY", report: dict | None = None) -> dict:
    """report 是按 base 的整份每月（页面上读入库时算好的，ledger.load_monthly）；没给的现算。
    empty：哪个月底都没有投资的钱（没有投资账户），总览不写今年投资收益率。"""
    report = report or monthly.build_monthly(data, today, base)
    bench_name, bench = _benchmark(data)
    months = report["months"]
    return {"base": base, "today": today, "empty": not any(_range_end(m) for m in months),
            "periods": {k: period(months, k, today, bench) for k in PERIODS}, "bench": bench_name, "missing_rates": report["missing_rates"]}
