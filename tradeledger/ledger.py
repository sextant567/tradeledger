"""算好的账（方案第 29 节，12-05 加的）：每个账户每月的账（原币）、贷款确认过的还款拆成本金和利息，入库时算好存在表里，
「每月」、投资收益、存档和总览走势过去的月底读表、按汇率折本位币，不用每次从头算（r76s 上「每月」从头算要一秒）。
今天每个账户的现值、现金、持仓、流水（calc.account_state，原币）也存着（第 2 步）：总览、资产构成和走势「现在」那个点读它。
对话里看数、问数，飞书早上推的提醒、休息日的「这周的账户」也读这几张表（第 3 步）。

- 存的是原币的数（monthly._Book.facts），读的时候按本位币折（monthly.assemble）：换本位币不用重算存着的账，
  和现算的（monthly.build_monthly）一分不差
- 按过去的日子折本位币的（每月折算用的汇率、走势过去的月底、流水那天的费用和点差、外币成本）
  人民币、美元、港币和设置页上挑的本位币各算好一份（ledger_past，第 13 版）：读页面的汇率只读最近的（db.load_all 的 recent），
  不用从 2024 年读起；别的本位币（对话里说了以欧元展示）问到了用全部的汇率现算
- 改了账（流水、余额、持仓、买卖、还款、贷款、汇率、价格、交易日志……）触发器在 ledger_dirty 记下这个事务改到的最早一天；
  改东西的请求一完、后台每 5 分钟、读表以前都补算一次（refresh）：从那个月起重算到这个月，今天的账户每次都整个重算。
  换了一天也重算（这个月算到今天）
- 有几样会往前改数：账户从哪天起算、没填过的货币从哪天的流水算起、有没有持仓、券商记录从哪天开始对、走势从哪个月画起。
  每次算完存一份（ledger_state.facts），下次算之前比一比，变了的从变的那天算。汇率、价格改的是一串里最早的一天，触发器记从头算
"""

from __future__ import annotations

import json
import logging
import os
from collections import defaultdict
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import TypeVar

from psycopg import pq
from psycopg.types.json import Jsonb

from . import calc, db, dca, monthly
from .assets import Tags
from .calc import (ZERO, Converter, D, Market, account_state, add_months, first_positions_day, has_holdings, month_end, month_key,
                   remaining_as_of, synced_from, trend_from)

log = logging.getLogger(__name__)
T = TypeVar("T")
LOCK = 2026_1205_28  # pg_advisory_lock：同时只有一个在算
MONTH_TABLES = ("ledger_months", "account_months", "account_month_gains", "account_month_items")
START = date.min  # 从头算


# ---------- 算、存 ----------

def refresh(conn: db.Connection, today: date | None = None) -> bool:
    """有改了没算的（ledger_dirty）、或者换了一天，就补算；返回算了没有。在事务里调的不算（读到的是上次算的）：
    算的时候要自己开一个事务，把改了哪几天和那时候的账一起读。"""
    today = today or calc.today_bj()
    if _in_tx(conn) or not _due(conn, today):
        return False
    conn.execute("SELECT pg_advisory_lock(%s)", (LOCK,))
    try:
        if not _due(conn, today):  # 等锁的时候别的请求算过了
            return False
        state = conn.execute("SELECT computed_on FROM ledger_state").fetchone()
        if state is None or state[0] != today:
            dca.sync(conn, today)  # 换了一天：每个交易日扣的定投先记到今天
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            dirty = db.rows(conn, "SELECT xid::text AS xid, CASE WHEN isfinite(from_day) THEN from_day END AS from_day FROM ledger_dirty")
            state = conn.execute("SELECT computed_on, facts FROM ledger_state").fetchone()
            _compute(conn, db.load_all(conn), today, state, [r["from_day"] or START for r in dirty])
            if dirty:
                conn.execute("DELETE FROM ledger_dirty WHERE xid::text = ANY(%s)", ([r["xid"] for r in dirty],))
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK,))
    return True


