"""资产类别和资产在哪（方案第 22 节）：一个账户里的钱按「是什么」分开，加起来等于账户的现值。

- 类别：券商里的现金算现金，银行里的股票算股票，当现金用的短债 ETF 算现金。嘉信的现金和持仓从 account_snapshots 取（account_state 只给总数）
- 在哪：钱放在哪是账户的地区（calc.assets_as_of 的 by_region）；资产在哪也跟账户的地区走，股票、ETF、基金、理财能手动标
  （asset_tags，key 是代码或者 a<账户编号>，期权跟着标的），标了的按标的算（12-05 改的：以前股票看 Yahoo 的发行人所在国，ETF、基金、理财没标的写未知）
- 多快能用上（12-05）：随时能用（内地的现金，和 calc.build_summary 的「内地的现金」同一个口径）、几天能到（境外的现金、
  短债 ETF、在途）、要卖才有（股票、基金、期权）、锁住的（理财和保险、期货权益）
- 目标配置（12-05）：每类资产占资产合计的目标，存在 settings 的 targets；差几个百分点以上算离得远
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from decimal import Decimal

from .calc import ZERO, Converter, D, Market, assets_as_of, has_holdings, index, polaris_as_of
from .db import Refused
from .journal.etfs import CASH_LIKE, all_etfs
from .journal.journal import parse_option

CLASSES = {"cash": "现金", "stock": "股票", "fund": "基金", "wealth": "理财和保险", "option": "期权", "futures": "期货权益", "other": "其他"}
PLACES = {"cn": "内地", "hk": "香港", "us": "美国", "sg": "新加坡", "other": "其他"}
BALANCE_CLASS = {"bank": "cash", "broker": "cash", "futures": "futures", "fund": "fund", "wealth": "wealth", "other": "other"}
LIQUIDITY = {"now": "随时能用", "days": "几天能到", "sell": "要卖才有", "locked": "锁住的"}
TARGET_CLASSES = ("cash", "stock", "fund", "wealth", "option", "futures")  # 能定目标的几类；「其他」是分不开的，不定
TARGET_BAND = 5  # 默认差 5 个百分点以上算离得远
_etfs: set[str] = set()


def _is_listed_etf(symbol: str) -> bool:
    if not _etfs:
        _etfs.update(e.symbol for e in all_etfs())
    return symbol in _etfs


class Tags:
    """标的的类别、所在国和手动标的；load_all 读出来的几张表。"""

    def __init__(self, data: dict):
        self.profiles = {r["symbol"]: r for r in data.get("symbol_profiles") or []}
        self.tags = {t["key"]: t for t in data.get("asset_tags") or []}
        self.snapshots = {(r["account_id"], r["day"]): r for r in data.get("journal_snapshots") or []}

    def profile(self, symbol: str) -> dict:
        """存的是 Yahoo 的写法：嘉信的 BRK.B 存成 BRK-B。"""
        return self.profiles.get(symbol) or self.profiles.get(symbol.replace(".", "-")) or {}

    def symbol_class(self, symbol: str) -> str:
        if parse_option(symbol) is not None:
            return "option"
        if symbol in CASH_LIKE:
            return "cash"
        if self.profile(symbol).get("type") == "ETF" or _is_listed_etf(symbol):
            return "fund"
        return "stock"

    def symbol_place(self, symbol: str, acct: dict) -> str:
        """手动标了的按标的，没标的跟账户走；期权看标的有没有标。"""
        option = parse_option(symbol)
        tag = self.tags.get(option.underlying if option else symbol)
        return tag["region"] if tag else acct["region"]

    def balance_place(self, acct: dict, cls: str) -> str:
        tag = self.tags.get(f"a{acct['id']}") if cls in ("fund", "wealth") else None
        return tag["region"] if tag else acct["region"]


def _item(key: str, label: str, cls: str, place: str, currency: str, value: Decimal, acct: dict, can_tag: bool) -> dict:
    return {"key": key, "label": label, "class": cls, "place": place, "currency": currency, "value": value,
            "account_id": acct["id"], "can_tag": can_tag}


def account_items(acct: dict, st: dict, ix: dict, tags: Tags, as_of: date) -> list[dict]:
    """一个账户某天的钱分开，加起来等于 st["values"]；st 是那天的 account_state。"""
    if st.get("closed"):
        return []
    if acct["method"] == "polaris":
        return _synced_items(acct, st, ix, tags, as_of)
    out = []
    for cur, v in st["cash"].items():
        cls = BALANCE_CLASS[acct["kind"]]
        out.append({**_item(f"a{acct['id']}", acct["name"], cls, tags.balance_place(acct, cls), cur, v, acct, cls in ("fund", "wealth")),
                    "balance": True})
    for p in st["positions"]:
        if p.get("value") is not None:
            out.append({**_position_item(p["symbol"], p["currency"], p["value"], acct, tags), "symbol": p["symbol"], "quantity": p["quantity"],
                        "cost": p.get("cost")})
    return out


def _position_item(symbol: str, currency: str, value: Decimal, acct: dict, tags: Tags) -> dict:
    cls = tags.symbol_class(symbol)
    option = parse_option(symbol)
    key = option.underlying if option else symbol
    return _item(key, key, cls, tags.symbol_place(symbol, acct), currency, value, acct, cls != "cash")


def _synced_items(acct: dict, st: dict, ix: dict, tags: Tags, as_of: date) -> list[dict]:
    read = polaris_as_of(ix["polaris_reads"], as_of)
    if not read:
        return []
    equity = D(read["equity"])
    pending = st["pending"]  # 券商记录还没到的转账（calc.synced_pending）算现金
    snap = tags.snapshots.get((acct["id"], read["day"])) if read.get("source") in ("journal", "history") else None
    if snap is None:  # 这天的净值不是交易日志算的，分不开
        out = [_item(f"a{acct['id']}", acct["name"], "other", acct["region"], "USD", equity, acct, False)]
        if pending:
            out.append(_item(f"a{acct['id']}", acct["name"], "cash", acct["region"], "USD", pending, acct, False))
        return out
    out = [{**_position_item(p["symbol"], "USD", D(p["value"] or 0), acct, tags), "symbol": p["symbol"], "quantity": D(p["quantity"]), "cost": None}
           for p in json.loads(snap["positions"])]
    cash = equity + pending - sum((x["value"] for x in out), ZERO)  # 现金：净值减持仓，加起来一定等于现值
    out.append(_item(f"a{acct['id']}", acct["name"], "cash", acct["region"], "USD", cash, acct, False))
    return out


def liquidity_of(it: dict, acct: dict, ix: dict) -> str:
    """多快能用上：内地的现金（内地的银行、券商的余额，别的账户有持仓的现金那一块，和 calc.build_summary 的 cash 一样）随时能用；
    别的现金（境外的、嘉信的、短债 ETF）几天能到；理财和保险、期货权益（保证金）锁住的；分不开的嘉信净值算要卖的。"""
    if (it.get("balance") and acct["region"] == "cn" and acct["method"] != "polaris"
            and (acct["kind"] in ("bank", "broker") or has_holdings(acct["id"], ix))):
        return "now"
    cls = it["class"]
    if cls == "cash":
        return "days"
    if cls in ("wealth", "futures") or (cls == "other" and acct["kind"] != "broker"):
        return "locked"
    return "sell"


def held_symbols(data: dict) -> list[str]:
    """手记账户持仓和买卖的代码：所在国、类别要问 Yahoo 的（导入账户的在交易日志重算时问）。"""
    return sorted({r["symbol"] for r in [*data["positions"], *data["trades"]]})


def breakdown(data: dict, today: date, base: str = "CNY") -> dict:
    """今天的资产按类别、按资产在哪，合计都是资产合计（含在途）；tag_items 是能手动标的那些，没标的排在前面。
    没标的同一只放在几个地区的账户里，就有几个地区（places）。"""
    ix = index(data)
    market = Market(data["rates"], data["prices"])
    conv = Converter(market, base)
    now = assets_as_of(ix, market, today, base)
    tags = Tags(data)
    by_class: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_place: dict[str, Decimal] = defaultdict(lambda: ZERO)
    liquidity: dict[str, Decimal] = defaultdict(lambda: ZERO)
    risk = ZERO  # 股票、基金、期权、期货权益：跟着行情涨跌的
    can_tag: dict[str, dict] = {}
    for aid, acct in ix["accounts"].items():
        for it in account_items(acct, now["states"][aid], ix, tags, today):
            v = conv(it["value"], it["currency"], today)
            by_class[it["class"]] += v
            by_place[it["place"]] += v
            tier = liquidity_of(it, acct, ix)
            liquidity[tier] += v
            if tier == "sell" or it["class"] == "futures":
                risk += v
            if it["can_tag"]:
                row = can_tag.setdefault(it["key"], {"key": it["key"], "label": it["label"], "class": it["class"], "places": [],
                                                     "value": ZERO, "tag": tags.tags.get(it["key"])})
                row["value"] += v
                if it["place"] not in row["places"]:
                    row["places"].append(it["place"])
    transit = now["by_region"].get("transit", ZERO)
    liquidity["days"] += transit  # 在途的过几天就到
    named = lambda names, got: [{"key": k, "label": label, "value": got[k]} for k, label in names.items() if got.get(k)]  # noqa: E731
    return {"by_class": named(CLASSES, by_class), "by_place": named(PLACES, by_place), "transit": transit,
            "liquidity": named(LIQUIDITY, liquidity), "risk": risk,
            "tag_items": sorted(can_tag.values(), key=lambda r: (r["tag"] is not None, -abs(r["value"])))}


def targets_of(settings: dict) -> dict | None:
    """存着的目标配置（settings 的 targets）：{"classes": {类别: 百分之几}, "band": 差几个百分点算离得远}；没定的回 None。"""
    raw = settings.get("targets")
    if not raw:
        return None
    try:
        t = json.loads(raw)
        return {"classes": {k: D(t["classes"].get(k) or 0) for k in TARGET_CLASSES}, "band": D(t.get("band") or TARGET_BAND)}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def clean_targets(body: dict) -> dict | None:
    """页面上填的目标配置：每类 0 到 100 的整数，空着算 0，加起来要正好是 100；几类都空着是不定了（清掉）。
    band 空着是 TARGET_BAND。不对的抛 db.Refused，说中文。"""
    got = {k: body.get(k) for k in TARGET_CLASSES}
    if all(v is None for v in got.values()):
        return None
    classes = {k: int(v or 0) for k, v in got.items()}
    bad = [CLASSES[k] for k, v in classes.items() if not 0 <= v <= 100]
    if bad:
        raise Refused(f"{'、'.join(bad)}要在 0 到 100 之间")
    total = sum(classes.values())
    if total != 100:
        raise Refused(f"几类加起来要是 100，现在是 {total}")
    band = TARGET_BAND if body.get("band") is None else body["band"]
    if not 1 <= int(band) <= 50:
        raise Refused("差几个百分点算离得远：要在 1 到 50 之间")
    return {"classes": classes, "band": int(band)}


def allocation(b: dict, targets: dict | None) -> dict | None:
    """现在的配置和目标比：每类占资产合计（含在途）的百分之几，和资产构成的横条一样，负的（卖出的期权）不算占比；
    drift 是现在减目标，差 band 个百分点以上的 far。没定目标的回 None；「其他」分不开，不比。"""
    if not targets:
        return None
    vals = {r["key"]: r["value"] for r in b["by_class"]}
    total = sum((v for v in vals.values() if v > 0), ZERO) + max(b["transit"], ZERO)
    band = targets["band"]
    rows = []
    for k in TARGET_CLASSES:
        v, target = vals.get(k, ZERO), targets["classes"][k]
        if not v and not target:
            continue
        pct = v / total * 100 if total and v > 0 else ZERO
        rows.append({"key": k, "label": CLASSES[k], "value": v, "pct": pct, "target": target, "drift": pct - target,
                     "far": abs(pct - target) >= band})
    return {"band": band, "rows": rows}
