"""纯计算：不读库、不联网。输入是从库里读出来的行（dict，金额是字符串），输出是页面要的数。

对应方案：还款计划和提前还款（第 6 节）、流水的分类和在途、费用、点差（第 7 节）、外币平均成本（第 8 节）、
账户的投入和收益（第 5 节）、汇总、提醒和走势（第 10 节）。
汇总和折算用的本位币能切换（人民币、美元、港币和常用的几种外币，第 9 节），名字里的 _base 都是折成本位币的数。
"""

from __future__ import annotations

import bisect
import calendar
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from . import tags as account_tags
from .journal.account import flow_kind

BJ = ZoneInfo("Asia/Shanghai")
CENT = Decimal("0.01")
ZERO = Decimal(0)
ONE = Decimal(1)

REGION_NAMES = {"cn": "内地", "hk": "香港", "us": "美国", "sg": "新加坡", "other": "其他"}
# 页面上的字写币种的中文名，不写 USD 这种缩写（和 frontend/src/fmt.ts 的 curName 一样；curName 还多了外汇交易中心报的
# 别的货币，只在汇率页签上用，这里的也发给对话的模型，没加）
CURRENCY_NAMES = {"CNY": "人民币", "USD": "美元", "HKD": "港币", "EUR": "欧元", "GBP": "英镑", "JPY": "日元",
                  "SGD": "新加坡元", "AUD": "澳元", "CAD": "加元", "MOP": "澳门元"}
# 币种的先后：人民币、美元、港币，别的按字母
CURRENCY_RANK = {"CNY": 0, "USD": 1, "HKD": 2}
# 常用的几种外币（12-05 加的，以前只有美元、港币）：汇率页签最上面一排、走势图写这几种合多少人民币，本位币也能挑这几种
MAJORS = ("USD", "HKD", "EUR", "GBP", "JPY", "SGD", "AUD", "CAD")
BASES = ("CNY", *MAJORS)
# 按过去的日子折的，补算时一直算好的本位币（ledger._store_past）：这三种加设置页上挑的，别的问到了用全部的汇率现算
STORED_BASES = ("CNY", "USD", "HKD")
# 汇率都从中国外汇交易中心取（10-28 定的，第 9 节）。最上面、图上的是常用的几种：1 单位合多少人民币，它们之间
# 用对人民币的相除。它报的别的货币也都存（10-28 晚上加的），照它的写法：人民币在后面的存 1 外币合多少人民币，在前面的存
# 1 人民币合多少外币
RATE_PAIRS = tuple((c, "CNY") for c in MAJORS)
# 外汇交易中心「人民币外汇即期报价」里的先后，汇率页签的全表照这个排；日元它报的是 100 日元的（库里存 1 日元的）
CFETS_ORDER = ("USD", "EUR", "JPY", "HKD", "GBP", "AUD", "NZD", "SGD", "CHF", "CAD", "MOP", "MYR", "RUB", "ZAR", "KRW",
               "AED", "SAR", "HUF", "PLN", "DKK", "SEK", "NOK", "TRY", "MXN", "THB")
RATE_UNITS = {"JPY": 100}
TRANSIT_ALERT_BUSINESS_DAYS = 5


# ---------- 基础 ----------

def D(x) -> Decimal:
    if isinstance(x, Decimal):
        return x
    if x is None or x == "":
        raise ValueError("缺金额")
    return Decimal(str(x))


def Dn(x) -> Decimal | None:
    return None if x is None or x == "" else D(x)


def cents(x: Decimal) -> Decimal:
    return x.quantize(CENT, ROUND_HALF_UP)


def day(x) -> date:
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    return date.fromisoformat(str(x)[:10])


def dayn(x) -> date | None:
    return None if x is None or x == "" else day(x)


def today_bj(now: datetime | None = None) -> date:
    """「今天」按北京时间算（电脑的时钟是美东）。"""
    return (now or datetime.now(BJ)).astimezone(BJ).date()


def month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def add_months(d: date, k: int) -> date:
    m = d.month - 1 + k
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def business_days_between(a: date, b: date) -> int:
    """a 之后到 b（含）有几个工作日（周一到周五，不管节假日）。"""
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


# ---------- 汇率和价格 ----------

class PastRate(LookupError):
    """只读了最近的汇率（db.load_all 的 recent），却按更早的日子查：该在补算时折好存着的没存（方案第 29 节）。"""


class Market:
    """库里的估值汇率和收盘价，按日期查。汇率按货币对存：1 currency 合多少 quote（第 9 节）。
    floors：只读了最近的汇率的（db.load_all 的 recent），每一对从哪天起是全的；按更早的日子查报 PastRate，
    不拿手上最早的一条凑（第 29 节）。"""

    def __init__(self, rate_rows: list[dict], price_rows: list[dict], floors: dict[tuple[str, str], date] | None = None):
        self._floors = floors or {}
        self._rates: dict[tuple[str, str], list[tuple[date, Decimal, str]]] = defaultdict(list)
        for r in rate_rows:
            self._rates[(r["currency"], r["quote"])].append((day(r["on_date"]), D(r["rate"]), r["source"]))
        self._prices: dict[str, list[tuple[date, Decimal, str]]] = defaultdict(list)
        for p in price_rows:
            self._prices[p["symbol"]].append((day(p["on_date"]), D(p["close"]), p["currency"]))
        for series in (*self._rates.values(), *self._prices.values()):
            series.sort(key=lambda t: t[0])
        # 每一串的日期另存一份：一页要查几千次，不每次重新列一遍
        self._days = {id(s): [t[0] for t in s] for s in (*self._rates.values(), *self._prices.values())}

    def rate_info(self, currency: str, d: date, quote: str = "CNY") -> dict | None:
        """那天 1 currency 合多少 quote；那天没有用之前最近的一个，再没有用之后最近的。
        库里存了这一对（或者反过来的一对）用存的；没存的（美元合多少港币这种）用两种对人民币的相除，日期是两种里旧的那个。"""
        if currency == quote:
            return {"rate": ONE, "date": d, "source": "fixed"}
        hit = self._nearest(self._series((currency, quote), d), d)
        if hit:
            return {"rate": hit[1], "date": hit[0], "source": hit[2]}
        hit = self._nearest(self._series((quote, currency), d), d)
        if hit:
            return {"rate": ONE / hit[1], "date": hit[0], "source": hit[2]}
        if "CNY" in (currency, quote):
            return None
        a, b = self.rate_info(currency, d), self.rate_info(quote, d)
        if a is None or b is None:
            return None
        return {"rate": a["rate"] / b["rate"], "date": min(a["date"], b["date"]), "source": "cross"}

    def rate(self, currency: str, d: date, quote: str = "CNY") -> Decimal | None:
        info = self.rate_info(currency, d, quote)
        return info["rate"] if info else None

    def price_info(self, symbol: str, d: date) -> dict | None:
        hit = self._nearest(self._prices.get(symbol, []), d)
        return {"close": hit[1], "date": hit[0], "currency": hit[2]} if hit else None

    def _nearest(self, series: list[tuple], d: date):
        return _nearest(series, d, self._days.get(id(series)))

    def _series(self, pair: tuple[str, str], d: date) -> list[tuple]:
        floor = self._floors.get(pair)
        if floor is not None and d < floor and pair in self._rates:
            raise PastRate(f"{pair[0]}/{pair[1]} 只读了 {floor} 以后的，查的是 {d}")
        return self._rates.get(pair, [])

    def history(self, currency: str, quote: str = "CNY") -> list[dict]:
        if (currency, quote) in self._floors:
            raise PastRate(f"{currency}/{quote} 只读了 {self._floors[currency, quote]} 以后的，要的是每天的")
        return [{"date": d, "rate": v, "source": s} for d, v, s in self._rates.get((currency, quote), [])]

    def pairs(self) -> list[tuple[str, str]]:
        return list(self._rates)


def cfets_rank(pair: tuple[str, str]) -> tuple:
    """一对货币在外汇交易中心的表上排第几（按里面那种外币，不在表上的排最后）。"""
    c = pair[1] if pair[0] == "CNY" else pair[0]
    return (CFETS_ORDER.index(c) if c in CFETS_ORDER else len(CFETS_ORDER), c)


def _nearest(series: list[tuple], d: date, days: list[date] | None = None):
    if not series:
        return None
    i = bisect.bisect_right(days if days is not None else [t[0] for t in series], d)
    return series[i - 1] if i > 0 else series[0]


def market_of(data: dict) -> Market:
    """db.load_all 读出来的汇率、价格；只读了最近的汇率的（recent）带上每一对从哪天起是全的。"""
    return Market(data["rates"], data["prices"], data.get("rate_floors"))


class Converter:
    """折成本位币；缺汇率的币种记下来，页面上写出来。"""

    def __init__(self, market: Market, base: str = "CNY"):
        self.market = market
        self.base = base
        self.missing: set[str] = set()

    def rate(self, currency: str, d: date) -> Decimal | None:
        r = self.market.rate(currency, d, self.base)
        if r is None:
            self.missing.update(c for c in (currency, self.base) if self.market.rate(c, d) is None)
        return r

    def __call__(self, amount: Decimal | None, currency: str, d: date) -> Decimal:
        if amount is None:
            return ZERO
        r = self.rate(currency, d)
        return amount * r if r is not None else ZERO


class FixedRates:
    """一天的汇率（每种货币合多少本位币，fx_history 的 closed：销户那天的）当 Converter 用。"""

    def __init__(self, base: str, rates: dict[str, Decimal | None]):
        self.base, self.rates = base, rates

    def rate(self, currency: str, d: date) -> Decimal | None:
        return self.rates[currency]

    def __call__(self, amount: Decimal | None, currency: str, d: date) -> Decimal:
        r = self.rates[currency]
        return amount * r if amount is not None and r is not None else ZERO


def normalize_symbol(s: str | None) -> str:
    """股票代码统一成 Yahoo 的写法再存（10-28 定的）：港股 00700.HK、0700.HK、700.HK 都存成 0700.HK（Yahoo 要四位，
    五位开头是 0 的去掉 0，不到四位的前面补 0；80737.HK 这种五位的照写）；上海写成 .SH 的改成 .SS；大写，去掉空格。"""
    s = re.sub(r"\s+", "", s or "").upper()
    m = re.fullmatch(r"(\d+)\.HK", s)
    if m:
        return f"{int(m.group(1)):04d}.HK"
    if s.endswith(".SH") and len(s) > 3:
        return s[:-3] + ".SS"
    return s


FUND_SUFFIX = ".OF"  # 场外基金存价格（单位净值）用的写法：6 位代码 + .OF（第 7 节「场外基金」）


def fund_code(symbol: str | None) -> str | None:
    """6 位数字的基金代码（写没写 .OF 都行）存成 xxxxxx.OF；别的写法不是场外基金。"""
    s = re.sub(r"\s+", "", symbol or "").upper().removesuffix(FUND_SUFFIX)
    return s + FUND_SUFFIX if re.fullmatch(r"\d{6}", s) else None


def fund_symbol(plan: dict, accounts: dict[int, dict]) -> str | None:
    """定投计划买的场外基金：定投账户是基金类型、代码是 6 位数字的（12-06 加的）。券商里定投的场内 ETF 照旧按股票记。"""
    acct = accounts.get(plan["account_id"])
    return fund_code(plan.get("symbol")) if acct and acct["kind"] == "fund" else None


def fund_confirm_lag(name: str | None) -> int:
    """申购以后第几个交易日确认份额：QDII 两个，别的一个。只写在扣款明细上，不影响份额和净值。"""
    return 2 if name and "QDII" in name.upper() else 1


def fund_buys(data: dict, accounts: dict[int, dict]) -> list[dict]:
    """定投扣的钱换成份额（第 7 节「场外基金」）：每一笔自动入账（或单改过）的定投流水，按扣款那天的单位净值换，扣款那天不是
    交易日的（按月、按周扣的）按下一个有净值的日子。份额 = 金额 ÷ 单位净值，四舍五入到 0.01 份；申购费按 0（I 类、C 类没有）。
    还没出净值的不换，钱留在账户的现金里（确认中）。返回的和买卖（trades）一样的样子，id 是负的流水编号，dca_move_id 是流水。"""
    plans = {p["id"]: (p, sym) for p in data["dca_plans"] if (sym := fund_symbol(p, accounts))}
    if not plans:
        return []
    wanted = {sym for _, sym in plans.values()}
    navs: dict[str, list[tuple[date, Decimal]]] = defaultdict(list)
    for r in data["prices"]:
        if r["symbol"] in wanted:
            navs[r["symbol"]].append((day(r["on_date"]), D(r["close"])))
    for series in navs.values():
        series.sort()
    days = {s: [t[0] for t in series] for s, series in navs.items()}
    out = []
    for m in data["moves"]:
        got = plans.get(m.get("dca_plan_id"))
        if not got or m.get("to_account") != got[0]["account_id"] or m["to_currency"] != "CNY":
            continue
        sym = got[1]
        paid = day(m["on_date"])
        i = bisect.bisect_left(days.get(sym, []), paid)
        if i == len(days.get(sym, [])) or days[sym][i] > paid + timedelta(days=14):
            continue
        nav_day, nav = navs[sym][i]
        amount = D(m["to_amount"])
        out.append({"id": -m["id"], "account_id": m["to_account"], "on_date": nav_day.isoformat(), "symbol": sym, "side": "buy",
                    "quantity": str((amount / nav).quantize(CENT, ROUND_HALF_UP)), "amount": m["to_amount"], "currency": "CNY",
                    "note": None, "version": 1, "dca_move_id": m["id"], "dca_plan_id": m["dca_plan_id"], "nav": nav})
    return out


def symbol_currency(symbol: str) -> str:
    """还没取到价格时，按代码猜是用什么货币买卖的：港股港币、A 股人民币、新加坡新加坡元、东京日元，别的美元。
    取到价格以后以 Yahoo 给的为准。"""
    for suffix, cur in ((".HK", "HKD"), (".SS", "CNY"), (".SZ", "CNY"), (FUND_SUFFIX, "CNY"), (".SI", "SGD"), (".T", "JPY")):
        if symbol.endswith(suffix):
            return cur
    return "USD"


# ---------- 贷款（第 6 节） ----------

def due_date(first_due: date, k: int) -> date:
    """第 k 期的还款日：每月同一天，那个月没有这一天的按月底。"""
    return add_months(first_due, k - 1)


def loan_dues(loan: dict) -> list[date]:
    """各期的还款日：每月同一天；填了到期日的，最后一期是到期日。"""
    first = day(loan["first_due"])
    dues = [due_date(first, k) for k in range(1, int(loan["months"]) + 1)]
    if loan.get("matures_on"):
        dues[-1] = day(loan["matures_on"])
    return dues


def loan_start(loan: dict) -> date:
    """放款日：没填的按第一期往前推一个月。"""
    return day(loan["disbursed_on"]) if loan.get("disbursed_on") else add_months(day(loan["first_due"]), -1)