def _due(conn: db.Connection, today: date) -> bool:
    """换了一天、有改了没算的、平时的花销还没算过（刚升到第 10 版）、按过去的日子折的还没算过（刚升到第 13 版，
    或者设置页刚换了一种没算过的本位币）。"""
    return conn.execute("SELECT (SELECT computed_on FROM ledger_state) IS DISTINCT FROM %s OR EXISTS (SELECT 1 FROM ledger_dirty) "
                        "OR (SELECT spend FROM ledger_state) IS NULL OR NOT EXISTS (SELECT 1 FROM ledger_past WHERE base = %s)",
                        (today, db.base(conn))).fetchone()[0]


def past_bases(conn: db.Connection) -> tuple[str, ...]:
    """补算时按过去的日子折好的本位币：人民币、美元、港币（calc.STORED_BASES），和设置页上挑的。别的（欧元这些）
    只在对话里说了以它展示、接口带了它的时候用，每次都多算一份不划算（编的库一种 9 毫秒，r76s 上慢好几倍），问到了现算。"""
    b = db.base(conn)
    return calc.STORED_BASES if b in calc.STORED_BASES else (*calc.STORED_BASES, b)


def global_facts(book: monthly._Book, data: dict) -> dict:
    """会往前改数的几样（改了一笔账，更早的月份也跟着变）：存着，下次算之前比一比。"""
    ix = book.ix
    first = trend_from(ix)
    return {"starts": {str(a): _iso(d) for a, d in book.starts.items()},
            "floors": {str(a): _iso(first_positions_day(a, ix)) for a in book.accounts},
            "holds": {str(a): has_holdings(a, ix) for a in book.accounts},
            "synced_from": _iso(synced_from(data)), "trend_from": _iso(first)}


def moved_from(old: dict, new: dict) -> date | None:
    """两份 global_facts 不一样的，从哪天起的数跟着变；都一样的是 None。"""
    out: list[date] = []

    def either(a: str | None, b: str | None) -> None:
        if a != b:
            out.append(min(_day(x) for x in (a, b) if x) if a and b else _day(a or b))

    for aid in set(old["starts"]) | set(new["starts"]):
        either(old["starts"].get(aid), new["starts"].get(aid))
        fa, fb = old["floors"].get(aid), new["floors"].get(aid)
        if fa != fb:  # 没填过的货币从哪天的流水算起：有一边是没有（流水全算）的，从头算
            out.append(min(_day(fa), _day(fb)) if fa and fb else START)
        if old["holds"].get(aid) != new["holds"].get(aid):  # 有没有持仓：分现金和持仓两块，每个月都变
            out.append(START)
    sa, sb = old["synced_from"], new["synced_from"]
    if sa != sb:
        out.append(min(_day(sa), _day(sb)) if sa and sb else START)
    either(old["trend_from"], new["trend_from"])
    return min(out) if out else None


def _compute(conn: db.Connection, data: dict, today: date, state, dirty: list[date]) -> None:
    book = monthly._Book(data, today)
    facts = global_facts(book, data)
    if state is None:
        frm = START
    else:
        got = [*dirty, moved_from(state["facts"], facts)]
        if state["computed_on"] != today:  # 上次算的那个月只算到那天（往回调了日子的也从今天这个月重算）
            got.append(min(state["computed_on"], today))
        frm = min((d for d in got if d is not None), default=None)
    first, monthly_from = _day(facts["trend_from"]), book.first_month()
    lo = min((d.replace(day=1) for d in (first, monthly_from) if d), default=None)
    cur = today.replace(day=1)
    if frm is not None:
        frm = frm.replace(day=1) if frm > START else START
        for t in MONTH_TABLES:
            conn.execute(f"DELETE FROM {t} WHERE month >= %s OR month < %s OR month > %s", (frm, lo or date.max, cur))
        m = max(frm, lo) if lo else None
        while m is not None and m <= cur:
            _store(conn, book.facts(m) if monthly_from and m >= monthly_from else book.pre_facts(m))
            m = add_months(m, 1)
    conn.execute("DELETE FROM loan_splits")
    conn.cursor().executemany("INSERT INTO loan_splits (seq, loan_id, paid_on, amount, principal, interest) VALUES (%s, %s, %s, %s, %s, %s)",
                              [(i, p["loan"]["id"], p["date"], p["amount"], p["principal"], p["interest"]) for i, p in enumerate(book.pays)])
    # 今天的账户：和 calc.assets_as_of(today) 里的一样（不分有没有开始记），每次整个重算（几十个账户，r76s 上几十毫秒）
    conn.execute("DELETE FROM account_states")
    conn.cursor().executemany("INSERT INTO account_states (account_id, state) VALUES (%s, %s)",
                              [(aid, Jsonb(_enc(account_state(a, book.ix, book.market, today)))) for aid, a in book.accounts.items()])
    conn.execute("""INSERT INTO ledger_state (id, computed_on, facts) VALUES (1, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET computed_on = excluded.computed_on, facts = excluded.facts""", (today, Jsonb(facts)))
    _store_past(conn, data, today, book)


