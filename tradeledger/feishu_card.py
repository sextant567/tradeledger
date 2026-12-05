"""飞书上回的卡片（方案第 26 节）：对话的一轮（模型说的那句、草稿、问数）写成一张卡片（JSON 2.0），能存的草稿底下带「存」「不要」按钮；
每天早上的提醒也是一张卡片；休息日另一张「这周的账户」（weekly_card，第 28 节），常用账户按流水算的余额带「都对上了」按钮。
12-05 以前每月 1–7 号推的上个月底的余额（month_end_card）不推了，留着给以前推过的那张点了重画。

- 一轮一张卡片：最上面是模型说的那句；一张草稿一块（是什么，要点用大一号的字，下面一行灰的是日期、汇率、费用），块之间一条分割线；
  几张的标上 ①②③，按钮照着写「存①」，两张以上底下多一行「全存」「都不要」；按钮里带着草稿的编号，点了回到账本的服务
- 问数一块一张表（账本算好的数，和对话页的问数卡片一样）；能画的画成飞书卡片的图（方案第 26 节「问数画什么」）
- 标题栏：有等着存的蓝，都存了绿，都不要了灰，没填好的橙，只有问数的靛蓝；只是说了一句话的没有标题栏
- 飞书的 markdown 不认反斜杠转义：名称、备注、模型说的话里的 markdown 记号换成全角的；表格里的字是纯文本，不用换
- 今天的不写日期，昨天、前天写字；问数按原来的币种列、一种货币一个合计，说了「以人民币展示」才折算（payload 的 converted）；
  「这个月」「今年」不写成起止日期（11-27 晚上在 QQ 上定的，搬过来）
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from . import calc, monthly
from . import tags as account_tags

FREQ = {"monthly": "每月", "weekly": "每周", "biweekly": "每两周", "daily": "每个交易日"}
WEEKDAY = "一二三四五六日"  # date.weekday() 0 是周一
PLAN_WEEKDAY = ["", "周一", "周二", "周三", "周四", "周五", "周六", "周日"]  # 定投计划的 day：1 是周一
DCA_ACTION = {"pause": "暂停", "resume": "恢复", "stop": "停掉", "amount": "改金额"}
MOVE_KINDS = {"deposit": "存入", "withdraw": "取出", "exchange": "换汇", "transfer": "转账", "remit": "跨境汇款"}
# 写汇率时哪种在前，照习惯的写法（和页面上 fmt.ts 的 quoteRank 一样）
QUOTE_ORDER = ["EUR", "GBP", "AUD", "USD", "CAD", "SGD", "HKD", "MOP", "CNY", "JPY"]
KIND_NAMES = {"bank": "银行", "broker": "券商", "futures": "期货", "fund": "基金", "wealth": "理财 / 保险", "other": "账户"}
LOAN_METHODS = {"annuity": "等额本息", "linear": "等额本金", "interest_only": "先息后本"}
RECORD_NAMES = {"move": "流水", "balance": "余额", "trade": "买卖"}
PURPOSES = {"dca": "长期定投", "active": "主动交易", None: "不写"}
COMPONENTS = {"income": "收入", "other_in": "其他进来的", "spend": "花销", "invest": "投资涨跌", "fx": "汇率涨跌", "interest": "利息",
              "costs": "费用"}
SAVE_LABEL = {"review": "开始复盘", "month_accept": "确认"}  # 「存」按钮写什么
MARKS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
MAX_TABLES = 5  # 飞书一张卡片最多 5 张表，再多的写成一行行字
_FULL = str.maketrans({"*": "＊", "_": "＿", "`": "'", "~": "～", "#": "＃", ">": "＞", "<": "＜", "[": "［", "]": "］",
                       "\\": "＼", "&": "＆", "|": "｜"})


class Names:
    """草稿里的账户编号写成名称；today 是北京时间的今天（今年的日期不写年）。"""

    def __init__(self, accounts: list[dict], today: date):
        self.accounts = {a["id"]: a for a in accounts}
        self.today = today

    def account(self, aid) -> str:
        if aid is None:
            return "外面"
        a = self.accounts.get(_int(aid))
        return a["name"] if a else f"账户 {aid}"

    def day(self, d) -> str:
        if not d:
            return "—"
        s = str(d)[:10]
        return s[5:] if s[:4] == str(self.today.year) else s

    def day_week(self, d) -> str:
        if not d:
            return "—"
        try:
            return f"{self.day(d)} 周{WEEKDAY[date.fromisoformat(str(d)[:10]).weekday()]}"
        except ValueError:
            return self.day(d)

    def when(self, d) -> str | None:
        """草稿里是哪天的：今天的不写，昨天、前天写字，别的写日期和星期。"""
        if not d:
            return None
        try:
            ago = (self.today - date.fromisoformat(str(d)[:10])).days
        except ValueError:
            return self.day(d)
        if ago == 0:
            return None
        return {1: "昨天", 2: "前天"}.get(ago) or self.day_week(d)

    def span(self, start, end) -> str:
        """一段日子：这个月、今年这样的不写起止日期。"""
        s, e = str(start or "")[:10], str(end or "")[:10]
        today, first = self.today.isoformat(), self.today.replace(day=1).isoformat()
        month_end = ((self.today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).isoformat()
        if s == first and e in (today, month_end):
            return "这个月"
        if s == f"{self.today.year}-01-01" and e == today:
            return "今年"
        if s == e:
            return self.day(s)
        return f"{self.day(s)} 到 {self.day(e)}"

    def region(self, aid) -> str | None:
        a = self.accounts.get(_int(aid))
        return a["region"] if a else None


def plain(text) -> str:
    """放进 markdown 的名称、备注、模型说的话：markdown 记号换成全角的，不让它变成格式（飞书不认反斜杠转义）。"""
    return str(text).translate(_FULL)


def _dec(x) -> Decimal | None:
    if x is None or x == "":
        return None
    try:
        return Decimal(str(x))
    except InvalidOperation:
        return None


def _int(x) -> int | None:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def amt(x, cur: str, sign: bool = False, minus: bool = False) -> str:
    """¥68,000、$10,000.50：整数的不写 .00。sign 时进来的带 +，minus 时写成出去的（-）。"""
    n = _dec(x)
    if n is None:
        return "—"
    n = -n if minus else n
    text = calc.money(n, cur)
    if text.endswith(".00"):
        text = text[:-3]
    return "+" + text if sign and n > 0 else text


def base_money(x, base: str, sign: bool = False) -> str:
    """折成本位币的数，不带小数（和页面上的一样）。sign 时进来的带 +。"""
    n = _dec(x)
    if n is None:
        return "—"
    return ("-" if n < 0 else "+" if sign and n > 0 else "") + calc.SYMBOLS.get(base, base + " ") + f"{abs(n):,.0f}"


def signed(x, base: str) -> str:
    return base_money(x, base, sign=True)


def pct(x, digits: int = 1) -> str:
    n = _dec(x)
    return "—" if n is None else f"{n:.{digits}f}%"


def qty(x) -> str:
    n = _dec(x)
    return "—" if n is None else f"{n.normalize():,f}"


def deal_rate(r: dict) -> str | None:
    a, b = _dec(r.get("from_amount")), _dec(r.get("to_amount"))
    fc, tc = r.get("from_currency"), r.get("to_currency")
    if fc == tc or not a or not b:
        return None
    rank = lambda c: QUOTE_ORDER.index(c) if c in QUOTE_ORDER else 5.5
    if rank(fc) <= rank(tc):
        return f"1 {calc.currency_name(fc)} = {_rate(b / a)} {calc.currency_name(tc)}"
    return f"1 {calc.currency_name(tc)} = {_rate(a / b)} {calc.currency_name(fc)}"


def _rate(x: Decimal) -> str:
    return f"{x:,.6f}" if abs(x) < Decimal("0.1") else f"{x:,.4f}"


# ---------- 一张草稿：标题、要点、细节 ----------

class View:
    """一张草稿怎么写：title 是什么，main 是要点（一行的写大一号，几行的列出来），detail 放在下面灰的一行，
    warn 是存以前要留意的。这几样是纯文本，放进 markdown 以前再换记号。quote 是照原话写的（日记），一行一段；
    extra 是跟在后面的几行 markdown（AI 复盘的结论、对上的几条），已经换过记号。"""

    def __init__(self, title: str, main: list[str] | None = None, detail: list | None = None, warn: str | None = None,
                 quote: list[str] | None = None, extra: list[str] | None = None):
        self.title, self.main, self.detail, self.warn = title, main or [], [x for x in detail or [] if x], warn
        self.quote, self.extra = quote or [], extra or []

    def line(self) -> str:
        """一句话说完（撤销的那张、存了不要了的回复里用）。"""
        return self.title + (f" {self.main[0]}" if len(self.main) == 1 else "")


def view(d: dict, n: Names, find=lambda _id: None) -> View:
    """和对话页上的草稿卡片（Chat.tsx 的 view）写的是同样的东西，按手机的样子排。find 按编号找这个会话里的别的草稿（撤销用）。"""
    p, i = d.get("payload") or {}, d.get("info") or {}
    kind = d.get("kind")
    named = lambda t: f"{t} · {i['name']}" if i.get("name") else t
    note = lambda x: f"备注：{x}" if x else None
    if kind == "move":
        r = p.get("row") or {}
        k = _move_kind(r, n)
        fx = r.get("from_currency") != r.get("to_currency")
        title = MOVE_KINDS.get(k, "流水") + ("带换汇" if fx and k in ("transfer", "remit", "deposit", "withdraw") else "")
        fa, ta = n.account(r.get("from_account")), n.account(r.get("to_account"))
        famt, tamt = amt(r.get("from_amount"), r.get("from_currency")), amt(r.get("to_amount"), r.get("to_currency"))
        where = None
        if k == "exchange":
            main, where = f"{famt} → {tamt}", fa
        elif k == "deposit":
            main = f"{ta} {amt(r.get('to_amount'), r.get('to_currency'), sign=True)}"
        elif k == "withdraw":
            main = f"{fa} {amt(r.get('from_amount'), r.get('from_currency'), minus=True)}"
        else:
            main = f"{fa} → {ta} {famt}" if not fx and famt == tamt else f"{fa} {famt} → {ta} {tamt}"
        fees = "、".join(f"{f.get('kind') or '其他'} {amt(f.get('amount'), f.get('currency'))}" for f in r.get("fees") or [])
        arrive = (f"{n.day(r['arrived_on'])} 到账" if r.get("arrived_on") else "在路上") if k == "remit" else None
        return View(title, [main], [where, n.when(r.get("on_date")), deal_rate(r), f"费用 {fees}" if fees else None,
                                    arrive, note(r.get("note"))])
    if kind == "income":
        r = p.get("row") or {}
        title = "收入" + (f" · {r['income_name']}" if r.get("income_name") else "")
        return View(title, [f"{n.account(r.get('to_account'))} {amt(r.get('to_amount'), r.get('to_currency'), sign=True)}"],
                    [n.when(r.get("on_date")), note(r.get("note"))])
    if kind == "balances":
        rows = p.get("rows") or []
        return View("填余额", [f"{n.account(r.get('account_id'))} {amt(r.get('amount'), r.get('currency'))}" for r in rows],
                    [f"{n.when(rows[0].get('on_date')) or '今天'}的余额" if rows else None])
    if kind == "pay_loan":
        cur = i.get("currency") or "CNY"
        if not p.get("period"):
            return View(named("还款"))
        same = _dec(p.get("amount")) is not None and _dec(p.get("amount")) == _dec(i.get("planned"))
        main = f"第 {p['period']} 期 {amt(p.get('amount'), cur)}" + ("（按计划）" if same else f"（计划 {amt(i.get('planned'), cur)}）")
        return View(named("还款"), [main],
                    [f"{n.when(p.get('paid_on'))}还的" if n.when(p.get("paid_on")) else None, f"{n.day(i.get('due'))} 应还",
                     f"其中本金 {amt(p['principal'], cur)}" if p.get("principal") is not None else None, note(p.get("note"))])
    if kind == "pay_through":
        cur, periods = i.get("currency") or "CNY", p.get("periods") or []
        if not periods:
            return View(named("还款"))
        which = f"第 {periods[0]['period']} 期" if len(periods) == 1 else f"第 {periods[0]['period']}–{periods[-1]['period']} 期"
        total = sum((_dec(x.get("payment")) or Decimal(0) for x in periods), Decimal(0))
        return View(named("还款"), [f"{which}共 {len(periods)} 期，按计划 {amt(total, cur)}"],
                    [f"到 {n.day(p.get('until'))} 为止应还的", "还款日按应还日记"])
    if kind == "prepay":
        r, cur = p.get("row") or {}, i.get("currency") or "CNY"
        if i.get("payoff"):
            interest = (_dec(r.get("amount")) or 0) - (_dec(r.get("principal")) or 0)
            assumed = i.get("assumed") or []
            warn = (f"第 {'、'.join(map(str, assumed))} 期还没确认，先按已经按计划还了算；存完去「贷款」确认" if assumed
                    else "扣了多少没说，先按剩的本金写；银行连利息一起扣的，去页面上改一下" if interest <= 0 else None)
            return View(named("全部还清"), [f"一共扣了 {amt(r.get('amount'), cur)}"],
                        [n.when(r.get("paid_on")), f"剩的本金 {amt(r.get('principal'), cur)}",
                         f"其中利息 {amt(interest, cur)}" if interest > 0 else None, note(r.get("note"))], warn)
        return View(named("提前还款"), [amt(r.get("amount"), cur)],
                    [n.when(r.get("paid_on")),
                     f"其中本金 {amt(r['principal'], cur)}" if r.get("principal") is not None else None,
                     "之后减少月供" if r.get("recalc") == "reduce" else "之后缩短期限、月供不变", note(r.get("note"))])
    if kind == "dca":
        if not p.get("due"):
            return View(named("定投扣了"))
        return View(named("定投扣了"), [amt(p.get("amount"), i.get("currency") or "CNY")],
                    [f"{n.day(p['due'])} 那一期", f"{n.account(i.get('from_account'))} → {n.account(i.get('account_id'))}"])
    if kind == "dca_skip":
        return View(named("定投没扣"), [n.day_week(p["due"])] if p.get("due") else [])
    if kind == "positions":
        rows, before = p.get("rows") or [], i.get("before") or {}
        main = []
        for r in rows:
            was = before.get(r.get("symbol"))
            text = f"{r.get('symbol')} {'没有' if was is None else qty(was)} → {qty(r.get('quantity'))} 股"
            if r.get("avg_cost") is not None:
                text += f"（平均成本 {qty(r['avg_cost'])}）"
            main.append(text)
        title = "改持仓" + (f" · {n.account(rows[0].get('account_id'))}" if rows else "")
        return View(title, main, [f"{n.when(rows[0].get('on_date'))}的持仓" if rows and n.when(rows[0].get("on_date")) else None])
    if kind == "trade":
        r = p.get("row") or {}
        sell = r.get("side") == "sell"
        title = ("卖了" if sell else "买了") + (f" · {n.account(r.get('account_id'))}" if r.get("account_id") else "")
        shares = f" {qty(r.get('quantity'))} 股" if r.get("quantity") is not None else ""
        money = "" if r.get("amount") is None else f"，{'到手' if sell else '付了'} {amt(r.get('amount'), r.get('currency'))}"
        warn = (f"金额按 {n.day(i['estimate'].get('date'))} 的收盘价估的，照成交记录改一下"
                if r.get("amount") is not None and i.get("estimate") else None)
        return View(title, [f"{r.get('symbol')}{shares}{money}"],
                    [n.when(r.get("on_date")), f"原来 {qty(i['held'])} 股" if i.get("held") is not None else None,
                     note(r.get("note"))], warn)
    if kind == "arrive":
        if not p.get("move_id"):
            return View("汇款到了")
        changed = p.get("to_amount") is not None and _dec(p["to_amount"]) != _dec(i.get("to_amount"))
        got = amt(p["to_amount"] if changed else i.get("to_amount"), i.get("to_currency"))
        fees = "、".join(amt(f.get("amount"), f.get("currency")) for f in p.get("fees") or [])
        return View("汇款到了", [f"{n.account(i.get('to_account'))} {got}"],
                    [f"{n.when(p.get('arrived_on')) or '今天'}到的",
                     f"{n.day(i.get('on_date'))} 从{n.account(i.get('from_account'))}汇出 {amt(i.get('from_amount'), i.get('from_currency'))}",
                     f"原来记的到账 {amt(i.get('to_amount'), i.get('to_currency'))}" if changed else None,
                     f"收款行扣了 {fees}" if fees else None])
    if kind == "dca_change":
        if not p.get("action"):
            return View("定投")
        cur, action = i.get("currency") or "CNY", p["action"]
        main = {"pause": f"从 {n.day_week(p.get('from_date'))} 起不扣",
                "stop": f"从 {n.day_week(p.get('from_date'))} 起不再扣",
                "resume": f"{n.day_week(p.get('from_date'))} 起接着扣",
                "amount": f"每期改成 {amt(p.get('amount'), cur)}，下一次扣起"}.get(action, "")
        detail = [f"原来{_dca_when(i)} {amt(i.get('amount'), cur)}",
                  f"{n.day(i.get('paused_on'))} 起暂停的" if action == "resume" else None]
        warn = "暂停的那几天不补记，也不算没扣" if action == "resume" else None
        return View(named(f"定投{DCA_ACTION.get(action, '')}"), [main] if main else [], detail, warn)
    if kind == "close_account":
        if not p.get("account_id"):
            return View(named("销户"))
        left = "、".join(amt(r.get("value"), r.get("currency")) for r in i.get("left") or [])
        return View(named("销户"), [f"{n.when(p.get('closed_on')) or '今天'}关"], [f"里面还有 {left}" if left else None],
                    "关掉以后这些钱不再算进资产：还在的先转走、记一笔，再关" if left else None)
    if kind == "account_new":
        r = p.get("row") or {}
        what = calc.REGION_NAMES.get(r.get("region"), "") + KIND_NAMES.get(r.get("kind"), "")
        return View("新账户", [r.get("name") or "—"],
                    [i.get("institution"), what or None, f"尾号 {r['last4']}" if r.get("last4") else None, note(r.get("note"))])
    if kind == "account_edit":
        ch, before = p.get("changes") or {}, i.get("before") or {}
        main = []
        if "name" in ch:
            main.append(f"改名 {before.get('name') or ''} → {ch['name']}")
        if "tags" in ch:
            had, now = set(before.get("tags") or []), ch["tags"] or []
            plus = [account_tags.NAMES.get(k, k) for k in now if k not in had]
            minus = [account_tags.NAMES.get(k, k) for k in before.get("tags") or [] if k not in now]
            main.append("；".join(([f"打上「{'」「'.join(plus)}」"] if plus else []) + ([f"去掉「{'」「'.join(minus)}」"] if minus else []))
                        or "标签不变")
        if "last4" in ch:
            main.append(f"尾号改成 {ch['last4']}")
        if "note" in ch:
            main.append(f"备注改成「{ch['note']}」")
        if "purpose" in ch:
            main.append(f"用途改成{PURPOSES.get(ch['purpose'], ch['purpose'])}")
        if "closed_on" in ch:
            main.append("重新打开")
        return View(named("改账户"), main)
    if kind == "loan_new":
        r = p.get("row") or {}
        cur = r.get("currency") or "CNY"
        main = f"{r.get('name') or ''} {amt(r.get('principal'), cur)}，{r.get('months') or '—'} 期，年利率 {r.get('annual_rate_pct') or '—'}%"
        method = LOAN_METHODS.get(r.get("method"), "") + ("" if i.get("method_said") else "（没说，先按这个算）")
        detail = [method, "按天计息" if r.get("interest_basis") == "daily" else None,
                  f"第一期 {n.day(i['first_due'])} 还 {amt(i['first_payment'], cur)}" if i.get("first_payment") is not None else None,
                  f"一共利息 {amt(i['interest_total'], cur)}" if i.get("interest_total") is not None else None,
                  f"{n.day(i['last_due'])} 还完" if i.get("last_due") else None,
                  f"从{n.account(r['account_id'])}扣" if r.get("account_id") else None, note(r.get("note"))]
        return View("新贷款", [main], detail)
    if kind == "plan_new":
        r = p.get("row") or {}
        where = f"{n.account(r['from_account'])} → {n.account(r.get('account_id'))}" if r.get("from_account") else n.account(r.get("account_id"))
        return View(f"新定投 · {r.get('name') or ''}", [f"{_dca_when(r)} {amt(r.get('amount'), r.get('currency') or 'CNY')}"],
                    [where, r["symbol"] if r.get("symbol") and r.get("symbol") != r.get("name") else None,
                     f"{n.when(r.get('start_on'))}起" if n.when(r.get("start_on")) else None,
                     "美股休市那天也不扣" if r.get("skip_us_holidays") else None, note(r.get("note"))])
    if kind == "diary":
        title = "记日记" + (f" · {n.when(p.get('day'))}" if n.when(p.get("day")) else "")
        return View(title, [], ["接在那天的日记后面" if i.get("exists") else None],
                    quote=[x for x in str(p.get("text") or "").splitlines() if x.strip()])
    if kind == "trade_note":
        add = p.get("add") or {}
        main = [f"笔记：{add['note']}" if add.get("note") else None, f"打法：{add['setup']}" if add.get("setup") else None,
                f"犯的错：{'、'.join(add['mistakes'])}" if add.get("mistakes") else None,
                f"情绪：{add['emotion']}" if add.get("emotion") else None,
                f"止损 {qty(add['stop'])}" if add.get("stop") else None, f"目标价 {qty(add['target'])}" if add.get("target") else None]
        when = [f"{n.day(i['entry_date'])} 开" if i.get("entry_date") else None,
                f"{n.day(i['exit_date'])} 平" if i.get("exit_date") else "还拿着" if i.get("label") else None]
        return View(f"交易笔记 · {i.get('label') or i.get('symbol') or ''}", [m for m in main if m], [*when, i.get("account_name")])
    if kind == "review":
        result = d.get("result")
        title = "AI 复盘" + (f" · {i['name']}" if i.get("name") else "")
        span = n.span(p.get("start"), p.get("end")) if p.get("start") else ""
        if result:
            return View(title, [f"{span} 平掉的 {result.get('count') or i.get('count')} 笔"], extra=review_result(result, head=False))
        return View(title, [f"{span} 平掉的 {i.get('count', '—')} 笔"] if p else [],
                    ["点「开始复盘」才把这段交易的代码、盈亏、标签和笔记发给模型"] if p else [])
    if kind in ("record_edit", "record_delete"):
        r = i.get("row") or {}
        label = RECORD_NAMES.get(r.get("what") or ((i.get("candidates") or [{}])[0]).get("what"), "记录")
        title = ("改" if kind == "record_edit" else "删掉") + label
        if not r:
            extra = [f"- {plain(record_line(x, n))}" for x in i.get("candidates") or []]
            if i.get("more"):
                extra.append(f"- 还有 {i['more']} 条")
            return View(title, [], extra=(["对上的："] if extra else []) + extra)
        ch = p.get("changes") or {}
        names = {"on_date": "日期", "from_amount": "付出", "to_amount": "到账", "amount": "金额", "quantity": "股数",
                 "arrived_on": "到账日期", "note": "备注"}
        cur = lambda k: r.get("from_currency") if k == "from_amount" else r.get("to_currency") if k == "to_amount" else r.get("currency")
        show = lambda k, v: amt(v, cur(k)) if k in ("from_amount", "to_amount", "amount") else qty(v) if k == "quantity" \
            else n.day(v) if k in ("on_date", "arrived_on") else str(v or "")
        changes = [f"{names.get(k, k)} {show(k, r.get(k)) if r.get(k) not in (None, '') else '没有'} → {show(k, v)}" for k, v in ch.items()]
        return View(title, [record_line(r, n)] + changes)
    if kind == "month_accept":
        base = i.get("base") or "CNY"
        comps = [f"{COMPONENTS.get(k, k)} {signed(v, base)}" for k, v in (i.get("components") or {}).items()]
        detail = comps + [f"那以后改过 {i['records_total']} 条记录" if i.get("records_total") else None,
                          "那以后导入过交易记录" if i.get("imported") else None]
        return View(f"确认 {_month_name(str(p.get('month') or ''), n)}的账", [f"月底净资产按现在算的变了 {signed(i.get('net_end'), base)}"],
                    detail)
    if kind == "undo":
        t = find(p.get("draft_id")) if p.get("draft_id") is not None else None
        if t is None:
            return View("撤销")
        v = view(t, n, find)
        return View("撤销", [v.line()], v.detail)
    return View("看不懂的一张")


def _move_kind(r: dict, n: Names) -> str:
    fa, ta = r.get("from_account"), r.get("to_account")
    if fa is None:
        return "deposit"
    if ta is None:
        return "withdraw"
    if fa == ta:
        return "exchange"
    return "remit" if n.region(fa) != n.region(ta) else "transfer"


def record_line(r: dict, n: Names) -> str:
    """以前记的一条（改、删的那一条，对上的几条）写成一行纯文本。"""
    what = r.get("what")
    if what == "balance":
        return f"{n.day(r.get('on_date'))} {n.account(r.get('account_id'))} 余额 {amt(r.get('amount'), r.get('currency'))}"
    if what == "trade":
        side = "卖了" if r.get("side") == "sell" else "买了"
        return (f"{n.day(r.get('on_date'))} {n.account(r.get('account_id'))} {side} {r.get('symbol') or ''} "
                f"{qty(r.get('quantity'))} 股 {amt(r.get('amount'), r.get('currency'))}")
    fa, ta = n.account(r.get("from_account")), n.account(r.get("to_account"))
    famt, tamt = amt(r.get("from_amount"), r.get("from_currency")), amt(r.get("to_amount"), r.get("to_currency"))
    if r.get("income_name"):
        return f"{n.day(r.get('on_date'))} {r['income_name']} {ta} {amt(r.get('to_amount'), r.get('to_currency'), sign=True)}"
    if r.get("from_account") is None:
        return f"{n.day(r.get('on_date'))} 存入 {ta} {amt(r.get('to_amount'), r.get('to_currency'), sign=True)}"
    if r.get("to_account") is None:
        return f"{n.day(r.get('on_date'))} 取出 {fa} {amt(r.get('from_amount'), r.get('from_currency'), minus=True)}"
    if r.get("from_account") == r.get("to_account"):
        return f"{n.day(r.get('on_date'))} 换汇 {fa} {famt} → {tamt}"
    return f"{n.day(r.get('on_date'))} {fa} {famt} → {ta} {tamt}"


def _month_name(month: str, n: Names) -> str:
    if len(month) < 7:
        return month
    return f"{int(month[5:7])} 月" if month[:4] == str(n.today.year) else f"{month[:4]} 年 {int(month[5:7])} 月"


def review_result(r: dict, head: bool = True) -> list[str]:
    """AI 复盘的结论（数是代码算的，模型只解读）：一句话、问题、下一段可以试的；完整的在交易页。几行 markdown，记号换过了。"""
    out = ["✅ 复盘好了"] if head else []
    if r.get("headline"):
        out.append(f"**{plain(r['headline'])}**")
    if r.get("summary"):
        out.append(plain(r["summary"]))
    for title, items in (("问题", r.get("problems")), ("做得好的", r.get("went_well")), ("下一段可以试的", r.get("rules"))):
        if items:
            out += [f"{title}：", *(f"- {plain(x)}" for x in items)]
    out.append("完整的在「交易」页签的复盘里")
    return out


def _dca_when(i: dict) -> str:
    """定投什么时候扣：每月 8 号、每周三、每两周的周三、每个交易日。"""
    freq = i.get("freq")
    if freq == "monthly":
        return f"每月 {i.get('day')} 号"
    if freq == "daily":
        return FREQ["daily"]
    day = _int(i.get("day"))
    if day is None or not 1 <= day <= 7:
        return FREQ.get(freq, "")
    return f"每周{PLAN_WEEKDAY[day][1:]}" if freq == "weekly" else f"{FREQ.get(freq, '')}的{PLAN_WEEKDAY[day]}"


# ---------- 卡片的零件 ----------

def md(text: str, size: str | None = None, grey: bool = False) -> dict:
    """一段 markdown；text 里的名称要先 plain 过。size：heading 大一号，notation 小一号。"""
    out = {"tag": "markdown", "content": f"<font color='grey'>{text}</font>" if grey else text}
    if size:
        out["text_size"] = size
    return out


HR = {"tag": "hr"}


def buttons(items: list[tuple[str, str, list[int], str]]) -> dict:
    """一排按钮：（字，save 或 drop，草稿编号，primary 或 default）。点了回到账本的服务，带着 act 和 ids。"""
    return _button_row([(label, {"act": act, "ids": ids}, kind) for label, act, ids, kind in items])


def _button_row(items: list[tuple[str, dict, str]]) -> dict:
    """一排按钮：（字，点了带回账本的服务的 value，primary 或 default）。"""
    return {"tag": "column_set", "flex_mode": "flow", "horizontal_spacing": "8px",
            "columns": [{"tag": "column", "width": "auto", "elements": [
                {"tag": "button", "type": kind, "text": {"tag": "plain_text", "content": label},
                 "behaviors": [{"type": "callback", "value": value}]}]}
                for label, value, kind in items]}


def card(elements: list[dict], title: str | None = None, color: str = "blue", subtitle: str | None = None) -> dict:
    """一张卡片（JSON 2.0）。update_multi：按钮点了以后卡片换成新的，所有看得到的人都看到新的（只有你）。"""
    out = {"schema": "2.0", "config": {"update_multi": True}, "body": {"elements": elements or [md("（没有要说的）")]}}
    if title:
        out["header"] = {"title": {"tag": "plain_text", "content": title}, "template": color}
        if subtitle:
            out["header"]["subtitle"] = {"tag": "plain_text", "content": subtitle}
    return out


def text_card(text: str) -> dict:
    """只有一句话（没认出来、出错、新对话）：没有标题栏。"""
    return card([md(plain(text))])


class _Tables:
    """一张卡片里用了几张表、几张图：表超过飞书的上限，后面的写成一行行字；图超过 5 张的不画，用表。"""

    def __init__(self):
        self.used = 0
        self.charts = 0

    def table(self, columns: list[tuple[str, str, str]], rows: list[list[str]]) -> list[dict]:
        """columns：（名字，表头，left 或 right）；rows 里是写好的字。一整列都是空的不要（飞书把空的格子写成「--」）。"""
        if not rows:
            return []
        if self.used >= MAX_TABLES:
            return [md("\n".join("- " + " · ".join(plain(x) for x in r if x) for r in rows))]
        self.used += 1
        keep = [k for k in range(len(columns)) if any(r[k] for r in rows)] or [0]
        columns, rows = [columns[k] for k in keep], [[r[k] for k in keep] for r in rows]
        return [{"tag": "table", "page_size": 10, "row_height": "low",
                 "header_style": {"text_align": "left", "background_style": "grey", "text_color": "grey", "bold": True},
                 "columns": [{"name": k, "display_name": label, "data_type": "text", "horizontal_align": align}
                             for k, label, align in columns],
                 "rows": [{k: x for (k, _, _), x in zip(columns, r)} for r in rows]}]

    def room(self) -> bool:
        """还能再画一张图。"""
        return self.charts < MAX_CHARTS

    def chart(self, spec: dict, height: int, caption: str | None = None) -> list[dict]:
        """一张图（先看过 room）；caption 是图上面一行灰的小字，说画的是什么。"""
        self.charts += 1
        out = [md(plain(caption), size="notation", grey=True)] if caption else []
        return out + [{"tag": "chart", "chart_spec": spec, "height": f"{height}px"}]


# ---------- 图：飞书卡片的图表组件（VChart 的 spec） ----------
# 飞书的图不跑 JS：条后面的字、点上去看到的字都在这里写好放进数据（text），spec 里用 VChart 的模板「{text}」引用；
# 轴上的数用模板加单位（万、%）。分涨跌的颜色写死（和页面上的 --up-soft、--down-soft 一样），别的跟飞书的主题（深色浅色都对）。

UP, DOWN = "#69bf95", "#d15b58"
MAX_CHARTS = 5  # 飞书建议一张卡片最多放 5 张图
ROW_H = 30  # 横条一行多高（px）
LINE_H = 200


def _num(x) -> float:
    n = _dec(x)
    return float(n) if n is not None else 0.0


def _signs(spec: dict) -> dict:
    """按正负上色：进来的、涨的绿，出去的、跌的红（一类一种颜色，叠起来画，同一个位置只有一条）。"""
    return {**spec, "seriesField": "dir", "stack": True, "legends": {"visible": False},
            "color": {"type": "ordinal", "domain": ["up", "down"], "range": [UP, DOWN]}}


def hbar(items: list[tuple[str, object, str]], signed: bool = False, full: float | None = None) -> tuple[dict, int]:
    """横条，一行一条：名字在左边，写好的字在条后面；items：（名字，数，字），从上往下按给的顺序。
    signed 的按正负上色，零在中间；full 是进度条（已还多少）：条从 0 到 full，底下一道灰的底。返回（spec，多高）。"""
    values = [{"name": name, "value": round(_num(v), 2), "text": text, "dir": "up" if _num(v) >= 0 else "down"}
              for name, v, text in items]
    hi, lo = max([0.0] + [v["value"] for v in values]), min([0.0] + [v["value"] for v in values])
    room = ((hi - lo) or 1) * 0.6  # 条后面要写字：有条的那头留出地方
    lo, hi = (0, full) if full else (lo - room if lo < 0 else 0, hi + room if hi > 0 else 0)
    spec = {"type": "bar", "direction": "horizontal", "data": [{"id": "bars", "values": values}],
            "xField": "value", "yField": "name", "barMaxWidth": 18,
            "axes": [{"orient": "left", "type": "band", "domainLine": {"visible": False}, "tick": {"visible": False}},
                     {"orient": "bottom", "type": "linear", "visible": False, "nice": False, "zero": True, "min": lo, "max": hi}],
            "label": {"visible": True, "position": "outside", "formatter": "{text}"},
            "tooltip": {"visible": False}}
    if full:
        spec["barBackground"] = {"visible": True}
    return (_signs(spec) if signed else spec), ROW_H * len(values) + 40  # 40：图上下留的空


def vbar(items: list[tuple[str, object, str]], key: str) -> dict:
    """竖的柱子按正负上色（每天的盈亏）：items：（横轴上的字，数，点上去看到的字）；key 是点上去那一行前面写的。"""
    values = [{"x": x, "value": round(_num(v), 2), "text": text, "dir": "up" if _num(v) >= 0 else "down"} for x, v, text in items]
    tip = [{"key": key, "valueFormatter": "{text}"}]
    return _signs({"type": "bar", "data": [{"id": "bars", "values": values}], "xField": "x", "yField": "value",
                   "axes": [{"orient": "bottom", "type": "band", "tick": {"visible": False}}, {"orient": "left", "type": "linear"}],
                   "tooltip": {"mark": {"content": tip}, "dimension": {"content": tip}}})


def vbars(values: list[dict], axis: str, stack: bool) -> dict:
    """几组柱子按月、按天一起比：values 里每根（x 横轴上的字、value 数、s 哪一组、text 点上去看到的字）。
    stack 的叠起来（正的往上、负的往下，几块加起来是一个数），不然并排；底下写哪组是哪组，颜色跟飞书的主题。"""
    tip = [{"keyFormatter": "{s}", "valueFormatter": "{text}"}]
    return {"type": "bar", "data": [{"id": "bars", "values": values}], "xField": "x" if stack else ["x", "s"],
            "yField": "value", "seriesField": "s", "stack": stack,
            "axes": [{"orient": "bottom", "type": "band", "tick": {"visible": False}},
                     {"orient": "left", "type": "linear", "label": {"formatter": axis}}],
            "legends": {"visible": True, "orient": "bottom"},
            "tooltip": {"mark": {"content": tip}, "dimension": {"content": tip}}}


def progress(items: list[tuple[str, float, str]]) -> tuple[dict, int]:
    """进度条，一行一条：items：（名字，做了百分之几，点上去看到的字），条后面写百分之几，底下一道灰的底。返回（spec，多高）。"""
    spec, height = hbar([(name, x, pct(x, 0)) for name, x, _ in items], full=100)
    for v, (_, _, tip) in zip(spec["data"][0]["values"], items):
        v["tip"] = tip
    spec["tooltip"] = {"visible": True, "mark": {"content": [{"key": "{name}", "value": "{tip}"}]}}
    return spec, height


def lines(values: list[dict], axis: str, area: bool = False) -> dict:
    """几条线：values 里每个点（x 横轴上的字、y 数、s 哪条线、text 点上去看到的字）；axis 是纵轴的写法，比如「{label}%」。
    纵轴不从 0 起（汇率、收益率挤在一小段里）；不止一条线的底下写哪条是哪条。"""
    names = list(dict.fromkeys(v["s"] for v in values))
    tip = [{"keyFormatter": "{s}", "valueFormatter": "{text}"}]
    return {"type": "area" if area else "line", "data": [{"id": "lines", "values": values}],
            "xField": "x", "yField": "y", "seriesField": "s", "point": {"visible": False},
            "axes": [{"orient": "bottom", "type": "band", "tick": {"visible": False}},
                     {"orient": "left", "type": "linear", "zero": False, "label": {"formatter": axis}}],
            "legends": {"visible": len(names) > 1, "orient": "bottom"},
            "tooltip": {"mark": {"content": tip}, "dimension": {"content": tip}}}


def _month_short(month: str, n: Names) -> str:
    """横轴上的月份：今年的写「3月」，以前的写「25-12」。"""
    month = str(month)
    if len(month) < 7:
        return month
    return f"{int(month[5:7])}月" if month[:4] == str(n.today.year) else f"{month[2:4]}-{month[5:7]}"


# ---------- 一张草稿：几块元素 ----------

STATUS = {"saved": "✅ 已存", "dropped": "不要了"}
STATUS_KIND = {"month_accept": "✅ 确认了"}


def draft(d: dict, n: Names, find=lambda _id: None, mark: str = "", can: bool = False) -> list[dict]:
    """一张草稿一块：「**① 换汇**  ✅ 已存」，要点大一号，下面一行灰的日期、汇率、费用；有问题、要留意的另起一行；
    能存的底下「存①」「不要①」。"""
    v = view(d, n, find)
    status = d.get("status")
    tag = "" if d.get("result") else STATUS_KIND.get(d.get("kind"), STATUS["saved"]) if status == "saved" else STATUS.get(status, "")
    out = [md(f"**{mark}{plain(v.title)}**" + (f"　{tag}" if tag else ""))]
    if len(v.main) == 1:
        out.append(md(f"**{plain(v.main[0])}**", size="heading"))
    elif v.main:
        out.append(md("\n".join(f"- {plain(m)}" for m in v.main)))
    if v.quote:  # 照原话写的（日记）
        out.append(md("\n".join(plain(x) for x in v.quote), grey=True))
    if v.detail:
        out.append(md(plain(" · ".join(v.detail)), size="notation", grey=True))
    if v.extra:  # AI 复盘的结论、对上的几条
        out.append(md("\n".join(v.extra)))
    if d.get("problems"):
        out.append(md("⚠️ 没填成：" + "；".join(plain(x) for x in d["problems"])))
    elif v.warn and d.get("status") == "pending":
        out.append(md(f"⚠️ {plain(v.warn)}"))
    if can:
        m = mark.strip()
        out.append(buttons([(f"{SAVE_LABEL.get(d['kind'], '存')}{m}", "save", [d["id"]], "primary"),
                            (f"不要{m}", "drop", [d["id"]], "default")]))
    return out


# ---------- 问数：一张表 ----------

def answer(d: dict, n: Names, t: _Tables) -> tuple[str, list[dict]]:
    """问数的一张：（标题，几块元素）。账本算好的数，和对话页上的问数卡片一样。"""
    p, base = d.get("payload") or {}, (d.get("info") or {}).get("base") or "CNY"
    if d.get("problems"):
        return "没算成", [md("⚠️ 没算成：" + "；".join(plain(x) for x in d["problems"]))]
    fn = ANSWERS.get(p.get("topic"))
    title, out = fn(p, n, base, t) if fn else ("看不懂", [md("看不懂问的是什么")])
    missing = p.get("missing") or []
    if missing:
        out.append(md(f"⚠️ 缺{'、'.join(calc.currency_name(c) for c in missing)}的汇率，折成{calc.currency_name(base)}的数不全"))
    return title, out


def total(p: dict, by: str, based: str, base: str) -> str:
    """合计：说了以哪种货币展示的折成它；没说的一种货币一个（¥12,000 · $3,000）。"""
    if p.get("converted") or not p.get(by):
        return base_money(p.get(based), base)
    return " · ".join(amt(v, c) for c, v in p[by].items())


def _loans(p: dict, n: Names, base: str, t: _Tables):
    rows = p.get("rows") or []
    if not rows:
        return "贷款", [md("没有没还完的贷款")]
    out = t.table([("name", "贷款", "left"), ("left", "还欠", "right"), ("next", "下一期", "left"), ("done", "已还", "right")],
                  [[r["name"], amt(r["remaining"], r["currency"]),
                    f"{n.day(r['next']['due'])} {amt(r['next']['payment'], r['currency'])}" if r.get("next") else "还清了",
                    f"{r['done']}/{r['periods']} 期"] for r in rows])
    if len(rows) > 1:
        out.append(md(f"一共还欠 **{total(p, 'totals', 'total_base', base)}**"))
    paid = [(r["name"], 100 * (1 - _num(r["remaining"]) / _num(r["principal"]))) for r in rows if _num(r.get("principal")) > 0]
    if paid and t.room():
        spec, height = hbar([(name, x, f"已还 {pct(x, 0)}") for name, x in paid], full=100)
        out += t.chart(spec, height, "本金已还多少")
    return "贷款还欠多少", out


def _upcoming(p: dict, n: Names, base: str, t: _Tables):
    items = p.get("items") or []
    title = f"{n.span(p.get('from'), p.get('to'))}要还、要扣的"
    if not items:
        return title, [md("这几天没有要还的贷款、要扣的定投")]
    rows = []
    for r in items:
        if r["kind"] == "dca_daily":
            rows.append([f"{n.day(r['due'])}–{n.day(r['last'])}", f"{r['name']} 每个交易日", amt(r["amount"], r["currency"]),
                         f"扣了 {r['done_days']}/{r['days']} 天"])
            continue
        status = (("还了" if r["kind"] == "loan" else "扣了") if r["done"]
                  else "还没确认" if str(r["due"]) < n.today.isoformat() else "")
        rows.append([n.day(r["due"]), f"{r['name']}{'还款' if r['kind'] == 'loan' else '定投'}", amt(r["amount"], r["currency"]), status])
    out = t.table([("day", "日子", "left"), ("what", "什么", "left"), ("amount", "多少", "right"), ("status", "状态", "left")], rows)
    out.append(md(f"一共 {total(p, 'totals', 'total_base', base)}，还没还、没扣的 **{total(p, 'lefts', 'left_base', base)}**"))
    return title, out


def _transit(p: dict, n: Names, base: str, t: _Tables):
    rows = p.get("rows") or []
    if not rows:
        return "在路上的汇款", [md("没有，都到了")]
    out = t.table([("day", "汇出", "left"), ("where", "从哪到哪", "left"), ("amount", "多少", "right")],
                  [[n.day(r["on_date"]) + ("（超过 5 个工作日）" if r.get("transit_overdue") else ""),
                    f"{n.account(r['from_account'])} → {n.account(r['to_account'])}", amt(r["from_amount"], r["from_currency"])]
                   for r in rows])
    if len(rows) > 1:
        out.append(md(f"一共 **{total(p, 'totals', 'total_base', base)}**"))
    return "在路上的汇款", out


def _accounts(p: dict, n: Names, base: str, t: _Tables):
    """账户有多少：按原来的币种列，一种货币一个合计；说了以哪种货币展示的才写净资产、每个账户折成多少。归档、中转的账本那边就没列。"""
    rows, top, converted = p.get("rows") or [], p.get("top"), p.get("converted")
    if not top:  # 点名问的一个账户
        title = f"{rows[0]['name']}现在有多少" if len(rows) == 1 else "账户现在有多少"
        out = []
    elif converted:
        transit = f"（含在路上的 {base_money(top['in_transit'], base)}）" if _dec(top.get("in_transit")) else ""
        title = f"净资产 {base_money(top['net_worth'], base)}"
        out = [md(f"资产 {base_money(top['assets'], base)}{transit} · 负债 {base_money(top['debt'], base)}", grey=True)]
    else:
        title, out = "账户现在有多少", []
    if not rows:
        return title, out + [md("这个账户里没有钱" if not top else "一个有钱的账户都没有")]
    if len(rows) > 1 and t.room():
        # 一个账户一条，长短按折成本位币的比；条后面写原来的币种（说了以哪种货币展示的写折成它的）
        items = [(r["name"], r["value_base"],
                  base_money(r["value_base"], base) if converted
                  else "、".join(amt(x["value"], x["currency"]) for x in r["rows"]) or "没有钱") for r in rows]
        spec, height = hbar(items)
        out += t.chart(spec, height)
    else:
        table = []
        for r in rows:
            money = "、".join(amt(x["value"], x["currency"]) for x in r["rows"]) or "没有钱"
            other = converted and any(x["currency"] != base for x in r["rows"]) and _dec(r.get("value_base"))
            table.append([r["name"], money, base_money(r["value_base"], base) if other else ""])
        columns = [("name", "账户", "left"), ("money", "有多少", "right")]
        if converted:
            columns.append(("base", f"折{calc.currency_name(base)}", "right"))
        else:
            table = [r[:2] for r in table]
        out += t.table(columns, table)
    if top and not converted and len(rows) > 1 and p.get("totals"):
        out.append(md(f"合计 **{total(p, 'totals', 'total_base', base)}**"))
    trend = p.get("trend") or []
    if top and len(trend) > 1 and t.room():
        values = [{"x": _month_short(r["month"], n), "y": round(_num(r["net"]) / 10000, 2), "s": "净资产",
                   "text": base_money(r["net"], base)} for r in trend]
        sym = calc.SYMBOLS.get(base, base + " ")
        out += t.chart(lines(values, sym + "{label}万", area=True), LINE_H,
                       f"近 {len(trend)} 个月的净资产" + ("" if converted else f"（折成{calc.currency_name(base)}）"))
    return title, out


def _month(p: dict, n: Names, base: str, t: _Tables):
    c = p.get("components") or {}
    get = lambda k: _dec(c.get(k)) or Decimal(0)
    name = _month_name(str(p.get("month") or ""), n)
    items = p.get("income_items") or []
    parts = [("收入", get("income"), base_money(get("income"), base))]
    if get("other_in"):
        parts.append(("其他进来的", get("other_in"), base_money(get("other_in"), base)))
    parts += [("花销", -get("spend"), base_money(-get("spend"), base)), ("投资涨跌", get("invest"), signed(get("invest"), base)),
              ("汇率涨跌", get("fx"), signed(get("fx"), base)),
              ("利息和费用", get("interest") + get("costs"), signed(get("interest") + get("costs"), base))]
    income = "、".join(i["name"] for i in items)
    title = f"{name}的账" + (f"（到 {n.day(p.get('to'))}）" if p.get("partial") else "")
    out = [md(f"净资产 **{signed(p.get('change'), base)}**，{'现在' if p.get('partial') else '月底'} "
              f"{base_money(p.get('net_end'), base)}")]
    if t.room():  # 进来的绿、出去的红，零在中间
        spec, height = hbar(parts, signed=True)
        out += t.chart(spec, height)
        if income:
            out.append(md(f"收入：{plain(income)}", size="notation", grey=True))
    else:
        out += t.table([("what", "哪样", "left"), ("amount", "多少", "right"), ("note", "说明", "left")],
                       [[what, text, income if what == "收入" else ""] for what, _, text in parts])
    return title, out


def usd(x, sign: bool = False) -> str:
    """交易日志的金额：美元，不带分（和交易页一样）。"""
    v = _dec(x)
    if v is None:
        return "—"
    text = f"${abs(v):,.0f}"
    return f"-{text}" if v < 0 and round(v) != 0 else f"+{text}" if sign and round(v) > 0 else text


def _ratio(x) -> str:
    if x == "inf":
        return "∞"
    v = _dec(x)
    return "—" if v is None else f"{v:.2f}"


def _trades(p: dict, n: Names, base: str, t: _Tables):
    span = n.span(p.get("from"), p.get("to")) + (f"，只看 {p['symbol']}" if p.get("symbol") else "")
    out = []
    for r in p.get("rows") or []:
        if out:
            out.append(HR)
        if r.get("empty"):
            out.append(md(f"**{plain(r['name'])}** 还没有交易日志，先在「设置」页签导入"))
            continue
        if not r.get("count"):
            out.append(md(f"**{plain(r['name'])}** {plain(span)}没有平掉的交易" + (f"，还拿着 {r['open']} 笔" if r.get("open") else "")))
            continue
        out.append(md(f"**{plain(r['name'])}** {plain(span)}平了 {r['count']} 笔，净盈亏 **{usd(r.get('net'), sign=True)}**"))
        rows = [["胜率", pct(r.get("win_rate")), f"赚 {r['wins']} 笔、亏 {r['losses']} 笔"],
                ["盈亏比", _ratio(r.get("payoff")), f"利润因子 {_ratio(r.get('profit_factor'))}"]]
        for label, x in (("最大的一笔赚", r.get("largest_win")), ("最大的一笔亏", r.get("largest_loss"))):
            if x:
                rows.append([label, usd(x["pnl"], sign=True), f"{x['label']}（{n.day(x['exit_date'])}）"])
        if _dec(r.get("fees")):
            rows.append(["手续费", usd(r["fees"]), ""])
        if r.get("open"):
            rows.append(["还拿着", f"{r['open']} 笔", ""])
        out += t.table([("what", "看什么", "left"), ("value", "多少", "right"), ("note", "说明", "left")], rows)
        days = r.get("days") or []
        if len(days) > 1 and t.room():
            out += _pnl_bars(days, n, t)
    return "交易", out


def _pnl_bars(days: list[dict], n: Names, t: _Tables) -> list[dict]:
    """每天平仓的盈亏柱子；超过 60 天的按周加起来（一周记在那周一）。"""
    if len(days) <= 60:
        items = [(n.day(d["day"]), d["pnl"], usd(d["pnl"], sign=True)) for d in days]
        return t.chart(vbar(items, "那天平仓的盈亏"), 180, "每天平仓的盈亏（美元）")
    weeks: dict[date, Decimal] = {}
    for d in days:
        day = date.fromisoformat(str(d["day"])[:10])
        monday = day - timedelta(days=day.weekday())
        weeks[monday] = weeks.get(monday, Decimal(0)) + (_dec(d["pnl"]) or Decimal(0))
    items = [(n.day(w), v, usd(v, sign=True)) for w, v in sorted(weeks.items())]
    return t.chart(vbar(items, "那周平仓的盈亏"), 180, "每周平仓的盈亏（美元，按周一写）")


def _invest(p: dict, n: Names, base: str, t: _Tables):
    bench = p.get("bench")
    rows = [[r["label"], signed(r.get("gain"), base), pct(r.get("return_pct")),
             pct(r["bench_return_pct"]) if bench and r.get("bench_return_pct") is not None else "",
             pct(r.get("max_drawdown"))] for r in p.get("rows") or []]
    out = t.table([("span", "哪段", "left"), ("gain", "涨跌", "right"), ("ret", "收益率", "right"),
                   ("bench", bench or "基准", "right"), ("dd", "最大回撤", "right")], rows)
    series = p.get("series") or []
    if len(series) > 1 and t.room():
        # 第一个点是这段开始的时候（从 0% 起），横轴上写成前一个月
        x = lambda k, s: _month_short(calc.month_key(calc.add_months(date.fromisoformat(s["month"] + "-01"), -1)) if k == 0
                                      else s["month"], n)
        values = [{"x": x(k, s), "y": round(_num(s["ret"]), 2), "s": "收益率", "text": pct(s["ret"])} for k, s in enumerate(series)]
        values += [{"x": x(k, s), "y": round(_num(s["bench"]), 2), "s": bench, "text": pct(s["bench"])}
                   for k, s in enumerate(series) if bench and s.get("bench") is not None]
        label = (p.get("rows") or [{}])[-1].get("label") or ""
        out += t.chart(lines(values, "{label}%"), LINE_H, f"{label}的收益率" + (f"和{bench}" if values[-1]["s"] == bench else ""))
    return "投资收益", out


def _moves(p: dict, n: Names, base: str, t: _Tables):
    from .chat import MOVE_TOPICS
    kind = MOVE_TOPICS.get(p.get("kind") or "", "")
    who = n.account(p["account"]) if p.get("account") else ""
    title = f"{n.span(p.get('from'), p.get('to'))}{who}的{kind}流水"
    rows = p.get("rows") or []
    if not rows:
        return title, [md("这段日子没有" + (kind or "流水"))]
    table = []
    for r in rows:
        fa, ta = n.account(r.get("from_account")), n.account(r.get("to_account"))
        famt, tamt = amt(r.get("from_amount"), r.get("from_currency")), amt(r.get("to_amount"), r.get("to_currency"))
        k = r["kind"]
        if k == "income":
            what, money = f"{r.get('income_name') or '收入'} → {ta}", amt(r.get("to_amount"), r.get("to_currency"), sign=True)
        elif k == "deposit":
            what, money = f"存入 {ta}", amt(r.get("to_amount"), r.get("to_currency"), sign=True)
        elif k == "withdraw":
            what, money = f"取出 {fa}", amt(r.get("from_amount"), r.get("from_currency"), minus=True)
        elif k == "exchange":
            what, money = f"换汇 {fa}", f"{famt} → {tamt}"
        else:
            name = "定投" if k == "dca" else MOVE_KINDS.get(k, k)
            what, money = f"{name} {fa} → {ta}", famt if famt == tamt else f"{famt} → {tamt}"
        table.append([n.day(r["on_date"]), what + ("（在路上）" if r.get("in_transit") else ""), money])
    out = t.table([("day", "日子", "left"), ("what", "什么", "left"), ("amount", "多少", "right")], table)
    if p.get("more"):
        out.append(md(f"还有 {p['more']} 条，去流水页签看", grey=True))
    return title, out


def _rates(p: dict, n: Names, base: str, t: _Tables):
    rows = []
    for r in p.get("rows") or []:
        name = calc.currency_name(r["currency"])
        if r.get("rate") is None:
            rows.append([f"1 {name}", "还没取到", ""])
            continue
        # 取到的是好几天以前的才写哪天的（周末、放假没有新的不用说）
        old = r.get("date") and (date.fromisoformat(str(p.get("on_date"))[:10]) - date.fromisoformat(str(r["date"])[:10])).days > 3
        rows.append([f"1 {name}", f"{_rate(_dec(r['rate']))} 人民币", f"{n.day(r['date'])} 的，好几天没取到新的了" if old else ""])
    now = str(p.get("on_date"))[:10] == n.today.isoformat()
    out = t.table([("cur", "货币", "left"), ("rate", "合", "right"), ("note", "说明", "left")], rows)
    for r in p.get("rows") or []:
        history = r.get("history") or []
        if len(history) > 1 and t.room():
            name = calc.currency_name(r["currency"])
            values = [{"x": n.day(h["date"]), "y": round(_num(h["rate"]), 6), "s": f"1 {name}",
                       "text": f"{_rate(_dec(h['rate']))} 人民币"} for h in history]
            out += t.chart(lines(values, "{label}"), 180, f"1 {name}合多少人民币，近 3 个月")
    return f"{'现在' if now else n.day(p.get('on_date'))}的汇率", out


# ---------- 模型排的卡片（对话里的 show）：照它排的画，数照单位写；对不上看过的账本数的标「模型算的」 ----------

CALC_MARK = "※"


def fmt_value(v: dict) -> str:
    """{value, unit} 写成字：币种 ¥12,000（整数不写 .00），%、股照模型写的位数；找不到出处的后面带 ※。"""
    n = _dec(v.get("value"))
    if n is None:
        return "—"
    unit = v.get("unit") or ""
    if unit in calc.CURRENCY_NAMES:
        text = amt(n, unit)
    elif unit == "%":
        text = f"{n:,}%"
    elif unit == "股":
        text = f"{qty(n)} 股"
    else:
        text = f"{n:,}"
    return text + (f" {CALC_MARK}" if v.get("ok") is False else "")


def shown(d: dict, n: Names, t: _Tables) -> tuple[str, list[dict]]:
    """模型排的一张卡片：（标题，几块元素）。图超过 5 张的写成表（_Tables 管）。"""
    from .chat import _number_cells
    p = d.get("payload") or {}
    if d.get("problems"):
        return "卡片没画成", [md("⚠️ " + "；".join(plain(x) for x in d["problems"]))]
    out: list[dict] = []
    for b in p.get("blocks") or []:
        kind, title = b.get("type"), b.get("title") or None
        if kind == "text":
            out.append(md(plain(b["text"])))
        elif kind == "table":
            if title:
                out.append(md(f"**{plain(title)}**"))
            numeric = [any("value" in r[k] for r in b["rows"]) for k in range(len(b["columns"]))]
            columns = [(f"c{k}", col, "right" if numeric[k] else "left") for k, col in enumerate(b["columns"])]
            out += t.table(columns, [[fmt_value(c) if "value" in c else c.get("text", "") for c in r] for r in b["rows"]])
        elif kind == "column" and b.get("series") is not None:
            unit = b.get("unit") or ""
            values = [{"x": pt["x"], "value": round(_num(pt["y"].get("value")), 4), "s": s["name"] or title or "",
                       "text": fmt_value(pt["y"])} for s in b["series"] for pt in s["points"]]
            if t.room():
                out += t.chart(vbars(values, _axis(unit), bool(b.get("stack"))), LINE_H, title)
            else:
                out += t.table([("x", title or "", "left"), ("s", "", "left"), ("y", "", "right")],
                               [[v["x"], v["s"], v["text"]] for v in values])
        elif kind == "progress":
            items = [(i["label"], 100 * _num(i["value"].get("value")) / _num(i["total"].get("value"))
                      if _num(i["total"].get("value")) > 0 else 0.0, f"{fmt_value(i['value'])} / {fmt_value(i['total'])}")
                     for i in b["items"]]
            if t.room():
                spec, height = progress(items)
                out += t.chart(spec, height, title)
            else:
                out += t.table([("label", title or "", "left"), ("value", "", "right"), ("pct", "", "right")],
                               [[name, tip, pct(x, 0)] for name, x, tip in items])
        elif kind in ("bar", "column"):
            items = [(i["label"], i["value"].get("value"), fmt_value(i["value"])) for i in b["items"]]
            if not t.room():
                out += t.table([("label", title or "", "left"), ("value", "", "right")], [[x, s] for x, _, s in items])
            elif kind == "bar":
                spec, height = hbar(items, signed=any(_num(v) < 0 for _, v, _ in items))
                out += t.chart(spec, height, title)
            else:
                out += t.chart(vbar(items, title or ""), 180, title)
        elif kind == "line":
            unit = b.get("unit") or ""
            values = [{"x": pt["x"], "y": round(_num(pt["y"].get("value")), 4), "s": s["name"] or title or "", "text": fmt_value(pt["y"])}
                      for s in b["series"] for pt in s["points"]]
            if t.room():
                out += t.chart(lines(values, _axis(unit)), LINE_H, title)
            else:
                out += t.table([("x", title or "", "left"), ("s", "", "left"), ("y", "", "right")],
                               [[v["x"], v["s"], v["text"]] for v in values])
    if any(c.get("ok") is False for c in _number_cells(p)):
        out.append(md(f"{CALC_MARK} 是模型自己算的，这一句看过的账本数里没有这个数", size="notation", grey=True))
    return p.get("title") or "账本里的数", out


def _axis(unit: str) -> str:
    """纵轴上的数怎么写：% 的写「12%」，币种的前面带符号。"""
    return "{label}%" if unit == "%" else calc.SYMBOLS.get(unit, "") + "{label}"


ANSWERS = {"loans": _loans, "upcoming": _upcoming, "transit": _transit, "accounts": _accounts, "month": _month,
           "trades": _trades, "invest": _invest, "moves": _moves, "rates": _rates}


# ---------- 一轮对话 → 一张卡片 ----------

def savable(drafts: list[dict]) -> list[dict]:
    """能直接存的：还没存、没问题、不是问数、看数、模型排的卡片的。"""
    from .chat import NO_SAVE
    return [d for d in drafts if d["kind"] not in NO_SAVE and d["status"] == "pending" and not d.get("problems")]


def turn(message: dict, n: Names, find=lambda _id: None) -> dict:
    """对话的一轮（模型那条消息和它的草稿）写成一张卡片。能存的草稿有几张时标上 ①②③，按钮照着写。
    存了、不要了以后按库里现在的样子再调一次，换掉原来那张。模型看过的数不画，最底下一行灰的写看了哪几块。"""
    from .chat import LOOKS
    looked = [LOOKS.get(d["payload"].get("what"), (None, "账本"))[1] for d in message.get("drafts") or []
              if d["kind"] == "look" and not d.get("problems")]
    drafts = [d for d in message.get("drafts") or [] if d["kind"] != "look"]
    can = savable(drafts)
    marks = {d["id"]: (MARKS[k] if k < len(MARKS) else f"({k + 1})") + " " for k, d in enumerate(can)} if len(can) > 1 else {}
    tables, elements, answer_titles = _Tables(), [], []
    if (message.get("content") or "").strip():
        elements.append(md(plain(message["content"].strip())))
    for d in drafts:
        if elements:
            elements.append(HR)
        if d["kind"] in ("answer", "card"):
            title, parts = (answer if d["kind"] == "answer" else shown)(d, n, tables)
            answer_titles.append(title)
            elements += [md(f"**{plain(title)}**")] + parts
        else:
            elements += draft(d, n, find, marks.get(d["id"], ""), d in can)
    if len(can) > 1:
        ids = [d["id"] for d in can]
        elements.append(HR)
        elements.append(buttons([("全存", "save", ids, "primary"), ("都不要", "drop", ids, "default")]))
    if looked:
        elements.append(md("看了账本里的：" + "、".join(dict.fromkeys(looked)), size="notation", grey=True))
    title, color = _header(drafts, can, answer_titles)
    if title and len(answer_titles) == 1 and len(drafts) == 1:  # 只问了一样：标题栏写它，底下不再写一遍
        elements = [e for e in elements if e != md(f"**{plain(answer_titles[0])}**")]
    return card(elements or [md("（模型什么都没说）")], title, color)


def _header(drafts: list[dict], can: list[dict], answer_titles: list[str]) -> tuple[str | None, str]:
    records = [d for d in drafts if d["kind"] not in ("answer", "card")]
    if can:
        return ("草稿 · 等你存" if len(can) == 1 else f"{len(can)} 张草稿 · 等你存"), "blue"
    if any(d.get("problems") and d["status"] == "pending" for d in records):
        return "草稿没填好", "orange"
    if records:
        if any(d["status"] == "saved" for d in records):
            return "存好了", "green"
        return "不要了", "grey"
    if answer_titles:
        return (answer_titles[0] if len(answer_titles) == 1 else "账本算的数"), "indigo"
    return None, "blue"


# ---------- 每天的提醒 ----------

LEVEL = {"red": "🔴", "warn": "🟠", "info": "🔵"}


REMIND = "remind"
DONE_LABEL = {"loan": "已还", "dca": "已扣", "through": "到上个月都按计划还了"}


def reminders(today: date, due: list[dict], alerts: list[dict]) -> dict:
    """每天早上一张：今天要还要扣、过了日期还没确认的（「这个月」那张表里的），和总览最上面的提醒。都是账本算好的字。
    带 act 的一行后面一个按钮（「已还」「已扣」「到上个月都按计划还了」），点了和网页上点一样按计划记；
    done 的是办了的（点了、网页上点了、对话里说了），打勾、没有按钮。day 是推的那天：点了以后照推的这张重画。"""
    n = Names([], today)
    elements = []
    if due:
        elements.append(md("**要还、要扣的**"))
        for r in due:
            late = "（过了还没确认）" if str(r["due"]) < today.isoformat() and not r.get("done") else ""
            elements.append(_remind_line(f"{plain(n.day(r['due']))} {plain(r['text'])}{late}", r, today))
    if alerts:
        if elements:
            elements.append(HR)
        for a in alerts:
            elements.append(_remind_line(f"{LEVEL.get(a.get('level'), '🔵')} {plain(a['text'])}", a, today))
    todo = [x for x in [*due, *alerts] if x.get("act") and not x.get("done")]
    if todo:
        elements.append(md("按计划还了、扣了的点一下；金额、日子和计划不一样的，在这里直接说一句", size="notation", grey=True))
    red = any(a.get("level") == "red" and not a.get("done") for a in alerts) or \
        any(str(r["due"]) < today.isoformat() and not r.get("done") for r in due)
    left = todo or [x for x in [*due, *alerts] if not x.get("act") and not x.get("done")]
    return card(elements, f"今天的提醒 · {n.day_week(today)}", "red" if red else "orange" if left else "green")


def _remind_line(text: str, item: dict, today: date) -> dict:
    """提醒的一行：办了的前面打勾、字是灰的；能点的后面一个按钮，带着推的那天和点了做什么。"""
    act = item.get("act")
    if item.get("done"):
        return md(f"✅ <font color='grey'>{text}</font>")
    if not act:
        return md(text)
    button = {"tag": "button", "type": "primary" if act["k"] != "through" else "default", "size": "small",
              "text": {"tag": "plain_text", "content": DONE_LABEL[act["k"]]},
              "behaviors": [{"type": "callback", "value": {"act": REMIND, "day": today.isoformat(), "do": act}}]}
    return {"tag": "column_set", "flex_mode": "none", "horizontal_spacing": "8px",
            "columns": [{"tag": "column", "width": "weighted", "weight": 1, "vertical_align": "center", "elements": [md(text)]},
                        {"tag": "column", "width": "auto", "vertical_align": "center", "elements": [button]}]}


MONTH_END_OK = "month_end_ok"
_DONE = {"saved": "✅ 记了", "filled": "填过了，没再记", "gone": "不用对了（归档、中转或者销户了）"}


IMPORT = "import"


def file_ask(name: str, accounts: list[dict], value: dict) -> dict:
    """飞书上收到一个交易记录的文件（feishu.Bot.ask_file）：不认是哪家的，问是哪个账户的，能导入的账户一个一个按钮
    （pipeline.journal_accounts）；还不能导入的（AMP）写在底下。value 是按钮带回去的消息编号、文件的 key、文件名。"""
    can = [a for a in accounts if a["can_import"]]
    note = "点了照网页「设置」里「导入交易记录」那样导入：去掉账号存下，已经有的成交跳过，导完重算交易日志"
    if cannot := [a for a in accounts if not a["can_import"]]:
        note += f"；{'、'.join(plain(a['name']) for a in cannot)}的导出还不能导入"
    return card([md(f"收到 {plain(name)}，是哪个账户的交易记录？"), md(note, size="notation", grey=True),
                 _button_row([(a["name"] if a["broker"] in a["name"] else f"{a['name']}（{a['broker']}）",
                               {"act": IMPORT, "account": a["id"], **value}, "default") for a in can])],
                "导进哪个账户", "blue")


def thinking(done: list[str], doing: str, seconds: int) -> dict:
    """一句话还没回好（feishu.Progress）：做完的几步灰的、打勾，这会儿在做的一行，后面灰的写走了几秒；回好了换成回答。
    没有标题栏（只说了一句话的回答也没有，换的时候不跳）。"""
    lines = [f"<font color='grey'>✓ {plain(x)}</font>" for x in done]
    lines.append(f"⏳ {plain(doing)}…" + (f"　<font color='grey'>{seconds} 秒</font>" if seconds >= 1 else ""))
    return card([md("\n".join(lines))])


def file_busy(name: str, account: str) -> dict:
    """点了账户、后台在导入：按钮拿掉，免得点两次。"""
    return card([md(f"{plain(name)} 在导入{plain(account)}，好了换掉这张")], "在导入", "blue")


def file_done(name: str, account: str, got: dict | None = None, error: str | None = None, rebuilding: bool = False) -> dict:
    """导完了（got 是 pipeline.add_file 回的）或者没导成（error）；写法照网页「导入交易记录」。"""
    if error:
        return card([md(f"{plain(name)} 没导进{plain(account)}：{plain(error)}")], "没导入", "orange")
    lines = [f"{plain(name)}：" + (f"{got['executions']} 笔成交、{got['cash_flows']} 条资金流水，新增 {got['added']} 笔、"
                                   f"{got['flows_added']} 条" if got["new"] else "传过了")]
    lines += [f"⚠️ {plain(w)}" for w in (got.get("warnings") or [])[:3]]
    elements = [md("\n".join(lines))]
    if rebuilding:
        elements.append(md("在重算交易日志，算完到网页「交易」页签看；导错了到网页「设置」里「导入交易记录」删掉这份",
                           size="notation", grey=True))
    return card(elements, f"导进了{account}", "green")


def month_end_card(me: date, rows: list[dict]) -> dict:
    """以前每月 1–7 号推的「11 月底的余额对一下」（12-05 起不推了，换成每周的 weekly_card）：推过的那几张点了照旧记成月底。
    「都对上了」把还等着对的按卡片上的数记成月底的余额（feishu.Bot.month_end_ok），点了按记了没有重画这张。
    row 的 status：没有的还等着对；saved 记了，filled 之前填过了，gone 不用对了；changed 是按流水算的变了、没记，
    写着新的数（was 是卡片上原来的），还等着对。"""
    lines = []
    for r in rows:
        what = plain(r["name"]) + (f"的{r['cash_word']}（不含股票）" if r.get("cash_word") else "")
        st = r.get("status")
        line = f"- {what} {amt(r['amount'], r['currency'])}" if st != "gone" else f"- {what}"
        if st in _DONE:
            line += f" · {_DONE[st]}"
        elif st == "changed":
            line += f" · ⚠️ 按流水算的变了（刚才是 {amt(r['was'], r['currency'])}），没记，再对一下"
        lines.append(line)
    waiting = [r for r in rows if r.get("status") in (None, "changed")]
    elements = [md("\n".join(lines))]
    if waiting:
        elements.append(md(f"账本按流水算的 {me:%m-%d} 晚上的数，跟 App 里的对一下。对不上的先在这里说一句「{plain(waiting[0]['name'])} "
                           f"{me.month} 月底是……」或者到网页的「每月」里填，剩下的点「都对上了」，按上面的数记成 {me:%m-%d} 的余额",
                           size="notation", grey=True))
        value = {"act": MONTH_END_OK, "month_end": me.isoformat(),
                 "rows": [[r["account_id"], r["currency"], str(r["amount"])] for r in waiting]}
        elements.append(_button_row([("都对上了", value, "primary")]))
        return card(elements, f"{me.month} 月底的余额对一下", "blue")
    elements.append(md(f"记成了 {me:%m-%d} 的余额，要改到网页的「每月」里改", size="notation", grey=True))
    return card(elements, f"{me.month} 月底的余额 · 对完了", "green")


# ---------- 每周维护账户（第 28 节） ----------

WEEK_OK = "week_ok"
_WEEK_DONE = {"saved": "✅ 记了", "filled": "✅ 填过了", "gone": "不用对了（不是常用的了，或者销户了）"}


def weekly_card(spec: dict, parts: dict, status: dict | None = None) -> dict:
    """休息日推的「这周的账户」（weekly.collect 算好的几块）：嘉信导到哪天了；常用账户按流水算的现金，跟 App 里的对一下，
    「都对上了」按卡片上的数记成点的那天的余额（feishu.Bot.week_ok）；下周要扣的不够的；中转账户剩着钱的；还没销户的。
    spec 是这张管哪几块、按哪几天算（weekly.spec_for），rows 是推的时候列了哪几行（重画时这几行填了的打勾）；
    status 是点了「都对上了」以后每行怎样（{(账户, 货币): {"status": saved / changed / gone, "was": 卡片上原来的}}）。"""
    status = status or {}
    today = date.fromisoformat(spec["day"])
    n = Names([], today)
    elements: list[dict] = []
    s = parts.get("schwab")
    if s:
        if s["done"]:
            line = f"✅ {plain(s['name'])}导入到 {n.day_week(s['through'] or s['target'])} 了"
        else:
            got = f"导入到 {n.day_week(s['through'])}" if s["through"] else "还没导入过"
            line = (f"{plain(s['name'])}{got}，到 {n.day_week(s['target'])} 收盘的还没导：嘉信的网站上导出交易历史（JSON），"
                    f"直接发给账房")
        elements += [md(f"**{plain(s['name'])}**"), md(line)]
    shown = {(a, c) for a, c in spec.get("rows") or []}
    rows = [r for r in parts.get("rows") or [] if not r["filled"] or (r["account_id"], r["currency"]) in shown
            or (r["account_id"], r["currency"]) in status]
    waiting = []
    if rows:
        lines = []
        for r in rows:
            what = plain(r["name"]) + (f"的{r['cash_word']}（不含股票）" if r.get("cash_word") else "")
            st = status.get((r["account_id"], r["currency"]), {})
            line = f"- {what} {amt(r['amount'], r['currency'])}"
            if st.get("status") == "changed":
                line += f" · ⚠️ 按流水算的变了（刚才是 {amt(st['was'], r['currency'])}），没记，再对一下"
                waiting.append(r)
            elif st.get("status") in _WEEK_DONE:
                line += f" · {_WEEK_DONE[st['status']]}"
            elif r["filled"]:
                line += f" · {_WEEK_DONE['filled']}"
            else:
                waiting.append(r)
            lines.append(line)
        if elements:
            elements.append(HR)
        elements += [md("**常用账户的余额**"), md("\n".join(lines))]
        if waiting:
            elements.append(md(f"账本按流水算的现在的数，跟 App 里的对一下。对不上的先在这里说一句「{plain(waiting[0]['name'])}是……」"
                               f"或者到网页上填，剩下的点「都对上了」，按上面的数记成点的那天的余额", size="notation", grey=True))
            value = {"act": WEEK_OK, "spec": spec,
                     "rows": [[r["account_id"], r["currency"], str(r["amount"])] for r in waiting]}
            elements.append(_button_row([("都对上了", value, "primary")]))
    end = spec.get("cn", {}).get("end")
    if parts.get("short"):
        lines = []
        for r in parts["short"]:
            items = "、".join(f"{plain(label)} {amt(v, r['currency'])}" for label, v in r["items"])
            lines.append(f"- {plain(r['name'])}到 {n.day_week(end)} 要扣 {amt(r['total'], r['currency'])}（{items}），"
                         f"按流水算有 {amt(r['have'], r['currency'])}，差 {amt(r['gap'], r['currency'])}")
        if elements:
            elements.append(HR)
        elements += [md("**要扣的不够**"), md("\n".join(lines))]
    if parts.get("transit"):
        lines = [f"- {plain(r['name'])} {amt(r['amount'], r['currency'])}"
                 + (f"（{n.day(r['since'])} 以后没动）" if r["since"] else "") for r in parts["transit"]]
        if elements:
            elements.append(HR)
        elements += [md("**中转账户剩着钱**"), md("\n".join(lines)),
                     md("多半是漏记了一笔转出；就是放着的，填一下余额", size="notation", grey=True)]
    if parts.get("to_close"):
        names = "、".join(plain(r["name"]) + (f"（剩 {'、'.join(amt(v, c) for c, v in r['left'])}）" if r["left"] else "")
                         for r in parts["to_close"])
        elements.append(md(f"还没销户：{names}；销了在网页上填销户日期", size="notation", grey=True))
    pending = bool((s and not s["done"]) or waiting)
    color = "orange" if pending else "blue" if parts.get("short") or parts.get("transit") else "green"
    title = f"这周的账户 · {n.day_week(today)}" + ("，今天最后一遍" if spec.get("last") and pending else "")
    return card(elements, title, color)
