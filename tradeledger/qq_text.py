"""QQ 上回的字（方案第 25 节）：对话的一轮（模型说的那句、草稿、问数）写成一条 markdown，能存的草稿底下带「存」「不要」按钮。

手机上一屏窄（11-27 你试了说读着费劲，改成这样）：
- 一张草稿一行要点：加粗的是什么，后面是钱从哪到哪、多少；日期、汇率、费用这些放在下面一行灰的引用里
- 几张草稿的标上 ①②③，按钮照着写「存①」；不写草稿的编号（按钮里带着，点了发过来的是「存 12」）
- 问数一条一行，不用表格；金额是整数的不写 .00
- QQ 不认 HTML，也不认反斜杠转义：名称里的 markdown 记号换成全角的
- 金额连符号用反引号括起来（行内代码）：一段里有两个 $ 时（「HK$10,323、$456」）QQ 把中间当成公式，两个 $ 都不显示了
  （11-27 你看到的）；先换成全角的 ＄，你说太宽，改成括起来试。名称、模型说的话里的 $ 照旧换成全角的
11-27 晚上又改了：今天的不写日期（昨天、前天写字）；问数不写「几号填的」「交易日志到哪天」；按原来的币种列、一种货币一个合计，
说了「以人民币展示」才折算（payload 的 converted）；「这个月」「今年」不写成起止日期
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from . import calc

FREQ = {"monthly": "每月", "weekly": "每周", "biweekly": "每两周", "daily": "每个交易日"}
WEEKDAY = "一二三四五六日"  # date.weekday() 0 是周一
PLAN_WEEKDAY = ["", "周一", "周二", "周三", "周四", "周五", "周六", "周日"]  # 定投计划的 day：1 是周一
DCA_ACTION = {"pause": "暂停", "resume": "恢复", "stop": "停掉", "amount": "改金额"}
MOVE_KINDS = {"deposit": "存入", "withdraw": "取出", "exchange": "换汇", "transfer": "转账", "remit": "跨境汇款"}
KIND_NAMES = {"bank": "银行", "broker": "券商", "futures": "期货", "fund": "基金", "wealth": "理财 / 保险", "other": "账户"}
LOAN_METHODS = {"annuity": "等额本息", "linear": "等额本金", "interest_only": "先息后本"}
RECORD_NAMES = {"move": "流水", "balance": "余额", "trade": "买卖"}
PURPOSES = {"dca": "长期定投", "active": "主动交易", None: "不写"}
COMPONENTS = {"income": "收入", "other_in": "其他进来的", "spend": "花销", "invest": "投资涨跌", "fx": "汇率涨跌", "interest": "利息",
              "costs": "费用"}
SAVE_LABEL = {"review": "开始复盘", "month_accept": "确认"}  # 一张草稿时「存」按钮写什么
# 写汇率时哪种在前，照习惯的写法（和页面上 fmt.ts 的 quoteRank 一样）
QUOTE_ORDER = ["EUR", "GBP", "AUD", "USD", "CAD", "SGD", "HKD", "MOP", "CNY", "JPY"]
MAX_ROWS = 4  # 一条回复里最多给几张草稿各一行「存」「不要」，再多的只有「全存」「都不要」
MARKS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
_FULL = str.maketrans({"*": "＊", "_": "＿", "`": "'", "|": "｜", "#": "＃", ">": "＞", "[": "［", "]": "］", "\\": "＼", "$": "＄"})


class Names:
    """草稿里的账户编号写成名称；today 是北京时间的今天（今年的日期不写年）。"""

    def __init__(self, accounts: list[dict], today: date):
        self.accounts = {a["id"]: a for a in accounts}
        self.today = today

    def account(self, aid) -> str:
        if aid is None:
            return "外面"
        a = self.accounts.get(_int(aid))
        return plain(a["name"]) if a else f"账户 {aid}"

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
    """名称、备注、模型说的话：markdown 的记号换成全角的，不让它变成格式（QQ 不认反斜杠转义）。"""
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


def code(text: str) -> str:
    """一个金额连符号、正负号括成行内代码：括起来的 $ 不算公式的记号。"""
    return f"`{text}`"


def no_code(text: str) -> str:
    """回成平常的字（不是 markdown）时去掉金额外面的反引号；名称、模型说的话里的反引号 plain 已经换掉了。"""
    return text.replace("`", "")


def amt(x, cur: str, sign: bool = False, minus: bool = False) -> str:
    """`¥68,000`、`$10,000.50`：整数的不写 .00。sign 时进来的带 +，minus 时写成出去的（-）。"""
    n = _dec(x)
    if n is None:
        return "—"
    n = -n if minus else n
    text = calc.money(n, cur)
    if text.endswith(".00"):
        text = text[:-3]
    return code("+" + text if sign and n > 0 else text)


def base_money(x, base: str, sign: bool = False) -> str:
    """折成本位币的数，不带小数（和页面上的一样）。sign 时进来的带 +。"""
    n = _dec(x)
    if n is None:
        return "—"
    return code(("-" if n < 0 else "+" if sign and n > 0 else "") + calc.SYMBOLS.get(base, base + " ") + f"{abs(n):,.0f}")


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
    """一张草稿怎么写：title 是什么（加粗），main 是要点（一行的跟在标题后面，几行的列在下面），detail 放在下面灰的引用里，
    warn 是存以前要留意的。"""

    def __init__(self, title: str, main: list[str] | None = None, detail: list | None = None, warn: str | None = None,
                 quote: list[str] | None = None, extra: list[str] | None = None):
        self.title, self.main, self.detail, self.warn = title, main or [], [x for x in detail or [] if x], warn
        self.quote = quote or []  # 照原话写的（日记）：一行一行放在引用里
        self.extra = extra or []  # 跟在后面的几行（AI 复盘的结论、对上的几条）

    def line(self) -> str:
        """一句话说完（撤销的那张、存了不要了的回复里用）。"""
        return self.title + (f" {self.main[0]}" if len(self.main) == 1 else "")


def view(d: dict, n: Names, find=lambda _id: None) -> View:
    """和对话页上的草稿卡片（Chat.tsx 的 view）写的是同样的东西，按手机的样子排。find 按编号找这个会话里的别的草稿（撤销用）。"""
    p, i = d.get("payload") or {}, d.get("info") or {}
    kind = d.get("kind")
    named = lambda t: f"{t} · {plain(i['name'])}" if i.get("name") else t
    note = lambda x: f"备注：{plain(x)}" if x else None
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
        fees = "、".join(f"{plain(f.get('kind') or '其他')} {amt(f.get('amount'), f.get('currency'))}" for f in r.get("fees") or [])
        arrive = (f"{n.day(r['arrived_on'])} 到账" if r.get("arrived_on") else "在路上") if k == "remit" else None
        return View(title, [main], [where, n.when(r.get("on_date")), deal_rate(r), f"费用 {fees}" if fees else None,
                                    arrive, note(r.get("note"))])
    if kind == "income":
        r = p.get("row") or {}
        title = "收入" + (f" · {plain(r['income_name'])}" if r.get("income_name") else "")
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
            text = f"{plain(r.get('symbol'))} {'没有' if was is None else qty(was)} → {qty(r.get('quantity'))} 股"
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
        return View(title, [f"{plain(r.get('symbol'))}{shares}{money}"],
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
        return View("新账户", [plain(r.get("name") or "—")],
                    [plain(i["institution"]) if i.get("institution") else None, what or None,
                     f"尾号 {plain(r['last4'])}" if r.get("last4") else None, note(r.get("note"))])
    if kind == "account_edit":
        ch, before = p.get("changes") or {}, i.get("before") or {}
        main = []
        if "name" in ch:
            main.append(f"改名 {plain(before.get('name') or '')} → {plain(ch['name'])}")
        if "tucked" in ch:
            main.append("收起来（问数时不列，照样算进资产）" if ch["tucked"] else "放回来")
        if "last4" in ch:
            main.append(f"尾号改成 {plain(ch['last4'])}")
        if "note" in ch:
            main.append(f"备注改成「{plain(ch['note'])}」")
        if "purpose" in ch:
            main.append(f"用途改成{PURPOSES.get(ch['purpose'], ch['purpose'])}")
        if "closed_on" in ch:
            main.append("重新打开")
        return View(named("改账户"), main)
    if kind == "loan_new":
        r = p.get("row") or {}
        cur = r.get("currency") or "CNY"
        main = f"{plain(r.get('name') or '')} {amt(r.get('principal'), cur)}，{r.get('months') or '—'} 期，年利率 {r.get('annual_rate_pct') or '—'}%"
        method = LOAN_METHODS.get(r.get("method"), "") + ("" if i.get("method_said") else "（没说，先按这个算）")
        detail = [method, "按天计息" if r.get("interest_basis") == "daily" else None,
                  f"第一期 {n.day(i['first_due'])} 还 {amt(i['first_payment'], cur)}" if i.get("first_payment") is not None else None,
                  f"一共利息 {amt(i['interest_total'], cur)}" if i.get("interest_total") is not None else None,
                  f"{n.day(i['last_due'])} 还完" if i.get("last_due") else None,
                  f"从{n.account(r['account_id'])}扣" if r.get("account_id") else None, note(r.get("note"))]
        return View("新贷款", [main], detail)
    if kind == "plan_new":
        r = p.get("row") or {}
        when = _dca_when(r)
        where = f"{n.account(r['from_account'])} → {n.account(r.get('account_id'))}" if r.get("from_account") else n.account(r.get("account_id"))
        return View(f"新定投 · {plain(r.get('name') or '')}", [f"{when} {amt(r.get('amount'), r.get('currency') or 'CNY')}"],
                    [where, plain(r["symbol"]) if r.get("symbol") and r.get("symbol") != r.get("name") else None,
                     f"{n.when(r.get('start_on'))}起" if n.when(r.get("start_on")) else None,
                     "美股休市那天也不扣" if r.get("skip_us_holidays") else None, note(r.get("note"))])
    if kind == "diary":
        title = "记日记" + (f" · {n.when(p.get('day'))}" if n.when(p.get("day")) else "")
        return View(title, [], ["接在那天的日记后面" if i.get("exists") else None],
                    quote=[plain(x) for x in str(p.get("text") or "").splitlines() if x.strip()])
    if kind == "trade_note":
        add = p.get("add") or {}
        main = [f"笔记：{plain(add['note'])}" if add.get("note") else None, f"打法：{plain(add['setup'])}" if add.get("setup") else None,
                f"犯的错：{'、'.join(plain(m) for m in add['mistakes'])}" if add.get("mistakes") else None,
                f"情绪：{plain(add['emotion'])}" if add.get("emotion") else None,
                f"止损 {qty(add['stop'])}" if add.get("stop") else None, f"目标价 {qty(add['target'])}" if add.get("target") else None]
        when = [f"{n.day(i['entry_date'])} 开" if i.get("entry_date") else None,
                f"{n.day(i['exit_date'])} 平" if i.get("exit_date") else "还拿着" if i.get("label") else None]
        return View(f"交易笔记 · {plain(i.get('label') or i.get('symbol') or '')}", [m for m in main if m],
                    [*when, plain(i["account_name"]) if i.get("account_name") else None])
    if kind == "review":
        result = d.get("result")
        title = "AI 复盘" + (f" · {plain(i['name'])}" if i.get("name") else "")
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
            extra = [f"- {record_line(x, n)}" for x in i.get("candidates") or []]
            if i.get("more"):
                extra.append(f"- 还有 {i['more']} 条")
            return View(title, [], extra=(["对上的："] if extra else []) + extra)
        ch = p.get("changes") or {}
        names = {"on_date": "日期", "from_amount": "付出", "to_amount": "到账", "amount": "金额", "quantity": "股数",
                 "arrived_on": "到账日期", "note": "备注"}
        cur = lambda k: r.get("from_currency") if k == "from_amount" else r.get("to_currency") if k == "to_amount" else r.get("currency")
        show = lambda k, v: amt(v, cur(k)) if k in ("from_amount", "to_amount", "amount") else qty(v) if k == "quantity" \
            else n.day(v) if k in ("on_date", "arrived_on") else plain(v or "")
        changes = [f"{names.get(k, k)} {show(k, r.get(k)) if r.get(k) not in (None, '') else '没有'} → {show(k, v)}" for k, v in ch.items()]
        return View(title, [record_line(r, n)] + changes)
    if kind == "month_accept":
        base = i.get("base") or "CNY"
        month = str(p.get("month") or "")
        comps = [f"{COMPONENTS.get(k, k)} {signed(v, base)}" for k, v in (i.get("components") or {}).items()]
        detail = comps + [f"那以后改过 {i['records_total']} 条记录" if i.get("records_total") else None,
                          "那以后导入过交易记录" if i.get("imported") else None]
        return View(f"确认 {_month_name(month, n)}的账", [f"月底净资产按现在算的变了 {signed(i.get('net_end'), base)}"], detail)
    if kind == "undo":
        t = find(p.get("draft_id")) if p.get("draft_id") is not None else None
        if t is None:
            return View("撤销")
        v = view(t, n, find)
        return View("撤销", [v.line()], v.detail)
    return View("看不懂的一张")


def record_line(r: dict, n: Names) -> str:
    """以前记的一条（改、删的那一条，对上的几条）写成一行。"""
    what = r.get("what")
    if what == "balance":
        return f"{n.day(r.get('on_date'))} {n.account(r.get('account_id'))} 余额 {amt(r.get('amount'), r.get('currency'))}"
    if what == "trade":
        side = "卖了" if r.get("side") == "sell" else "买了"
        return (f"{n.day(r.get('on_date'))} {n.account(r.get('account_id'))} {side} {plain(r.get('symbol') or '')} "
                f"{qty(r.get('quantity'))} 股 {amt(r.get('amount'), r.get('currency'))}")
    fa, ta = n.account(r.get("from_account")), n.account(r.get("to_account"))
    famt, tamt = amt(r.get("from_amount"), r.get("from_currency")), amt(r.get("to_amount"), r.get("to_currency"))
    if r.get("income_name"):
        return f"{n.day(r.get('on_date'))} {plain(r['income_name'])} {ta} {amt(r.get('to_amount'), r.get('to_currency'), sign=True)}"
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
    """AI 复盘的结论（数是代码算的，模型只解读）：一句话、问题、下一段可以试的；完整的在交易页。"""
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


def _move_kind(r: dict, n: Names) -> str:
    fa, ta = r.get("from_account"), r.get("to_account")
    if fa is None:
        return "deposit"
    if ta is None:
        return "withdraw"
    if fa == ta:
        return "exchange"
    return "remit" if n.region(fa) != n.region(ta) else "transfer"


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


STATUS = {"saved": "✅ 已经存了", "dropped": "不要了"}
STATUS_KIND = {"month_accept": "✅ 确认了"}


def draft(d: dict, n: Names, find=lambda _id: None, mark: str = "") -> list[str]:
    """一张草稿的几行 markdown：「**① 换汇** `¥68,000` → `$10,000`」，下一行灰的引用是日期、汇率这些；有问题、要留意的另起一段。"""
    v = view(d, n, find)
    head = f"**{mark}{v.title}**"
    out = [f"{head} {v.main[0]}" if len(v.main) == 1 else head]
    if len(v.main) > 1:
        out += [f"- {m}" for m in v.main]
    if v.detail:
        out.append("> " + " · ".join(v.detail))
    if v.quote:
        out += [""] + [f"> {x}" for x in v.quote]
    tail = list(v.extra)
    if d.get("problems"):
        tail.append("⚠️ 没填成：" + "；".join(plain(x) for x in d["problems"]))
    elif v.warn and d.get("status") == "pending":
        tail.append(f"⚠️ {v.warn}")
    if d.get("status") in STATUS and not d.get("result"):
        tail.append(STATUS_KIND.get(d.get("kind"), STATUS[d["status"]]) if d.get("status") == "saved" else STATUS[d["status"]])
    return blocks(out + tail)


def blocks(lines: list[str]) -> list[str]:
    """标题、列表、引用之间空一行：QQ 上试过的是空一行的写法；引用后面紧跟的一行还会被算进引用里。"""
    kind = lambda x: "list" if x.startswith("- ") else "quote" if x.startswith("> ") else "blank" if not x else "text"
    out: list[str] = []
    for x in lines:
        if out and kind(x) != "blank" and kind(out[-1]) != "blank" and (kind(x) != kind(out[-1]) or kind(x) == "text"):
            out.append("")
        out.append(x)
    return out


# ---------- 问数：一条一行 ----------

def answer(d: dict, n: Names) -> list[str]:
    """问数的一张：账本算好的数（和对话页上的问数卡片一样），标题加粗，下面一条一行。"""
    p, base = d.get("payload") or {}, (d.get("info") or {}).get("base") or "CNY"
    if d.get("problems"):
        return ["⚠️ 没算成：" + "；".join(plain(x) for x in d["problems"])]
    fn = ANSWERS.get(p.get("topic"))
    out = fn(p, n, base) if fn else ["看不懂问的是什么"]
    missing = p.get("missing") or []
    if missing:
        out += [f"⚠️ 缺{'、'.join(calc.currency_name(c) for c in missing)}的汇率，折成{calc.currency_name(base)}的数不全"]
    return blocks(out)


def _loans(p: dict, n: Names, base: str) -> list[str]:
    rows = p.get("rows") or []
    if not rows:
        return ["**贷款**", "没有没还完的贷款"]
    out = ["**贷款还欠多少**"]
    for r in rows:
        nxt = r.get("next")
        when = f"下一期 {n.day(nxt['due'])} 应还 {amt(nxt['payment'], r['currency'])}" if nxt else "还清了"
        out.append(f"- {plain(r['name'])} **{amt(r['remaining'], r['currency'])}**，{when}（已还 {r['done']}/{r['periods']} 期）")
    if len(rows) > 1:
        out += ["", f"一共还欠 **{total(p, 'totals', 'total_base', base)}**"]
    return out


def total(p: dict, by: str, based: str, base: str) -> str:
    """合计：说了以哪种货币展示的折成它；没说的一种货币一个（¥12,000 · $3,000）。"""
    if p.get("converted") or not p.get(by):
        return base_money(p.get(based), base)
    return " · ".join(amt(v, c) for c, v in p[by].items())


def _upcoming(p: dict, n: Names, base: str) -> list[str]:
    items = p.get("items") or []
    title = f"**{n.span(p.get('from'), p.get('to'))}要还、要扣的**"
    if not items:
        return [title, "这几天没有要还的贷款、要扣的定投"]
    out = [title]
    for r in items:
        if r["kind"] == "dca_daily":
            out.append(f"- {n.day(r['due'])}–{n.day(r['last'])} {plain(r['name'])} 每个交易日 {amt(r['amount'], r['currency'])}"
                       f"（扣了 {r['done_days']}/{r['days']} 天）")
            continue
        what = "还款" if r["kind"] == "loan" else "定投"
        status = (("还了" if r["kind"] == "loan" else "扣了") if r["done"]
                  else "还没确认" if str(r["due"]) < n.today.isoformat() else "")
        out.append(f"- {n.day(r['due'])} {plain(r['name'])}{what} {amt(r['amount'], r['currency'])}" + (f"（{status}）" if status else ""))
    return out + ["", f"一共 {total(p, 'totals', 'total_base', base)}，还没还、没扣的 **{total(p, 'lefts', 'left_base', base)}**"]


def _transit(p: dict, n: Names, base: str) -> list[str]:
    rows = p.get("rows") or []
    if not rows:
        return ["**在路上的汇款**", "没有，都到了"]
    out = ["**在路上的汇款**"]
    out += [f"- {n.day(r['on_date'])} {n.account(r['from_account'])} → {n.account(r['to_account'])} "
            f"{amt(r['from_amount'], r['from_currency'])}" + ("（超过 5 个工作日了）" if r.get("transit_overdue") else "") for r in rows]
    if len(rows) > 1:
        out += ["", f"一共 **{total(p, 'totals', 'total_base', base)}**"]
    return out


def _accounts(p: dict, n: Names, base: str) -> list[str]:
    """账户有多少：按原来的币种列，一种货币一个合计；说了以哪种货币展示的才写净资产、每个账户折成多少。收起来的账本那边就没列。"""
    rows, top, converted = p.get("rows") or [], p.get("top"), p.get("converted")

    def money(r: dict) -> str:
        text = "、".join(amt(x["value"], x["currency"]) for x in r["rows"]) or "没有钱"
        if converted and any(x["currency"] != base for x in r["rows"]) and _dec(r.get("value_base")):
            text += f"（≈ {base_money(r['value_base'], base)}）"
        return text + ("（很久没填了）" if r.get("stale") else "")

    if not top:  # 点名问的一个账户
        return [f"**{plain(r['name'])}** {money(r)}" for r in rows] or ["这个账户里没有钱"]
    if converted:
        transit = f"（含在路上的 {base_money(top['in_transit'], base)}）" if _dec(top.get("in_transit")) else ""
        out = [f"**净资产 {base_money(top['net_worth'], base)}**",
               f"资产 {base_money(top['assets'], base)}{transit} · 负债 {base_money(top['debt'], base)}"]
    else:
        out = ["**账户现在有多少**"]
    out += [f"- {plain(r['name'])} {money(r)}" for r in rows] or ["一个有钱的账户都没有"]
    if not converted and len(rows) > 1 and p.get("totals"):
        out += ["", f"合计 **{total(p, 'totals', 'total_base', base)}**"]
    return out


def _month(p: dict, n: Names, base: str) -> list[str]:
    c = p.get("components") or {}
    get = lambda k: _dec(c.get(k)) or Decimal(0)
    month = str(p.get("month") or "")
    name = (f"{int(month[5:7])} 月" if month[:4] == str(n.today.year) else f"{month[:4]} 年 {int(month[5:7])} 月") if len(month) >= 7 else month
    items = p.get("income_items") or []
    out = [f"**{name}的账{'（到 ' + n.day(p.get('to')) + '）' if p.get('partial') else ''}**",
           f"- 收入 {base_money(get('income'), base)}" + (f"（{'、'.join(plain(i['name']) for i in items)}）" if items else "")]
    if get("other_in"):
        out.append(f"- 其他进来的 {base_money(get('other_in'), base)}")
    out += [f"- 花销 {base_money(-get('spend'), base)}", f"- 投资涨跌 {signed(get('invest'), base)}",
            f"- 汇率涨跌 {signed(get('fx'), base)}", f"- 利息和费用 {signed(get('interest') + get('costs'), base)}", "",
            f"净资产 **{signed(p.get('change'), base)}**，{'现在' if p.get('partial') else '月底'} {base_money(p.get('net_end'), base)}"]
    return out


def usd(x, sign: bool = False) -> str:
    """交易日志的金额：美元，不带分（和交易页一样）。"""
    v = _dec(x)
    if v is None:
        return "—"
    text = f"${abs(v):,.0f}"
    return code(f"-{text}" if v < 0 and round(v) != 0 else f"+{text}" if sign and round(v) > 0 else text)


def _ratio(x) -> str:
    if x == "inf":
        return "∞"
    v = _dec(x)
    return "—" if v is None else f"{v:.2f}"


def _trades(p: dict, n: Names, base: str) -> list[str]:
    span = n.span(p.get("from"), p.get("to")) + (f"，只看 {plain(p['symbol'])}" if p.get("symbol") else "")
    out = []
    for r in p.get("rows") or []:
        if out:
            out.append("")
        if r.get("empty"):
            out.append(f"**{plain(r['name'])}** 还没有交易日志，先在「设置」页签导入")
            continue
        if not r.get("count"):
            out += [f"**{plain(r['name'])}** {span}没有平掉的交易" + (f"，还拿着 {r['open']} 笔" if r.get("open") else "")]
            continue
        out += [f"**{plain(r['name'])}** {span}平了 {r['count']} 笔，净盈亏 **{usd(r.get('net'), sign=True)}**", "",
                f"- 胜率 {pct(r.get('win_rate'))}（赚 {r['wins']} 笔、亏 {r['losses']} 笔）",
                f"- 盈亏比 {_ratio(r.get('payoff'))} · 利润因子 {_ratio(r.get('profit_factor'))}"]
        for label, t in (("最大的一笔赚", r.get("largest_win")), ("最大的一笔亏", r.get("largest_loss"))):
            if t:
                out.append(f"- {label} {plain(t['label'])} {usd(t['pnl'], sign=True)}（{n.day(t['exit_date'])}）")
        if _dec(r.get("fees")):
            out.append(f"- 手续费 {usd(r['fees'])}")
        if r.get("open"):
            out.append(f"- 还拿着 {r['open']} 笔")
    return out


def _invest(p: dict, n: Names, base: str) -> list[str]:
    bench = p.get("bench")
    out = ["**投资收益**"]
    for r in p.get("rows") or []:
        vs = f"（{plain(bench)} {pct(r['bench_return_pct'])}）" if bench and r.get("bench_return_pct") is not None else ""
        out.append(f"- {r['label']} **{signed(r.get('gain'), base)}**，收益率 {pct(r.get('return_pct'))}{vs}，"
                   f"最大回撤 {pct(r.get('max_drawdown'))}")
    return out


def _moves(p: dict, n: Names, base: str) -> list[str]:
    from .chat import MOVE_TOPICS
    kind = MOVE_TOPICS.get(p.get("kind") or "", "")
    who = n.account(p["account"]) if p.get("account") else ""
    title = f"**{n.span(p.get('from'), p.get('to'))}{who}的{kind}流水**" if who else f"**{n.span(p.get('from'), p.get('to'))}的{kind}流水**"
    rows = p.get("rows") or []
    if not rows:
        return [title, "这段日子没有" + (kind or "流水")]
    out = [title]
    for r in rows:
        fa, ta = n.account(r.get("from_account")), n.account(r.get("to_account"))
        famt, tamt = amt(r.get("from_amount"), r.get("from_currency")), amt(r.get("to_amount"), r.get("to_currency"))
        k = r["kind"]
        if k == "income":
            text = f"{plain(r.get('income_name') or '收入')} {ta} {amt(r.get('to_amount'), r.get('to_currency'), sign=True)}"
        elif k == "deposit":
            text = f"存入 {ta} {amt(r.get('to_amount'), r.get('to_currency'), sign=True)}"
        elif k == "withdraw":
            text = f"取出 {fa} {amt(r.get('from_amount'), r.get('from_currency'), minus=True)}"
        elif k == "exchange":
            text = f"换汇 {fa} {famt} → {tamt}"
        else:
            name = "定投" if k == "dca" else MOVE_KINDS.get(k, k)
            text = f"{name} {fa} → {ta} {famt}" if famt == tamt else f"{name} {fa} {famt} → {ta} {tamt}"
        out.append(f"- {n.day(r['on_date'])} {text}" + ("（在路上）" if r.get("in_transit") else ""))
    if p.get("more"):
        out += ["", f"还有 {p['more']} 条，去流水页签看"]
    return out


def _rates(p: dict, n: Names, base: str) -> list[str]:
    out = [f"**{'现在' if str(p.get('on_date'))[:10] == n.today.isoformat() else n.day(p.get('on_date'))}的汇率**"]
    for r in p.get("rows") or []:
        name = calc.currency_name(r["currency"])
        if r.get("rate") is None:
            out.append(f"- {name}：还没取到")
            continue
        # 取到的是好几天以前的才写哪天的（周末、放假没有新的不用说）
        old = r.get("date") and (date.fromisoformat(str(p.get("on_date"))[:10]) - date.fromisoformat(str(r["date"])[:10])).days > 3
        late = f"（{n.day(r['date'])} 的，好几天没取到新的了）" if old else ""
        out.append(f"- 1 {name} = **{_rate(_dec(r['rate']))}** 人民币{late}")
    return out


ANSWERS = {"loans": _loans, "upcoming": _upcoming, "transit": _transit, "accounts": _accounts, "month": _month,
           "trades": _trades, "invest": _invest, "moves": _moves, "rates": _rates}


# ---------- 一轮对话 → 一条回复 ----------

def turn(message: dict, n: Names, find=lambda _id: None) -> tuple[str, dict | None]:
    """对话的一轮（模型那条消息和它的草稿）写成一条 markdown 和按钮（没有能存的草稿时按钮是 None）。
    能存的草稿有几张时标上 ①②③，按钮照着写。"""
    drafts = message.get("drafts") or []
    can = savable(drafts)
    marks = {d["id"]: (MARKS[k] if k < len(MARKS) else f"({k + 1})") + " " for k, d in enumerate(can)} if len(can) > 1 else {}
    parts = []
    if (message.get("content") or "").strip():
        parts.append(plain(message["content"].strip()))
    for d in drafts:
        parts.append("\n".join(answer(d, n) if d["kind"] == "answer" else draft(d, n, find, marks.get(d["id"], ""))))
    text = "\n\n".join(parts) or "（模型什么都没说）"
    return text, keyboard(can, marks)


def savable(drafts: list[dict]) -> list[dict]:
    """能直接存的：还没存、没问题、不是问数的。"""
    return [d for d in drafts if d["kind"] != "answer" and d["status"] == "pending" and not d.get("problems")]


def keyboard(drafts: list[dict], marks: dict | None = None) -> dict | None:
    """按钮：一张的是「存」「不要」；几张的一张一行「存①」「不要①」，再多一行「全存」「都不要」。按钮是「指令」，
    点了把 data（「存 12」，带着草稿的编号）当成一句发过来。"""
    if not drafts:
        return None
    ids = [str(d["id"]) for d in drafts]
    if len(ids) == 1:
        rows = [[(SAVE_LABEL.get(drafts[0]["kind"], "存"), f"存 {ids[0]}", 4), ("不要", f"不要 {ids[0]}", 0)]]
    else:
        mark = lambda d: (marks or {}).get(d["id"], "").strip()
        rows = [[(f"存{mark(d)}", f"存 {d['id']}", 1), (f"不要{mark(d)}", f"不要 {d['id']}", 0)] for d in drafts] \
            if len(ids) <= MAX_ROWS else []
        rows.append([("全存", "存 " + " ".join(ids), 4), ("都不要", "不要 " + " ".join(ids), 0)])
    return {"content": {"rows": [{"buttons": [_button(f"{k}-{j}", label, data, style) for j, (label, data, style) in enumerate(row)]}
                                 for k, row in enumerate(rows)]}}


def _button(bid: str, label: str, data: str, style: int) -> dict:
    return {"id": bid, "render_data": {"label": label, "visited_label": label, "style": style},
            "action": {"type": 2, "permission": {"type": 2}, "data": data, "enter": True,
                       "unsupport_tips": f"这个版本的 QQ 点不了按钮，直接回「{data}」"}}