def whole_month(loan: dict, k: int, prev: date, due: date) -> bool:
    """第 k 期是不是正好一个月：第一期看放款日，最后一期看到期日，中间的都是。"""
    if k == 1 and loan.get("disbursed_on"):
        return add_months(prev, 1) == due
    return due == due_date(day(loan["first_due"]), k)


def annuity_payment(principal: Decimal, i: Decimal, n: int) -> Decimal:
    if n <= 0:
        return principal
    if i == 0:
        return cents(principal / n)
    f = (1 + i) ** n
    return cents(principal * i * f / (f - 1))


def loan_schedule(loan: dict, payments: list[dict], today: date | None = None) -> dict:
    """按确认记录从头算一笔贷款：确认过的期按实际金额，没确认的按计划。

    每期利息 = 上一期的剩余本金 × 月利率，算到分；最后一期把尾差一起还掉。
    按天计息的每期利息 = 剩余本金 × 年利率 ÷ 360 × 这一期的天数；按月计息的第一期（从放款日起）、最后一期（到到期日）
    不是正好一个月的，也按天数算。等额本息的本金还是月供减按月算的利息（按天计息的减实际利息）。
    比计划少还的先抵利息，剩下的算本金；多还的算提前还本。还款填了其中本金多少的（银行 App 里写着），按填的分，
    利息是剩下的。提前还款记在它那天以前到期的、或者那天以前已经还了的最后一期之后。
    上一期提前还了、或者后来又提前还了一笔的，利息只结到那天：下一期把到上一期还款日的那几天按天补上。
    """
    P = D(loan["principal"])
    n = int(loan["months"])
    i = D(loan["annual_rate_pct"]) / 100 / 12
    di = D(loan["annual_rate_pct"]) / 100 / 360
    daily = loan.get("interest_basis") == "daily"
    method = loan["method"]
    dues = loan_dues(loan)
    start = loan_start(loan)

    scheduled = {p["period"]: p for p in payments if p["kind"] == "scheduled"}
    prepays = sorted((p for p in payments if p["kind"] == "prepay"), key=lambda p: (p["paid_on"], p.get("id") or 0))
    after: dict[int, list[dict]] = defaultdict(list)
    for p in prepays:
        d = day(p["paid_on"])
        done = max((k for k, c in scheduled.items() if k <= n and day(c["paid_on"]) <= d), default=0)
        after[max(sum(1 for x in dues if x <= d), done)].append(p)

    M = D(loan["contract_payment"]) if method == "annuity" and loan.get("contract_payment") else annuity_payment(P, i, n)
    lin = cents(P / n)
    R = P
    periods: list[dict] = []
    prepay_rows: list[dict] = []
    events: list[tuple[date, Decimal]] = []  # 确认过的本金减少：(日期, 多少)
    applied: set[int] = set()
    settled = start  # 利息结到哪天了

    def recalc(mode: str, done: int) -> None:
        nonlocal M, lin
        left = n - done
        if mode == "reduce" and left > 0 and R > 0:
            if method == "annuity":
                M = annuity_payment(R, i, left)
            elif method == "linear":
                lin = cents(R / left)

    def apply_prepays(j: int) -> None:
        nonlocal R, settled
        applied.add(j)
        for p in after.get(j, []):
            # 填了其中本金的，剩下的是一起付的利息；没填的全部算本金
            given = p.get("principal") not in (None, "")
            amt = min(D(p["principal"]) if given else D(p["amount"]), R)
            R -= amt
            settled = max(settled, day(p["paid_on"]))
            events.append((day(p["paid_on"]), amt))
            mode = p.get("recalc") or "shorten"
            recalc(mode, j)
            prepay_rows.append({"id": p.get("id"), "version": p.get("version"), "paid_on": day(p["paid_on"]),
                                "amount": D(p["amount"]), "principal": amt,
                                "interest": D(p["amount"]) - amt if given else ZERO, "after_period": j,
                                "recalc": mode, "remaining": R, "note": p.get("note")})

    for k in range(1, n + 1):
        apply_prepays(k - 1)
        if R <= 0:
            break
        prev = start if k == 1 else dues[k - 2]
        monthly = cents(R * i)
        if daily or not whole_month(loan, k, prev, dues[k - 1]):
            interest = cents(R * di * (dues[k - 1] - prev).days)
        else:
            interest = monthly
        if settled < prev:
            interest += cents(R * di * (prev - settled).days)
        base = interest if daily else monthly
        last = k == n
        if method == "annuity":
            principal = R if (last or R + base <= M) else max(M - base, ZERO)
        elif method == "linear":
            principal = R if (last or lin >= R) else lin
        else:
            principal = R if last else ZERO
        planned = principal + interest
        row = {"period": k, "due": dues[k - 1], "payment": planned, "interest": interest, "principal": principal,
               "confirmed": False, "paid": None, "paid_on": None, "payment_id": None, "payment_version": None,
               "short": ZERO, "extra": ZERO}
        c = scheduled.get(k)
        if c:
            A = D(c["amount"])
            if c.get("principal") not in (None, ""):
                # 按银行写的本金分：这一期的月供、利息就是实际的（提前还的当期利息按天算到还款那天），只看本金少还、多还
                paid_principal = min(D(c["principal"]), R)
                short, extra = max(principal - paid_principal, ZERO), max(paid_principal - principal, ZERO)
                row.update(payment=A, interest=A - paid_principal, principal=paid_principal)
            else:
                paid_principal = min(A - min(A, interest), R)
                short, extra = max(planned - A, ZERO), max(A - planned, ZERO)
            R -= paid_principal
            events.append((day(c["paid_on"]), paid_principal))
            row.update(confirmed=True, paid=A, paid_on=day(c["paid_on"]), payment_id=c.get("id"),
                       payment_version=c.get("version"), principal_paid=paid_principal, short=short, extra=extra)
            if extra > 0:
                recalc(c.get("recalc") or "shorten", k)
            settled = max(settled, min(day(c["paid_on"]), dues[k - 1]))
        else:
            R -= principal
            settled = max(settled, dues[k - 1])
        row["remaining"] = R
        periods.append(row)
    for j in sorted(after):
        if j not in applied:
            apply_prepays(j)

    paid_down = sum((amt for _, amt in events), ZERO)
    remaining = P - paid_down
    confirmed = [p for p in periods if p["confirmed"]]
    payoff = periods[-1] if periods and periods[-1]["remaining"] <= 0 else None
    out = {
        "principal": P, "monthly_rate": i, "months": n, "periods": periods, "prepays": prepay_rows,
        "events": events, "remaining": remaining, "confirmed_count": len(confirmed),
        "total_periods": len(periods), "payoff_period": payoff["period"] if payoff else None,
        "payoff_due": payoff["due"] if payoff else None,
        # 提前还款时一起付的利息也算上
        "interest_total": sum((p["interest"] for p in periods), ZERO) + sum((pp["interest"] for pp in prepay_rows), ZERO),
        "next": next((p for p in periods if not p["confirmed"]), None),
        "settled": remaining <= 0,
        "orphans": [p for k, p in scheduled.items() if k > len(periods)],
    }
    if today is not None:
        out.update(loan_status(out, today))
    return out


def loan_status(s: dict, today: date) -> dict:
    """计划余额（要是每期都按时还，现在该剩多少）和差在哪几期。"""
    planned = s["principal"]
    behind = []
    for p in s["periods"]:
        if p["due"] > today:
            break
        planned -= p["principal_paid"] if p["confirmed"] else p["principal"]
        if not p["confirmed"] or p["short"] > 0 or p["extra"] > 0:
            behind.append(p)
    planned -= sum((pp["principal"] for pp in s["prepays"] if pp["paid_on"] <= today), ZERO)
    return {"planned_remaining": max(planned, ZERO), "behind": behind}


def remaining_as_of(loan: dict, sched: dict, d: date) -> Decimal:
    """某天的剩余本金（只算那天以前确认过的）；还没放款的算 0。"""
    if d < loan_start(loan):
        return ZERO
    return sched["principal"] - sum((amt for when, amt in sched["events"] if when <= d), ZERO)


def projected_remaining(loan: dict, sched: dict, d: date) -> Decimal:
    """按计划往下还，到某天还剩多少（以后的走势用）。"""
    last = None
    for p in sched["periods"]:
        if p["due"] <= d:
            last = p
    if last is None:
        return sched["principal"] - sum((pp["principal"] for pp in sched["prepays"] if pp["after_period"] == 0), ZERO)
    later = sum((pp["principal"] for pp in sched["prepays"] if pp["after_period"] == last["period"]), ZERO)
    return max(last["remaining"] - later, ZERO)


def regular_payment(loan: dict, sched: dict) -> Decimal:
    """每月固定要还的：下一期的应还；先息后本到期那一期只算利息（本金在提醒里单独写）。"""
    nxt = sched["next"]
    if nxt is None:
        return ZERO
    if loan["method"] == "interest_only":
        return nxt["interest"]
    return nxt["payment"]


# ---------- 交易日（第 7 节） ----------

SSE_INDEX = "000001.SS"  # 上证指数：日线里有哪天，内地交易所那天就开了盘
US_INDEX = "^GSPC"  # 标普 500：美股哪天开了盘


def easter(y: int) -> date:
    """复活节（公历），美股的耶稣受难日是它前两天。"""
    a = y % 19
    b, c = divmod(y, 100)
    d, e = divmod(b, 4)
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, rest = divmod(h + l - 7 * m + 114, 31)
    return date(y, month, rest + 1)


def us_market_holidays(y: int) -> set[date]:
    """纽交所的假日（纳斯达克一样）：落在周六的提前到周五，周日的挪到周一；元旦是周六的不补。"""
    def nth(month: int, weekday: int, n: int) -> date:
        first = date(y, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))

    def last(month: int, weekday: int) -> date:
        end = month_end(date(y, month, 1))
        return end - timedelta(days=(end.weekday() - weekday) % 7)

    def observed(d: date) -> date:
        return d + timedelta(days={5: -1, 6: 1}.get(d.weekday(), 0))

    out = {nth(1, 0, 3), nth(2, 0, 3), easter(y) - timedelta(days=2), last(5, 0), observed(date(y, 7, 4)),
           nth(9, 0, 1), nth(11, 3, 4), observed(date(y, 12, 25))}
    if date(y, 1, 1).weekday() != 5:
        out.add(observed(date(y, 1, 1)))
    if y >= 2022:
        out.add(observed(date(y, 6, 19)))
    return out


class TradingDays:
    """内地交易所、美股哪天开盘。

    指数的日线有的那几天（第一根到最后一根之间）看日线：那天有收盘价就是开了盘，交易所比国务院多休的
    （2024 年的除夕）、临时休市的都对得上。日线以外的日子（今天还没收盘、以后）按规则：内地是周一到周五去掉
    国务院放假的日子（调休上班的周末交易所也不开），还没取到那一年的放假安排就只去掉周末；美股是周一到周五
    去掉纽交所的假日。
    """

    def __init__(self, cn_off: dict[int, set[date]] | None = None, sse: list[date] = (), us: list[date] = (),
                 cn_years: set[int] | None = None, cn_work: set[date] = frozenset(), fund_off: dict[str, set[date]] | None = None):
        self.cn_off = cn_off or {}
        self.fund_off = fund_off or {}  # 场外基金暂停申购的日子（天天基金的申购状态，第 7 节）
        self.cn_work = set(cn_work)  # 调休上班的周末
        self.cn_years = set(self.cn_off) if cn_years is None else cn_years  # 取到了放假安排的年份
        self.sse, self.us = set(sse), set(us)
        self.sse_span = (min(sse), max(sse)) if sse else None
        self.us_span = (min(us), max(us)) if us else None
        self._us_holidays: dict[int, set[date]] = {}

    def cn_known(self, year: int) -> bool:
        return year in self.cn_years

    def cn_open(self, d: date) -> bool:
        if self.sse_span and self.sse_span[0] <= d <= self.sse_span[1]:
            return d in self.sse
        return d.weekday() < 5 and d not in self.cn_off.get(d.year, ())

    def cn_rest(self, d: date) -> bool:
        """内地哪天休息（每周维护账户，第 28 节）：周末、国务院放假的日子，调休上班的周末不算。不看交易所：
        调休上班的周六交易所也不开，按交易日算会在要上班的周六推。还没取到那一年的放假安排就是周六周日。"""
        if d in self.cn_off.get(d.year, ()):
            return True
        return d.weekday() >= 5 and d not in self.cn_work

    def us_open(self, d: date) -> bool:
        if self.us_span and self.us_span[0] <= d <= self.us_span[1]:
            return d in self.us
        if d.year not in self._us_holidays:
            self._us_holidays[d.year] = us_market_holidays(d.year)
        return d.weekday() < 5 and d not in self._us_holidays[d.year]

    def fund_closed(self, symbol: str | None, d: date) -> bool:
        return bool(symbol) and d in self.fund_off.get(symbol, ())

    def cn_after(self, d: date, n: int) -> date:
        """d 以后第 n 个内地交易日。"""
        while n > 0:
            d += timedelta(days=1)
            n -= self.cn_open(d)
        return d


def trading_days(data: dict) -> TradingDays:
    """库里的放假安排（一年一行，days 是空的说明国务院还没发；放假的日子按日期归年，元旦的假可能从上一年放起）
    和两个指数的日线。"""
    off: dict[int, set[date]] = defaultdict(set)
    work: set[date] = set()
    years = set()
    for r in data.get("cn_holidays", []):
        days = json.loads(r["days"])
        if days:
            years.add(r["year"])
            for x in days:
                if x["off"]:
                    off[day(x["date"]).year].add(day(x["date"]))
                else:
                    work.add(day(x["date"]))
    bars = defaultdict(list)
    for p in data["prices"]:
        if p["symbol"] in (SSE_INDEX, US_INDEX):
            bars[p["symbol"]].append(day(p["on_date"]))
    fund_off: dict[str, set[date]] = defaultdict(set)
    for r in data.get("fund_status") or []:
        fund_off[r["symbol"]].add(day(r["on_date"]))
    return TradingDays(dict(off), bars[SSE_INDEX], bars[US_INDEX], years, work, dict(fund_off))


# ---------- 定投（第 7 节） ----------

