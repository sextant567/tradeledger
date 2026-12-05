"""「投资」页签（方案第 22 节）：所有投资账户合起来。

算哪些钱和每月的「投资涨跌」一样：所有股票，加上非银行账户的余额（monthly.py 就是这么分的），所以这里的总收益等于每月投资涨跌的合计。
用途只用来分开比定投和主动，不决定算不算。手填账户只有月度真数，合起来的都按月算，不插值。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from . import assets, monthly
from .calc import (ONE, ZERO, Converter, D, account_flow_events, account_state, add_months, assets_as_of, day, fx_pools, market_of,
                   has_holdings, index, read_as_of, start_day, synced_pending)
from .journal.journal import parse_option

PERIODS = {"ytd": "今年", "12m": "近 12 个月", "all": "全部"}


def in_range(acct: dict, it: dict) -> bool:
    """银行的现金不算投资，别的都算。"""
    return acct["kind"] != "bank" or "symbol" in it


def holdings(data: dict, today: date, base: str, account_id: int | None = None, states: dict[int, dict] | None = None) -> dict:
    """合并持仓：同一标的跨账户合起来，期权挂到标的下面；账户的余额（券商的现金、基金、理财、期货权益）一个账户一行。
    account_id：只算这一个账户的（对话里问某个账户的持仓）。states：今天的账户算好了的（ledger.load_states）。"""
    ix = index(data)
    market = market_of(data)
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
    detail: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_group: dict[str, dict] = {}
    by_class: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_account: dict[tuple, dict] = {}
    # 选的都是最近的几个月：这段开始时的钱是前一个月底的；前面没有月份的从 0 起，第一次记的数算投进去的
    before = months[len(months) - len(picked) - 1] if picked and len(picked) < len(months) else None
    end = principal = _range_end(before) if before else ZERO
    gained = fx = ZERO
    # 从这段开始的那一天起算：两条都从 1 出发
    series = [{"month": picked[0]["from"].strftime("%Y-%m"), "index": ONE, "bench": ONE if bench else None, "drawdown": ZERO,
               "bench_drawdown": ZERO if bench else None, "value": end, "principal": principal, "invest": ZERO, "fx": ZERO}] if picked else []
    index_ = peak = bench_peak = ONE
    bench_start = _bench_at(bench, picked[0]["from"].isoformat()) if picked and bench else None
    for m in picked:
        for k, v in m["invest_detail"].items():
            detail[k] += v
        month_class: dict[str, Decimal] = defaultdict(lambda: ZERO)
        month_group: dict[str, Decimal] = defaultdict(lambda: ZERO)
        month_account: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for it in m["invest_items"].values():
            by_class[it["class"]] += it["value"]
            month_class[it["class"]] += it["value"]
            month_group[it["group"]] += it["value"]
            g = by_group.setdefault(it["group"], {"key": it["group"], "class": it["class"], "value": ZERO, "accounts": set()})
            g["value"] += it["value"]
            g["accounts"] |= it["accounts"]
        for r in m["accounts"]:
            if r["invest_base"]:
                a = by_account.setdefault(r["account_id"], {"account_id": r["account_id"], "name": r["name"], "value": ZERO})
                a["value"] += r["invest_base"]
                month_account[str(r["account_id"])] += r["invest_base"]
        ret = _month_return(m)
        if ret is not None:
            index_ *= ONE + ret
        peak = max(peak, index_)
        b = _bench_at(bench, m["to"].isoformat()) if bench else None
        b_index = b / bench_start if b and bench_start else None
        bench_peak = max(bench_peak, b_index) if b_index else bench_peak
        # 投资的钱的变化拆三块：投进去的（净转入、新记的账户）、投资涨跌、汇率（上个月底的钱换成这个月底的汇率差多少）
        principal += m["range_flow"] + m["range_new"]
        fx += m["range_base"] - m["range_new"] - end
        gained += m["components"]["invest"]
        end = _range_end(m)
        series.append({"month": m["month"], "index": index_, "bench": b_index, "drawdown": index_ / peak - 1,
                       "bench_drawdown": b_index / bench_peak - 1 if b_index else None, "partial": m["partial"], "value": end, "principal": principal,
                       "invest": gained, "fx": fx, "gain": m["components"]["invest"], "by_class": dict(month_class), "by_group": dict(month_group),
                       "by_account": dict(month_account)})
    gross = detail["price"] + detail["dividend"] + detail["interest"] + detail["other"]
    deepest = min(series, key=lambda x: x["drawdown"], default=None)
    bench_dd = [x["bench_drawdown"] for x in series if x["bench_drawdown"] is not None]
    return {"key": key, "label": PERIODS[key], "gain": gained, "return_pct": (index_ - 1) * 100 if picked else None,
            "max_drawdown": deepest["drawdown"] * 100 if deepest else None, "max_drawdown_month": deepest["month"] if deepest and deepest["drawdown"] else None,
            "bench_max_drawdown": min(bench_dd) * 100 if bench_dd else None,
            "gross": gross, "net": gross + detail["fees"] + detail["margin_interest"] + detail["tax"], "detail": dict(detail),
            "by_group": sorted(by_group.values(), key=lambda g: -abs(g["value"])),
            "by_class": [{"key": k, "label": assets.CLASSES.get(k, k), "value": by_class[k]} for k in assets.CLASSES if by_class.get(k)],
            "by_account": sorted(by_account.values(), key=lambda a: -abs(a["value"])), "series": series}


def fx_split(data: dict, today: date, base: str, states: dict[int, dict] | None = None, hist: dict | None = None) -> dict:
    """本位币拆解：原币的收益折本位币，加纯汇率，减路费。第 8 节的平均成本已经含费用和点差，不能再减一次：
    另算一份不含它们的（fx_pools 的 pure），纯汇率 − 路费 = 第 5 节的汇率赚的。银行不算（钱进进出出的地方，第 5 节）。
    hist：补算时算好的两份外币成本（calc.fx_history，ledger.load_past）；没给的现算。"""
    ix = index(data)
    market = market_of(data)
    conv = Converter(market, base)
    if hist is not None:
        pools, pure = hist["pools"], hist["pure"]
    else:
        pools, pure = fx_pools(data["moves"], conv)["pools"], fx_pools(data["moves"], conv, pure=True)["pools"]
    avg = lambda p, c: p[c]["cost"] / p[c]["qty"] if c in p and p[c]["qty"] > 0 else None  # noqa: E731
    rows: dict[str, dict] = {}
    for aid, acct in ix["accounts"].items():
        if acct["kind"] == "bank":
            continue
        st = (states or {}).get(aid) or account_state(acct, ix, market, today)
        for cur, value in st["values"].items():
            invested = st["invested"].get(cur, ZERO)
            r = conv.rate(cur, today)
            if r is None:
                continue
            row = rows.setdefault(cur, {"currency": cur, "invested": ZERO, "invested_base": ZERO, "value_base": ZERO, "invest_gain": ZERO,
                                        "pure_fx": ZERO, "road": ZERO, "avg_cost": None, "pure_cost": None})
            row["invested"] += invested
            row["value_base"] += value * r
            row["invest_gain"] += (value - invested) * r
            a, b = avg(pools, cur), avg(pure, cur)
            if cur == base or a is None or b is None:
                row["invested_base"] += invested * r
                continue
            row.update(avg_cost=a, pure_cost=b)
            row["invested_base"] += invested * a
            row["pure_fx"] += invested * (r - b)
            row["road"] += invested * (a - b)
    out = sorted(rows.values(), key=lambda x: -x["value_base"])
    total = {k: sum((x[k] for x in out), ZERO) for k in ("invested_base", "value_base", "invest_gain", "pure_fx", "road")}
    total["gain"] = total["invest_gain"] + total["pure_fx"] - total["road"]
    return {"rows": out, "total": total}


def _purpose(acct: dict, data: dict) -> str:
    if acct.get("purpose"):
        return acct["purpose"]
    return "dca" if any(p["account_id"] == acct["id"] for p in data["dca_plans"]) else "active"


def _group_accounts(ix: dict, today: date):
    """和基准比的账户：没销户的；银行只算有股票的；还没开始记的不算。"""
    for aid, acct in ix["accounts"].items():
        if acct.get("closed_on") and day(acct["closed_on"]) <= today:
            continue
        if acct["kind"] == "bank" and not has_holdings(aid, ix):
            continue
        start = start_day(acct, ix)
        if start is not None:
            yield aid, acct, start


def group_flows(data: dict, today: date, base: str) -> dict[int, list[tuple[date, Decimal, Decimal]]]:
    """和基准比的每个账户投进去的每一笔：哪天、按那天的汇率折本位币多少、折美元多少（「同样的出入金都买基准」按美元买）。
    银行只算股票那块：买的付的算投入；第一次记的数当第一笔投入。按过去的日子折，补算时算好存着（ledger.load_past 的 groups）。"""
    ix = index(data)
    market = market_of(data)
    conv, usd = Converter(market, base), Converter(market, "USD")
    out: dict[int, list[tuple[date, Decimal, Decimal]]] = {}
    for aid, acct, start in _group_accounts(ix, today):
        got = out[aid] = []

        def flow(amount: Decimal, cur: str, d: date) -> None:
            got.append((d, conv(amount, cur, d), usd(amount, cur, d)))

        if acct["method"] == "journal":
            prev = ZERO
            for r in ix["journal_reads"]:
                delta = D(r["deposits"]) - prev
                prev = D(r["deposits"])
                if delta:
                    flow(delta, "USD", day(r["day"]))
            read = read_as_of(ix["journal_reads"], today)
            for leg in synced_pending(aid, ix, read, today) if read else []:  # 券商记录还没到的转账：现值算了，投入也要算
                flow(leg["amount"], "USD", leg["date"])
        elif acct["kind"] == "bank":  # 只算股票那块
            s0 = account_state(acct, ix, market, start)
            for cur, v in s0["values"].items():
                if v - s0["cash"].get(cur, ZERO):
                    flow(v - s0["cash"].get(cur, ZERO), cur, start)
            for t in ix["trades_by_account"].get(aid, []):
                if day(t["on_date"]) > start:
                    flow(D(t["amount"]) if t["side"] == "buy" else -D(t["amount"]), t["currency"], day(t["on_date"]))
        else:
            for cur, v in account_state(acct, ix, market, start)["values"].items():
                if v:
                    flow(v, cur, start)
            for e in account_flow_events(aid, ix):
                if e["role"] != "trade" and e["date"] is not None and start < e["date"] <= today:
                    flow(e["amount"], e["currency"], e["date"])
    return out


def groups(data: dict, today: date, base: str, bench: list[tuple[str, Decimal]], bench_name: str | None,
           states: dict[int, dict] | None = None, flows: dict[int, list] | None = None) -> list[dict]:
    """定投、主动分开，和「同样的出入金都买基准」比。投进去的每一笔见 group_flows（flows：补算时算好的，没给的现算），
    现值按今天的。"""
    ix = index(data)
    market = market_of(data)
    conv = Converter(market, base)
    flows = group_flows(data, today, base) if flows is None else flows
    out: dict[str, dict] = {}
    last = bench[-1][1] if bench else None
    for aid, acct, _start in _group_accounts(ix, today):
        st = (states or {}).get(aid) or account_state(acct, ix, market, today)
        key = _purpose(acct, data)
        g = out.setdefault(key, {"key": key, "label": {"dca": "定投", "active": "主动"}[key], "accounts": [], "invested": ZERO, "value": ZERO, "units": ZERO})
        g["accounts"].append(acct["name"])
        for d, in_base, in_usd in flows[aid]:
            g["invested"] += in_base
            price = _bench_at(bench, d.isoformat())
            if price:
                g["units"] += in_usd / price
        if acct["method"] == "journal":
            g["value"] += conv(st["values"].get("USD", ZERO), "USD", today)
        elif acct["kind"] == "bank":  # 只算股票那块
            for cur, v in st["values"].items():
                g["value"] += conv(v - st["cash"].get(cur, ZERO), cur, today)
        else:
            for cur, v in st["values"].items():
                g["value"] += conv(v, cur, today)
    rows = []
    for g in sorted(out.values(), key=lambda g: g["key"] != "dca"):
        shadow = conv(g["units"] * last, "USD", today) if bench and last else None
        rows.append({**{k: g[k] for k in ("key", "label", "accounts", "invested", "value")}, "gain": g["value"] - g["invested"], "shadow": shadow,
                     "diff": g["value"] - shadow if shadow is not None else None, "bench": bench_name})
    return rows


def build(data: dict, today: date, base: str = "CNY", report: dict | None = None, states: dict[int, dict] | None = None,
          hist: dict | None = None, flows: dict[int, list] | None = None) -> dict:
    """report 是按 base 的整份每月、states 是今天的账户，hist、flows 是按过去的日子折的外币成本、每个账户投进去的每一笔
    （页面上读补算时算好的，ledger.load_monthly、load_states、load_past）；没给的现算。"""
    report = report or monthly.build_monthly(data, today, base)
    bench_name, bench = _benchmark(data)
    months = report["months"]
    return {"base": base, "today": today, "holdings": holdings(data, today, base, states=states),
            "periods": {k: period(months, k, today, bench) for k in PERIODS}, "fx": fx_split(data, today, base, states, hist),
            "groups": groups(data, today, base, bench, bench_name, states, flows), "bench": bench_name,
            "places": assets.PLACES, "classes": assets.CLASSES, "missing_rates": report["missing_rates"]}
