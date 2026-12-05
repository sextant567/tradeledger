"""每周维护账户（方案第 28 节，12-05 定的）：休息日在飞书上推一张「这周的账户」，代替每月 1–7 号的月初对余额。

两套日历各管各的：嘉信的导入按美股的收市日期（美股连着不开盘、带周末的几天算一段），常用账户的余额、下周要扣的够不够、
中转账户剩着钱按内地的休息日（周末、国务院放假，调休上班的周末不算；TradingDays.cn_rest）。每套在自己的一段里推三次：
第一天 9:00，最后一天 9:00 和 20:00（北京时间；美股的日子对到北京的同一天）；只休一天的没有最后一天的 9:00。
两套撞在同一个时间点的合成一张。这套要弄的弄完了，后面几次不推；只剩看一眼的（下周要扣的、中转剩着的）只在第一次推。

这里只算推什么（collect）、什么时候推（current、next_push）；推是 feishu.Pusher.week_tick，卡片是 feishu_card.weekly_card，
「都对上了」是 feishu.Bot.week_ok。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from . import calc, db, ledger
from . import tags as account_tags
from .journal import pipeline

CN, US = "cn", "us"
FIRST, LAST_AM, LAST_PM = "first", "last_am", "last_pm"
MORNING, EVENING = 9, 20  # 北京时间几点推
LOOK = 40  # 往前、往后找上一段、下一段休息最多看几天（春节、国庆连着调休也够）
TRANSIT_IDLE_DAYS = 7  # 中转账户剩着钱、这么多天没动的写出来
SETTING = "feishu_weekly"  # 推过哪几次、最近那张的消息编号和样子
NEW_YORK = ZoneInfo("America/New_York")
US_CLOSE = time(16)  # 美股收盘（美东）


@dataclass(frozen=True)
class Break:
    """一段休息：第一天、最后一天（内地的是北京的日子，美股的是美国的日子，对到北京的同一天推）。"""
    first: date
    last: date


def _rest(cal: calc.TradingDays, system: str):
    return cal.cn_rest if system == CN else (lambda d: not cal.us_open(d))


def break_of(cal: calc.TradingDays, system: str, d: date) -> Break | None:
    """d 在哪一段休息里；不休息的、美股周中单休一天的（那周还没完）是 None。"""
    rest = _rest(cal, system)
    if not rest(d):
        return None
    a, b = d, d
    while rest(a - timedelta(days=1)) and (d - a).days < LOOK:
        a -= timedelta(days=1)
    while rest(b + timedelta(days=1)) and (b - d).days < LOOK:
        b += timedelta(days=1)
    if system == US and not any((a + timedelta(days=k)).weekday() >= 5 for k in range((b - a).days + 1)):
        return None
    return Break(a, b)


def prev_break(cal: calc.TradingDays, system: str, br: Break) -> Break | None:
    d = br.first - timedelta(days=1)
    for _ in range(LOOK):
        if (got := break_of(cal, system, d)) is not None:
            return got
        d -= timedelta(days=1)
    return None


def next_break(cal: calc.TradingDays, system: str, br: Break) -> Break | None:
    d = br.last + timedelta(days=1)
    for _ in range(LOOK):
        if (got := break_of(cal, system, d)) is not None:
            return got
        d += timedelta(days=1)
    return None


def _at(d: date, hour: int) -> datetime:
    return datetime.combine(d, time(hour), tzinfo=calc.BJ)


def slots(br: Break) -> list[tuple[str, datetime]]:
    out = [(FIRST, _at(br.first, MORNING))]
    if br.last != br.first:
        out.append((LAST_AM, _at(br.last, MORNING)))
    out.append((LAST_PM, _at(br.last, EVENING)))
    return out


def current(cal: calc.TradingDays, system: str, now: datetime) -> tuple[Break, str] | None:
    """现在该推这套的哪一次：到了那个时间点、还没到下一次，也没过那天（服务没在跑的，起来了当天补；
    过了 20:00 才起来的只推最后一遍，不一下推两张）。"""
    now = now.astimezone(calc.BJ)
    br = break_of(cal, system, now.date())
    if br is None:
        return None
    ss = slots(br)
    for i, (name, t) in enumerate(ss):
        until = _at(t.date() + timedelta(days=1), 0)
        if i + 1 < len(ss):
            until = min(until, ss[i + 1][1])
        if t <= now < until:
            return br, name
    return None


def next_push(cal: calc.TradingDays, now: datetime) -> datetime | None:
    """下次什么时候看要不要推（设置页上写）：两套里最近的一个时间点。"""
    now = now.astimezone(calc.BJ)
    best = None
    for system in (CN, US):
        d = now.date()
        for _ in range(LOOK):
            br = break_of(cal, system, d)
            if br is not None:
                later = [t for _, t in slots(br) if t > now]
                if later:
                    best = min(best or later[0], later[0])
                    break
                d = br.last
            d += timedelta(days=1)
    return best


def last_trading_day(cal: calc.TradingDays, br: Break) -> date:
    """这段美股休市前的最后一个交易日（普通的周末是周五）。"""
    d = br.first - timedelta(days=1)
    while not cal.us_open(d):
        d -= timedelta(days=1)
    return d


def calendar(conn) -> calc.TradingDays:
    """只读算哪天休息要的几样（放假安排、两个指数的日线），不读整本账：常驻服务一分钟看一次。"""
    return calc.trading_days({
        "cn_holidays": db.rows(conn, "SELECT * FROM cn_holidays ORDER BY year"),
        "prices": db.rows(conn, "SELECT symbol, on_date FROM prices WHERE symbol IN (%s, %s) ORDER BY symbol, on_date",
                          (calc.SSE_INDEX, calc.US_INDEX))})


def check_spec(spec) -> None:
    """按钮带回来的 spec 认不认得（被改过的不认）：日子都是日期，rows 是一串 [账户, 货币]。"""
    def iso(v):
        date.fromisoformat(v)

    if not isinstance(spec, dict) or not all(isinstance(spec.get(k), (dict, type(None))) for k in ("cn", "us")):
        raise ValueError("spec")
    iso(spec.get("day"))
    if spec.get("cn") is not None:
        iso(spec["cn"].get("since"))
        iso(spec["cn"].get("end"))
    if spec.get("us") is not None:
        iso(spec["us"].get("target"))
    for r in spec.get("rows") or []:
        if not (isinstance(r, list) and len(r) == 2 and isinstance(r[0], int) and isinstance(r[1], str)):
            raise ValueError("rows")


# ---------- 推什么 ----------

def spec_for(cal: calc.TradingDays, systems: dict[str, Break], today: date) -> dict:
    """一张卡片管哪几块、按哪几天算：cn 是上一段休息结束的那天（以后填过的算这周填过）和下周要扣的算到哪天，
    us 是要导入到的那个美股交易日。存进按钮和 settings，点了、导入了按它重画。"""
    spec: dict = {"day": today.isoformat()}
    if CN in systems:
        br = systems[CN]
        prev, nxt = prev_break(cal, CN, br), next_break(cal, CN, br)
        spec["cn"] = {"since": (prev.last if prev else br.first - timedelta(days=7)).isoformat(),
                      "end": (nxt.first if nxt else br.last + timedelta(days=7)).isoformat()}
    if US in systems:
        spec["us"] = {"target": last_trading_day(cal, systems[US]).isoformat()}
    return spec


def collect(conn, data: dict, today: date, spec: dict) -> dict:
    """卡片上的几块（都是账本算好的数）：schwab 嘉信导到哪天了；rows 常用账户每种货币按流水算的现金和这周填过没有；
    short 到 end 那天要扣的比按流水算的多的；transit 中转账户剩着钱、7 天以上没动的；to_close 打了待销户、还没销的。"""
    out: dict = {"schwab": None, "rows": [], "short": [], "transit": [], "to_close": []}
    if spec.get("us"):
        out["schwab"] = schwab(conn, data, date.fromisoformat(spec["us"]["target"]))
    if spec.get("cn"):
        since, end = date.fromisoformat(spec["cn"]["since"]), date.fromisoformat(spec["cn"]["end"])
        ix = calc.index(data)
        market = calc.Market(data["rates"], data["prices"])
        stored = ledger.load_states(conn, today) or {}  # 入库时算好的（ledger.py）；在事务里的现算
        states = {a["id"]: stored.get(a["id"]) or calc.account_state(a, ix, market, today) for a in data["accounts"]
                  if a["method"] != "journal" and not _closed(a, today)}
        out["rows"] = balance_rows(data, ix, states, today, since)
        out["short"] = short(data, states, today, end)
        out["transit"] = transit(data, states, today, since)
        out["to_close"] = [{"name": a["name"], "left": [(cur, calc.cents(v)) for cur, v in _ranked(states[a["id"]]["values"]) if v]}
                           for a in data["accounts"] if a["id"] in states and account_tags.has(a, "to_close")]
    return out


def todo(parts: dict) -> bool:
    """有这周要弄的：嘉信没导、常用账户还有没填的。"""
    return bool((parts["schwab"] and not parts["schwab"]["done"]) or any(not r["filled"] for r in parts["rows"]))


def look(parts: dict) -> bool:
    """只是看一眼的：下周要扣的不够、中转剩着钱、还没销户的。"""
    return bool(parts["short"] or parts["transit"] or parts["to_close"])


def _closed(a: dict, today: date) -> bool:
    return bool(a.get("closed_on")) and calc.day(a["closed_on"]) <= today


def _ranked(d: dict) -> list:
    return sorted(d.items(), key=lambda kv: (calc.CURRENCY_RANK.get(kv[0], 9), kv[0]))


def schwab(conn, data: dict, target: date) -> dict | None:
    """嘉信（净值从交易日志算的那条，打了常用的）导入到 target 那个美股交易日没有：JSON 的导出看文件里写的截止日期；
    CSV 没有日期，看是不是那天收盘以后传的。through 是导到哪天（JSON 的截止日期，没有的看记录里最晚的一天）。"""
    acct = next((a for a in data["accounts"] if a["method"] == "journal"), None)
    if acct is None or not account_tags.has(acct, "frequent") or _closed(acct, target):
        return None
    close = datetime.combine(target, US_CLOSE, tzinfo=NEW_YORK)
    files = pipeline.file_rows(conn, acct["id"])
    tos = [date.fromisoformat(f["to"]) for f in files if f["to"]]
    done = any(t >= target for t in tos) or any(
        not f["to"] and datetime.fromisoformat(f["uploaded_at"]) >= close for f in files)
    seen = data.get("journal_record_days", {}).get(acct["id"])
    through = max([*tos, *([calc.day(seen)] if seen else [])], default=None)
    return {"account_id": acct["id"], "name": acct["name"], "target": target, "through": through, "done": done}


def balance_rows(data: dict, ix: dict, states: dict, today: date, since: date) -> list[dict]:
    """打了常用的账户（嘉信除外，它看导入），一种货币一行：现在按流水算的现金（有股票的只算现金），since 以后填过没有。"""
    rows = []
    for a in data["accounts"]:
        if a["id"] not in states or not account_tags.has(a, "frequent"):
            continue
        st = states[a["id"]]
        bals = ix["balances_by_account"].get(a["id"], [])
        holdings = calc.has_holdings(a["id"], ix)
        for cur, v in _ranked(st["cash"]):
            if not v and not st["values"].get(cur):
                continue
            rows.append({"account_id": a["id"], "name": a["name"], "currency": cur, "amount": calc.cents(v),
                         "cash_word": calc.cash_word(a, ix) if holdings else None,
                         "filled": any(b["currency"] == cur and since < calc.day(b["on_date"]) <= today for b in bals)})
    return rows


def short(data: dict, states: dict, today: date, end: date) -> list[dict]:
    """从今天到 end 那天（下一段休息的第一天）要扣的：没确认的还款、还没扣的定投（每个交易日扣的按那几天的交易日数），
    按扣款账户、货币加起来，比现在按流水算的现金多的一行。"""
    need: dict[tuple[int, str], dict] = {}

    def add(aid, cur, label, amount, when):
        if aid not in states:
            return
        x = need.setdefault((aid, cur), {"total": Decimal(0), "items": []})
        x["total"] += amount
        x["items"].append((when, label, amount))

    for loan in data["loans"]:
        if not loan["account_id"] or loan.get("settled_on"):
            continue
        pays = [p for p in data["loan_payments"] if p["loan_id"] == loan["id"]]
        for p in calc.loan_schedule(loan, pays, today)["periods"]:
            if not p["confirmed"] and today <= p["due"] <= end:
                add(loan["account_id"], loan["currency"], f"{loan['name']} {p['due']:%m-%d}", p["payment"], p["due"])
    cal = calc.trading_days(data)
    done = {(m["dca_plan_id"], m["dca_due"]) for m in data["moves"] if m.get("dca_plan_id")}
    skipped = {(s["plan_id"], s["due"]) for s in data["dca_skips"]}
    for plan in data["dca_plans"]:
        if not plan["from_account"] or not calc.dca_active(plan, today):
            continue
        dues = [d for d in calc.dca_dues(plan, today, end, cal)
                if (plan["id"], d.isoformat()) not in done and (plan["id"], d.isoformat()) not in skipped]
        if not dues:
            continue
        amount = calc.D(plan["amount"])
        if plan["freq"] == "daily":
            add(plan["from_account"], plan["currency"], f"定投{plan['name']} {len(dues)} 天", amount * len(dues), dues[0])
        else:
            for d in dues:
                add(plan["from_account"], plan["currency"], f"定投{plan['name']} {d:%m-%d}", amount, d)
    names = {a["id"]: a["name"] for a in data["accounts"]}
    out = []
    for (aid, cur), x in need.items():
        have = calc.cents(states[aid]["cash"].get(cur, Decimal(0)))
        if x["total"] > have:
            items = [(label, calc.cents(amount)) for _, label, amount in sorted(x["items"], key=lambda i: i[0])]
            out.append({"account_id": aid, "name": names[aid], "currency": cur, "total": calc.cents(x["total"]),
                        "have": have, "gap": calc.cents(x["total"] - have), "items": items})
    return sorted(out, key=lambda r: (r["account_id"], calc.CURRENCY_RANK.get(r["currency"], 9)))


def transit(data: dict, states: dict, today: date, since: date) -> list[dict]:
    """打了中转的账户按流水算还剩着钱、TRANSIT_IDLE_DAYS 天以上没动的（多半是漏记了一笔转出）；这周填过这种货币的不写。"""
    out = []
    for a in data["accounts"]:
        if a["id"] not in states or not account_tags.has(a, "transit"):
            continue
        last = _last_moved(data, a["id"])
        if last is not None and last > today - timedelta(days=TRANSIT_IDLE_DAYS):
            continue
        for cur, v in _ranked(states[a["id"]]["cash"]):
            filled = any(b["account_id"] == a["id"] and b["currency"] == cur and since < calc.day(b["on_date"]) <= today
                         for b in data["balances"])
            if abs(v) >= Decimal("0.01") and not filled:
                out.append({"account_id": a["id"], "name": a["name"], "currency": cur, "amount": calc.cents(v), "since": last})
    return out


def _last_moved(data: dict, aid: int) -> date | None:
    days = [calc.day(b["on_date"]) for b in data["balances"] if b["account_id"] == aid]
    days += [calc.day(t["on_date"]) for t in data["trades"] if t["account_id"] == aid]
    for m in data["moves"]:
        if m["from_account"] == aid:
            days.append(calc.day(m["on_date"]))
        if m["to_account"] == aid:
            days.append(calc.day(m["arrived_on"] or m["on_date"]))
    return max(days, default=None)
