"""改过代码的股票：券商的成交记录里是成交当时的代码。改代码以后 Yahoo 把全部历史挪到新代码下，旧代码什么行情都取不到；
改代码前后都有成交的话，记录里前后是两个代码，不处理就会配成一笔只买不卖、一笔只卖不买。所以每次变更都要记下来：
库里的 symbol_renames（store.py），一只一行，写新代码、生效日、公司名和来源。

这里只管找和核对，存取在 store.py；找到的自动加进去（已有的不动）：
- 每次重算交易日志时对一遍 Nasdaq 网站的代码变更记录（近半年，纽交所和纳斯达克都有，一天最多取一次）：交易过的
  股票（含期权的标的）出现在旧代码一栏就记下来。改代码当天就能对上，不用等到取不到行情
- 更早的变更 Nasdaq 记录里没有：交易日志取不到某只股票的日线时，用成交记录里的公司名（Description）搜
  Yahoo，候选只要美国交易所的股票和 ETF。这种不知道生效日
两种都先拿新代码的实际成交价日线核对旧代码的每笔股票成交：至少 MATCH_SHARE 的成交价落在当天最高最低价的
TOLERANCE 以内才记，防止旧代码早年被别的公司用过。只做过期权、没有股票成交的，Nasdaq 的变更在最近一笔成交后
RECENT_DAYS 天内生效才记；Yahoo 搜到的没法核对，不记。核对没通过、没搜到的记在 cache_dir/renames_missing.json，
当天不再重试。

用法：
- tickers：取行情、行业、财报日和账户估值时，旧代码换成新代码
- apply：生效日还拿着的仓位，从上一次清仓之后起的旧代码成交改记成新代码（只改内存里的，不动数据库），和之后新代码
  的成交配成一笔；期权按合约分别看，代码前缀跟着换。生效日之前已经平掉的交易仍是旧代码，交易编号不变；跨过生效日的
  那笔编号变成新代码开头，之前按旧编号写的笔记要跟着改。不知道生效日的，按新代码第一次成交的日子算，新代码还没有
  成交的看现在还拿不拿着

不交给模型：改代码多是最近的事，模型的知识里可能还没有，猜错了也看不出来；Nasdaq 的记录和成交价核对都不花钱、能验证。
连续改两次（A → B → C）、旧代码之后又被别的公司用了而你也交易了新公司的，都不处理。
"""
from __future__ import annotations

import json
import logging
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import pandas as pd
import yfinance as yf

from .journal import Execution, Trade, parse_option
from .market import fetch_prices, fetch_symbol_changes, yahoo_symbol

log = logging.getLogger(__name__)

US_EXCHANGES = {"NYQ", "NMS", "NGM", "NCM", "ASE", "PCX", "BTS", "PNK"}  # 纽交所、纳斯达克三层、NYSE American、Arca、Cboe、OTC
QUOTE_TYPES = {"EQUITY", "ETF"}
TOLERANCE = 0.03    # 成交价可以超出当天最高最低价多少：盘前盘后的成交不在常规时段的区间里
MATCH_SHARE = 0.8   # 至少多少比例的成交对得上
RECENT_DAYS = 365   # 只做过期权的：变更在最近一笔成交后多少天内生效才认
FLAT = 1e-6         # 持仓数量小于这个算清仓（零股有小数）
NASDAQ_CACHE = "nasdaq_symbol_changes.json"  # cache 目录下：当天取过的 Nasdaq 变更记录
MISSING_CACHE = "renames_missing.json"       # cache 目录下：{旧代码: 日期}，这天查过没找到或核对没通过
SOURCE_NASDAQ, SOURCE_YAHOO = "Nasdaq 代码变更记录", "Yahoo 按公司名搜索"

@dataclass(frozen=True)
class Rename:
    old: str
    new: str
    effective: date | None = None  # 新代码开始交易的第一天
    name: str = ""
    source: str = ""


def tickers(renamed: dict[str, Rename], symbols: Iterable[str]) -> dict[str, str]:
    """嘉信的代码 → 取行情用的 Yahoo 代码，改过代码的换成新代码。renamed 是记下的变更（store.load_renames）。"""
    return {symbol: yahoo_symbol(renamed[symbol].new if symbol in renamed else symbol) for symbol in symbols}


