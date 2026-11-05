"""和 TradeZella 对数（docs/tradezella-replace.md 第 7 节）：拿它的导出当一个独立的对照，比按天的净盈亏、按标的的净盈亏、笔数。

一次性的工具，对完连这个文件和 scripts/compare_tradezella.py 一起删。导出里一笔一行还是一次成交一行要看到才知道，所以这里只认
三列（平仓日、代码、净盈亏），哪一列叫什么运行时说。对不上的全摆出来，不设差多少以内算一样的门槛，也不替它调成对得上。
"""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y")
CENT = Decimal("0.01")


@dataclass(frozen=True)
class Row:
    """一边的一行：哪天平的、什么代码、净盈亏。name 是显示用的（我们这边是交易编号）。"""
    day: str
    symbol: str
    pnl: Decimal
    name: str = ""


def columns(text: str) -> list[str]:
    """导出的列名（第一行），不碰下面的数据。"""
    first = next(csv.reader(io.StringIO(text.lstrip("﻿"))), [])
    return [c.strip() for c in first]


def parse_day(value: str) -> str:
    head = re.split(r"[T ]", value.strip())[0]
    for form in DATE_FORMATS:
        try:
            return datetime.strptime(head, form).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"认不出的日期：{value!r}")


def parse_money(value: str) -> Decimal:
    """$1,234.50、-$12、$-12、(12.34) 都认。"""
    text = value.strip()
    negative = text.startswith("(") and text.endswith(")")
    cleaned = text.strip("()").replace("$", "").replace(",", "").replace(" ", "")
    try:
        amount = Decimal(cleaned)
    except InvalidOperation as e:
        raise ValueError(f"认不出的金额：{value!r}") from e
    return -amount if negative else amount


def read_export(text: str, close: str, symbol: str, pnl: str) -> tuple[list[Row], int]:
    """返回 (行, 跳过了几行)：没有平仓日或者净盈亏的（还拿着的）跳过。列名写错了直接报，把有哪些列写出来。"""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    names = [c.strip() for c in reader.fieldnames or []]
    missing = [c for c in (close, symbol, pnl) if c not in names]
    if missing:
        raise ValueError(f"导出里没有这些列：{'、'.join(missing)}；有的是：{'、'.join(names)}")
    rows, skipped = [], 0
    for raw in reader:
        row = {(k or "").strip(): (v or "") for k, v in raw.items()}
        if not row[close].strip() or not row[pnl].strip():
            skipped += 1
            continue
        rows.append(Row(parse_day(row[close]), row[symbol].strip(), parse_money(row[pnl])))
    return rows, skipped


def our_rows(data: dict) -> list[Row]:
    """交易日志里已平仓的：股票和期权都算在标的上（journal_stats 的筛选也这样），盈亏已经扣了手续费。"""
    return [Row(t["exit_date"], t["underlying"], Decimal(str(t["pnl"])), t["id"]) for t in data.get("trades") or []]


def _group(rows: list[Row], key) -> dict[str, list[Row]]:
    out: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        out[key(r)].append(r)
    return out


def _table(theirs: list[Row], ours: list[Row], key) -> list[dict]:
    """按 key 分组两边都算一遍：哪一组、两边的净盈亏和笔数、差。"""
    a, b = _group(theirs, key), _group(ours, key)
    out = []
    for name in sorted(set(a) | set(b)):
        x, y = sum((r.pnl for r in a.get(name, [])), Decimal(0)), sum((r.pnl for r in b.get(name, [])), Decimal(0))
        out.append({"key": name, "theirs": x.quantize(CENT), "ours": y.quantize(CENT), "diff": (y - x).quantize(CENT),
                    "theirs_count": len(a.get(name, [])), "ours_count": len(b.get(name, []))})
    return out


def compare(theirs: list[Row], ours: list[Row], until: date) -> dict:
    """比 until（含）以前的。两边的起止日期也摆出来：它只有接上同步以后的，我们只有导出覆盖到的。"""
    limit = until.isoformat()
    theirs, ours = [r for r in theirs if r.day <= limit], [r for r in ours if r.day <= limit]
    days = _table(theirs, ours, lambda r: r.day)
    symbols = _table(theirs, ours, lambda r: r.symbol)
    differs = lambda row: row["diff"] != 0 or row["theirs_count"] != row["ours_count"]  # noqa: E731
    by_day_a, by_day_b = _group(theirs, lambda r: r.day), _group(ours, lambda r: r.day)
    return {
        "until": limit,
        "theirs": {"count": len(theirs), "net": sum((r.pnl for r in theirs), Decimal(0)).quantize(CENT),
                   "first": min((r.day for r in theirs), default=None), "last": max((r.day for r in theirs), default=None)},
        "ours": {"count": len(ours), "net": sum((r.pnl for r in ours), Decimal(0)).quantize(CENT),
                 "first": min((r.day for r in ours), default=None), "last": max((r.day for r in ours), default=None)},
        "days": {"same": sum(not differs(r) for r in days), "differ": [r for r in days if differs(r)]},
        "symbols": {"same": sum(not differs(r) for r in symbols), "differ": [r for r in symbols if differs(r)]},
        "details": {r["key"]: {"theirs": by_day_a.get(r["key"], []), "ours": by_day_b.get(r["key"], [])} for r in days if differs(r)},
    }


def render(result: dict, skipped: int = 0) -> str:
    """写成一段字：先总数，再按天、按标的里对不上的，最后每个对不上的日子两边各有哪几笔，看原因用（配对规则、手续费、期权、部分平仓）。"""
    a, b = result["theirs"], result["ours"]
    lines = [f"比到 {result['until']}（含）。TradeZella 的导出跳过了 {skipped} 行没有平仓日或净盈亏的。", "",
             f"{'':<12}{'笔数':>8}{'净盈亏':>16}  起止",
             f"{'TradeZella':<12}{a['count']:>8}{a['net']:>16}  {a['first']} ~ {a['last']}",
             f"{'我们':<12}{b['count']:>8}{b['net']:>16}  {b['first']} ~ {b['last']}",
             f"{'差':<12}{b['count'] - a['count']:>8}{b['net'] - a['net']:>16}"]
    for title, part in (("按天", result["days"]), ("按标的", result["symbols"])):
        lines += ["", f"{title}：一样的 {part['same']} 个，对不上的 {len(part['differ'])} 个"]
        if part["differ"]:
            lines.append(f"{'':<14}{'它':>14}{'我们':>14}{'差':>14}{'它的笔数':>9}{'我们笔数':>9}")
            lines += [f"{r['key']:<14}{r['theirs']:>14}{r['ours']:>14}{r['diff']:>14}{r['theirs_count']:>9}{r['ours_count']:>9}" for r in part["differ"]]
    if result["details"]:
        lines += ["", "对不上的日子，两边各有哪几笔："]
    for day, part in result["details"].items():
        lines.append(f"{day}")
        lines += [f"  它    {r.symbol:<24}{r.pnl:>14}" for r in part["theirs"]]
        lines += [f"  我们  {(r.name or r.symbol):<24}{r.pnl:>14}" for r in part["ours"]]
    return "\n".join(lines)