def dca_dues(plan: dict, start: date, end: date, cal: TradingDays | None = None) -> list[date]:
    """一个定投计划在 [start, end] 里的应扣日。暂停那天起不再扣。
    每个交易日扣的（daily）是内地交易所开盘的日子；勾了「美股休市也不扣」的再去掉美股休市的日子；买场外基金的再去掉
    那只基金暂停申购的日子（12-06 加的，天天基金的申购状态，出了净值才知道）。"""
    s = max(day(plan["start_on"]), start)
    e = end
    if plan.get("end_on"):
        e = min(e, day(plan["end_on"]))
    if plan.get("paused_on"):
        e = min(e, day(plan["paused_on"]) - timedelta(days=1))
    if s > e:
        return []
    out = []
    if plan["freq"] == "daily":
        cal = cal or TradingDays()
        fund = fund_code(plan.get("symbol"))
        d = s
        while d <= e:
            if cal.cn_open(d) and not (plan.get("skip_us_holidays") and not cal.us_open(d)) and not cal.fund_closed(fund, d):
                out.append(d)
            d += timedelta(days=1)
    elif plan["freq"] == "monthly":
        y, m = s.year, s.month
        while date(y, m, 1) <= e:
            d = date(y, m, min(int(plan["day"]), calendar.monthrange(y, m)[1]))
            if s <= d <= e:
                out.append(d)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    else:
        step = 7 if plan["freq"] == "weekly" else 14
        origin = day(plan["start_on"])
        anchor = origin + timedelta(days=(int(plan["day"]) - origin.isoweekday()) % 7)
        if anchor < s:
            anchor += timedelta(days=-(-(s - anchor).days // step) * step)
        d = anchor
        while d <= e:
            out.append(d)
            d += timedelta(days=step)
    return out


def dca_monthly_amount(plan: dict, cal: TradingDays | None = None, today: date | None = None) -> Decimal:
    """折成每月多少。每个交易日扣的按（今天或开始那天起）以后 12 个月有几个扣款日算。"""
    amt = D(plan["amount"])
    if plan["freq"] == "daily":
        s = max(today or today_bj(), day(plan["start_on"]))
        n = len(dca_dues({**plan, "end_on": None, "paused_on": None}, s, add_months(s, 12) - timedelta(days=1), cal))
        return amt * n / 12
    return {"monthly": amt, "weekly": amt * 52 / 12, "biweekly": amt * 26 / 12}[plan["freq"]]


def dca_active(plan: dict, today: date) -> bool:
    if plan.get("paused_on") and day(plan["paused_on"]) <= today:
        return False
    return not (plan.get("end_on") and day(plan["end_on"]) < today)


def daily_dca_view(plan: dict, cal: TradingDays, confirmed: dict, skipped: set, today: date,
                   fund: dict | None = None) -> tuple[dict, dict]:
    """每个交易日扣的计划：「这个月」里的一行，和计划上写的（这个月、开始以来扣了几天多少钱，上个月和这个月每天的情况）。

    记了流水的算扣了（自动记到今天，金额以流水为准，单改过哪天的照改的算），标了没扣的不算，以后的按计划的金额。
    days 的 status：done 扣了、skipped 标了没扣、later 还没到（或者还没记上）。

    fund：买场外基金的（fund_view 给的这只的那份）。days 从计划开始那天列起，扣了的写单位净值、确认份额、确认日（confirmed：到了确认日），
    暂停申购的日子也列出来（status 是 suspended）；extra 多一份 fund：份额、成本、确认中的几笔（第 7 节「场外基金」）。"""
    pid, amt = plan["id"], D(plan["amount"])
    ms, me = today.replace(day=1), month_end(today)
    mine = {d: m for (p, d), m in confirmed.items() if p == pid}
    days = []
    for d in dca_dues(plan, day(plan["start_on"]) if fund else add_months(ms, -1), me, cal):
        k, m = d.isoformat(), mine.get(d.isoformat())
        status = "skipped" if (pid, k) in skipped else "done" if m else "later"
        days.append({"date": d, "status": status, "amount": D(m["to_amount"]) if m else amt,
                     "move_id": m["id"] if m else None})
    if fund is not None:
        days = _fund_days(plan, cal, days, fund, today)
    month = [x for x in days if x["date"] >= ms and x["status"] != "suspended"]
    counted = [x for x in month if x["status"] != "skipped"]
    done = [x for x in month if x["status"] == "done"]
    row = {"plan_id": pid, "name": plan["name"], "account_id": plan["account_id"], "daily": True, "due": None,
           "amount": amt, "currency": plan["currency"],
           "month_days": len(counted), "month_amount": sum((x["amount"] for x in counted), ZERO),
           "done_days": len(done), "done_amount": sum((x["amount"] for x in done), ZERO),
           "skipped_days": sum(1 for x in month if x["status"] == "skipped")}
    nxt = (d for d in dca_dues(plan, today + timedelta(days=1), today + timedelta(days=400), cal)
           if (pid, d.isoformat()) not in skipped)
    extra = {"done_count": len(mine), "done_amount": sum((D(m["to_amount"]) for m in mine.values()), ZERO),
             "skipped_count": sum(1 for p, _ in skipped if p == pid),
             "month_done_days": row["done_days"], "month_done_amount": row["done_amount"],
             "days": days, "next_due": next(nxt, None)}
    if fund is not None:
        extra["fund"] = _fund_summary(fund, mine, today)
    return row, extra


def fund_view(data: dict, ix: dict, cal: TradingDays, market: Market, today: date) -> dict[str, dict]:
    """买场外基金的定投计划（按代码）：名称、确认要几个交易日、最新的单位净值，和每一笔换成的份额（按流水编号），
    每一笔写上确认日（净值那天以后第几个交易日）、到了没有。"""
    names = {r["symbol"]: r.get("name") for r in data.get("symbol_profiles") or []}
    out: dict[str, dict] = {}
    for p in data["dca_plans"]:
        sym = fund_symbol(p, ix["accounts"])
        if sym and sym not in out:
            lag = fund_confirm_lag(names.get(sym))
            out[sym] = {"symbol": sym, "code": sym.removesuffix(FUND_SUFFIX), "name": names.get(sym), "lag": lag,
                        "nav": market.price_info(sym, today), "buys": {}}
    for t in ix.get("fund_buys") or []:
        f = out.get(t["symbol"])
        if f is not None:
            confirm_on = cal.cn_after(day(t["on_date"]), f["lag"])
            f["buys"][t["dca_move_id"]] = {**t, "confirm_on": confirm_on, "confirmed": confirm_on <= today}
    return out


def _fund_days(plan: dict, cal: TradingDays, days: list[dict], fund: dict, today: date) -> list[dict]:
    """扣款明细一天一行：扣了的写单位净值（哪天的）、确认份额、确认日；还没出净值的确认日按扣款那天算的，写「预计」。
    暂停申购的日子（不扣）也列上：从计划开始到今天，内地开盘、计划在扣（没暂停、没结束、美股休市不扣的照样去掉）的那几天。"""
    out = []
    for x in days:
        b = fund["buys"].get(x["move_id"]) if x["status"] == "done" else None
        if b:
            x = {**x, "nav_date": day(b["on_date"]), "nav": b["nav"], "shares": D(b["quantity"]), "confirm_on": b["confirm_on"],
                 "confirmed": b["confirmed"]}
        elif x["status"] == "done":
            x = {**x, "nav_date": None, "nav": None, "shares": None, "confirm_on": cal.cn_after(x["date"], fund["lag"]), "confirmed": False}
        out.append(x)
    off = sorted(cal.fund_off.get(fund["symbol"], ()))
    if off:
        whole = {**plan, "symbol": None}  # 不去掉暂停申购的日子：看那天本来扣不扣
        for d in dca_dues(whole, day(plan["start_on"]), today, cal):
            if cal.fund_closed(fund["symbol"], d):
                out.append({"date": d, "status": "suspended", "amount": D(plan["amount"]), "move_id": None})
        out.sort(key=lambda x: x["date"])
    return out


def _fund_summary(fund: dict, mine: dict[str, dict], today: date) -> dict:
    """计划上写的这只基金：换成了多少份（出了净值的都算）、其中到了确认日的、成本和平均成本；确认中的几笔（没到确认日的，
    包括还没出净值的）多少钱；按最新的单位净值算的市值和浮动盈亏。"""
    buys = [fund["buys"][m["id"]] for m in mine.values() if m["id"] in fund["buys"]]
    shares = sum((D(b["quantity"]) for b in buys), ZERO)
    cost = sum((D(b["amount"]) for b in buys), ZERO)
    waiting = [m for m in mine.values() if not (fund["buys"].get(m["id"]) or {}).get("confirmed")]
    nav = fund["nav"]
    value = shares * nav["close"] if nav else None
    return {"symbol": fund["symbol"], "code": fund["code"], "name": fund["name"], "lag": fund["lag"],
            "nav": nav["close"] if nav else None, "nav_date": nav["date"] if nav else None,
            "shares": shares, "cost": cost, "avg_cost": cost / shares if shares else None,
            "confirmed_shares": sum((D(b["quantity"]) for b in buys if b["confirmed"]), ZERO),
            "confirmed_count": sum(1 for b in buys if b["confirmed"]),
            "waiting_count": len(waiting), "waiting_amount": sum((D(m["to_amount"]) for m in waiting), ZERO),
            "value": value, "gain": value - cost if value is not None else None}


# ---------- 流水（第 7 节） ----------

def move_kind(m: dict, accounts: dict[int, dict]) -> str:
    """是什么看从哪到哪：同一个账户是换汇；不同账户是转账，跨了地区是跨境汇款；外面进来是存入，到外面是取出。"""
    if m.get("is_opening"):
        return "opening"
    if m.get("dca_plan_id"):
        return "dca"
    fa, ta = m.get("from_account"), m.get("to_account")
    if fa is None and ta is None:
        return "invalid"
    if fa is None:
        return "deposit"
    if ta is None:
        return "withdraw"
    if fa == ta:
        return "exchange"
    if accounts[fa]["region"] != accounts[ta]["region"]:
        return "remit"
    return "transfer"


def parse_fees(m: dict) -> list[dict]:
    raw = m.get("fees") or "[]"
    fees = json.loads(raw) if isinstance(raw, str) else raw
    return [{"kind": f.get("kind") or "其他", "currency": f["currency"], "amount": D(f["amount"])} for f in fees]


def fee_on_arrival(m: dict, f: dict) -> bool:
    """收款行的费用是钱到了以后从收款账户扣的（到账那天）；别的从付出的账户扣，记在流水那天。"""
    return f["kind"] == "收款行" and m.get("to_account") is not None


def in_transit(m: dict, kind: str, as_of: date) -> bool:
    if kind != "remit" or day(m["on_date"]) > as_of:
        return False
    arrived = dayn(m.get("arrived_on"))
    return arrived is None or arrived > as_of


def arrival_day(m: dict, kind: str) -> date | None:
    """钱进到收款账户那天：跨境汇款看到账日期（空着是还在路上），别的就是流水那天。"""
    if kind == "remit":
        return dayn(m.get("arrived_on"))
    return day(m["on_date"])


def move_costs(m: dict, kind: str, conv: Converter) -> dict:
    """另外付的费用、中途扣掉的、点差，都折本位币，再算占汇出金额（sent_base）的百分之几。"""
    return costs_of(m, kind, move_rates(m, kind, conv))


def move_rates(m: dict, kind: str, conv: Converter) -> tuple:
    """move_costs 里按流水那天的汇率折的几个数：另外付的费用、中途扣掉的、点差折本位币，市场价，汇出金额折本位币。
    补算时算好存着（fx_history 的 moves），读的时候不用那天的汇率（costs_of 拼回整份）。"""
    d = day(m["on_date"])
    fc, tc = m["from_currency"], m["to_currency"]
    fa_amt, ta_amt = D(m["from_amount"]), D(m["to_amount"])
    fees_base = sum((conv(f["amount"], f["currency"], d) for f in parse_fees(m)), ZERO)
    if kind == "opening":
        return (ZERO, ZERO, ZERO, None, ZERO)
    deducted_base = spread_base = ZERO
    mid_rate = None
    if fc == tc:
        if m.get("from_account") is not None and m.get("to_account") is not None:
            deducted_base = conv(fa_amt - ta_amt, fc, d)
    else:
        # 市场价：1 到账的货币合多少付出的货币（美元换港币用两种对人民币的相除）；点差先按付出的货币算再折本位币
        mid_rate = conv.market.rate(tc, d, fc)
        if mid_rate is not None:
            spread_base = conv(fa_amt - ta_amt * mid_rate, fc, d)
    return (fees_base, deducted_base, spread_base, mid_rate, conv(fa_amt, fc, d))


def costs_of(m: dict, kind: str, rates: tuple) -> dict:
    """move_costs 的整份：按那天的汇率折的几个数（move_rates）加上不用汇率的（一笔一笔的费用、成交价、中途扣掉的原币），
    合计、占汇出金额的百分之几。"""
    fees_base, deducted_base, spread_base, mid_rate, sent = rates
    fc, tc = m["from_currency"], m["to_currency"]
    fa_amt, ta_amt = D(m["from_amount"]), D(m["to_amount"])
    fees = parse_fees(m)
    if kind == "opening":
        return {"fees": fees, "fees_base": ZERO, "deducted": ZERO, "deducted_base": ZERO, "spread_base": ZERO,
                "deal_rate": fa_amt / ta_amt if ta_amt else None, "mid_rate": None, "total_base": ZERO,
                "sent_base": ZERO, "pct": None}
    both = m.get("from_account") is not None and m.get("to_account") is not None
    deducted = fa_amt - ta_amt if fc == tc and both else ZERO
    deal_rate = fa_amt / ta_amt if fc != tc and ta_amt else None
    total = fees_base + deducted_base + spread_base
    return {"fees": fees, "fees_base": fees_base, "deducted": deducted, "deducted_base": deducted_base,
            "spread_base": spread_base, "deal_rate": deal_rate, "mid_rate": mid_rate, "total_base": total,
            "sent_base": sent, "pct": (total / sent * 100) if sent else None}


# ---------- 外币成本和汇兑盈亏（第 8 节） ----------

def fx_pools(moves: list[dict], conv: Converter, pure: bool = False) -> dict:
    """本位币以外的每种货币：换进来、还没换走的数量和它们的本位币成本，按日期顺序走一遍全部流水。

    本位币是人民币时就是第 8 节说的外币成本；切成美元时，人民币、港币是「外币」，成本按美元算。
    返回 pools（币种 -> qty、cost）、realized（实现的汇兑盈亏，一次一条）、after（每条流水之后到账币种的平均成本）、
    bought（累计换入：换汇换进来的数量和本位币成本，换出、花掉的不减；外面进来的、花到外面的不算）。

    pure 是另算一份不含费用和点差的（第 22 节本位币拆解）：换汇按当天市场价，数量和正常的一样，
    和正常那份平均成本的差就是路费。期初是自己写的大概的成本，两份一样。
    """
    home = conv.base
    pools: dict[str, dict] = defaultdict(lambda: {"qty": ZERO, "cost": ZERO})
    realized: list[dict] = []
    after: dict[int, Decimal] = {}
    bought: dict[str, dict] = defaultdict(lambda: {"qty": ZERO, "cost": ZERO})

    def rate(c, d):
        r = conv.rate(c, d)
        return ZERO if r is None else r

    def take(c: str, amount: Decimal, d: date) -> Decimal:
        """按比例转出成本；比池子里多出来的那部分成本按当天估值汇率。"""
        p = pools[c]
        if p["qty"] <= 0:
            return amount * rate(c, d)
        if amount <= p["qty"]:
            out = p["cost"] * amount / p["qty"]
            p["qty"] -= amount
            p["cost"] -= out
            return out
        out = p["cost"] + (amount - p["qty"]) * rate(c, d)
        p["qty"] = p["cost"] = ZERO
        return out

    for m in sorted(moves, key=lambda m: (m["on_date"], m.get("id") or 0)):
        d = day(m["on_date"])
        fc, tc = m["from_currency"], m["to_currency"]
        fa, ta = m.get("from_account"), m.get("to_account")
        f_amt, t_amt = D(m["from_amount"]), D(m["to_amount"])
        outside_in = fa is None and not m.get("is_opening")
        if m.get("is_opening") and tc == home:
            continue  # 本位币的期初没有成本可记（比如按美元看时，嘉信美元的期初）
        gain = None  # 换回本位币的实现汇兑盈亏（还没减费用）
        spent = False  # 外币直接花到外面：成本跟着钱走掉，没换成本位币，不算实现
        swapped = None  # 换汇换进来的这一笔付出的成本（累计换入），费用后面加
        if fc == home:
            if tc != home:  # 本位币换外币：数量加到账金额，成本加付出的本位币和费用（期初也走这里）
                pools[tc]["qty"] += t_amt
                pools[tc]["cost"] += t_amt * rate(tc, d) if pure and not m.get("is_opening") else f_amt
                if ta is not None:  # 本位币的卡在外面花外币（按美元看时美元卡在国内刷）不算换进来
                    swapped = f_amt
        elif outside_in or (m.get("is_opening") and fc == tc):
            if tc != home:  # 外面进来的外币，成本按当天估值汇率
                pools[tc]["qty"] += t_amt
                pools[tc]["cost"] += t_amt * rate(tc, d)
        elif fc == tc and ta is not None:  # 同币种转账：中途扣掉的减数量、成本不变，另外付的费用加进成本
            if pure:
                take(fc, f_amt - t_amt, d)
            else:
                pools[fc]["qty"] -= f_amt - t_amt
        else:
            out = take(fc, f_amt, d)
            if tc == home:  # 换回本位币（对方收本位币的也算）：实现汇兑盈亏
                gain = t_amt - out
            elif ta is None:  # 外币花到外面：按比例转出的成本就是花掉的，平均成本不变
                spent = True
            else:  # 外币换外币：成本跟着转过去
                pools[tc]["qty"] += t_amt
                if pure and rate(tc, d) and rate(fc, d):  # 点差不进成本：按两边的市场价折
                    out = out * (t_amt * rate(tc, d)) / (f_amt * rate(fc, d))
                pools[tc]["cost"] += out
                swapped = out
        # 另外付的费用：本位币的按金额；外币的从那种货币里按比例转出成本，数量跟着少（汇出行收的港币、收款行扣的美元），
        # 到账的钱先进池子再扣，扣到账币种的就是数量少、成本不变
        fees = sum((f["amount"] if f["currency"] == home else take(f["currency"], f["amount"], d)
                    for f in parse_fees(m)), ZERO)
        if gain is not None:
            realized.append({"date": d, "currency": fc, "move_id": m.get("id"), "amount": gain - fees})
        elif spent:
            continue  # 花到外面的费用就是花掉的；到账那种的池子没进钱，平均成本没变
        elif tc != home and not pure:
            pools[tc]["cost"] += fees
        if swapped is not None and not pure:
            bought[tc]["qty"] += t_amt
            bought[tc]["cost"] += swapped + fees
        if tc != home and pools[tc]["qty"] > 0:
            after[m.get("id")] = pools[tc]["cost"] / pools[tc]["qty"]
    return {"pools": dict(pools), "realized": realized, "after": after, "bought": dict(bought)}


# ---------- 账户（第 5 节） ----------

def latest_by(rows: list[dict], key: str, as_of: date, date_field: str = "on_date") -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        d = day(r[date_field])
        if d > as_of:
            continue
        k = r[key]
        if k not in out or (out[k][date_field], out[k]["id"]) <= (r[date_field], r["id"]):
            out[k] = r
    return out


def read_as_of(reads: list[dict], as_of: date) -> dict | None:
    """嘉信那条 as_of 那天或以前最近一个交易日的净值和累计入金（db.load_all 的 journal_reads，按日期排好的）。"""
    best = None
    for r in reads:
        if day(r["day"]) > as_of:
            break
        best = r
    return best


SYNCED_MATCH_DAYS = 7  # 流水和券商记录的日子差几天以内算同一笔（券商记的日子常和银行差一两天）


def synced_legs(data: dict, accounts: dict) -> dict[int, list[dict]]:
    """导入账户（嘉信）的现值和投入只看券商记录，记录到哪天就算到哪天。转进转出的流水要等券商记录：这里列出每一笔和券商记录里
    对上的那天（seen，还没有的是 None）。美元以外的不管（净值只有美元，第 22 节「净值同步」）；还在路上的跨境汇款算在途，不在这里。

    从开始对汇款那天算（journal_check_from，那以前的算新记的，第 7 节）；还没导入过的只看最后一天净值以后的。金额一样、差几天以内的，
    挑最近的一条，一条券商记录只对一笔。"""
    floor = synced_from(data)
    if floor is None:
        return {}
    out: dict[int, list[dict]] = {}
    for aid, acct in accounts.items():
        if acct["method"] != "journal":
            continue
        legs = []
        for m in data["moves"]:
            if m.get("is_opening") or m.get("from_account") == m.get("to_account"):
                continue
            if m.get("to_account") == aid and m["to_currency"] == "USD":
                legs.append({"move_id": m["id"], "date": arrival_day(m, move_kind(m, accounts)), "amount": D(m["to_amount"])})
            elif m.get("from_account") == aid and m["from_currency"] == "USD":
                legs.append({"move_id": m["id"], "date": day(m["on_date"]), "amount": -D(m["from_amount"])})
        legs = sorted((x for x in legs if x["date"] is not None and x["date"] >= floor), key=lambda x: (x["date"], x["move_id"]))
        flows = [{"date": day(f["flow_date"]), "amount": D(f["amount"])} for f in data.get("cash_flows") or []
                 if f["account_id"] == aid and flow_kind(f["action"], float(D(f["amount"]))) in ("deposit", "withdrawal")]
        for leg in legs:
            near = [f for f in flows if f["amount"] == leg["amount"] and abs((f["date"] - leg["date"]).days) <= SYNCED_MATCH_DAYS]
            got = min(near, key=lambda f: (abs((f["date"] - leg["date"]).days), f["date"]), default=None)
            leg["seen"] = got["date"] if got else None
            if got:
                flows.remove(got)
        out[aid] = legs
    return out


def synced_from(data: dict) -> date | None:
    """导入账户的转账从哪天起等券商记录（synced_legs）：开始对汇款那天，还没导入过的是最后一天净值的第二天；没有净值的是 None。"""
    reads = data.get("journal_reads") or []
    if not reads:
        return None
    start = (data.get("settings") or {}).get("journal_check_from")
    return day(start) if start else max(day(r["day"]) for r in reads) + timedelta(days=1)


def synced_pending(aid: int, ix: dict, read: dict, as_of: date) -> list[dict]:
    """as_of 那天钱已经动了、read 那天的券商记录里还没有的转账：钱从对面账户出去了（或者进来了），这边的净值还没算，不加上净资产会少一块。
    券商记录里对上的，算到对上那天；对不上的等 SYNCED_MATCH_DAYS 天，之后就不算了（金额记错之类，transfers.py 列成没对上）。"""
    read_day = day(read["day"])
    return [leg for leg in ix["synced_legs"].get(aid, [])
            if leg["date"] <= as_of and (leg["seen"] or leg["date"] + timedelta(days=SYNCED_MATCH_DAYS)) > read_day]


def account_flow_events(aid: int, ix: dict) -> list[dict]:
    """这个账户的每一笔进出（期初的流水不算）：转出去的和从这个账户另外付的费用记在流水那天，
    转进来的记在到账那天，跨境汇款还在路上的没有日期。on_date 是流水（或还款）那天，排先后用。

    贷款的扣款账户：借的钱在放款那天进来，确认过的还款（按期的、提前还的）在还款那天出去（role 是 loan，第 6 节）。
    买卖股票（role 是 trade）：买的付出去、卖的收进来，在买卖那天，现金跟着变（第 5 节「股票」）；定投扣款换成的场外基金份额
    （fund_buys）也是买入，带 dca_move_id。
    """
    out = []
    for m in ix["moves_by_account"].get(aid, []):
        if m.get("is_opening"):
            continue
        on = day(m["on_date"])
        arrived = arrival_day(m, move_kind(m, ix["accounts"]))
        if m.get("from_account") == aid:
            out.append({"move_id": m["id"], "role": "out", "currency": m["from_currency"],
                        "amount": -D(m["from_amount"]), "date": on, "on_date": on})
        if m.get("to_account") == aid:
            out.append({"move_id": m["id"], "role": "in", "currency": m["to_currency"], "amount": D(m["to_amount"]),
                        "date": arrived, "on_date": on})
        for f in parse_fees(m):
            payer, d = ("to_account", arrived) if fee_on_arrival(m, f) else ("from_account", on)
            if m.get(payer) == aid:
                out.append({"move_id": m["id"], "role": "fee", "fee_kind": f["kind"], "currency": f["currency"],
                            "amount": -f["amount"], "date": d, "on_date": on})
    for loan in ix["loans"]:
        if loan.get("account_id") != aid:
            continue
        start = loan_start(loan)
        out.append({"move_id": None, "role": "loan", "loan_id": loan["id"], "payment_id": None,
                    "loan_kind": "disburse", "period": None, "currency": loan["currency"],
                    "amount": D(loan["principal"]), "date": start, "on_date": start})
        for p in ix["payments_by_loan"].get(loan["id"], []):
            paid = day(p["paid_on"])
            out.append({"move_id": None, "role": "loan", "loan_id": loan["id"], "payment_id": p["id"],
                        "loan_kind": p["kind"], "period": p.get("period"), "currency": loan["currency"],
                        "amount": -D(p["amount"]), "date": paid, "on_date": paid})
    for t in ix["trades_by_account"].get(aid, []):
        on, amt = day(t["on_date"]), D(t["amount"])
        out.append({"move_id": None, "role": "trade", "trade_id": t["id"], "side": t["side"], "symbol": t["symbol"],
                    "quantity": D(t["quantity"]), "currency": t["currency"],
                    "amount": -amt if t["side"] == "buy" else amt, "date": on, "on_date": on,
                    **({"dca_move_id": t["dca_move_id"]} if t.get("dca_move_id") else {})})
    return out


def first_record_day(aid: int, ix: dict) -> date | None:
    first = [day(b["on_date"]) for b in ix["balances_by_account"].get(aid, [])]
    first += [day(p["on_date"]) for p in ix["positions_by_account"].get(aid, [])]
    return min(first) if first else None


def first_positions_day(aid: int, ix: dict) -> date | None:
    """没填过的货币从哪天以后的流水算起：第一次记持仓（改持仓）那天，那以前转进来的钱买了多少股票算不清，剩多少现金
    也就算不清。一开始就记买卖的（第一笔买卖比第一次改持仓早）、没有持仓的，流水全算。别的货币填了不影响它。"""
    snaps = [day(p["on_date"]) for p in ix["positions_by_account"].get(aid, [])]
    if not snaps:
        return None
    trades = [day(t["on_date"]) for t in ix["trades_by_account"].get(aid, [])]
    return None if trades and min(trades) < min(snaps) else min(snaps)


def flows_since_fill(aid: int, ix: dict, as_of: date, bal: dict[str, dict]) -> tuple[dict[str, dict], list[dict]]:
    """余额（有持仓的是现金）：最近一次填的数之后的流水和买卖，按币种加减，不然换汇、汇款的钱会算两遍。

    填余额那天的流水当作已经在填的数里；一种货币没填过的，流水全算（有持仓的从第一次记持仓那天以后算）。
    返回按币种加起来的数，和每一笔算没算进去（status：counted 算进了、in_fill 在填的数里、
    transit 还在路上、later 在那天以后）。
    """
    floor = first_positions_day(aid, ix)
    out: dict[str, dict] = {}
    events = []
    for e in account_flow_events(aid, ix):
        since = day(bal[e["currency"]]["on_date"]) if e["currency"] in bal else floor
        d = e["date"]
        if d is None:
            status = "transit"
        elif d > as_of:
            status = "later"
        elif since is not None and d <= since:
            status = "in_fill"
        else:
            status = "counted"
            out.setdefault(e["currency"], {"amount": ZERO, "since": since})["amount"] += e["amount"]
        events.append({**e, "status": status, "since": since})
    return out, events


def fill_checks(aid: int, ix: dict) -> dict[int, dict]:
    """每次填余额（期初的除外）和「上次填的 + 之间的流水」比：差的是利息、收益、工资、花销这些没记流水的。

    一种货币第一次填的，和那天以前的流水比（有持仓的从第一次记持仓那天以后算）；以前没流水、账户也是那天才开始记的不比。
    """
    bals = sorted(ix["balances_by_account"].get(aid, []), key=lambda b: (b["on_date"], b["id"]))
    floor = first_record_day(aid, ix)
    start = first_positions_day(aid, ix)
    events = account_flow_events(aid, ix)
    out = {}
    for i, b in enumerate(bals):
        d = day(b["on_date"])
        prev = next((p for p in reversed(bals[:i]) if p["currency"] == b["currency"]), None)
        if b["is_opening"]:
            continue
        since = day(prev["on_date"]) if prev else start
        flows = [e["amount"] for e in events if e["currency"] == b["currency"] and e["date"] is not None
                 and (since is None or since < e["date"]) and e["date"] <= d]
        if prev is None and not flows and (floor is None or floor >= d):
            continue
        expected = (D(prev["amount"]) if prev else ZERO) + sum(flows, ZERO)
        out[b["id"]] = {"expected": expected, "diff": D(b["amount"]) - expected, "since": since}
    return out


def has_holdings(aid: int, ix: dict, own: bool = False) -> bool:
    """记过持仓或者买卖的账户（不管哪天、卖光了没有）：现值 = 现金 + 持仓，页面上有持仓表。
    own：只看自己记的，定投扣款换成的场外基金份额（fund_buys）不算：那种账户的现金是确认中的钱，不是能花的现金。"""
    trades = ix["trades_by_account"].get(aid) or []
    return bool(ix["positions_by_account"].get(aid) or any(not (own and t.get("dca_move_id")) for t in trades))


def cash_word(acct: dict, ix: dict) -> str:
    """填的叫「现金」还是「余额」：有持仓的券商这类账户填的是现金；银行（有持仓的也是）、没持仓的叫余额。"""
    return "现金" if acct["kind"] != "bank" and has_holdings(acct["id"], ix) else "余额"


def holdings_book(aid: int, ix: dict, market: Market | None, as_of: date) -> dict[str, dict]:
    """一个账户每只股票到 as_of 那天为止的股数、成本和落袋的赚亏（第 5 节「股票」），按日期走一遍改持仓和买卖。

    - 买了：股数加上，成本加上付了多少（含佣金、印花税这些）
    - 卖了：成本按卖掉的比例转出，到手的减转出的成本就是落袋的赚亏（和第 8 节外币成本一样的平均成本法）
    - 改持仓填的是那天晚上的股数，那天的买卖已经在里面：填了平均成本的，成本 = 平均成本 × 股数；没填的，多出来的股数
      按那天的收盘价算成本（第一次记的就是那天的市值，以前赚的不算），少了的按比例转出成本
    成本按买卖的币种（和价格的币种一样）；那天取不到价格、算不出成本的 cost_known 是 False。market 是 None 时只算股数。
    """
    events = [(day(t["on_date"]), 0, t["id"], t) for t in ix["trades_by_account"].get(aid, [])]
    events += [(day(p["on_date"]), 1, p["id"], p) for p in ix["positions_by_account"].get(aid, [])]
    out: dict[str, dict] = {}
    for d, is_snap, _, r in sorted(events, key=lambda e: e[:3]):
        if d > as_of:
            break
        h = out.setdefault(r["symbol"], {"symbol": r["symbol"], "quantity": ZERO, "cost": ZERO, "cost_known": True,
                                         "realized": ZERO, "currency": None, "sells": {}})
        q = D(r["quantity"])
        if not is_snap:
            h["currency"] = r["currency"]
            if r["side"] == "buy":
                h["quantity"] += q
                h["cost"] += D(r["amount"])
                continue
            held = h["quantity"]
            out_cost = h["cost"] if q >= held else h["cost"] * q / held
            gain = D(r["amount"]) - out_cost if h["cost_known"] else None
            h["sells"][r["id"]] = gain
            h["realized"] += gain or ZERO
            h["quantity"], h["cost"] = max(held - q, ZERO), h["cost"] - out_cost
            continue
        avg = Dn(r.get("avg_cost"))
        if avg is not None:
            h["cost"], h["cost_known"] = avg * q, True
        elif q > h["quantity"]:
            price = market.price_info(r["symbol"], d) if market else None
            if price:
                h["cost"] += (q - h["quantity"]) * price["close"]
                h["currency"] = h["currency"] or price["currency"]
            else:
                h["cost_known"] = False
        elif q < h["quantity"]:
            h["cost"] -= h["cost"] * (h["quantity"] - q) / h["quantity"]
        h["quantity"] = q
        if q == 0:
            h["cost"], h["cost_known"] = ZERO, True
    return out


def holdings_value(aid: int, ix: dict, market: Market, d: date) -> dict[str, Decimal]:
    """某天持仓的市值，按币种；取不到价格的不算。"""
    out: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for sym, h in holdings_book(aid, ix, None, d).items():
        price = market.price_info(sym, d)
        if price and h["quantity"]:
            out[price["currency"]] += h["quantity"] * price["close"]
    return dict(out)


def account_state(acct: dict, ix: dict, market: Market, as_of: date) -> dict:
    """一个账户某天各币种的现值和投入。投入 = 期初投入 + 转进来的 − 转出去的（含定投）；嘉信用交易日志算的累计入金。

    现金（余额）= 最近一次填的数 + 之后的流水和买卖；现值 = 现金 + 持仓的市值。任何账户都能有持仓（10-28 起不分记法）：
    holdings 是持仓那一块按币种的市值、成本（算得出成本的那几只）。
    """
    values: dict[str, Decimal] = defaultdict(lambda: ZERO)
    invested: dict[str, Decimal] = defaultdict(lambda: ZERO)
    # 投入拆成两边：一共投进去（期初投入、转进来的、借进来的）和拿回来（转出去的、扣的还款），投入 = 投进去 − 拿回来
    put_in: dict[str, Decimal] = defaultdict(lambda: ZERO)
    taken_out: dict[str, Decimal] = defaultdict(lambda: ZERO)
    cashflows: list[tuple[date, str, Decimal]] = []  # 每一笔投进去（正）、拿回来（负）是哪天的：各账户赚亏的年化用

    def add(cur: str, amount: Decimal, on: date) -> None:
        invested[cur] += amount
        (put_in if amount > 0 else taken_out)[cur] += abs(amount)
        if amount:
            cashflows.append((on, cur, amount))

    cash: dict[str, Decimal] = defaultdict(lambda: ZERO)
    holdings: dict[str, dict] = {}
    realized: dict[int, Decimal | None] = {}
    flows: dict[str, dict] = {}
    events: list[dict] = []
    pending = ZERO
    updated = filled = None
    missing_prices: list[str] = []
    positions_out: list[dict] = []
    aid = acct["id"]
    if acct.get("closed_on") and day(acct["closed_on"]) <= as_of:
        return {"values": {}, "invested": {}, "put_in": {}, "taken_out": {}, "cashflows": [], "cash": {}, "holdings": {}, "realized": {}, "flows": {},
                "events": [], "updated_on": None, "filled_on": None, "missing_prices": [], "positions": [], "pending": ZERO, "closed": True}
    if acct["method"] == "journal":
        r = read_as_of(ix["journal_reads"], as_of)
        if r:
            pending = sum((leg["amount"] for leg in synced_pending(aid, ix, r, as_of)), ZERO)
            values["USD"] = D(r["equity"]) + pending
            # 累计入金逐日的增减：涨了是转进来，跌了是转出去
            prev = ZERO
            for x in ix["journal_reads"]:
                if day(x["day"]) > as_of:
                    break
                add("USD", D(x["deposits"]) - prev, day(x["day"]))
                prev = D(x["deposits"])
            add("USD", pending, as_of)
            updated = day(r["day"])
    else:
        bal = latest_by(ix["balances_by_account"].get(aid, []), "currency", as_of)
        for cur, b in bal.items():
            cash[cur] += D(b["amount"])
            filled = max(filled, day(b["on_date"])) if filled else day(b["on_date"])
        updated = filled
        flows, events = flows_since_fill(aid, ix, as_of, bal)
        for cur, f in flows.items():
            cash[cur] += f["amount"]
        for cur, v in cash.items():
            values[cur] += v
        snaps = [day(p["on_date"]) for p in ix["positions_by_account"].get(aid, []) if day(p["on_date"]) <= as_of]
        if snaps:
            updated = max(updated, max(snaps)) if updated else max(snaps)
        book = holdings_book(aid, ix, market, as_of)
        realized = {tid: g for h in book.values() for tid, g in h["sells"].items()}
        for sym, h in sorted(book.items()):
            qty = h["quantity"]
            if qty == 0:
                continue
            price = market.price_info(sym, as_of)
            row = {"symbol": sym, "quantity": qty, "price": None, "price_date": None, "currency": h["currency"],
                   "value": None, "cost": h["cost"] if h["cost_known"] else None,
                   "avg_cost": h["cost"] / qty if h["cost_known"] else None,
                   "gain": None, "gain_pct": None, "realized": h["realized"]}
            if price:
                value = qty * price["close"]
                row.update(price=price["close"], price_date=price["date"], currency=price["currency"], value=value)
                values[price["currency"]] += value
                hv = holdings.setdefault(price["currency"], {"value": ZERO, "cost": ZERO, "cost_value": ZERO})
                hv["value"] += value
                if h["cost_known"] and h["currency"] in (None, price["currency"]):
                    row.update(gain=value - h["cost"], gain_pct=(value - h["cost"]) / h["cost"] * 100 if h["cost"] else None)
                    hv["cost"] += h["cost"]
                    hv["cost_value"] += value
            else:
                missing_prices.append(sym)
            positions_out.append(row)
        # 期初投入不填就当等于那天的现值（以前赚的不算）：有持仓的是现金加上那天持仓的市值
        # 填了开户日期的，期初投入算开户那天投进去的（开始记账以前就有的账户，年化从开户起算）
        openings = [b for b in ix["balances_by_account"].get(aid, []) if b["is_opening"] and day(b["on_date"]) <= as_of]
        for b in openings:
            on = day(b["on_date"])
            since = min(on, day(acct["opened_on"])) if acct.get("opened_on") else on
            if b["opening_invested"] not in (None, ""):
                add(b["currency"], D(b["opening_invested"]), since)
            else:
                add(b["currency"], D(b["amount"]) + holdings_value(aid, ix, market, on).get(b["currency"], ZERO), since)
        # 期初那天和以前的流水已经在那种货币的期初投入里，不再加；没记期初的货币流水全算
        opened: dict[str, date] = {}
        for b in openings:
            opened[b["currency"]] = max(opened.get(b["currency"], date.min), day(b["on_date"]))

        def before_opening(cur: str, d: date) -> bool:
            return cur in opened and d <= opened[cur]

        for m in ix["moves_by_account"].get(aid, []):
            on = day(m["on_date"])
            if m.get("is_opening") or on > as_of:
                continue
            if m.get("from_account") == aid and not before_opening(m["from_currency"], on):
                add(m["from_currency"], -D(m["from_amount"]), on)
            if m.get("to_account") == aid and not before_opening(m["to_currency"], on):
                kind = move_kind(m, ix["accounts"])
                if not in_transit(m, kind, as_of):
                    add(m["to_currency"], D(m["to_amount"]), on)
        # 借进这个账户的钱和转进来的一样，投入跟着多；从这个账户扣的还款和转出去的一样，投入跟着少
        for loan in ix["loans"]:
            if loan.get("account_id") != aid:
                continue
            start = loan_start(loan)
            if start <= as_of and not before_opening(loan["currency"], start):
                add(loan["currency"], D(loan["principal"]), start)
            for p in ix["payments_by_loan"].get(loan["id"], []):
                paid = day(p["paid_on"])
                if paid <= as_of and not before_opening(loan["currency"], paid):
                    add(loan["currency"], -D(p["amount"]), paid)
    return {"values": dict(values), "invested": dict(invested), "put_in": dict(put_in), "taken_out": dict(taken_out),
            "cashflows": cashflows,
            "cash": dict(cash), "holdings": holdings,
            "realized": realized, "flows": flows, "events": events, "updated_on": updated, "filled_on": filled,
            "missing_prices": missing_prices, "positions": positions_out, "pending": pending, "closed": False}


def assets_as_of(ix: dict, market: Market, as_of: date, base: str = "CNY", rate_day: date | None = None,
                 started_only: bool = False, states: dict[int, dict] | None = None) -> dict:
    """某天的全部资产：每个账户各币种的现值，加上在途的（按汇出的金额）；total 和 by_region 折本位币。

    started_only：只算那天已经开始记的账户（start_day，和「每月」一样）。算过去的月底要这样：还没开始记的账户没有填的数，
    account_state 会把那以前的流水全加起来当余额（借的钱进来是正的、转出去和还款是负的），资产就多出来或者成了负数。
    states：那天每个账户的 account_state 已经有了的（页面上读入库时算好的今天的，ledger.load_states），不再算。"""
    conv = Converter(market, base)
    rd = rate_day or as_of
    by_currency: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_region: dict[str, Decimal] = defaultdict(lambda: ZERO)
    given, states = states, {}
    for a in ix["accounts"].values():
        if started_only:
            sd = start_day(a, ix)
            if sd is None or sd > as_of:
                continue
        st = (given or {}).get(a["id"]) or account_state(a, ix, market, as_of)  # 读完算好的以后才加的账户现算
        states[a["id"]] = st
        for cur, v in st["values"].items():
            by_currency[cur] += v
            by_region[a["region"]] += conv(v, cur, rd)
    transit = []
    for m in ix["moves"]:
        if in_transit(m, move_kind(m, ix["accounts"]), as_of):
            transit.append(m)
            by_currency[m["from_currency"]] += D(m["from_amount"])
            by_region["transit"] += conv(D(m["from_amount"]), m["from_currency"], rd)
    total = sum((conv(v, c, rd) for c, v in by_currency.items()), ZERO)
    return {"by_currency": dict(by_currency), "by_region": dict(by_region), "total": total,
            "states": states, "transit": transit, "missing": conv.missing}


def account_first_date(aid: int, ix: dict) -> date | None:
    ds = [day(b["on_date"]) for b in ix["balances_by_account"].get(aid, [])]
    ds += [day(p["on_date"]) for p in ix["positions_by_account"].get(aid, [])]
    ds += [day(t["on_date"]) for t in ix["trades_by_account"].get(aid, [])]
    ds += [day(m["on_date"]) for m in ix["moves"] if aid in (m.get("from_account"), m.get("to_account"))]
    if ix["accounts"][aid]["method"] == "journal":
        ds += [day(r["day"]) for r in ix["journal_reads"]]
    return min(ds) if ds else None


def start_day(acct: dict, ix: dict) -> date | None:
    """账户从哪天起算：第一次填余额或持仓那天（那天的数当期初，那天和以前的流水在填的数里）；嘉信是净值记录的
    第一天；没填过、只有流水的，从第一笔流水的前一天起（第一笔就算进来的钱）。「每月」和走势过去的月底都只算这天以后的。
    第一次填的没勾期初、那以前又有流水的（照对账单从开户记起的，12-05 加的）：流水就是全的，也从第一笔流水的前一天起，
    填的数只是对一下（fill_checks 本来就拿它和以前的流水比）；那天改了持仓的还是从那天起（以前的买了多少股票算不清）。"""
    if acct["method"] == "journal":
        return day(ix["journal_reads"][0]["day"]) if ix["journal_reads"] else None
    aid = acct["id"]
    floor = first_record_day(aid, ix)
    first = account_first_date(aid, ix)
    if floor and (first >= floor or any(day(b["on_date"]) == floor and b["is_opening"] for b in ix["balances_by_account"].get(aid, []))
                  or any(day(p["on_date"]) == floor for p in ix["positions_by_account"].get(aid, []))):
        return floor
    return first - timedelta(days=1) if first else None


# ---------- 用到哪些代码（取 Yahoo 用） ----------

def symbols_in_use(data: dict, today: date | None = None) -> dict[str, date]:
    """持仓和买卖的代码：没关掉的账户的（任何账户都能有持仓，10-28 起不分记法），从第一次记的那天取；有每个交易日扣的
    定投时加上证指数（勾了「美股休市也不扣」的再加标普 500），从计划开始那天取，只用来看哪天开了盘；定投买场外基金的
    加那只基金（xxxxxx.OF），从计划开始那天取。"""
    today = today or today_bj()
    accounts = {a["id"]: a for a in data["accounts"]}
    first: dict[str, date] = {}
    for p in [*data["positions"], *data["trades"]]:
        a = accounts.get(p["account_id"])
        if not a or a["method"] == "journal" or (a.get("closed_on") and day(a["closed_on"]) <= today):
            continue
        d = day(p["on_date"])
        first[p["symbol"]] = min(first.get(p["symbol"], d), d)
    for p in data["dca_plans"]:
        d = day(p["start_on"])
        if p["freq"] == "daily":
            for sym in (SSE_INDEX, US_INDEX) if p.get("skip_us_holidays") else (SSE_INDEX,):
                first[sym] = min(first.get(sym, d), d)
        # 买场外基金的定投：单位净值和申购状态从天天基金取（market.fetch_fund），从计划开始那天取；停了的计划已经扣的还要估值，照样取
        if (sym := fund_symbol(p, accounts)) and not (accounts[p["account_id"]].get("closed_on") and day(accounts[p["account_id"]]["closed_on"]) <= today):
            first[sym] = min(first.get(sym, d), d)
    return first


# ---------- 整页的数（第 10 节） ----------

def index(data: dict) -> dict:
    ix = dict(data)
    ix["accounts"] = {a["id"]: a for a in data["accounts"]}
    ix["balances_by_account"] = defaultdict(list)
    for b in data["balances"]:
        ix["balances_by_account"][b["account_id"]].append(b)
    ix["positions_by_account"] = defaultdict(list)
    for p in data["positions"]:
        ix["positions_by_account"][p["account_id"]].append(p)
    # 定投扣款换成的场外基金份额当成买入（fund_buys），和自己记的买卖一起算持仓、现金
    ix["fund_buys"] = fund_buys(data, ix["accounts"])
    ix["trades"] = [*data["trades"], *ix["fund_buys"]]
    ix["trades_by_account"] = defaultdict(list)
    for t in ix["trades"]:
        ix["trades_by_account"][t["account_id"]].append(t)
    ix["payments_by_loan"] = defaultdict(list)
    for p in data["loan_payments"]:
        ix["payments_by_loan"][p["loan_id"]].append(p)
    ix["moves_by_account"] = defaultdict(list)
    for m in data["moves"]:
        for aid in {m.get("from_account"), m.get("to_account")} - {None}:
            ix["moves_by_account"][aid].append(m)
    ix["synced_legs"] = synced_legs(data, ix["accounts"])
    return ix


def _loan_schedules(data: dict, ix: dict, today: date) -> list[dict]:
    return [{"loan": loan, "s": loan_schedule(loan, ix["payments_by_loan"].get(loan["id"], []), today)} for loan in data["loans"]]


def _debt_by_currency(loans: list[dict]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for x in loans:
        if x["s"]["remaining"] > 0:
            out[x["loan"]["currency"]] += x["s"]["remaining"]
    return out


def summary_trend(data: dict, today: date, base: str = "CNY", past: list[dict] | None = None,
                  states: dict[int, dict] | None = None) -> dict:
    """总览的走势和以后每个月（GET /api/trend）：和 build_summary 里的是同一份。12-05 从整页的数里拆出来：要算每个过去的月底，
    r76s 上要 0.25 秒，总览的卡片不用等它。past、states 是入库时算好的过去的月底、今天的账户（ledger.trend_past、load_states）。"""
    ix = index(data)
    market = market_of(data)
    conv = Converter(market, base)
    loans = _loan_schedules(data, ix, today)
    now_assets = assets_as_of(ix, market, today, base, states=states)
    debt_base = sum((conv(v, c, today) for c, v in _debt_by_currency(loans).items()), ZERO)
    trend, future = build_trend(ix, loans, market, today, now_assets, debt_base, base, past)
    return {"trend": trend, "future": future}


def rate_history(data: dict) -> list[dict]:
    """汇率页签的图：常用的几种对人民币每天的（GET /api/rates，不跟着本位币变）；unit 是按多少单位写（日元 100）。"""
    market = market_of(data)
    return [{"currency": a, "quote": b, "unit": RATE_UNITS.get(a, 1), "points": market.history(a, b)}
            for a, b in RATE_PAIRS if market.history(a, b)]


def fx_history(data: dict, today: date, conv: Converter, ix: dict | None = None) -> dict:
    """按过去的日子折本位币的那几样（第 29 节）：每笔流水的费用和点差（move_rates）、外币成本（fx_pools）、
    今年的费用、销户的账户销户那天的汇率，和折的时候缺汇率的币种。补算时用全部的汇率算好存着（ledger.load_past 的 fx），
    读页面的只读最近的汇率（db.load_all 的 recent）；在事务里的、对话里改刚才那张的现算。"""
    ix = ix or index(data)
    accounts = ix["accounts"]
    fx = fx_pools(data["moves"], conv)
    rates: dict[int, tuple] = {}
    year = today.year
    fees_year = {"by_kind": defaultdict(lambda: ZERO), "fees_base": ZERO, "deducted_base": ZERO, "spread_base": ZERO,
                 "total_base": ZERO, "sent_base": ZERO}
    for m in sorted(data["moves"], key=lambda m: (m["on_date"], m["id"]), reverse=True):
        kind = move_kind(m, accounts)
        rates[m["id"]] = move_rates(m, kind, conv)
        c = costs_of(m, kind, rates[m["id"]])
        if day(m["on_date"]).year == year and kind not in ("opening", "invalid"):
            for f in c["fees"]:
                fees_year["by_kind"][f["kind"]] += conv(f["amount"], f["currency"], day(m["on_date"]))
            for k in ("fees_base", "deducted_base", "spread_base", "total_base"):
                fees_year[k] += c[k]
            if c["total_base"] or kind in ("exchange", "transfer", "remit"):
                fees_year["sent_base"] += c["sent_base"]
    fees_year["pct"] = fees_year["total_base"] / fees_year["sent_base"] * 100 if fees_year["sent_base"] else None
    fees_year["by_kind"] = dict(fees_year["by_kind"])
    # 销户的账户：表里写销户那天的现值、投入、收益，按那天的汇率折（build_summary 的账户）
    closed: dict[int, dict[str, Decimal | None]] = {}
    for a in data["accounts"]:
        if a.get("closed_on") and day(a["closed_on"]) <= today:
            at = day(a["closed_on"])
            st = account_state({**a, "closed_on": None}, ix, conv.market, at)
            closed[a["id"]] = {c: conv.rate(c, at) for c in sorted(set(st["values"]) | set(st["invested"]))}
    return {"pools": fx["pools"], "realized": fx["realized"], "after": fx["after"], "bought": fx["bought"],
            "moves": rates, "fees_year": fees_year,
            "closed": closed, "missing": set(conv.missing)}


def build_summary(data: dict, today: date, now: datetime | None = None, base: str = "CNY", trend: bool = True,
                  states: dict[int, dict] | None = None, past: list[dict] | None = None, hist: dict | None = None) -> dict:
    """base 是本位币：汇总、折算、外币成本都按它算。
    trend：带不带走势、以后每个月和汇率历史（对话、飞书要；网页的总览另取 summary_trend、rate_history，12-05 拆的）。
    states、past、hist：今天每个账户的 account_state、走势过去的月底、按过去的日子折的（fx_history）——补算时算好的
    （ledger.load_states、trend_past、load_past）；没给的现算。"""
    if base not in BASES:
        raise ValueError(f"本位币只能是 {'、'.join(BASES)}")
    now = now or datetime.now(BJ)
    ix = index(data)
    market = market_of(data)
    conv = Converter(market, base)
    accounts = ix["accounts"]

    # 贷款
    loans = _loan_schedules(data, ix, today)

    # 资产（现在）
    now_assets = assets_as_of(ix, market, today, base, states=states)
    conv.missing |= now_assets["missing"]
    debt_by_currency = _debt_by_currency(loans)
    assets_base = now_assets["total"]
    debt_base = sum((conv(v, c, today) for c, v in debt_by_currency.items()), ZERO)
    transit_base = now_assets["by_region"].get("transit", ZERO)
    # 借钱的成本：平均年利率按剩余本金折本位币加权，一年利息按现在的剩余本金估（不管以后还掉多少）
    debt_interest_year = sum((conv(x["s"]["remaining"], x["loan"]["currency"], today) * D(x["loan"]["annual_rate_pct"]) / 100
                              for x in loans if x["s"]["remaining"] > 0), ZERO)
    debt_rate = debt_interest_year / debt_base * 100 if debt_base > 0 else None
    # 贷款页的剩余利息、最晚结清（12-05 换掉「年利息」：那个是负债合计 × 平均年利率，乘得出来）：
    # 还款计划里没确认的期的利息加起来，逾期没确认的也算（还是要付的）；最晚结清是没还清的里最晚的那一期
    owing = [x for x in loans if x["s"]["remaining"] > 0 and not x["s"]["settled"]]
    debt_interest_left = sum((conv(p["interest"], x["loan"]["currency"], today)
                              for x in owing for p in x["s"]["periods"] if not p["confirmed"]), ZERO)
    debt_payoff = max((x["s"]["payoff_due"] or x["s"]["periods"][-1]["due"] for x in owing if x["s"]["periods"]), default=None)

    # 流水、外币成本：按流水那天的汇率折的，补算时算好了（hist）
    fx = hist if hist is not None else fx_history(data, today, conv, ix)
    conv.missing |= fx["missing"]
    moves_out = []
    year = today.year
    fees_year = fx["fees_year"]
    for m in sorted(data["moves"], key=lambda m: (m["on_date"], m["id"]), reverse=True):
        kind = move_kind(m, accounts)
        costs = costs_of(m, kind, fx["moves"][m["id"]])
        transit = in_transit(m, kind, today)
        overdue = transit and business_days_between(day(m["on_date"]), today) > TRANSIT_ALERT_BUSINESS_DAYS
        moves_out.append({**m, "fees": costs["fees"], "kind": kind, "with_fx": m["from_currency"] != m["to_currency"],
                          "costs": costs, "in_transit": transit, "transit_overdue": overdue,
                          "avg_cost_after": fx["after"].get(m["id"]),
                          "realized": sum((r["amount"] for r in fx["realized"] if r["move_id"] == m["id"]), ZERO)})

    pools_out = []
    unrealized = ZERO
    for cur, p in sorted(fx["pools"].items()):
        r = conv.rate(cur, today)
        avg = p["cost"] / p["qty"] if p["qty"] > 0 else None
        u = p["qty"] * (r - avg) if (r is not None and avg is not None) else ZERO
        unrealized += u
        got = fx["bought"].get(cur)
        pools_out.append({"currency": cur, "qty": p["qty"], "cost": p["cost"], "avg_cost": avg, "rate": r,
                          "unrealized": u, "bought_qty": got["qty"] if got else ZERO, "bought_cost": got["cost"] if got else ZERO,
                          "realized_year": sum((x["amount"] for x in fx["realized"]
                                                if x["currency"] == cur and x["date"].year == year), ZERO)})
    realized_year = sum((x["amount"] for x in fx["realized"] if x["date"].year == year), ZERO)

    # 按币种：本位币排第一，别的按人民币、美元、港币、再按字母；汇率变 1% 只对本位币以外的算
    by_currency = []
    all_cur = sorted(set(now_assets["by_currency"]) | set(debt_by_currency),
                     key=lambda c: (c != base, CURRENCY_RANK.get(c, 9), c))
    for c in all_cur:
        a, l = now_assets["by_currency"].get(c, ZERO), debt_by_currency.get(c, ZERO)
        a_b, l_b = conv(a, c, today), conv(l, c, today)
        by_currency.append({"currency": c, "assets": a, "liabilities": l, "net": a - l, "assets_base": a_b,
                            "liabilities_base": l_b, "net_base": a_b - l_b,
                            "pct_of_assets": a_b / assets_base * 100 if assets_base else None,
                            "per_1pct": (a_b - l_b) / 100 if c != base else None})
    # 港币和美元挂钩：本位币是别的（人民币、欧元……）时两者合成一行看汇率风险；本位币是美元或港币时，另一种几乎不动，不用合
    pegged = [x for x in by_currency if x["currency"] in ("USD", "HKD")] if base not in ("USD", "HKD") else []
    usd_hkd = None
    if pegged:
        net = sum((x["net_base"] for x in pegged), ZERO)
        usd_hkd = {"assets_base": sum((x["assets_base"] for x in pegged), ZERO),
                   "liabilities_base": sum((x["liabilities_base"] for x in pegged), ZERO),
                   "net_base": net, "per_1pct": net / 100, "per_5pct": net / 20}

    by_region = [{"region": k, "name": REGION_NAMES.get(k, "在途"), "assets_base": v,
                  "pct": v / assets_base * 100 if assets_base else None}
                 for k, v in sorted(now_assets["by_region"].items(), key=lambda kv: [*REGION_NAMES, "transit"].index(kv[0]))]

    # 这个月、每月固定出去多少
    ms, me = today.replace(day=1), month_end(today)
    month_loans, month_due, month_paid = [], ZERO, ZERO
    regular = ZERO
    for x in loans:
        loan, s = x["loan"], x["s"]
        cur = loan["currency"]
        regular += conv(regular_payment(loan, s), cur, today)
        for p in s["periods"]:
            in_month = ms <= p["due"] <= me
            overdue = p["due"] < ms and not p["confirmed"]
            if in_month or overdue:
                month_loans.append({"loan_id": loan["id"], "name": loan["name"], "currency": cur, **p,
                                    "overdue": p["due"] < today and not p["confirmed"]})
            if in_month:
                month_due += conv(p["payment"], cur, today)
                if p["confirmed"]:
                    month_paid += conv(p["paid"], cur, today)
    cal = trading_days(data)
    confirmed_dca = {(m["dca_plan_id"], m["dca_due"]): m for m in data["moves"] if m.get("dca_plan_id")}
    skipped_dca = {(s["plan_id"], s["due"]) for s in data["dca_skips"]}
    funds = fund_view(data, ix, cal, market, today)
    month_dca = []
    dca_regular = ZERO
    plans_out = []
    for plan in data["dca_plans"]:
        active = dca_active(plan, today)
        monthly_amount = dca_monthly_amount(plan, cal, today)
        if active:
            dca_regular += conv(monthly_amount, plan["currency"], today)
        if plan["freq"] == "daily":
            row, extra = daily_dca_view(plan, cal, confirmed_dca, skipped_dca, today, funds.get(fund_symbol(plan, accounts)))
            if row["month_days"] or row["done_days"]:
                month_dca.append(row)
            plans_out.append({**plan, "active": active, "monthly_amount": monthly_amount, **extra})
            continue
        dues = dca_dues(plan, day(plan["start_on"]), me)
        done = [d for d in dues if (plan["id"], d.isoformat()) in confirmed_dca]
        for d in dues:
            mv = confirmed_dca.get((plan["id"], d.isoformat()))
            if (ms <= d <= me) or (d < ms and mv is None):
                month_dca.append({"plan_id": plan["id"], "name": plan["name"], "account_id": plan["account_id"],
                                  "due": d, "amount": D(plan["amount"]), "currency": plan["currency"],
                                  "confirmed": mv is not None, "move_id": mv["id"] if mv else None,
                                  "overdue": d < today and mv is None})
        plans_out.append({**plan, "active": active, "monthly_amount": monthly_amount,
                          "done_count": len(done),
                          "next_due": next((d for d in dca_dues(plan, today, today + timedelta(days=400))), None)})

    # 现金：只算内地的账户（10-28 定的，香港、美国这些地方的不算）：银行、券商的余额，和别的账户有持仓的现金那一块
    # （都是最近填的数加之后的流水和买卖）；持仓不算，基金、理财没持仓的余额是投资，期货户的权益是保证金（10-29），也不算
    # 打了「应急金」标签的（第 28 节，12-05）只算这几个，在哪、什么类型都算它的现金那一块（余额宝这类也算）；一个都没打的照上面
    cash = ZERO
    emergency = [a for a in data["accounts"] if account_tags.has(a, "emergency") and not now_assets["states"][a["id"]].get("closed")]
    for a in emergency or data["accounts"]:
        if emergency or (a["region"] == "cn" and a["method"] != "journal" and (a["kind"] in ("bank", "broker") or has_holdings(a["id"], ix, own=True))):
            for cur, v in now_assets["states"][a["id"]]["cash"].items():
                cash += conv(v, cur, today)
    cash_name = "应急金" if emergency else "内地现金"

    # 账户
    fx_avg = {c: (p["cost"] / p["qty"] if p["qty"] > 0 else None) for c, p in fx["pools"].items()}
    accounts_out = []
    for a in data["accounts"]:
        st = now_assets["states"][a["id"]]
        # 销户只是个状态（12-05）：表里照样一种货币一行，写销户那天的现值、投入、收益，点开照样有余额和流水；
        # 那天以后不算进资产：账户的折本位币是 0（不加进合计和最下面一行），不提醒算成负数、缺价格
        closed = st.get("closed", False)
        at = day(a["closed_on"]) if closed else today
        cv = conv  # 销户的按销户那天的汇率折（补算时算好的）
        if closed:
            st = account_state({**a, "closed_on": None}, ix, market, at)
            cv = FixedRates(base, fx["closed"][a["id"]])
        curs = sorted(set(st["values"]) | set(st["invested"]), key=lambda c: (c != "CNY", c))
        rows_ = []
        for c in curs:
            v, inv = st["values"].get(c, ZERO), st["invested"].get(c, ZERO)
            f = st["flows"].get(c)
            h = st["holdings"].get(c)
            ib = None if a["kind"] == "bank" else gain_in_base(v, inv, c, fx_avg, cv, at)
            rows_.append({"currency": c, "value": v, "invested": inv, "gain": v - inv,
                          "gain_pct": (v - inv) / inv * 100 if inv else None, "value_base": cv(v, c, at),
                          "in_base": ib,
                          # 投入折本位币：外币的按平均成本（同 in_base），没换过的按现在的汇率；银行的没有投入。账户表最下面那行加起来用
                          "invested_base": None if a["kind"] == "bank" else ib["invested"] if ib else cv(inv, c, at),
                          "cash": st["cash"].get(c),
                          # 持仓那一块：银行账户的投入、收益不写，只写持仓赚了多少（算得出成本的那几只）
                          "holdings": h and {"value": h["value"], "cost": h["cost"],
                                             "gain": h["cost_value"] - h["cost"] if h["cost"] else None,
                                             "gain_pct": (h["cost_value"] - h["cost"]) / h["cost"] * 100 if h["cost"] else None},
                          "flow": f["amount"] if f else ZERO, "flow_since": f["since"] if f else None,
                          "cash_negative": not closed and st["cash"].get(c, ZERO) < 0})
        filled = st.get("filled_on")
        # 点开账户时的流水：每一笔这个账户进出多少，算没算进现值；嘉信的现值看交易日志，不跟流水。买卖单独列
        if a["method"] == "journal":
            read = read_as_of(ix["journal_reads"], today)
            waiting = {leg["move_id"] for leg in synced_pending(a["id"], ix, read, today)} if read else set()
            events = [{**e, "status": "transit" if e["date"] is None else "pending" if e["move_id"] in waiting else "journal", "since": None}
                      for e in account_flow_events(a["id"], ix)]
        else:
            events = st["events"]
        trade_status = {e["trade_id"]: e for e in events if e["role"] == "trade"}
        events = sorted((e for e in events if e["role"] != "trade"),
                        key=lambda e: (e["on_date"], e["move_id"] or 0, e.get("payment_id") or 0), reverse=True)
        # 定投换成的份额不列（在定投的扣款明细里），只列自己记的买卖
        trades = [{**t, "realized": st["realized"].get(t["id"]), "status": trade_status.get(t["id"], {}).get("status"),
                   "since": trade_status.get(t["id"], {}).get("since")}
                  for t in sorted(ix["trades_by_account"].get(a["id"], []), key=lambda t: (t["on_date"], t["id"]), reverse=True)
                  if not t.get("dca_move_id")]
        checks = fill_checks(a["id"], ix)
        balances = [{**b, "check": checks.get(b["id"])}
                    for b in sorted(ix["balances_by_account"].get(a["id"], []), key=lambda b: (b["on_date"], b["id"]), reverse=True)]
        # 上次更新：上次填余额、改持仓，和那以后算进现值的流水、买卖里最晚的一天（余额很少填，多是记流水，11-28 定的）；
        # 净值从交易日志算的不跟流水，是日志算到哪天。filled_on 只是上次填余额。
        # 很久没填余额不提醒（11-28 拿掉的：余额很少填，上次更新跟着流水走）
        updated = max([d for d in [st["updated_on"], *(e["date"] for e in st["events"] if e["status"] == "counted")] if d],
                      default=None)
        accounts_out.append({**a, "rows": rows_, "updated_on": updated, "filled_on": filled,
                             "tags": account_tags.of(a), "auto_tags": [] if closed else account_tags.auto(a, data, today),
                             "folded": account_tags.folded(a),
                             "closed": closed, "positions": [_position_out(p, a["id"], funds, today) for p in st["positions"]],
                             "pending": st["pending"],
                             "has_holdings": has_holdings(a["id"], ix), "cash_word": cash_word(a, ix),
                             "missing_prices": [] if closed else st["missing_prices"],
                             "value_base": ZERO if closed else sum((r["value_base"] for r in rows_), ZERO),
                             "balances": balances, "flow_events": events, "trades": trades})

    # 嘉信最近一个交易日的净值和累计入金（账户页点开嘉信写着）
    journal_last = data["journal_reads"][-1] if data["journal_reads"] else None

    # 提醒
    alerts, short_funds = build_alerts(today, loans, month_loans, data, moves_out, accounts_out, now_assets["states"], cal)

    # 汇率页签：最上面是常用的几种对人民币现在的（日元按 100 日元），图是这几种每天的（不跟着本位币变）；再下面是
    # 外汇交易中心报的全部现在的，照它的先后和写法，从它那取到过的才写
    rates_now = []
    for a, b in RATE_PAIRS:
        info = market.rate_info(a, today, b)
        if info:
            rates_now.append({"currency": a, "quote": b, "unit": RATE_UNITS.get(a, 1), **info})
    rates_market = []
    for a, b in sorted((p for p in market.pairs() if "CNY" in p), key=cfets_rank):
        info = market.rate_info(a, today, b)
        if info and info["source"] == "cfets":
            rates_market.append({"currency": a, "quote": b, "unit": RATE_UNITS.get(a, 1), **info})
    out = {
        "today": today, "now": now, "base": base,
        "rates_now": rates_now, "rates_market": rates_market,
        "market_refreshed_at": data["settings"].get("market_refreshed_at"),
        "market_error": data["settings"].get("market_error"),
        "journal_last": journal_last,
        "top": {"net_worth": assets_base - debt_base, "assets": assets_base, "debt": debt_base, "in_transit": transit_base,
                "debt_rate": debt_rate, "debt_interest_left": debt_interest_left, "debt_payoff": debt_payoff,
                "month_due": month_due, "month_paid": month_paid,
                "fx_realized_year": realized_year, "fx_unrealized": unrealized},
        "alerts": alerts,
        "short_funds": short_funds,  # 3 天内扣款账户不够扣的（funding_short），总览「本月」表标那几期
        # 每个交易日扣的一个计划一行（due 是空的），排在前面
        "this_month": {"loans": sorted(month_loans, key=lambda r: r["due"]),
                       "dca": sorted(month_dca, key=lambda r: r["due"] or date.min)},
        "by_currency": by_currency, "usd_hkd": usd_hkd, "by_region": by_region,
        # 每月要出去的：月供、定投；花销、合计和现金够付几个月要每月的账，在 monthly.add_to_summary 里补上
        "monthly_out": {"loans": regular, "dca": dca_regular},
        "cash": {"amount": cash, "word": cash_name},
        "fees_year": fees_year,
        "loans": [loan_view(x["loan"], x["s"], conv, today) for x in loans],
        "accounts": accounts_out,
        "gains": lifetime_gains(data, ix, market, conv, fx_avg, today, now_assets["states"]),
        "moves": moves_out, "fx_pools": pools_out,
        "dca_plans": plans_out,
        "missing_rates": sorted(conv.missing),
    }
    if trend:  # 走势和以后每个月
        out["trend"], out["future"] = build_trend(ix, loans, market, today, now_assets, debt_base, base, past)
        out["rate_history"] = rate_history(data)
    return out


def _position_out(p: dict, aid: int, funds: dict[str, dict], today: date) -> dict:
    """账户点开的持仓一行：定投买的场外基金加上名称、代码，和还没到确认日的份额（unconfirmed，第 7 节「场外基金」）。"""
    f = funds.get(p["symbol"])
    if f is None:
        return p
    waiting = sum((D(b["quantity"]) for b in f["buys"].values() if b["account_id"] == aid and not b["confirmed"]), ZERO)
    return {**p, "fund": True, "code": f["code"], "name": f["name"], "unconfirmed": waiting}


def gain_in_base(value: Decimal, invested: Decimal, c: str, fx_avg: dict, conv: Converter, today: date) -> dict | None:
    """一个账户一种外币的投入和收益折本位币（第 5 节）：投入按这种货币的平均成本（第 8 节）折，
    赚的拆成投资赚的 =（现值 − 投入）× 现在的汇率、汇率赚的 = 投入 ×（现在的汇率 − 平均成本）。
    本位币本身、没换过（没有平均成本）的不拆。"""
    avg, r = fx_avg.get(c), conv.rate(c, today)
    if c == conv.base or avg is None or r is None or not invested:
        return None
    return {"avg_cost": avg, "rate": r, "invested": invested * avg, "value": value * r,
            "gain": value * r - invested * avg, "investment_gain": (value - invested) * r,
            "fx_gain": invested * (r - avg)}


def xirr(flows: list[tuple[date, Decimal]]) -> Decimal | None:
    """按每笔钱的日期算的年化收益率（%）：投进去是负的、拿回来和最后的现值是正的，找一个年利率让它们折到同一天加起来是 0。
    只有投进去、没拿回来一分的是 −100%；只有拿回来的、找不到的给 None。"""
    flows = [(d, float(v)) for d, v in flows if v]
    if not any(v < 0 for _, v in flows) or not flows:
        return None
    if not any(v > 0 for _, v in flows):
        return Decimal(-100)
    t0 = min(d for d, _ in flows)
    ts = [((d - t0).days / 365.25, v) for d, v in flows]

    def npv(r: float) -> float:
        return sum(v / (1 + r) ** t for t, v in ts)

    lo, hi = -0.999999, 1.0
    while npv(hi) > 0 and hi < 1e6:  # 赚得多的往上找
        hi *= 2
    if npv(lo) * npv(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return Decimal(str(round((lo + hi) / 2 * 100, 4)))


def lifetime_gains(data: dict, ix: dict, market: Market, conv: Converter, fx_avg: dict, today: date, states: dict) -> dict:
    """账户页「各账户赚亏」（12-05 加的）：每个投资账户从开户起赚亏多少。投进去 = 期初投入 + 转进来的（转出去的不减），
    拿回来 = 转出去的，赚亏 = 现在值 + 拿回来 − 投进去（和账户页的现值 − 投入一样）。
    归档、中转的、销户的也算（销户的算到销户那天）：以前的盈亏在这里看，不进净资产。银行只算里面的股票（买的和第一次记的持仓
    成本算投进去，卖的算拿回来，算不出成本的不算）。外币按换汇的平均成本折（第 5 节），赚的拆成投资和汇率；没换过汇的、
    银行里的股票按现在的汇率，不拆。账户之间转的钱两边都算投进去、拿回来，赚亏不受影响。
    开了多久从开户日期（没填的从第一笔钱）算到今天或销户那天；年化按每笔钱的日期算（xirr），折算的汇率和赚亏一样，
    每笔加起来就是赚亏；不到一年的、转空了（现值是 0）的、销户的不年化。"""
    rows = []
    for a in data["accounts"]:
        closed = bool(a.get("closed_on")) and day(a["closed_on"]) <= today
        when = day(a["closed_on"]) if closed else today
        parts: dict[str, dict] = {}  # 币种 → 投进去、拿回来、现在值（原币）
        dated: list[tuple[date, str, Decimal]] = []  # 哪天、币种、投进去（正）拿回来（负）
        if a["kind"] == "bank":
            trades = [t for t in ix["trades_by_account"].get(a["id"], []) if day(t["on_date"]) <= when]
            sold: dict[str, Decimal] = defaultdict(lambda: ZERO)
            for t in trades:
                if t["side"] == "sell":
                    sold[t["symbol"]] += D(t["amount"])
            for sym, h in holdings_book(a["id"], ix, market, when).items():
                price = market.price_info(sym, when) if h["quantity"] else None
                cur = (price or {}).get("currency") or h["currency"]
                if not h["cost_known"] or cur is None or (h["quantity"] and price is None):
                    continue
                p = parts.setdefault(cur, {"put_in": ZERO, "taken_out": ZERO, "value": ZERO})
                put_in = h["cost"] + sold[sym] - h["realized"]  # 留着的成本 + 卖掉的那部分成本
                p["put_in"] += put_in
                p["taken_out"] += sold[sym]
                p["value"] += h["quantity"] * price["close"] if price else ZERO
                # 买的、卖的按成交那天；改持仓记进来的成本（买的以外的）按第一次记这只的那天
                mine = [t for t in trades if t["symbol"] == sym]
                bought = sum((D(t["amount"]) for t in mine if t["side"] == "buy"), ZERO)
                dated += [(day(t["on_date"]), cur, D(t["amount"]) * (1 if t["side"] == "buy" else -1)) for t in mine]
                snaps = [day(x["on_date"]) for x in ix["positions_by_account"].get(a["id"], [])
                         if x["symbol"] == sym and day(x["on_date"]) <= when]
                if put_in != bought:
                    dated.append((min(snaps or [day(t["on_date"]) for t in mine] or [when]), cur, put_in - bought))
        else:
            st = account_state({**a, "closed_on": None}, ix, market, when) if closed else states[a["id"]]
            for cur in set(st["put_in"]) | set(st["taken_out"]) | set(st["values"]):
                parts[cur] = {"put_in": st["put_in"].get(cur, ZERO), "taken_out": st["taken_out"].get(cur, ZERO),
                              "value": st["values"].get(cur, ZERO)}
            dated = st["cashflows"]
        row = {"account_id": a["id"], "name": a["name"], "kind": a["kind"], "tags": account_tags.of(a), "folded": account_tags.folded(a), "closed": closed,
               "put_in": ZERO, "taken_out": ZERO, "value": ZERO, "gain": ZERO, "investment_gain": ZERO, "fx_gain": ZERO,
               "since": None, "years": None, "annual_pct": None}
        k_of: dict[str, Decimal] = {}  # 投进去、拿回来按哪个汇率折
        end_value = ZERO
        for cur, p in parts.items():
            r = conv.rate(cur, today)
            if r is None:
                continue
            invested = p["put_in"] - p["taken_out"]
            avg = fx_avg.get(cur) if a["kind"] != "bank" and cur != conv.base and invested else None
            k = k_of[cur] = avg if avg is not None else r
            row["put_in"] += p["put_in"] * k
            row["taken_out"] += p["taken_out"] * k
            row["value"] += p["value"] * r
            end_value += p["value"] * r
            row["investment_gain"] += (p["value"] - invested) * r
            row["fx_gain"] += invested * (r - k)
        row["gain"] = row["investment_gain"] + row["fx_gain"]
        if not (row["put_in"] or row["taken_out"] or row["value"]):
            continue
        row["gain_pct"] = row["gain"] / row["put_in"] * 100 if row["put_in"] > 0 else None
        flows = [(d, -v * k_of[c]) for d, c, v in dated if c in k_of]
        # 银行只算里面的股票，开户日期是银行卡的，不用
        starts = [d for d, _ in flows] + ([day(a["opened_on"])] if a.get("opened_on") and a["kind"] != "bank" else [])
        if starts:
            since = min(starts)
            row["since"], row["years"] = since, Decimal((when - since).days) / Decimal("365.25")
            # 钱还在里面的才年化：转空了、销户的只在里面放过一阵，亏的一点折成年化会放大（12-05）
            if row["years"] >= 1 and not closed and end_value > 0:
                row["annual_pct"] = xirr(flows + [(when, end_value)])
        rows.append(row)
    rows.sort(key=lambda x: x["gain"])
    total = {k: sum((x[k] for x in rows), ZERO) for k in ("put_in", "taken_out", "value", "gain", "investment_gain", "fx_gain")}
    return {"rows": rows, "total": total}


def loan_view(loan: dict, s: dict, conv: Converter, today: date) -> dict:
    cur = loan["currency"]
    return {**loan, "remaining": s["remaining"], "remaining_base": conv(s["remaining"], cur, today),
            "confirmed_count": s["confirmed_count"], "total_periods": s["total_periods"],
            "payoff_due": s["payoff_due"], "payoff_period": s["payoff_period"],
            "planned_remaining": s["planned_remaining"],
            "behind": [{"period": p["period"], "due": p["due"], "confirmed": p["confirmed"], "short": p["short"],
                        "extra": p["extra"]} for p in s["behind"]],
            "schedule": s["periods"], "prepays": s["prepays"], "interest_total": s["interest_total"],
            "next": s["next"], "settled": s["settled"]}


def trend_from(ix: dict) -> date | None:
    """走势从哪天画起：第一次记资产（余额、流水、持仓、买卖、嘉信的净值）那天；贷款早就借了也不往前画，不然那几个月资产是 0。"""
    starts = [day(b["on_date"]) for b in ix["balances"]] + [day(m["on_date"]) for m in ix["moves"]]
    starts += [day(p["on_date"]) for p in [*ix["positions"], *ix["trades"]]] + [day(r["day"]) for r in ix["journal_reads"]]
    return min(starts) if starts else None


def build_trend(ix, loans, market: Market, today: date, now_assets: dict, debt_now: Decimal, base: str = "CNY",
                past: list[dict] | None = None):
    """每月一个点，折本位币：过去按月底（汇率、价格也按月底），这个月按今天，以后资产不动、负债按计划往下还。

    过去的月底只算那天已经开始记的账户（start_day），和「每月」的月底资产、负债、净资产是同一个数（12-05 改的：以前没开始记的
    银行也算，借的钱放进去、从它转出去和还款都加在一个没有底数的余额上，资产多出一大块或者成了负数）。
    记全以前（monthly.full_from）还有没开始记的账户，那几个月的净资产不全；这里照样给，总览页、对话里从 full_from 起用。
    past：入库时算好的过去的月底（ledger.trend_past，和这里现算的一样），给了的不再算。"""
    conv = Converter(market, base)
    first = trend_from(ix)
    trend = list(past) if past is not None else []
    if first and past is None:
        d = first.replace(day=1)
        cur_month = today.replace(day=1)
        while d < cur_month:
            me = month_end(d)
            a = assets_as_of(ix, market, me, base, started_only=True)
            debt = sum((conv(remaining_as_of(x["loan"], x["s"], me), x["loan"]["currency"], me) for x in loans), ZERO)
            trend.append({"month": month_key(d), "assets": a["total"], "debt": debt,
                          "net": a["total"] - debt, "kind": "past"})
            d = add_months(d, 1)
    trend.append({"month": month_key(today), "assets": now_assets["total"], "debt": debt_now,
                  "net": now_assets["total"] - debt_now, "kind": "now"})

    last_due = max((x["s"]["payoff_due"] or (x["s"]["periods"][-1]["due"] if x["s"]["periods"] else today)
                    for x in loans if not x["s"]["settled"]), default=today)
    horizon = max(month_end(last_due), month_end(add_months(today, 12)))
    future = []
    plans = ix["dca_plans"]
    cal = trading_days(ix)
    skipped = {(s["plan_id"], s["due"]) for s in ix["dca_skips"]}
    d = today.replace(day=1)
    while d <= horizon and len(future) < 480:
        me = month_end(d)
        pay = ZERO
        for x in loans:
            for p in x["s"]["periods"]:
                if d <= p["due"] <= me:
                    pay += conv(p["payment"], x["loan"]["currency"], today)
        dca = ZERO
        for plan in plans:
            for due in dca_dues(plan, d, me, cal):
                if (plan["id"], due.isoformat()) not in skipped:
                    dca += conv(D(plan["amount"]), plan["currency"], today)
        debt = sum((conv(projected_remaining(x["loan"], x["s"], me) if me > today
                         else remaining_as_of(x["loan"], x["s"], me), x["loan"]["currency"], today) for x in loans), ZERO)
        future.append({"month": month_key(d), "loan_payments": pay, "dca": dca, "debt_end": debt})
        if d > today:
            trend.append({"month": month_key(d), "assets": now_assets["total"], "debt": debt,
                          "net": now_assets["total"] - debt, "kind": "future"})
        d = add_months(d, 1)
    return trend, future


def build_alerts(today, loans, month_loans, data, moves_out, accounts_out, states: dict,
                 cal: TradingDays | None = None) -> tuple[list[dict], list[dict]]:
    """总览最上面的提醒，分级照 docs/ui.md 第 13 节（12-05 晚上定的）：只有会出事的才上色。
    red：今天要扣、扣款账户按流水算不够；warn：3 天内要扣、扣款账户不够，部分还款没补，在途超时，余额为负，持仓没取到过价格；
    info：等你点一下、记一笔的（一笔贷款好几期没确认，transfers 加的待对账），总览上收成一行「记账待处理」，飞书每天不推
    （带 loan_id 的那条有「批量确认至上月」，照推）。
    不写的：到期还本的预告（贷款页写着）、余额够的到期和待扣款（「本月」表里写着）、放假安排没取到、现金覆盖月数（是指标）。
    「本月」那张表里已经有的部分还款不再写一遍。缺汇率不写（10-25 定的）。
    tab、account_id：页面上点了去哪个页签、打开哪个账户；loan_id：好几期没确认的那笔贷款。
    另外返回扣款不足的几行（funding_short），总览「本月」表按它标那几期。"""
    out = []
    for x in loans:
        loan, s = x["loan"], x["s"]
        listed = {r["period"] for r in month_loans if r["loan_id"] == loan["id"]}
        late = [p for p in s["periods"] if not p["confirmed"] and p["due"] < today]
        if len(late) > 2:  # 刚开始用时一次确认，不一期一行；账本只知道没确认，不知道没还，不说逾期
            out.append({"level": "info", "kind": "unconfirmed", "tab": "loans", "loan_id": loan["id"],  # 飞书的提醒上点了直接按计划确认
                        "text": f"{loan['name']} 第 {late[0]['period']}–{late[-1]['period']} 期待确认"})
        for p in s["periods"]:
            if p["confirmed"] and p["short"] > 0 and p["due"] <= today and p["period"] not in listed:
                out.append({"level": "warn", "kind": "short", "tab": "loans",
                            "text": f"{loan['name']} 第 {p['period']} 期部分还款，未还 {money(p['short'], loan['currency'])}"})
    # 扣款不足：今天到 3 天后要扣的，按扣款账户、货币加起来比按流水算的现金多；今天就要扣的红
    short = funding_short(data, states, today, today + timedelta(days=3), cal)
    for r in short:
        out.append({"level": "red" if r["first"] <= today else "warn", "kind": "funds", "account_id": r["account_id"],
                    "text": f"扣款不足 · {r['name']}{currency_name(r['currency'])} 差 {money(r['gap'], r['currency'])}"})
    # 在途超过 TRANSIT_ALERT_BUSINESS_DAYS 个工作日的，写法照 docs/ui.md 第 8.4 节：「在途超时 · 汇丰港币 → 嘉信 HK$10,000.00」
    names = {a["id"]: a["name"] for a in data["accounts"]}
    for m in moves_out:
        if m["transit_overdue"]:
            out.append({"level": "warn", "kind": "transit", "tab": "moves",
                        "text": f"在途超时 · {names.get(m['from_account'], '外部')} → {names.get(m['to_account'], '外部')} "
                                f"{money(D(m['from_amount']), m['from_currency'])}"})
    # 账户的提醒带上 account_id，页面上点了直接打开那个账户。余额为负一定是漏记、记错；一次价格都没取到的持仓按 0 算进市值
    for a in accounts_out:
        for r in a["rows"]:
            if r["cash_negative"]:
                what = a["cash_word"]
                out.append({"level": "warn", "kind": "negative", "account_id": a["id"],
                            "text": f"{a['name']}{currency_name(r['currency'])}{what}为负"})
        if a["missing_prices"]:
            out.append({"level": "warn", "kind": "price", "account_id": a["id"],
                        "text": f"{a['name']}未取到价格：{'、'.join(a['missing_prices'])}"})
    rank = {"red": 0, "warn": 1, "info": 2}
    return sorted(out, key=lambda a: rank[a["level"]]), short


def funding_short(data: dict, states: dict, today: date, end: date, cal: TradingDays | None = None) -> list[dict]:
    """从今天到 end 那天要扣的：没确认的还款、还没扣的定投（每个交易日扣的按那几天的交易日数），
    按扣款账户、货币加起来，比现在按流水算的现金多的一行（总览的扣款不足、飞书每周核对的「扣款余额不足」）。
    due 是这一行里的哪几期、哪天扣：l{贷款}-{期}、d{定投}-{日期}，每个交易日扣的是 d{定投}（写最早那天）；first 是最早要扣的那天。"""
    need: dict[tuple[int, str], dict] = {}

    def add(aid, cur, label, amount, when, key):
        if aid not in states:
            return
        x = need.setdefault((aid, cur), {"total": ZERO, "items": []})
        x["total"] += amount
        x["items"].append((when, label, amount, key))

    for loan in data["loans"]:
        if not loan["account_id"] or loan.get("settled_on"):
            continue
        pays = [p for p in data["loan_payments"] if p["loan_id"] == loan["id"]]
        for p in loan_schedule(loan, pays, today)["periods"]:
            if not p["confirmed"] and today <= p["due"] <= end:
                add(loan["account_id"], loan["currency"], f"{loan['name']} {p['due']:%m-%d}", p["payment"], p["due"],
                    f"l{loan['id']}-{p['period']}")
    cal = cal or trading_days(data)
    done = {(m["dca_plan_id"], m["dca_due"]) for m in data["moves"] if m.get("dca_plan_id")}
    skipped = {(x["plan_id"], x["due"]) for x in data["dca_skips"]}
    for plan in data["dca_plans"]:
        if not plan["from_account"] or not dca_active(plan, today):
            continue
        dues = [d for d in dca_dues(plan, today, end, cal)
                if (plan["id"], d.isoformat()) not in done and (plan["id"], d.isoformat()) not in skipped]
        if not dues:
            continue
        amount = D(plan["amount"])
        if plan["freq"] == "daily":
            add(plan["from_account"], plan["currency"], f"定投{plan['name']} {len(dues)} 期", amount * len(dues), dues[0],
                f"d{plan['id']}")  # 扣款按期数
        else:
            for d in dues:
                add(plan["from_account"], plan["currency"], f"定投{plan['name']} {d:%m-%d}", amount, d, f"d{plan['id']}-{d.isoformat()}")
    names = {a["id"]: a["name"] for a in data["accounts"]}
    out = []
    for (aid, cur), x in need.items():
        have = cents(states[aid]["cash"].get(cur, ZERO))
        if x["total"] > have:
            items = sorted(x["items"], key=lambda i: i[0])
            out.append({"account_id": aid, "name": names[aid], "currency": cur, "total": cents(x["total"]),
                        "have": have, "gap": cents(x["total"] - have), "first": items[0][0],
                        "items": [(label, cents(amount)) for _, label, amount, _ in items], "due": {k: when for when, *_, k in items}})
    return sorted(out, key=lambda r: (r["account_id"], CURRENCY_RANK.get(r["currency"], 9)))


SYMBOLS = {"CNY": "¥", "USD": "$", "HKD": "HK$", "EUR": "€", "GBP": "£", "JPY": "JP¥", "SGD": "S$", "AUD": "A$", "CAD": "C$",
           "MOP": "MOP$"}


def currency_name(c: str) -> str:
    return CURRENCY_NAMES.get(c, c)


def money(x: Decimal, currency: str) -> str:
    sign = "-" if x < 0 else ""
    sym = SYMBOLS.get(currency, currency + " ")
    return f"{sign}{sym}{abs(cents(x)):,.2f}"


# ---------- 给接口用：Decimal、日期转成 JSON 能放的 ----------

def plain(x):
    if isinstance(x, Decimal):
        return float(x)
    if isinstance(x, (date, datetime)):
        return x.isoformat()
    if isinstance(x, dict):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [plain(v) for v in x]
    return x