def _store_past(conn: db.Connection, data: dict, today: date, book: monthly._Book) -> None:
    """几种本位币（past_bases）各算一份按过去的日子折的（ledger_past，第 29 节），用全部的汇率：读页面的只读最近的汇率，不用从 2024 年读起。
    - months：「每月」每个月折算用到的汇率（月初、月底、上个月底……，monthly.Ctx.rate 查过的），和缺汇率的币种
    - trend：总览走势过去的月底（月底已经开始记的账户加在途，负债是那天剩的本金，都按那天的汇率）
    - fx：每笔流水的费用和点差、外币成本、今年的费用、销户那天的汇率（calc.fx_history）
    还有平时每月的花销（monthly.usual_spend，ledger_state.spend）：用的是全部月份按本位币折完的，读的时候算要 0.14 秒（r76s），
    总览、飞书的提醒、对话里看总览每次都要。都读刚存好的表，和 load_monthly 读到的一样。"""
    facts = _facts(conn)
    ends = db.rows(conn, "SELECT month, to_day, assets FROM ledger_months WHERE month < %s ORDER BY month", (today.replace(day=1),))
    spends, past = {}, []
    for base, ctx in _ctxs(conn, past_bases(conn), book.market).items():
        months = [monthly.assemble(f, ctx) for f in facts]
        spend, n = monthly.usual_spend({"months": months, "full_from": monthly.full_from(months)})
        spends[base] = [None if spend is None else str(spend), n]
        past += [(base, "months", {"rates": ctx._rates, "missing": set(ctx.conv.missing)}),
                 (base, "trend", _trend(ends, ctx, base)),
                 (base, "fx", calc.fx_history(data, today, Converter(book.market, base), book.ix))]
    conn.execute("UPDATE ledger_state SET spend = %s", (Jsonb(spends),))
    conn.execute("DELETE FROM ledger_past")
    conn.cursor().executemany("INSERT INTO ledger_past (base, part, body) VALUES (%s, %s, %s)",
                              [(b, part, Jsonb(_enc(body))) for b, part, body in past])


def _trend(ends: list[dict], ctx: monthly.Ctx, base: str) -> list[dict]:
    """走势过去的每个月底（和 calc.build_trend 现算的一样）：资产是月底已经开始记的账户加在途，负债是那天剩的本金。"""
    conv = Converter(ctx.conv.market, base)
    out = []
    for r in ends:
        me = month_end(r["month"])
        assets = sum((conv(D(v), c, me) for c, v in r["assets"]), ZERO)
        debt = sum((conv(remaining_as_of(loan, s, me), loan["currency"], me) for loan, s in ctx.loans), ZERO)
        out.append({"month": month_key(r["month"]), "assets": assets, "debt": debt, "net": assets - debt, "kind": "past"})
    return out


