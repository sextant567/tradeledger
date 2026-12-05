"""每月对账（方案第 10 节「每月对账」、第 7 节「工资这类收入」）：每个账户每月的账，每月净资产涨跌从哪来。

和 calc.py 一样是纯计算。账户某天的数用 calc.account_state（最近一次填的数 + 之后的流水），在这上面：

- 每个账户每种货币一个月一行：月初 + 收入 + 转进转出 + 记了的花出去 + 贷款进出（放款进、还款出扣款账户）= 应剩，
  月底 − 应剩 = 没记的。
  没记的分两块（10-28 定的）：持仓那一块（市值的变化减掉买卖花的、收的钱）是投资涨跌，不管在银行还是券商；
  现金（余额）那一块，银行的是花销、利息这些，别的账户（券商、基金、理财）是投资涨跌。买卖是现金换股票，两边对消。
  嘉信（净值从交易日志算）的进出以交易日志的累计入金为准，流水里没记的那部分算「新记的」，没记的就只剩投资涨跌
- 每月净资产的变化拆成收入、花销、投资涨跌、汇率、贷款利息、手续费和点差，几块加起来正好等于变化。
  月中才开始记的账户，开始那天的数是「新记的」，不算增长；借的钱进了还没开始记的账户、或者没填扣款账户的，欠的也是新记的
- 折本位币（和总览一样能切换）按月底的汇率；汇率那一块是月初就有的钱 ×（月底汇率 − 月初汇率）
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from . import tags as account_tags, transfers
from .assets import BALANCE_CLASS, Tags, account_items, breakdown
from .calc import (ONE, ZERO, Converter, D, Market, account_flow_events, account_state, add_months, arrival_day,
                   cash_word, cents, day, has_holdings, index, loan_schedule, loan_start, market_of, month_end, month_key, move_kind,
                   read_as_of, remaining_as_of, start_day)

from .journal.journal import parse_option

FILL_WINDOW_DAYS = 7  # 月底前 7 天里填的余额算月底的数
FILL_WAIT_UNTIL_DAY = 10  # 过完的月份，月底余额没填的等到下个月 10 号再存档（archive）
FULL_SHARE = Decimal("0.05")  # 一个月新记的超过月底资产的 5% 算大笔新记的：那以前还有没记的账户（full_from）
COMPONENTS = ["income", "other_in", "spend", "invest", "fx", "interest", "costs"]
SPEND_MONTHS = 6  # 现金够付几个月：每月的花销按记全以后最近几个整月算
SPEND_MIN_MONTHS = 3  # 不到 3 个整月不算花销：一两个月里买了大件，中位数就是它
# 每个账户一年的账按月加起来的几样：记了的进出（加起来是应剩减年初）、没记的两块、折本位币的投资涨跌
YEAR_FLOWS = ["income", "other_in", "internal", "opening", "loans", "spent"]
YEAR_SUMS = [*YEAR_FLOWS, "residual_spend", "residual_invest", "invest_base"]
# 投资涨跌拆开（第 22 节）：导入账户的几项（价格涨跌是减出来的）、手记账户的股票、没记的，加起来正好是投资涨跌。
# price_* 是价格涨跌里的落袋和浮盈的变化，stock_* 是手记股票里的，是「其中」，不再加一次
INVEST_FLOWS = ["dividend", "interest", "other", "fees", "margin_interest", "tax"]  # fees、margin_interest、tax 是负的
INVEST_PARTS = ["price", *INVEST_FLOWS, "stock", "unrecorded"]
INVEST_OF_WHICH = ["price_realized", "price_unrealized", "stock_realized", "stock_unrealized"]


# ---------- 月底没填的（等着存档） ----------

def missing_fills(ix: dict, me: date) -> list[dict]:
    """月底前 FILL_WINDOW_DAYS 天里没填余额的账户（填过余额、现金的；净值从交易日志算的、归档和中转的不算）；那个月才开始记的不算。
    只用来等着存档（archive）；不提醒。月底没填、多久没填、上个月没记收入都不提醒（11-28 拿掉的：余额很少填，多是记流水）。"""
    out = []
    lo = me - timedelta(days=FILL_WINDOW_DAYS - 1)
    for a in ix["accounts"].values():
        if a["method"] == "journal" or account_tags.folded(a) or (a.get("closed_on") and day(a["closed_on"]) <= me):
            continue
        bals = ix["balances_by_account"].get(a["id"], [])
        first = min((day(b["on_date"]) for b in bals), default=None)
        if first is None or first >= lo:
            continue
        if not any(lo <= day(b["on_date"]) <= me for b in bals):
            out.append({"account_id": a["id"], "name": a["name"]})
    return out


def usual_spend(report: dict) -> tuple[Decimal | None, int]:
    """每月的花销按多少算（现金够付几个月用，12-05）：记全以后最近 SPEND_MONTHS 个整月的花销（倒算的，第 10 节）取中位数，
    哪个月买了大件不把它拉高；钱少了才算花销，多出来的月份算 0。第二个数是用了几个月；
    记全以后的整月不到 SPEND_MIN_MONTHS 个的不算（回 None 和有几个整月）。"""
    ff = report["full_from"]
    done = [m for m in report["months"] if not m["partial"] and (ff is None or m["month"] >= ff)][-SPEND_MONTHS:]
    if len(done) < SPEND_MIN_MONTHS:
        return None, len(done)
    xs = sorted(max(ZERO, -m["components"]["spend"]) for m in done)
    n = len(xs)
    return (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2), n


def add_to_summary(s: dict, data: dict, today: date, report: dict | None = None, states: dict[int, dict] | None = None,
                   spend: tuple[Decimal | None, int] | None = None) -> dict:
    """calc.build_summary 以外、要别的几份数的。总览、飞书每天推的提醒、对话里看总览都用这一份，三处一样：
    - 资产构成、多快能用上（assets.breakdown）
    - 每月要付的：月供加花销（每月的账倒算的，usual_spend），内地的现金（打了应急金标签的只算那几个，calc 里算好，
      s["cash"]["word"] 是叫什么）够付几个月，不够付 3 个月的提醒（kind 是 liquidity：总览上标在流动性那张卡片里，不进最上面）。
      12-05 改的：以前是月供加定投，定投能停、钱还是自己的，不算；花销以前没算。
      花销还没算出来的（记全以后不到 3 个整月）：合计和够付几个月都是空的，不再只拿月供除（12-05 晚上改的，除出来偏长）；
      months_max 是只按月供算的够付几个月，真的只会更短，它不够 3 个月的照样提醒
    - 券商出入金没对上的（transfers）
    上个月底的余额没填、上个月没记收入的 11-28 起都不提醒（12-05 起常用账户的余额每周在飞书上推着对一下，weekly）。
    report 是按 s["base"] 的整份每月、states 是今天的账户、spend 是平时的花销（usual_spend 那两个数）：页面上读入库时算好的
    （ledger.load_monthly、load_states、load_spend）；给了 spend 的不用 report，都没给的现算。"""
    base = s["base"]
    s["assets"] = breakdown(data, today, base, states)
    out = s["monthly_out"]
    out["spend"], out["spend_months"] = spend if spend is not None else usual_spend(report or build_monthly(data, today, base))
    out["total"] = None if out["spend"] is None else out["loans"] + out["spend"]
    cash = s["cash"]["amount"]
    s["cash"]["months"] = cash / out["total"] if out["total"] else None
    s["cash"]["months_max"] = cash / out["loans"] if out["total"] is None and out["loans"] > 0 else None
    if s["cash"]["months"] is not None and s["cash"]["months"] < 3:
        s["alerts"].append({"level": "info", "kind": "liquidity", "text": f"现金覆盖月数 {s['cash']['months']:.1f}，不足 3 个月"})
    elif s["cash"]["months_max"] is not None and s["cash"]["months_max"] < 3:
        s["alerts"].append({"level": "info", "kind": "liquidity",
                            "text": f"{s['cash']['word']}不足 3 个月月供（{s['cash']['months_max']:.1f} 个月）"})
    return transfers.add_to_summary(s, data)


def month_end_rows(data: dict, today: date, me: date, base: str = "CNY") -> list[dict]:
    """me 那个月底按流水算的数，和「每月」里「填 X 月底的余额」那个对话框写的「按流水算」同一份（有股票的只算现金，到分）：
    一个账户一种货币一行；嘉信（净值从交易日志算）、归档和中转的、销户的、月底什么都没有的不列。
    filled：月底前 FILL_WINDOW_DAYS 天到今天之间填过这种货币的余额。"""
    lo = me - timedelta(days=FILL_WINDOW_DAYS - 1)
    book = _Book(data, today)
    rows = []
    for r in book.month(me.replace(day=1), base)["accounts"]:
        a = book.accounts[r["account_id"]]
        if a["method"] == "journal" or account_tags.folded(a) or (a.get("closed_on") and day(a["closed_on"]) <= me):
            continue
        if r["cash_end"] == 0 and r["end"] == 0:
            continue
        bals = book.ix["balances_by_account"].get(a["id"], [])
        rows.append({"account_id": a["id"], "name": a["name"], "currency": r["currency"], "amount": cents(r["cash_end"]),
                     "cash_word": r["cash_word"] if r["has_holdings"] else None,
                     "filled": any(b["currency"] == r["currency"] and lo <= day(b["on_date"]) <= today for b in bals)})
    return rows


# ---------- 每月的账 ----------

def loan_payments(loans: list[tuple[dict, dict]]) -> list[dict]:
    """确认过的每一次还款：多少、其中本金和利息。"""
    out = []
    for loan, s in loans:
        for p in s["periods"]:
            if p["confirmed"]:
                out.append({"loan": loan, "date": p["paid_on"], "amount": p["paid"], "principal": p["principal_paid"],
                            "interest": p["paid"] - p["principal_paid"]})
        for p in s["prepays"]:
            out.append({"loan": loan, "date": p["paid_on"], "amount": p["amount"], "principal": p["principal"],
                        "interest": p["amount"] - p["principal"]})
    return out


def build_monthly(data: dict, today: date, base: str = "CNY") -> dict:
    """现算全部月份（页面读的是入库时算好的，ledger.load_monthly，两个一分不差）。base 是本位币，和总览一样：折算、拆分都按它算。"""
    book = _Book(data, today)
    ctx = book.ctx(base)
    months = []
    m = book.first_month()
    while m is not None and m <= today:
        months.append(assemble(book.facts(m), ctx))
        m = add_months(m, 1)
    return from_months(months, today, base, ctx)


def from_months(months: list[dict], today: date, base: str, ctx: Ctx) -> dict:
    # 第一个月的月初手里有什么（期初期末那张表从第一个月看起时用），后面的月份用上个月底的
    start = months[0].pop("start", None) if months else None
    return {"today": today, "base": base, "months": months, "start": start, "years": build_years(months), "full_from": full_from(months),
            "missing_rates": sorted(ctx.conv.missing),
            "accounts": [{k: a[k] for k in ("id", "name", "region", "kind", "method")} for a in ctx.accounts.values()],
            "loans": [{"id": loan["id"], "name": loan["name"]} for loan, _s in ctx.loans]}


def full_from(months: list[dict]) -> str | None:
    """从哪个月起记全了：最后一次大笔新记的那个月（新记的有多有少，正负都算，超过那个月底资产的 FULL_SHARE），
    没有的是第一个月。那以前还有没记的账户，借的钱进了还没开始记的银行、从没记的地方转进券商，都算新记的，
    月底的净资产不全，一会儿多一会儿少。总览的「净资产从哪来」从这个月起累加（12-05 改的：导入的券商从开户起有数、
    贷款从放款起有数，银行却是后来才开始记的，以前的月份画出来净资产跟着借钱、转钱上下跳，看不懂）。"""
    out = months[0]["month"] if months else None
    for m in months:
        if abs(m["opening"]) >= ONE and abs(m["opening"]) > FULL_SHARE * max(m["assets_end"], ZERO):
            out = m["month"]
    return out


def account_detail(data: dict, today: date, month: str, aid: int, currency: str, base: str = "CNY", chat_saved: set | None = None) -> dict:
    """一个账户一种货币那个月的明细（第 22 节「数从哪来」）：每条写是什么、多少、从哪来（手填、对话、自动记、券商导出、倒算）。"""
    book = _Book(data, today)
    acct = book.accounts.get(aid)
    y, m = month.split("-")
    mstart = date(int(y), int(m), 1)
    row = next((r for r in book.month(mstart, base)["accounts"] if r["account_id"] == aid and r["currency"] == currency), None)
    if acct is None or row is None:
        return {"rows": []}
    lo, hi = row["from_day"], min(month_end(mstart), today)
    names = {a["id"]: a["name"] for a in book.accounts.values()}
    loans = {x["id"]: x["name"] for x in data["loans"]}
    plans = {p["id"]: p for p in data["dca_plans"]}
    chat_saved = chat_saved or set()

    def source(table: str, r: dict | None) -> str:
        if r is not None and (table, r["id"]) in chat_saved:
            return "对话"
        if table == "moves" and r is not None and r.get("dca_plan_id") and (plans.get(r["dca_plan_id"]) or {}).get("freq") == "daily":
            return "自动入账"
        return "手动录入"

    out = []
    for e in book.events[aid]:
        if e["date"] is None or e["currency"] != currency or not lo < e["date"] <= hi:
            continue
        if e["role"] == "loan":
            what = ("放款 " if e["loan_kind"] == "disburse" else "还款 ") + loans.get(e["loan_id"], "")
            src = "手动录入"
        elif e["role"] == "trade":
            what = f"{'买入' if e['side'] == 'buy' else '卖出'} {e['symbol']} {e['quantity']:f} 股"
            src = source("trades", {"id": e["trade_id"]})
        else:
            mv = book.moves[e["move_id"]]
            other = mv["from_account"] if e["role"] == "in" else mv["to_account"]
            if e["role"] == "fee":
                what = f"费用 {e['fee_kind']}"
            elif other == aid:
                what = "换汇"
            elif other is None:
                what = mv.get("income_name") or mv.get("note") or ("其他流入" if e["role"] == "in" else "支出")
            else:
                what = ("转入 · " if e["role"] == "in" else "转出 · ") + names.get(other, "")
            src = source("moves", mv)
        out.append({"date": e["date"], "what": what, "amount": e["amount"], "source": src})
    if acct["method"] == "journal":
        total: dict[str, Decimal] = defaultdict(lambda: ZERO)
        extra: dict[str, Decimal] = defaultdict(lambda: ZERO)
        last = None
        for d in book.ledger.get(aid, []):
            if lo.isoformat() < d["date"] <= hi.isoformat():
                last = d["date"]
                for symbol, pnl in d["moves"]:
                    total[symbol] += D(pnl)
                for kind, _symbol, amount in d["income"]:
                    extra[kind] += D(amount)
        names_of = {"dividend": "股息", "interest": "利息", "other": "其他", "margin_interest": "融资利息", "tax": "预扣税"}
        for symbol, v in sorted(total.items(), key=lambda kv: -abs(kv[1])):
            out.append({"date": last, "what": f"{symbol} 盈亏（含交易费）", "amount": v, "source": "券商导出"})
        for kind, v in extra.items():
            out.append({"date": last, "what": names_of.get(kind, kind), "amount": v, "source": "券商导出"})
    elif row["residual"]:
        out.append({"date": hi, "what": "轧差（月末 − 账面余额）", "amount": row["residual"], "source": "倒算"})
    return {"rows": sorted(out, key=lambda r: (str(r["date"] or ""), r["what"])), "currency": currency}


def strip_for_page(report: dict) -> dict:
    """「每月」页用不到每个月按标的的明细（对话问投资收益时按类别拆用），不发给页面。"""
    for m in report["months"]:
        m.pop("invest_items", None)
    return report


def build_years(months: list[dict]) -> list[dict]:
    """自然年汇总（第 22 节）：每一块是那年每个月的合计，各按那个月底的汇率；年底的数是那年最后一个月的。"""
    out: dict[str, dict] = {}
    for m in months:
        y = out.setdefault(m["month"][:4], {"year": m["month"][:4], "net_prev": m["net_prev"], "opening": ZERO, "change": ZERO,
                                            "components": {k: ZERO for k in COMPONENTS},
                                            "invest_detail": {k: ZERO for k in m["invest_detail"]},
                                            "income_items": {}, "accounts": {}})
        y.update(net_end=m["net_end"], partial=m["partial"], to=m["to"], assets_end=m["assets_end"], debt_end=m["debt_end"])
        y["opening"] += m["opening"]
        y["change"] += m["change"]
        for k, v in m["components"].items():
            y["components"][k] += v
        for k, v in m["invest_detail"].items():
            y["invest_detail"][k] += v
        for it in m["income_items"]:
            got = y["income_items"].setdefault((it["name"], it["currency"]), {**it, "amount": ZERO, "base": ZERO})
            got["amount"] += it["amount"]
            got["base"] += it["base"]
        # 每个账户的账（12-05 从删掉的「报表」页挪过来）：年初是那年第一个月的月初（那年才开始记的是开始那天的数），
        # 进出、没记的是每个月的合计，年底是最后一个月的；和每个月的一样，年初 + 进出 = 应剩，应剩 + 没记的 = 年底
        for r in m["accounts"]:
            got = y["accounts"].get((r["account_id"], r["currency"]))
            if got is None:
                got = y["accounts"][(r["account_id"], r["currency"])] = (
                    {k: r[k] for k in ("account_id", "name", "currency", "new", "from_day", "start")} | {k: ZERO for k in YEAR_SUMS})
            for k in YEAR_SUMS:
                got[k] += r[k]
            got["end"] = r["end"]
        y["last_rows"] = [(r["account_id"], r["currency"]) for r in m["accounts"]]
    for y in out.values():
        y["income_items"] = sorted(y["income_items"].values(), key=lambda x: -x["base"])
        # 和每个月的账一样的先后；年中关掉、最后一个月没有的放最后
        order = {k: i for i, k in enumerate(y.pop("last_rows"))}
        y["accounts"] = sorted(y["accounts"].values(), key=lambda a: order.get((a["account_id"], a["currency"]), len(order)))
        for a in y["accounts"]:
            a["expected"] = a["start"] + sum((a[k] for k in YEAR_FLOWS), ZERO)
    return list(out.values())


class Ctx:
    """折本位币要的（assemble 用）：账户、各账户从哪天起算、贷款确认过的还款（本金减少的、每次还了多少利息）、汇率、股票的类别。
    现算的从 _Book 来（_Book.ctx），读表的从库里来（ledger.py）。"""

    def __init__(self, accounts: dict[int, dict], starts: dict[int, date | None], loans: list[tuple[dict, dict]], pays: list[dict],
                 market: Market, base: str, tags: Tags):
        self.accounts, self.starts, self.loans, self.pays, self.tags = accounts, starts, loans, pays, tags
        self.conv = Converter(market, base)
        self._rates: dict[tuple[str, date], Decimal] = {}

    def rate(self, cur: str, d: date) -> Decimal:
        """1 单位合多少本位币；缺汇率的按 0，记在 missing_rates 里。一页要查几千次，查过的记住。"""
        k = (cur, d)
        if k not in self._rates:
            self._rates[k] = self.conv(ONE, cur, d)
        return self._rates[k]

    def counted(self, aid: int | None, d: date | None) -> bool:
        sd = self.starts.get(aid)
        return sd is not None and d is not None and d > sd


class _Book:
    """算每个月都要用的：每个账户从哪天起算、每个账户的进出、在途的进出、确认过的还款。

    一个月先算原币的数（facts，不管本位币，入库时存进表里，ledger.py），再按本位币折算、加起来（assemble，读的时候算）。"""

    def __init__(self, data: dict, today: date):
        self.today = today
        self.ix = ix = index(data)
        self.market = market_of(data)
        self.accounts = ix["accounts"]
        self.moves = {m["id"]: m for m in data["moves"]}
        self.loans = [(l, loan_schedule(l, ix["payments_by_loan"].get(l["id"], []), today)) for l in data["loans"]]
        self.starts = {aid: start_day(a, ix) for aid, a in self.accounts.items()}
        self.pays = loan_payments(self.loans)
        self.ledger = {aid: body.get("days") or [] for aid, body in (data.get("journal_ledger") or {}).items()}
        self.tags = Tags(data)

        # 每个账户的进出：流水，和从这个账户扣的还款（calc.account_flow_events 里 role 是 loan）
        self.events = {aid: account_flow_events(aid, ix) for aid in self.accounts}

        # 在途：汇出那天进、到账那天出，和 calc.in_transit 一样只算跨境汇款；other 是对面那一笔在哪个账户、哪天
        self.transit_ev = []
        for m in data["moves"]:
            if m.get("is_opening") or move_kind(m, self.accounts) != "remit":
                continue
            amt, cur = D(m["from_amount"]), m["from_currency"]
            self.transit_ev.append({"date": day(m["on_date"]), "amount": amt, "currency": cur,
                                    "other": m["from_account"], "other_day": day(m["on_date"])})
            arrived = arrival_day(m, "remit")
            if arrived:
                self.transit_ev.append({"date": arrived, "amount": -amt, "currency": cur,
                                        "other": m["to_account"], "other_day": arrived})

    def ctx(self, base: str) -> Ctx:
        return Ctx(self.accounts, self.starts, self.loans, self.pays, self.market, base, self.tags)

    def month(self, mstart: date, base: str) -> dict:
        return assemble(self.facts(mstart), self.ctx(base))

    def first_month(self) -> date | None:
        """「每月」从哪个月起：开始那天的数当期初，从第二天算起，月底最后一天开始记的从下个月起。"""
        first = [d for d in self.starts.values() if d is not None]
        return (min(first) + timedelta(days=1)).replace(day=1) if first else None

    def counted(self, aid: int | None, d: date | None) -> bool:
        """这笔钱那天在那个账户里算进去了没有：账户开始记以后的才算。"""
        sd = self.starts.get(aid)
        return sd is not None and d is not None and d > sd

    def transit_at(self, d: date) -> dict[str, Decimal]:
        out: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for e in self.transit_ev:
            if e["date"] <= d:
                out[e["currency"]] += e["amount"]
        return out

    def assets_at(self, d: date, states: dict[int, dict] | None = None) -> list[tuple[str, Decimal]]:
        """那天已经开始记的账户和在途的，按币种（原币）：和 calc.assets_as_of(started_only=True) 的 by_currency 一样，
        总览的走势过去的月底用。states 是算好的那天的 account_state（有的不再算）。"""
        out: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for aid, acct in self.accounts.items():
            sd = self.starts[aid]
            if sd is None or sd > d:
                continue
            st = (states or {}).get(aid) or account_state(acct, self.ix, self.market, d)
            for cur, v in st["values"].items():
                out[cur] += v
        for cur, v in self.transit_at(d).items():
            out[cur] += v
        return list(out.items())

    def imported_items(self, aid: int, lo: date, hi: date) -> dict[str, Decimal] | None:
        """导入账户 (lo, hi] 这段的收入、手续费、落袋（原币）。没有明细（上线后还没重算过）、那天还没有净值的拆不了，是 None。"""
        days = self.ledger.get(aid)
        if not days or not read_as_of(self.ix["journal_reads"], hi):
            return None
        out = {k: ZERO for k in (*INVEST_FLOWS, "realized")}
        for d in days:
            if not lo.isoformat() < d["date"] <= hi.isoformat():
                continue
            for kind, _symbol, amount in d["income"]:
                out[kind] += D(amount)
            out["fees"] -= D(d["fees"])
            out["realized"] += D(d["realized"])
        return out

    def gains(self, acct: dict, cur: str, items, invest_res, hold_res, st0, st1, lo: date, hi: date) -> list[tuple]:
        """这个月投资涨跌按标的拆开（收益归因，原币）：(代码, 标的, 类别, 多少)。代码是 None 的是账户自己一块（余额没记的、
        导入账户的利息），标的是账户名、类别是这里给的；有代码的类别读的时候按 Tags 定（标了类别不用重算）。
        加起来等于这个账户这种货币的投资涨跌。"""
        aid = acct["id"]
        out: list[tuple] = []

        def add(symbol: str | None, group: str | None, cls: str | None, value: Decimal) -> None:
            if value:
                out.append((symbol, group, cls, value))

        if acct["method"] == "journal":
            left = invest_res
            if items is not None and cur == "USD":
                total: dict[str, Decimal] = defaultdict(lambda: ZERO)
                for d in self.ledger.get(aid, []):
                    if lo.isoformat() < d["date"] <= hi.isoformat():
                        for symbol, pnl in d["moves"]:
                            total[symbol] += D(pnl)
                        for _kind, symbol, amount in d["income"]:
                            if symbol:
                                total[symbol] += D(amount)
                for symbol, v in total.items():
                    option = parse_option(symbol)
                    add(symbol, option.underlying if option else symbol, None, v)
                    left -= v
            add(None, None, "other" if items is None else "cash", left)  # 利息这些不属于哪一只，还有分的尾差
            return out
        # 手记的：市值的变化加上买卖收付的钱，一只一只加起来就是股票那块
        v0 = {p["symbol"]: p["value"] or ZERO for p in st0.get("positions") or [] if p["currency"] == cur}
        v1 = {p["symbol"]: p["value"] or ZERO for p in st1.get("positions") or [] if p["currency"] == cur}
        paid: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for t in self.ix["trades_by_account"].get(aid, []):
            if t["currency"] == cur and lo < day(t["on_date"]) <= hi:
                paid[t["symbol"]] += D(t["amount"]) if t["side"] == "sell" else -D(t["amount"])
        left = invest_res
        for symbol in sorted(set(v0) | set(v1) | set(paid)):
            v = v1.get(symbol, ZERO) - v0.get(symbol, ZERO) + paid.get(symbol, ZERO)
            add(symbol, symbol, None, v)
            left -= v
        add(None, None, BALANCE_CLASS[acct["kind"]], left)
        return out

    def stock_realized(self, aid: int, st: dict, lo: date, hi: date) -> dict[str, Decimal]:
        """手记账户 (lo, hi] 这段卖出落袋多少，按币种；st 是 hi 那天的 account_state，成本算不出来的卖出不算。"""
        out: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for t in self.ix["trades_by_account"].get(aid, []):
            if lo < day(t["on_date"]) <= hi and st["realized"].get(t["id"]) is not None:
                out[t["currency"]] += st["realized"][t["id"]]
        return out

    def classify(self, e: dict) -> str:
        """一笔进出算哪一类：外面进来的有名目的是收入、名目空着的是其他进来的，到外面的是记了的花出去，还款，账户之间的是转进转出；
        对面的账户那天还没开始记的，钱是从没记的地方来、到没记的地方去，算「新记的」，不算增长。
        买卖股票是同一个账户里现金换股票（trade），只用来分开现金和持仓两块没记的。"""
        if e.get("role") == "loan":
            return "loans"
        if e.get("role") == "trade":
            return "trade"
        if e["role"] == "fee":
            return "internal"
        m = self.moves[e["move_id"]]
        kind = move_kind(m, self.accounts)
        if e["role"] == "in":
            if m["from_account"] is None:
                return "income" if m.get("income_name") else "other_in"
            if kind == "remit":  # 对面是在途
                return "internal"
            return "internal" if self.counted(m["from_account"], day(m["on_date"])) else "opening"
        if m["to_account"] is None:
            return "spent"
        if kind == "remit":
            return "internal"
        return "internal" if self.counted(m["to_account"], arrival_day(m, kind)) else "opening"

    def facts(self, mstart: date) -> dict:
        """一个月的原币的数，不管本位币（入库时存进表里，ledger.py）：每个账户每种货币一行（rows）、月底的钱按是什么分（items_end）、
        在途、这个月才开始记的账户、月底没填余额的账户。贷款那块读的时候从确认过的还款算（Ctx.loans、Ctx.pays）。"""
        ix = self.ix
        pe = mstart - timedelta(days=1)
        me = month_end(mstart)
        end = min(me, self.today)
        rows: list[dict] = []
        items_end: list[tuple] = []
        new_accounts: list[int] = []
        states: dict[int, dict] = {}
        # 第一个月：月初已经开始记的账户（开始那天就是上月底的）月初的钱按是什么分，期初期末那张表用；后面的月份用上个月底的 items_end
        items_start: list[tuple] | None = [] if mstart == self.first_month() else None

        for aid, acct in self.accounts.items():
            sd = self.starts[aid]
            if sd is None or sd > end:
                continue
            ws = max(pe, sd)  # 这个月从哪天算起：上月底，或者这个月才开始记的那天
            new = sd > pe
            st0, st1 = account_state(acct, ix, self.market, ws), account_state(acct, ix, self.market, end)
            states[aid] = st1
            if items_start is not None and not new:
                for it in account_items(acct, st0, ix, self.tags, ws):
                    items_start.append((aid, it["currency"], it.get("symbol"), None if "symbol" in it else it["class"], it["value"]))
            v0, v1 = st0["values"], st1["values"]
            flows: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
            incomes: dict[str, dict[str, Decimal]] = defaultdict(dict)  # 币种 → 收入的名目 → 多少
            for e in self.events[aid]:
                if e["date"] is None or not (ws < e["date"] <= end):
                    continue
                k = self.classify(e)
                flows[e["currency"]][k] += e["amount"]
                if k == "income":
                    name = self.moves[e["move_id"]]["income_name"]
                    got = incomes[e["currency"]]
                    got[name] = got.get(name, ZERO) + e["amount"]
            if acct["method"] == "journal":
                # 嘉信的进出以交易日志的累计入金为准：入金变了、流水里没记的那部分（券商之间来回转的）算新记的，
                # 不然会当成投资涨跌；券商记录还没到的转账已经算进入金（calc.synced_pending），这里正好对消
                usd = flows["USD"]
                usd["opening"] += st1["invested"].get("USD", ZERO) - st0["invested"].get("USD", ZERO) - sum(usd.values(), ZERO)
            # 没记的分两块：现金（余额）那一块，银行的是花销、利息这些，别的账户（券商、基金、理财）是投资涨跌；
            # 持仓那一块（市值的变化 − 买的花的 + 卖的收的）不管在哪都是投资涨跌。嘉信全是投资涨跌
            bank = acct["kind"] == "bank" and acct["method"] != "journal"
            holds = acct["method"] != "journal" and has_holdings(aid, ix)
            c0, c1 = st0["cash"], st1["cash"]
            bals = ix["balances_by_account"].get(aid, [])
            items = self.imported_items(aid, ws, end) if acct["method"] == "journal" else None
            stock_gain = self.stock_realized(aid, st1, ws, end) if holds else {}
            word = cash_word(acct, ix)
            for cur in sorted(set(v0) | set(v1) | set(flows)):
                q0, q1 = v0.get(cur, ZERO), v1.get(cur, ZERO)
                f = flows[cur]
                trade = f.pop("trade", ZERO)
                known = sum(f.values(), ZERO)
                residual = q1 - q0 - known
                cash_res = residual if acct["method"] == "journal" else c1.get(cur, ZERO) - c0.get(cur, ZERO) - known - trade
                hold_res = residual - cash_res
                spend_res, invest_res = (cash_res, hold_res) if bank else (ZERO, residual)
                fills = [day(b["on_date"]) for b in bals if b["currency"] == cur and ws < day(b["on_date"]) <= end]
                fill_me = max((b for b in bals if b["currency"] == cur and day(b["on_date"]) == me),
                              key=lambda b: b["id"], default=None)
                rows.append({"account_id": aid, "currency": cur, "from_day": ws, "new": new,
                             "start": q0, "end": q1, "cash_start": c0.get(cur, ZERO), "cash_end": c1.get(cur, ZERO),
                             **{k: f[k] for k in FLOW_CLASSES}, "trade": trade,
                             "residual": residual, "residual_spend": spend_res, "residual_invest": invest_res, "residual_held": hold_res,
                             "stock_realized": stock_gain.get(cur, ZERO), "pending": st1["pending"] if cur == "USD" else ZERO,
                             "imported": items if items is not None and cur == "USD" else None,
                             "income_items": list(incomes[cur].items()),
                             "filled_on": max(fills, default=None),
                             "fill_row": {k: fill_me[k] for k in ("id", "version", "amount")} if fill_me else None,
                             "has_holdings": holds, "cash_word": word,
                             "gains": self.gains(acct, cur, items, invest_res, hold_res, st0, st1, ws, end)})
            for it in account_items(acct, st1, ix, self.tags, end):
                # 股票这些的类别读的时候按 Tags 定；账户自己的余额（现金、基金、理财……）的类别跟账户的类型走，这里定
                items_end.append((aid, it["currency"], it.get("symbol"), None if "symbol" in it else it["class"], it["value"]))
            if new:
                new_accounts.append(aid)

        t0, t1 = self.transit_at(pe), self.transit_at(end)
        return {
            "month": mstart, "to": end, "partial": end < me, "in_monthly": True,
            "rows": rows, "items_end": items_end, "new_accounts": new_accounts,
            "transit": [(cur, t0.get(cur, ZERO), t1.get(cur, ZERO)) for cur in sorted(set(t0) | set(t1))],
            # 这个月汇出、到账的：对面那个账户那天开始记了的是在途进出的手续费这些，没开始记的是新记的
            "transit_moves": [(e["currency"], e["amount"], self.counted(e["other"], e["other_day"]))
                              for e in self.transit_ev if pe < e["date"] <= end],
            "missing_fills": None if end < me else [x["account_id"] for x in missing_fills(ix, me)],
            "assets": self.assets_at(end, states), "items_start": items_start,
        }

    def pre_facts(self, mstart: date) -> dict:
        """「每月」第一个月以前的月份（走势从第一次记资产的那个月画起，可能早一点）：只有月底的资产，别的都空着。"""
        me = month_end(mstart)
        end = min(me, self.today)
        return {"month": mstart, "to": end, "partial": end < me, "in_monthly": False, "rows": [], "items_end": [], "new_accounts": [],
                "transit": [], "transit_moves": [], "missing_fills": None, "assets": self.assets_at(end), "items_start": None}


FLOW_CLASSES = ["income", "other_in", "internal", "spent", "loans", "opening"]  # 每个账户每月的进出按 _Book.classify 分（trade 另算）


def assemble(f: dict, ctx: Ctx) -> dict:
    """一个月原币的数（_Book.facts）按本位币折算、加起来：「每月」页一个月的那份。每个账户每种货币的收支按月底的汇率，
    汇率那一块是月初就有的钱 ×（月底汇率 − 月初汇率）；贷款那块从确认过的还款算。"""
    mstart = f["month"]
    pe = mstart - timedelta(days=1)
    end = f["to"]
    comps = {k: ZERO for k in COMPONENTS}
    detail = {k: ZERO for k in (*INVEST_PARTS, *INVEST_OF_WHICH)}
    spent_recorded = opening = net_prev = assets_end = ZERO
    rows = []
    by_region: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_account: dict[int, Decimal] = defaultdict(lambda: ZERO)
    by_class: dict[str, Decimal] = defaultdict(lambda: ZERO)
    income_items: dict[tuple, dict] = {}
    items_out: dict[str, dict] = {}
    range_base = range_flow = ZERO
    # 月初手里有什么，和月底的一样分：只有第一个月发给页面（from_months 的 start），后面的月份用上个月底的
    region0: dict[str, Decimal] = defaultdict(lambda: ZERO)
    account0: dict[int, Decimal] = defaultdict(lambda: ZERO)
    class0: dict[str, Decimal] = defaultdict(lambda: ZERO)

    for r in f["rows"]:
        aid, cur = r["account_id"], r["currency"]
        acct = ctx.accounts[aid]
        ws, new = r["from_day"], r["new"]
        q0, q1, c0 = r["start"], r["end"], r["cash_start"]
        trade, items = r["trade"], r["imported"]
        spend_res, invest_res, hold_res = r["residual_spend"], r["residual_invest"], r["residual_held"]
        known = sum((r[k] for k in FLOW_CLASSES), ZERO)
        bank = acct["kind"] == "bank" and acct["method"] != "journal"
        r0, r1 = ctx.rate(cur, ws), ctx.rate(cur, end)
        for name, amount in r["income_items"]:
            it = income_items.setdefault((name, cur), {"name": name, "currency": cur, "amount": ZERO, "base": ZERO})
            it["amount"] += amount
            it["base"] += amount * r1
        comps["income"] += r["income"] * r1
        comps["other_in"] += r["other_in"] * r1
        comps["costs"] += r["internal"] * r1
        # 还贷和下面负债减少的本金、利息对消，剩下的是从没记的地方付的还款，算花销
        comps["spend"] += (r["spent"] + r["loans"] + spend_res) * r1
        comps["invest"] += invest_res * r1
        if items is not None:  # 导入账户的美元：价格涨跌是减出来的，几项加起来一定等于投资涨跌
            price = invest_res - sum((items[k] for k in INVEST_FLOWS), ZERO)
            for k in INVEST_FLOWS:
                detail[k] += items[k] * r1
            detail["price"] += price * r1
            detail["price_realized"] += items["realized"] * r1
            detail["price_unrealized"] += (price - items["realized"]) * r1
        elif acct["method"] == "journal":
            detail["unrecorded"] += invest_res * r1
        else:  # 手记的：买卖金额含佣金、股息不单独记，股票那块拆不开，只分得出落袋和浮盈；余额那块是没记的
            gain = r["stock_realized"]
            detail["stock"] += hold_res * r1
            detail["stock_realized"] += gain * r1
            detail["stock_unrealized"] += (hold_res - gain) * r1
            detail["unrecorded"] += (invest_res - hold_res) * r1
        comps["fx"] += q0 * (r1 - r0)
        for symbol, group, cls, value in r["gains"]:
            key = symbol or f"a{aid}"
            got = items_out.setdefault(key, {"key": key, "group": group if symbol else acct["name"],
                                             "class": cls or ctx.tags.symbol_class(symbol), "value": ZERO, "accounts": set()})
            got["value"] += value * r1
            got["accounts"].add(acct["name"])
        # 合起来的收益率（第 22 节）：银行只算股票那块，别的账户整个算；都按月底汇率，这块本来就不含汇率
        if bank:
            range_base += (q0 - c0) * r1
            range_flow -= trade * r1
        else:
            range_base += q0 * r1
            range_flow += known * r1
        spent_recorded += r["spent"] * r1
        opening += r["opening"] * r1 + (q0 * r0 if new else ZERO)
        net_prev += ZERO if new else q0 * r0
        if not new:
            region0[acct["region"]] += q0 * r0
            account0[aid] += q0 * r0
        assets_end += q1 * r1
        by_region[acct["region"]] += q1 * r1
        by_account[aid] += q1 * r1
        rows.append({"account_id": aid, "name": acct["name"], "region": acct["region"], "kind": acct["kind"],
                     "method": acct["method"], "currency": cur, "new": new, "from_day": ws,
                     "has_holdings": r["has_holdings"], "cash_word": r["cash_word"], "pending": r["pending"],
                     "start": q0, "income": r["income"], "other_in": r["other_in"], "invest_base": invest_res * r1,
                     "internal": r["internal"], "spent": r["spent"],
                     "loans": r["loans"], "opening": r["opening"], "trade": trade, "expected": q0 + known, "end": q1,
                     "cash_end": r["cash_end"], "residual": r["residual"],
                     "residual_spend": spend_res, "residual_invest": invest_res,
                     "end_base": q1 * r1, "filled_on": r["filled_on"], "fill_row": r["fill_row"]})
    for _aid, cur, symbol, cls, value in f["items_end"]:
        by_class[cls or ctx.tags.symbol_class(symbol)] += value * ctx.rate(cur, end)
    for _aid, cur, symbol, cls, value in f["items_start"] or []:
        class0[cls or ctx.tags.symbol_class(symbol)] += value * ctx.rate(cur, pe)

    # 在途
    for cur, t0, t1 in f["transit"]:
        r0, r1 = ctx.rate(cur, pe), ctx.rate(cur, end)
        comps["fx"] += t0 * (r1 - r0)
        net_prev += t0 * r0
        region0["transit"] += t0 * r0
        class0["transit"] += t0 * r0
        assets_end += t1 * r1
        by_region["transit"] += t1 * r1
        by_class["transit"] += t1 * r1
    for cur, amount, counted in f["transit_moves"]:
        x = amount * ctx.rate(cur, end)
        if counted:
            comps["costs"] += x
        else:
            opening += x

    # 负债：借的让负债多，还的本金让负债少，利息算「贷款利息」；放款进、还款出扣款账户的那一笔在上面的还贷里
    debt_prev = debt_end = ZERO
    loan0: dict[int, Decimal] = {}
    by_loan: dict[int, Decimal] = {}  # 每笔贷款月底剩的本金（期初期末那张表）
    for loan, s in ctx.loans:
        cur = loan["currency"]
        r0, r1 = ctx.rate(cur, pe), ctx.rate(cur, end)
        R0, R1 = remaining_as_of(loan, s, pe), remaining_as_of(loan, s, end)
        paid = sum((amt for when, amt in s["events"] if pe < when <= end), ZERO)
        borrowed = R1 - R0 + paid  # 这个月新借的（放款以前剩余本金算 0）
        comps["fx"] -= R0 * (r1 - r0)
        comps["spend"] += (paid - borrowed) * r1
        # 借的钱放款那天进扣款账户，在上面的还贷里对消；扣款账户那天还没开始记、或者没填扣款账户的，
        # 钱到了没记的地方，欠的这一块算「新记的」，不算花掉了
        aid = loan.get("account_id")
        if borrowed and not (aid in ctx.accounts and ctx.counted(aid, loan_start(loan))):
            comps["spend"] += borrowed * r1
            opening -= borrowed * r1
        debt_prev += R0 * r0
        debt_end += R1 * r1
        if R0:
            loan0[loan["id"]] = R0 * r0
        if R1:
            by_loan[loan["id"]] = R1 * r1
    for p in ctx.pays:
        if pe < p["date"] <= end:
            r1 = ctx.rate(p["loan"]["currency"], end)
            comps["interest"] -= p["interest"] * r1
            comps["spend"] += p["interest"] * r1
            # 扣款账户那天还没开始记：钱是从没记的地方出的，负债少的这一块算「新记的」
            aid = p["loan"].get("account_id")
            if aid in ctx.accounts and not ctx.counted(aid, p["date"]):
                comps["spend"] -= p["amount"] * r1
                opening += p["amount"] * r1
    net_prev -= debt_prev
    net_end = assets_end - debt_end
    change = sum(comps.values(), ZERO)
    out = {
        "month": month_key(mstart), "from": pe, "to": end, "partial": f["partial"],
        "net_prev": net_prev, "opening": opening, "new_accounts": [ctx.accounts[a]["name"] for a in f["new_accounts"]],
        "net_start": net_prev + opening,
        "change": change, "net_end": net_end, "assets_end": assets_end, "debt_end": debt_end,
        "components": comps, "invest_detail": detail, "invest_items": items_out, "range_base": range_base, "range_flow": range_flow,
        "spend_recorded": spent_recorded,
        # 按说是 0：几块加起来和净资产的变化对不上的部分
        "unexplained": net_end - net_prev - opening - change,
        "by_region_end": dict(by_region), "by_account_end": dict(by_account), "by_class_end": dict(by_class), "by_loan_end": by_loan,
        "income_items": sorted(income_items.values(), key=lambda x: -x["base"]),
        "accounts": rows,
        "missing_fills": [{"account_id": a, "name": ctx.accounts[a]["name"]} for a in f["missing_fills"] or []],
    }
    if f["items_start"] is not None:  # 第一个月
        out["start"] = {"day": pe, "net": net_prev, "assets": net_prev + debt_prev, "debt": debt_prev, "by_region": dict(region0),
                        "by_account": dict(account0), "by_class": dict(class0), "by_loan": loan0}
    return out
