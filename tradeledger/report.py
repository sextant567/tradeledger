"""月度、年度报表（方案第 27 节，12-05 加的）：每月底、每年底每个账户和每笔贷款有多少，每月、每年的收支，每年每个账户的账。

数都是 monthly.build_monthly 算好的，这里只换个摆法、按年加起来，不另算：

- 每个账户每种货币每月底的数是那个月那一行的 end，折本位币按月底的汇率（end_base）；还没开始记的月份没有这一格。
  每年底的数是那年最后一个月的（今年是到今天）
- 收支是每月净资产变化拆开的几块（components）和新记的；一年的是那年每个月的合计，加起来等于那年净资产的变化
- 每年每个账户的账：年初是上年底的数，年中才开始记的账户年初是 0、开始那天的数写在「新记的」（不然合计的年初比上年底多出一块），
  进出是每个月的合计，年末是最后一个月的 end。原币的年初 + 新记的 + 进出 + 没记的 = 年末；折本位币的进出按每个月底的汇率，
  多一列汇率（每月月初的数 × 那个月汇率的变化），年初 + 新记的 + 进出 + 没记的 + 汇率 = 年末
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from . import monthly
from .calc import ZERO, day

REGION_ORDER = ["us", "hk", "cn", "sg", "other"]  # 和账户页一样的先后（方案第 5 节「账户页的先后」）
KIND_ORDER = ["broker", "futures", "fund", "wealth", "other", "bank"]
REGION_NAME = {"us": "美国", "hk": "香港", "cn": "内地", "sg": "新加坡", "other": "其他"}
TUCKED = "tucked"  # 收起来的、关掉的放最后一组
# 每年每个账户的账的几列进出：转进转出含和还没开始记的账户之间的（新记的那部分），和「每月」页一样
FLOWS = ["income", "other_in", "transfer", "loans", "spent", "residual_spend", "residual_invest"]


def build(data: dict, today: date, base: str = "CNY") -> dict:
    return from_monthly(monthly.build_monthly(data, today, base), data, today)


def from_monthly(rep: dict, data: dict, today: date) -> dict:
    months = rep["months"]
    keys = [m["month"] for m in months]
    by_year: dict[str, list[dict]] = defaultdict(list)
    for m in months:
        by_year[m["month"][:4]].append(m)
    accounts = _accounts(months, data, today)
    order = {a["id"]: i for i, a in enumerate(accounts)}
    return {
        "base": rep["base"], "today": today, "missing_rates": rep["missing_rates"],
        "months": [{"key": m["month"], "to": m["to"], "partial": m["partial"]} for m in months],
        "years": [{"key": y, "to": ms[-1]["to"], "partial": ms[-1]["partial"], "last": ms[-1]["month"]} for y, ms in by_year.items()],
        "groups": [{"key": k, "label": REGION_NAME[k]} for k in REGION_ORDER] + [{"key": TUCKED, "label": "收起来的、关掉的"}],
        "accounts": accounts,
        "loans": _loans(months),
        "transit": {m["month"]: {"base": m["by_region_end"].get("transit", ZERO), "by_currency": m["transit_end"]} for m in months},
        "totals": {m["month"]: {"assets": m["assets_end"], "debt": m["debt_end"], "net": m["net_end"]} for m in months},
        "flows": {m["month"]: _flows([m]) for m in months},
        "year_flows": {y: _flows(ms) for y, ms in by_year.items()},
        "year_accounts": {y: _year_accounts(ms, order) for y, ms in by_year.items()},
        "first_month": keys[0] if keys else None,
    }


def _accounts(months: list[dict], data: dict, today: date) -> list[dict]:
    """每个账户一条，下面每种货币每月底的数；按账户页的先后排：地区、类型、最近一个月折本位币大的在上，收起来的、关掉的最后。"""
    meta = {a["id"]: a for a in data["accounts"]}
    out: dict[int, dict] = {}
    for m in months:
        for r in m["accounts"]:
            a = meta[r["account_id"]]
            closed = bool(a.get("closed_on")) and day(a["closed_on"]) <= today
            x = out.setdefault(a["id"], {"id": a["id"], "name": a["name"], "region": a["region"], "kind": a["kind"],
                                         "group": TUCKED if a.get("tucked") or closed else a["region"],
                                         "closed": closed, "started": None, "currencies": {}})
            if r["new"]:
                x["started"] = r["from_day"]
            c = x["currencies"].setdefault(r["currency"], {"currency": r["currency"], "end": {}})
            c["end"][m["month"]] = {"amount": r["end"], "base": r["end_base"]}
    last = months[-1]["month"] if months else None

    def latest(a: dict) -> Decimal:
        return sum((c["end"].get(last, {}).get("base", ZERO) for c in a["currencies"]), ZERO)

    for a in out.values():
        a["currencies"] = sorted(a["currencies"].values(), key=lambda c: (-abs(c["end"].get(last, {}).get("base", ZERO)), c["currency"]))
    return sorted(out.values(), key=lambda a: (a["group"] == TUCKED, a["closed"], REGION_ORDER.index(a["region"]) if a["region"] in REGION_ORDER else 99,
                                               KIND_ORDER.index(a["kind"]) if a["kind"] in KIND_ORDER else 99, -round(latest(a)), a["id"]))


def _loans(months: list[dict]) -> list[dict]:
    """每笔贷款每月底剩多少本金；一直是 0 的（还没放款、早还清了）也给，页面上只画看的那段有数的。"""
    out: dict[int, dict] = {}
    for m in months:
        for x in m["loans_end"]:
            got = out.setdefault(x["loan_id"], {"id": x["loan_id"], "name": x["name"], "currency": x["currency"], "end": {}})
            got["end"][m["month"]] = {"amount": x["end"], "base": x["end_base"]}
    return list(out.values())


def _flows(ms: list[dict]) -> dict:
    """几个月的收支加起来：工资等收入按名目分开（折本位币按到账那个月底的汇率），利息和手续费合成一块，和「每月」页一样。
    收入 + 其他进来的 + 花销 + 利息和手续费 + 投资涨跌 + 汇率 = 净资产变化；上期末 + 新记的 + 变化 = 期末。"""
    comps = {k: sum((m["components"][k] for m in ms), ZERO) for k in monthly.COMPONENTS}
    items: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for m in ms:
        for it in m["income_items"]:
            items[it["name"]] += it["base"]
    return {"income": comps["income"], "income_items": [{"name": k, "base": v} for k, v in sorted(items.items(), key=lambda kv: -kv[1])],
            "other_in": comps["other_in"], "spend": comps["spend"], "cost": comps["interest"] + comps["costs"],
            "invest": comps["invest"], "fx": comps["fx"],
            "change": sum((m["change"] for m in ms), ZERO), "opening": sum((m["opening"] for m in ms), ZERO),
            "net_prev": ms[0]["net_prev"], "net_end": ms[-1]["net_end"]}


def _year_accounts(ms: list[dict], order: dict[int, int]) -> list[dict]:
    """一年里每个账户每种货币的账：年初、新记的、几样进出、没记的、年末，原币一份、折本位币一份（折本位币的多一列汇率）。"""
    out: dict[tuple, dict] = {}
    for m in ms:
        for r in m["accounts"]:
            r0, r1 = r["rate_start"], r["rate_end"]
            x = out.get((r["account_id"], r["currency"]))
            if x is None:
                x = out[(r["account_id"], r["currency"])] = {
                    "account_id": r["account_id"], "name": r["name"], "currency": r["currency"],
                    "started": r["from_day"] if r["new"] else None,
                    "orig": {"start": ZERO, "new": ZERO, **{k: ZERO for k in FLOWS}},
                    "base": {"start": ZERO, "new": ZERO, **{k: ZERO for k in FLOWS}, "fx": ZERO}}
                k = "new" if r["new"] else "start"  # 这一年才开始记的：开始那天的数是新记的
                x["orig"][k] = r["start"]
                x["base"][k] = r["start"] * r0
            flows = {"income": r["income"], "other_in": r["other_in"], "transfer": r["internal"] + r["opening"], "loans": r["loans"],
                     "spent": r["spent"], "residual_spend": r["residual_spend"], "residual_invest": r["residual_invest"]}
            for k, v in flows.items():
                x["orig"][k] += v
                x["base"][k] += v * r1
            x["base"]["fx"] += r["start"] * (r1 - r0)
            x["orig"]["end"] = r["end"]
            x["base"]["end"] = r["end_base"]
    return sorted(out.values(), key=lambda x: (order.get(x["account_id"], 1 << 30), -abs(x["base"]["end"]), x["currency"]))