def apply(executions: list[Execution], renamed: dict[str, Rename]) -> list[Execution]:
    """生效日还拿着的仓位，旧代码的成交改记成新代码（股票和每张期权合约分别看），其余原样。executions 按时间排好序。"""
    out = list(executions)
    for r in renamed.values():
        cutoff = r.effective or min((e.trade_date for e in out if _root(e.symbol) == r.new), default=None)
        chains = defaultdict(list)
        for i, e in enumerate(out):
            if _root(e.symbol) == r.old and (cutoff is None or e.trade_date < cutoff):
                chains[e.symbol].append(i)
        for indexes in chains.values():
            position, start = 0.0, 0
            for k, i in enumerate(indexes):
                e = out[i]
                position = 0.0 if e.side == "close" else position + (e.quantity if e.side == "buy" else -e.quantity)
                if abs(position) < FLAT:
                    start = k + 1
            for i in indexes[start:]:  # 生效日还拿着：上一次清仓之后的成交
                out[i] = replace(out[i], symbol=r.new + out[i].symbol[len(r.old):])
    return out


def check(known: dict[str, Rename], cache_dir: Path, executions: list[Execution], today: date,
          changes: list[dict] | None = None,
          fetch: Callable[..., dict[str, pd.DataFrame]] | None = None) -> list[Rename]:
    """对一遍 Nasdaq 的代码变更记录：交易过的股票改了代码、核对也通过的，返回这次新找到的（调用方存进库里）。
    known 是已经记下的。changes 不给就取 Nasdaq 的（一天一次，fetch_symbol_changes）。
    """
    if not executions:
        return []
    known, missing = dict(known), _read_json(cache_dir / MISSING_CACHE)
    traded = {}  # Yahoo 写法 → 嘉信的代码：Nasdaq 写 BRK.B，嘉信写 BRKB
    for e in executions:
        traded.setdefault(yahoo_symbol(_root(e.symbol)), _root(e.symbol))
    if changes is None:
        changes = nasdaq_changes(cache_dir, today)
    found = []
    for change in changes:
        old = traded.get(yahoo_symbol(change["old"]))
        if old is None or old in known or change["effective"] > today or missing.get(old, "") >= today.isoformat():
            continue
        rename = Rename(old, change["new"], change["effective"], change["name"], SOURCE_NASDAQ)
        if _confirmed(rename, executions, fetch):
            found.append(rename)
            known[old] = rename
            log.info("%s 改了代码：%s 起是 %s（%s），记进改代码记录", old, rename.effective, rename.new, rename.name)
        else:
            missing[old] = today.isoformat()
            log.warning("Nasdaq 记录里 %s 在 %s 改成了 %s，但你的成交价和 %s 的历史对不上（可能是早年同代码的另一家公司），"
                        "没有记", old, change["effective"], change["new"],
                        change["new"])
    _write_json(cache_dir / MISSING_CACHE, missing)
    return found


def nasdaq_changes(cache_dir: Path, today: date) -> list[dict]:
    """Nasdaq 的代码变更记录，当天取过的用 cache 里存的。"""
    path = cache_dir / NASDAQ_CACHE
    saved = _read_json(path)
    if saved.get("date") == today.isoformat():
        return [{**c, "effective": date.fromisoformat(c["effective"])} for c in saved.get("changes", [])]
    changes = fetch_symbol_changes()
    if changes:  # 没取到的不存，下次导入再取
        _write_json(path, {"date": today.isoformat(),
                           "changes": [{**c, "effective": c["effective"].isoformat()} for c in changes]})
    return changes


