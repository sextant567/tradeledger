"""资产类别和资产在哪（方案第 22 节）：一个账户里的钱按「是什么」分开，加起来等于账户的现值。

- 类别：券商里的现金算现金，银行里的股票算股票，当现金用的短债 ETF 算现金。嘉信的现金和持仓从 account_snapshots 取（account_state 只给总数）
- 在哪：钱放在哪是账户的地区（calc.assets_as_of 的 by_region）；资产在哪看标的：现金跟账户走，股票看发行人所在国（Yahoo 的 country），
  期权看标的，ETF、基金、理财取不到真实分布，手动标（asset_tags，key 是代码或者 a<账户编号>），没标的写未知
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from decimal import Decimal

from .calc import ZERO, Converter, D, Market, assets_as_of, index, polaris_as_of
from .journal.etfs import CASH_LIKE, all_etfs
from .journal.journal import parse_option

CLASSES = {"cash": "现金", "stock": "股票", "fund": "基金", "wealth": "理财和保险", "option": "期权", "futures": "期货权益", "other": "其他"}
PLACES = {"cn": "内地", "hk": "香港", "us": "美国", "sg": "新加坡", "other": "其他", "unknown": "未知"}
BALANCE_CLASS = {"bank": "cash", "broker": "cash", "futures": "futures", "fund": "fund", "wealth": "wealth", "other": "other"}
COUNTRY = {"United States": "us", "China": "cn", "Hong Kong": "hk", "Singapore": "sg"}  # Yahoo 的 country，别的国家都算其他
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
        option = parse_option(symbol)
        symbol = option.underlying if option else symbol
        if symbol in self.tags:
            return self.tags[symbol]["region"]
        if symbol in CASH_LIKE:
            return acct["region"]
        country = self.profile(symbol).get("country")
        return COUNTRY.get(country, "other") if country else "unknown"

    def balance_place(self, acct: dict, cls: str) -> str:
        if cls not in ("fund", "wealth"):
            return acct["region"]
        tag = self.tags.get(f"a{acct['id']}")
        return tag["region"] if tag else "unknown"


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
        out.append(_item(f"a{acct['id']}", acct["name"], cls, tags.balance_place(acct, cls), cur, v, acct, cls in ("fund", "wealth")))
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


def held_symbols(data: dict) -> list[str]:
    """手记账户持仓和买卖的代码：所在国、类别要问 Yahoo 的（导入账户的在交易日志重算时问）。"""
    return sorted({r["symbol"] for r in [*data["positions"], *data["trades"]]})


def breakdown(data: dict, today: date, base: str = "CNY") -> dict:
    """今天的资产按类别、按资产在哪，合计都是资产合计（含在途）；tag_items 是能手动标的那些。"""
    ix = index(data)
    market = Market(data["rates"], data["prices"])
    conv = Converter(market, base)
    now = assets_as_of(ix, market, today, base)
    tags = Tags(data)
    by_class: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_place: dict[str, Decimal] = defaultdict(lambda: ZERO)
    can_tag: dict[str, dict] = {}
    for aid, acct in ix["accounts"].items():
        for it in account_items(acct, now["states"][aid], ix, tags, today):
            v = conv(it["value"], it["currency"], today)
            by_class[it["class"]] += v
            by_place[it["place"]] += v
            if it["can_tag"]:
                row = can_tag.setdefault(it["key"], {"key": it["key"], "label": it["label"], "class": it["class"],
                                                     "place": it["place"], "value": ZERO, "tag": tags.tags.get(it["key"])})
                row["value"] += v
    transit = now["by_region"].get("transit", ZERO)
    named = lambda names, got: [{"key": k, "label": label, "value": got[k]} for k, label in names.items() if got.get(k)]  # noqa: E731
    return {"by_class": named(CLASSES, by_class), "by_place": named(PLACES, by_place), "transit": transit,
            "tag_items": sorted(can_tag.values(), key=lambda r: (r["place"] != "unknown", -abs(r["value"])))}