def _store(conn: db.Connection, f: dict) -> None:
    m = f["month"]
    conn.execute("""INSERT INTO ledger_months (month, to_day, partial, in_monthly, assets, transit, transit_moves, new_accounts, missing_fills,
                                               items_start)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                 (m, f["to"], f["partial"], f["in_monthly"], _j(f["assets"]), _j(f["transit"]), _j(f["transit_moves"]),
                  _j(f["new_accounts"]), None if f["missing_fills"] is None else _j(f["missing_fills"]),
                  None if f["items_start"] is None else _j(f["items_start"])))
    cur = conn.cursor()
    cur.executemany(f"INSERT INTO account_months (month, seq, {', '.join(c for c, _ in COLUMNS)}) "
                    f"VALUES (%s, %s, {', '.join('%s' for _ in COLUMNS)})",
                    [(m, i, *(_j(r[k]) if k in JSON_KEYS else r[k] for _, k in COLUMNS)) for i, r in enumerate(f["rows"])])
    gains = [(r["account_id"], r["currency"], *g) for r in f["rows"] for g in r["gains"]]
    cur.executemany("INSERT INTO account_month_gains (month, seq, account_id, currency, symbol, grp, class, value) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    [(m, i, *g) for i, g in enumerate(gains)])
    cur.executemany("INSERT INTO account_month_items (month, seq, account_id, currency, symbol, class, value) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    [(m, i, *it) for i, it in enumerate(f["items_end"])])


# account_months 的列和 _Book.facts 一行里的键
COLUMNS = [("account_id", "account_id"), ("currency", "currency"), ("from_day", "from_day"), ("is_new", "new"),
           ("start_value", "start"), ("end_value", "end"), ("cash_start", "cash_start"), ("cash_end", "cash_end"),
           *((k, k) for k in monthly.FLOW_CLASSES), ("trade", "trade"),
           ("residual", "residual"), ("residual_spend", "residual_spend"), ("residual_invest", "residual_invest"),
           ("residual_held", "residual_held"), ("stock_realized", "stock_realized"), ("pending", "pending"),
           ("imported", "imported"), ("income_items", "income_items"), ("filled_on", "filled_on"), ("fill_row", "fill_row"),
           ("has_holdings", "has_holdings"), ("cash_word", "cash_word")]
JSON_KEYS = {"imported", "income_items", "fill_row"}


# ---------- 读 ----------

def load_monthly(conn: db.Connection, today: date | None = None, base: str = "CNY") -> dict:
    """「每月」的整份（和 monthly.build_monthly 现算的一样）：先补算，再读表按本位币折。在事务里的（对话里几张草稿一起存）
    现算：这个事务里刚改的还没算进表里。"""
    today = today or calc.today_bj()
    if _in_tx(conn):
        return monthly.build_monthly(db.load_all(conn), today, base)

    def assemble(recent: bool) -> dict:
        with _reading(conn):
            ctx = _ctx(conn, base, today if recent else None)
            months = [monthly.assemble(f, ctx) for f in _facts(conn)]
        return monthly.from_months(months, today, base, ctx)
    return recent_first(assemble, stored(conn, base, today))


def trend_past(conn: db.Connection, today: date | None = None, base: str = "CNY") -> list[dict] | None:
    """总览走势过去的每个月底（和 calc.build_trend 现算的一样）：补算时按那天的汇率折好的（_trend）。
    在事务里的是 None（calc.build_trend 现算）。"""
    return load_past(conn, today, base, "trend")


def load_past(conn: db.Connection, today: date | None = None, base: str = "CNY", part: str = "fx"):
    """补算时按过去的日子折好的一份（ledger_past，见 _store_past）：先补算再读。在事务里的是 None（现算）。"""
    today = today or calc.today_bj()
    if _in_tx(conn):
        return None
    refresh(conn, today)
    got = conn.execute("SELECT body::text FROM ledger_past WHERE base = %s AND part = %s", (base, part)).fetchone()
    return None if got is None else _loads(got[0])


def stored(conn: db.Connection, base: str, today: date | None = None) -> bool:
    """这种本位币按过去的日子折的补算时算好了没有（past_bases）：先补算再看。在事务里的是 False（现算）。"""
    today = today or calc.today_bj()
    if _in_tx(conn):
        return False
    refresh(conn, today)
    return conn.execute("SELECT EXISTS (SELECT 1 FROM ledger_past WHERE base = %s)", (base,)).fetchone()[0]


def recent_first(compute: Callable[[bool], T], recent: bool = True) -> T:
    """先只读最近的汇率、用补算时折好的算（compute(True)）；按更早的日子查了（calc.PastRate：该存的没存）记一笔，
    用全部的汇率再算一遍（compute(False)）。测试里（TRADELEDGER_STRICT_RATES）直接报错，好知道哪里漏存了。
    recent 是 False 的（这种本位币没算好，stored）直接用全部的汇率算。"""
    if not recent:
        return compute(False)
    try:
        return compute(True)
    except calc.PastRate:
        if os.environ.get("TRADELEDGER_STRICT_RATES"):
            raise
        log.exception("只读最近的汇率不够，用全部的汇率重算")
        return compute(False)


def load_states(conn: db.Connection, today: date | None = None) -> dict[int, dict] | None:
    """今天每个账户的 calc.account_state（和现算的一模一样）：先补算再读。在事务里的是 None（现算）。"""
    today = today or calc.today_bj()
    if _in_tx(conn):
        return None
    refresh(conn, today)
    with _reading(conn):
        rows = conn.execute("SELECT account_id, state::text FROM account_states ORDER BY account_id").fetchall()
    return {aid: _loads(state) for aid, state in rows}


def load_spend(conn: db.Connection, today: date | None = None, base: str = "CNY") -> tuple[Decimal | None, int] | None:
    """平时每月的花销和用了几个月（和 monthly.usual_spend 拿整份每月算的一样）：先补算，再读补算时算好的。
    在事务里的是 None（拿整份每月现算）。"""
    today = today or calc.today_bj()
    if _in_tx(conn):
        return None
    refresh(conn, today)
    got = conn.execute("SELECT spend -> %s FROM ledger_state", (base,)).fetchone()
    if got is None or got[0] is None:
        return None
    spend, n = got[0]
    return (None if spend is None else D(spend)), n


@contextmanager
def _reading(conn: db.Connection):
    """几张表在一个快照里读：读到一半别的请求算完了，也不会一半是新的一半是旧的。"""
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        yield


def _in_tx(conn: db.Connection) -> bool:
    return conn.info.transaction_status != pq.TransactionStatus.IDLE


def _ctx(conn: db.Connection, base: str, today: date | None) -> monthly.Ctx:
    """读「每月」时折本位币要的：每个月折算用到的汇率是补算时查好的（ledger_past 的 months），汇率表只读最近的（today；
    给 None 的读全部）。"""
    if today is None:
        return _ctxs(conn, (base,), Market(db.rows(conn, "SELECT * FROM rates ORDER BY currency, quote, on_date"), []))[base]
    got = conn.execute("SELECT body::text FROM ledger_past WHERE base = %s AND part = 'months'", (base,)).fetchone()
    past = _loads(got[0]) if got else {"rates": {}, "missing": set()}
    book = set(calc.BASES) | {cur for cur, _ in past["rates"]}
    rates, floors = db.recent_rates(conn, today, book)
    ctx = _ctxs(conn, (base,), Market(rates, [], floors))[base]
    ctx._rates.update(past["rates"])
    ctx.conv.missing |= past["missing"]
    return ctx


def _ctxs(conn: db.Connection, bases, market: Market) -> dict[str, monthly.Ctx]:
    """折本位币要的（monthly.Ctx），几种本位币读一遍库。"""
    state = conn.execute("SELECT facts FROM ledger_state").fetchone()
    starts = {int(a): _day(d) for a, d in (state[0]["starts"] if state else {}).items()}
    accounts = {a["id"]: a for a in db.rows(conn, "SELECT * FROM accounts ORDER BY id")}
    loans = db.rows(conn, "SELECT * FROM loans ORDER BY id")
    by_id = {x["id"]: x for x in loans}
    events: dict[int, list[tuple[date, Decimal]]] = defaultdict(list)
    pays = []
    for p in db.rows(conn, "SELECT * FROM loan_splits ORDER BY seq"):
        events[p["loan_id"]].append((p["paid_on"], p["principal"]))
        pays.append({"loan": by_id[p["loan_id"]], "date": p["paid_on"], "amount": p["amount"], "principal": p["principal"],
                     "interest": p["interest"]})
    tags = Tags({"symbol_profiles": db.rows(conn, "SELECT symbol, type, name, country FROM symbol_profiles ORDER BY symbol")})
    schedules = [(x, {"principal": D(x["principal"]), "events": events[x["id"]]}) for x in loans]
    return {b: monthly.Ctx(accounts, starts, schedules, pays, market, b, tags) for b in bases}


def _facts(conn: db.Connection) -> list[dict]:
    """「每月」里的每个月原币的数，和 monthly._Book.facts 的一样。"""
    rows: dict[date, list[dict]] = defaultdict(list)
    by_key: dict[tuple, dict] = {}
    for r in db.rows(conn, "SELECT * FROM account_months ORDER BY month, seq"):
        x = {k: r[c] for c, k in COLUMNS}
        x["imported"] = {k: D(v) for k, v in x["imported"].items()} if x["imported"] is not None else None
        x["income_items"] = [(name, D(v)) for name, v in x["income_items"]]
        x["gains"] = []
        rows[r["month"]].append(x)
        by_key[(r["month"], r["account_id"], r["currency"])] = x
    for g in db.rows(conn, "SELECT * FROM account_month_gains ORDER BY month, seq"):
        by_key[(g["month"], g["account_id"], g["currency"])]["gains"].append((g["symbol"], g["grp"], g["class"], g["value"]))
    items: dict[date, list[tuple]] = defaultdict(list)
    for it in db.rows(conn, "SELECT * FROM account_month_items ORDER BY month, seq"):
        items[it["month"]].append((it["account_id"], it["currency"], it["symbol"], it["class"], it["value"]))
    return [{"month": m["month"], "to": m["to_day"], "partial": m["partial"], "in_monthly": True,
             "rows": rows[m["month"]], "items_end": items[m["month"]], "new_accounts": m["new_accounts"],
             "transit": [(c, D(a), D(b)) for c, a, b in m["transit"]],
             "transit_moves": [(c, D(a), counted) for c, a, counted in m["transit_moves"]],
             "missing_fills": m["missing_fills"], "assets": [(c, D(v)) for c, v in m["assets"]],
             "items_start": None if m["items_start"] is None else [(a, c, s, k, D(v)) for a, c, s, k, v in m["items_start"]]}
            for m in db.rows(conn, "SELECT * FROM ledger_months WHERE in_monthly ORDER BY month")]


# ---------- 小工具 ----------

def _j(x) -> Jsonb:
    """存进 jsonb：金额存成文字（读出来换回 Decimal，不经过浮点数），日期存成 2026-12-05。"""
    return Jsonb(_plain(x))


def _enc(x):
    """存进 jsonb、读出来要和原来一模一样的（account_state 整份）：金额、日期、元组、不是文字的键都带上是什么。
    字典存成一对一对的（jsonb 的键不保先后）。"""
    if isinstance(x, Decimal):
        return {"d": str(x)}
    if isinstance(x, datetime):
        return {"dt": x.isoformat()}
    if isinstance(x, date):
        return {"t": x.isoformat()}
    if isinstance(x, tuple):
        return {"u": [_enc(v) for v in x]}
    if isinstance(x, set):
        return {"s": sorted(_enc(v) for v in x)}
    if isinstance(x, dict):
        return {"k": [[_enc(k), _enc(v)] for k, v in x.items()]}
    if isinstance(x, list):
        return [_enc(v) for v in x]
    if x is None or isinstance(x, (str, bool, int)):
        return x
    raise TypeError(f"存不了 {type(x).__name__}")


def _loads(text: str):
    """_enc 存的 jsonb 按文字读出来换回原来的：_enc 存的每个 {} 都是带标记的一个键，json 解析的时候一个一个换
    （比解析完再整个走一遍快一倍）。"""
    return json.loads(text, object_hook=_hook)


def _hook(o: dict):
    (tag, v), = o.items()
    if tag == "d":
        return Decimal(v)
    if tag == "t":
        return date.fromisoformat(v)
    if tag == "k":
        return dict(v)
    if tag == "u":
        return tuple(v)
    if tag == "s":
        return set(v)
    if tag == "dt":
        return datetime.fromisoformat(v)
    raise ValueError(f"不认识的标记 {tag}")


def _plain(x):
    if isinstance(x, Decimal):
        return str(x)
    if isinstance(x, date):
        return x.isoformat()
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    return x


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _day(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None