def resolve(known: dict[str, Rename], cache_dir: Path, symbols: list[str], trades: list[Trade], names: dict[str, str],
            today: date, search: Callable[[str], list[dict]] | None = None,
            fetch: Callable[..., dict[str, pd.DataFrame]] | None = None) -> list[Rename]:
    """取不到日线的股票，按公司名在 Yahoo 找新代码，返回核对通过的（调用方存进库里）。known 是已经记下的。

    names 是成交记录里的公司名（嘉信的代码 → Description），trades 用来核对成交价。
    """
    missing = _read_json(cache_dir / MISSING_CACHE)
    todo = [s for s in symbols if s not in known and missing.get(s, "") < today.isoformat()]
    if not todo:
        return []
    search = search or search_yahoo
    log.info("交易日志：%d 只股票取不到行情，按公司名在 Yahoo 找是不是改了代码：%s", len(todo), "、".join(todo))
    found = []
    for symbol in todo:
        fills = [(f.date, f.price) for t in trades if t.symbol == symbol for f in t.fills]
        match = _search(symbol, names.get(symbol), fills, search, fetch) if fills and names.get(symbol) else None
        if match:
            found.append(Rename(symbol, match[0], None, match[1], SOURCE_YAHOO))
            log.info("%s 改了代码，现在是 %s（%s），用 %d 笔成交价核对过，记进改代码记录", symbol, *match, len(fills))
        else:
            missing[symbol] = today.isoformat()
            log.info("%s 没找到新代码（退市、被收购，或者被 Yahoo 限流），明天再试", symbol)
    _write_json(cache_dir / MISSING_CACHE, missing)
    return found


def _confirmed(rename: Rename, executions: list[Execution], fetch: Callable[..., dict[str, pd.DataFrame]] | None) -> bool:
    """新代码的历史对得上旧代码的股票成交；只做过期权的，看变更是不是在最近一笔成交后不久。"""
    fills = [(e.trade_date, e.price) for e in executions if e.symbol == rename.old]
    if fills:
        ticker = yahoo_symbol(rename.new)
        got = (fetch or partial(fetch_prices, as_traded=True))([ticker], start=min(d for d, _ in fills) - timedelta(days=7))
        return ticker in got and fills_match(got[ticker], fills)
    last = max(e.trade_date for e in executions if _root(e.symbol) == rename.old)
    return rename.effective is not None and rename.effective - last <= timedelta(days=RECENT_DAYS)


def _search(symbol: str, name: str, fills: list[tuple[date, float]], search: Callable[[str], list[dict]],
            fetch: Callable[..., dict[str, pd.DataFrame]] | None) -> tuple[str, str] | None:
    """按公司名搜到的候选里，成交价对得上的那只：(新代码, 公司名)。"""
    for query in queries(name):
        found = candidates(search(query), symbol)
        if found:
            break
    else:
        return None
    fetch = fetch or partial(fetch_prices, as_traded=True)
    got = fetch([q["symbol"] for q in found], start=min(day for day, _ in fills) - timedelta(days=7))
    for quote in found:
        bars = got.get(quote["symbol"])
        if bars is not None and fills_match(bars, fills):
            return quote["symbol"], quote.get("longname") or quote.get("shortname") or quote["symbol"]
    return None


def queries(description: str) -> list[str]:
    """搜索用的公司名：先用嘉信的完整描述，搜不到再用前两个词（描述常被截断，或者带着 SPONSORED ADR 这类后缀）。"""
    words = description.split()
    return list(dict.fromkeys([" ".join(words), " ".join(words[:2])])) if words else []


def candidates(quotes: list[dict], symbol: str) -> list[dict]:
    """搜索结果里美国交易所的股票和 ETF，去掉旧代码本身。"""
    old = {symbol, yahoo_symbol(symbol)}
    return [q for q in quotes if q.get("symbol") and q["symbol"] not in old
            and q.get("exchange") in US_EXCHANGES and q.get("quoteType") in QUOTE_TYPES]


def fills_match(bars: pd.DataFrame, fills: list[tuple[date, float]]) -> bool:
    """至少 MATCH_SHARE 的成交价落在当天最高最低价的 TOLERANCE 以内；候选那天没有 K 线的算对不上。"""
    hits = 0
    for day, price in fills:
        stamp = pd.Timestamp(day)
        if stamp in bars.index:
            bar = bars.loc[stamp]
            hits += bar["Low"] * (1 - TOLERANCE) <= price <= bar["High"] * (1 + TOLERANCE)
    return bool(fills) and hits >= MATCH_SHARE * len(fills)


def search_yahoo(query: str) -> list[dict]:
    """Yahoo 的代码搜索；网络错误、限流时返回空列表。"""
    try:
        quotes = yf.Search(query, max_results=10, news_count=0).quotes or []
    except Exception as e:  # 网络、限流
        log.debug("Yahoo 搜索「%s」失败：%s", query, e)
        quotes = []
    time.sleep(1.0)
    return quotes


def _root(symbol: str) -> str:
    """股票是代码本身，期权是标的。"""
    option = parse_option(symbol)
    return option.underlying if option else symbol


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
