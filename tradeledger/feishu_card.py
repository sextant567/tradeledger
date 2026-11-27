"""飞书上回的卡片（方案第 26 节）：对话的一轮（模型说的那句、草稿、问数）写成一张卡片（JSON 2.0），能存的草稿底下带「存」「不要」按钮；
每天早上的提醒也是一张卡片。

- 一轮一张卡片：最上面是模型说的那句；一张草稿一块（是什么，要点用大一号的字，下面一行灰的是日期、汇率、费用），块之间一条分割线；
  几张的标上 ①②③，按钮照着写「存①」，两张以上底下多一行「全存」「都不要」；按钮里带着草稿的编号，点了回到电脑
- 问数一块一张表（账本算好的数，和对话页的问数卡片一样）
- 标题栏：有等着存的蓝，都存了绿，都不要了灰，没填好的橙，只有问数的靛蓝；只是说了一句话的没有标题栏
- 飞书的 markdown 不认反斜杠转义：名称、备注、模型说的话里的 markdown 记号换成全角的；表格里的字是纯文本，不用换
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from . import calc

FREQ = {"monthly": "每月", "weekly": "每周", "biweekly": "每两周", "daily": "每个交易日"}
WEEKDAY = "一二三四五六日"  # date.weekday() 0 是周一
PLAN_WEEKDAY = ["", "周一", "周二", "周三", "周四", "周五", "周六", "周日"]  # 定投计划的 day：1 是周一
DCA_ACTION = {"pause": "暂停", "resume": "恢复", "stop": "停掉", "amount": "改金额"}
MOVE_KINDS = {"deposit": "存入", "withdraw": "取出", "exchange": "换汇", "transfer": "转账", "remit": "跨境汇款"}
# 写汇率时哪种在前，照习惯的写法（和页面上 fmt.ts 的 quoteRank 一样）
QUOTE_ORDER = ["EUR", "GBP", "AUD", "USD", "CAD", "SGD", "HKD", "MOP", "CNY", "JPY"]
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


def amt(x, cur: str, sign: bool = False) -> str:
    """¥68,000、$10,000.50：整数的不写 .00。sign 时进来的带 +。"""
    n = _dec(x)
    if n is None:
        return "—"
    text = calc.money(n, cur)
    if text.endswith(".00"):
        text = text[:-3]
    return "+" + text if sign and n > 0 else text


def base_money(x, base: str) -> str:
    """折成本位币的数，不带小数（和页面上的一样）。"""
    n = _dec(x)
    if n is None:
        return "—"
    return ("-" if n < 0 else "") + calc.SYMBOLS.get(base, base + " ") + f"{abs(n):,.0f}"


def signed(x, base: str) -> str:
    n = _dec(x)
    return "—" if n is None else ("+" if n > 0 else "") + base_money(n, base)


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
    warn 是存以前要留意的。都是纯文本，放进 markdown 以前再换记号。"""

    def __init__(self, title: str, main: list[str] | None = None, detail: list | None = None, warn: str | None = None):
        self.title, self.main, self.detail, self.warn = title, main or [], [x for x in detail or [] if x], warn

    def line(self) -> str:
        """一句话说完（存了、不要了的回复里用）。"""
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
            main = f"{fa} -{famt}"
        else:
            main = f"{fa} → {ta} {famt}" if not fx and famt == tamt else f"{fa} {famt} → {ta} {tamt}"
        fees = "、".join(f"{f.get('kind') or '其他'} {amt(f.get('amount'), f.get('currency'))}" for f in r.get("fees") or [])
        arrive = (f"{n.day(r['arrived_on'])} 到账" if r.get("arrived_on") else "在路上") if k == "remit" else None
        return View(title, [main], [where, n.day_week(r.get("on_date")), deal_rate(r), f"费用 {fees}" if fees else None,
                                    arrive, note(r.get("note"))])
    if kind == "income":
        r = p.get("row") or {}
        title = "收入" + (f" · {r['income_name']}" if r.get("income_name") else "")
        return View(title, [f"{n.account(r.get('to_account'))} {amt(r.get('to_amount'), r.get('to_currency'), sign=True)}"],
                    [n.day_week(r.get("on_date")), note(r.get("note"))])
    if kind == "balances":
        rows = p.get("rows") or []
        return View("填余额", [f"{n.account(r.get('account_id'))} {amt(r.get('amount'), r.get('currency'))}" for r in rows],
                    [f"{n.day(rows[0].get('on_date'))} 的余额" if rows else None])
    if kind == "pay_loan":
        cur = i.get("currency") or "CNY"
        if not p.get("period"):
            return View(named("还款"))
        same = _dec(p.get("amount")) is not None and _dec(p.get("amount")) == _dec(i.get("planned"))
        main = f"第 {p['period']} 期 {amt(p.get('amount'), cur)}" + ("（按计划）" if same else f"（计划 {amt(i.get('planned'), cur)}）")
        return View(named("还款"), [main],
                    [f"{n.day(p.get('paid_on'))} 还的", f"{n.day(i.get('due'))} 应还",
                     f"其中本金 {amt(p['principal'], cur)}" if p.get("principal") is not None else None, note(p.get("note"))])
    if kind == "prepay":
        r, cur = p.get("row") or {}, i.get("currency") or "CNY"
        if i.get("payoff"):
            interest = (_dec(r.get("amount")) or 0) - (_dec(r.get("principal")) or 0)
            assumed = i.get("assumed") or []
            warn = (f"第 {'、'.join(map(str, assumed))} 期还没确认，先按已经按计划还了算；存完去「贷款」确认" if assumed
                    else "扣了多少没说，先按剩的本金写；银行连利息一起扣的，去页面上改一下" if interest <= 0 else None)
            return View(named("全部还清"), [f"一共扣了 {amt(r.get('amount'), cur)}"],
                        [n.day_week(r.get("paid_on")), f"剩的本金 {amt(r.get('principal'), cur)}",
                         f"其中利息 {amt(interest, cur)}" if interest > 0 else None, note(r.get("note"))], warn)
        return View(named("提前还款"), [amt(r.get("amount"), cur)],
                    [n.day_week(r.get("paid_on")),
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
        return View(title, main, [f"{n.day(rows[0].get('on_date'))} 的持仓" if rows else None])
    if kind == "trade":
        r = p.get("row") or {}
        sell = r.get("side") == "sell"
        title = ("卖了" if sell else "买了") + (f" · {n.account(r.get('account_id'))}" if r.get("account_id") else "")
        shares = f" {qty(r.get('quantity'))} 股" if r.get("quantity") is not None else ""
        money = "" if r.get("amount") is None else f"，{'到手' if sell else '付了'} {amt(r.get('amount'), r.get('currency'))}"
        warn = (f"金额按 {n.day(i['estimate'].get('date'))} 的收盘价估的，照成交记录改一下"
                if r.get("amount") is not None and i.get("estimate") else None)
        return View(title, [f"{r.get('symbol')}{shares}{money}"],
                    [n.day_week(r.get("on_date")), f"原来 {qty(i['held'])} 股" if i.get("held") is not None else None,
                     note(r.get("note"))], warn)
    if kind == "arrive":
        if not p.get("move_id"):
            return View("汇款到了")
        changed = p.get("to_amount") is not None and _dec(p["to_amount"]) != _dec(i.get("to_amount"))
        got = amt(p["to_amount"] if changed else i.get("to_amount"), i.get("to_currency"))
        fees = "、".join(amt(f.get("amount"), f.get("currency")) for f in p.get("fees") or [])
        return View("汇款到了", [f"{n.account(i.get('to_account'))} {got}"],
                    [f"{n.day(p.get('arrived_on'))} 到的",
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
        return View(named("销户"), [f"{n.day_week(p.get('closed_on'))} 关"], [f"里面还有 {left}" if left else None],
                    "关掉以后这些钱不再算进资产：还在的先转走、记一笔，再关" if left else None)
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


def _dca_when(i: dict) -> str:
    freq = i.get("freq")
    if freq == "monthly":
        return f"每月 {i.get('day')} 号"
    if freq == "daily":
        return FREQ["daily"]
    day = _int(i.get("day"))
    return f"{FREQ.get(freq, '')}{PLAN_WEEKDAY[day]}" if day is not None and 1 <= day <= 7 else FREQ.get(freq, "")


# ---------- 卡片的零件 ----------

def md(text: str, size: str | None = None, grey: bool = False) -> dict:
    """一段 markdown；text 里的名称要先 plain 过。size：heading 大一号，notation 小一号。"""
    out = {"tag": "markdown", "content": f"<font color='grey'>{text}</font>" if grey else text}
    if size:
        out["text_size"] = size
    return out


HR = {"tag": "hr"}


def buttons(items: list[tuple[str, str, list[int], str]]) -> dict:
    """一排按钮：（字，save 或 drop，草稿编号，primary 或 default）。点了回到电脑，带着 act 和 ids。"""
    return {"tag": "column_set", "flex_mode": "flow", "horizontal_spacing": "8px",
            "columns": [{"tag": "column", "width": "auto", "elements": [
                {"tag": "button", "type": kind, "text": {"tag": "plain_text", "content": label},
                 "behaviors": [{"type": "callback", "value": {"act": act, "ids": ids}}]}]}
                for label, act, ids, kind in items]}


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
    """一张卡片里用了几张表：超过飞书的上限，后面的写成一行行字。"""

    def __init__(self):
        self.used = 0

    def table(self, columns: list[tuple[str, str, str]], rows: list[list[str]]) -> list[dict]:
        """columns：（名字，表头，left 或 right）；rows 里是写好的字。"""
        if not rows:
            return []
        if self.used >= MAX_TABLES:
            return [md("\n".join("- " + " · ".join(plain(x) for x in r if x) for r in rows))]
        self.used += 1
        return [{"tag": "table", "page_size": 10, "row_height": "low",
                 "header_style": {"text_align": "left", "background_style": "grey", "text_color": "grey", "bold": True},
                 "columns": [{"name": k, "display_name": label, "data_type": "text", "horizontal_align": align}
                             for k, label, align in columns],
                 "rows": [{k: x for (k, _, _), x in zip(columns, r)} for r in rows]}]


# ---------- 一张草稿：几块元素 ----------

STATUS = {"saved": "✅ 已存", "dropped": "不要了"}


def draft(d: dict, n: Names, find=lambda _id: None, mark: str = "", can: bool = False) -> list[dict]:
    """一张草稿一块：「**① 换汇**  ✅ 已存」，要点大一号，下面一行灰的日期、汇率、费用；有问题、要留意的另起一行；
    能存的底下「存①」「不要①」。"""
    v = view(d, n, find)
    tag = STATUS.get(d.get("status"), "")
    out = [md(f"**{mark}{plain(v.title)}**" + (f"　{tag}" if tag else ""))]
    if len(v.main) == 1:
        out.append(md(f"**{plain(v.main[0])}**", size="heading"))
    elif v.main:
        out.append(md("\n".join(f"- {plain(m)}" for m in v.main)))
    if v.detail:
        out.append(md(plain(" · ".join(v.detail)), size="notation", grey=True))
    if d.get("problems"):
        out.append(md("⚠️ 没填成：" + "；".join(plain(x) for x in d["problems"])))
    elif v.warn and d.get("status") == "pending":
        out.append(md(f"⚠️ {plain(v.warn)}"))
    if can:
        m = mark.strip()
        out.append(buttons([(f"存{m}", "save", [d["id"]], "primary"), (f"不要{m}", "drop", [d["id"]], "default")]))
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


def _loans(p: dict, n: Names, base: str, t: _Tables):
    rows = p.get("rows") or []
    if not rows:
        return "贷款", [md("没有没还完的贷款")]
    out = t.table([("name", "贷款", "left"), ("left", "还欠", "right"), ("next", "下一期", "left"), ("done", "已还", "right")],
                  [[r["name"], amt(r["remaining"], r["currency"]),
                    f"{n.day(r['next']['due'])} {amt(r['next']['payment'], r['currency'])}" if r.get("next") else "还清了",
                    f"{r['done']}/{r['periods']} 期"] for r in rows])
    if len(rows) > 1:
        out.append(md(f"一共还欠 **{base_money(p.get('total_base'), base)}**"))
    return "贷款还欠多少", out


def _upcoming(p: dict, n: Names, base: str, t: _Tables):
    items = p.get("items") or []
    title = f"{n.day(p.get('from'))} 到 {n.day(p.get('to'))} 要还、要扣的"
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
    out = t.table([("day", "日子", "left"), ("what", "什么", "left"), ("amount", "多少", "right"), ("status", "", "left")], rows)
    out.append(md(f"一共 {base_money(p.get('total_base'), base)}，还没还、没扣的 **{base_money(p.get('left_base'), base)}**"))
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
        out.append(md(f"一共 **{base_money(p.get('total_base'), base)}**"))
    return "在路上的汇款", out


def _accounts(p: dict, n: Names, base: str, t: _Tables):
    rows, top = p.get("rows") or [], p.get("top")
    out = []
    if top:
        transit = f"（含在路上的 {base_money(top['in_transit'], base)}）" if _dec(top.get("in_transit")) else ""
        title = f"净资产 {base_money(top['net_worth'], base)}"
        out.append(md(f"资产 {base_money(top['assets'], base)}{transit} · 负债 {base_money(top['debt'], base)}", grey=True))
    else:
        title = f"{rows[0]['name']}现在有多少" if len(rows) == 1 else "账户"
    if not rows:
        return title, out + [md("这个账户里没有钱")]
    table = []
    for r in rows:
        money = "、".join(amt(x["value"], x["currency"]) for x in r["rows"])
        other = any(x["currency"] != base for x in r["rows"]) and _dec(r.get("value_base"))
        note = (f"{n.day(r['updated_on'])} 填的" if r.get("updated_on") and r.get("method") == "balance" else "") + \
               ("，很久没填了" if r.get("stale") else "")
        table.append([r["name"], money, base_money(r["value_base"], base) if other else "", note.lstrip("，")])
    out += t.table([("name", "账户", "left"), ("money", "有多少", "right"), ("base", f"折{calc.currency_name(base)}", "right"),
                    ("note", "", "left")], table)
    return title, out


def _month(p: dict, n: Names, base: str, t: _Tables):
    c = p.get("components") or {}
    get = lambda k: _dec(c.get(k)) or Decimal(0)
    month = str(p.get("month") or "")
    name = (f"{int(month[5:7])} 月" if month[:4] == str(n.today.year) else f"{month[:4]} 年 {int(month[5:7])} 月") if len(month) >= 7 else month
    items = p.get("income_items") or []
    rows = [["收入", base_money(get("income"), base), "、".join(i["name"] for i in items)]]
    if get("other_in"):
        rows.append(["其他进来的", base_money(get("other_in"), base), ""])
    rows += [["花销", base_money(-get("spend"), base), ""], ["投资涨跌", signed(get("invest"), base), ""],
             ["汇率涨跌", signed(get("fx"), base), ""], ["利息和费用", signed(get("interest") + get("costs"), base), ""]]
    title = f"{name}的账" + (f"（到 {n.day(p.get('to'))}）" if p.get("partial") else "")
    out = [md(f"净资产 **{signed(p.get('change'), base)}**，{'现在' if p.get('partial') else '月底'} "
              f"{base_money(p.get('net_end'), base)}")]
    out += t.table([("what", "", "left"), ("amount", "多少", "right"), ("note", "", "left")], rows)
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
    span = f"{n.day(p.get('from'))} 到 {n.day(p.get('to'))}" + (f"，只看 {p['symbol']}" if p.get("symbol") else "")
    out = []
    for r in p.get("rows") or []:
        if out:
            out.append(HR)
        if r.get("empty"):
            out.append(md(f"**{plain(r['name'])}** 还没有交易日志，先在「设置」页签导入"))
            continue
        if not r.get("count"):
            out += [md(f"**{plain(r['name'])}** 这段日子没有平掉的交易" + (f"，还拿着 {r['open']} 笔" if r.get("open") else "")),
                    md(plain(f"{span} · 交易日志到 {n.day(r.get('as_of'))}"), size="notation", grey=True)]
            continue
        out += [md(f"**{plain(r['name'])}** 平了 {r['count']} 笔，净盈亏 **{usd(r.get('net'), sign=True)}**"),
                md(plain(f"{span} · 交易日志到 {n.day(r.get('as_of'))}"), size="notation", grey=True)]
        rows = [["胜率", pct(r.get("win_rate")), f"赚 {r['wins']} 笔、亏 {r['losses']} 笔"],
                ["盈亏比", _ratio(r.get("payoff")), f"利润因子 {_ratio(r.get('profit_factor'))}"]]
        for label, x in (("最大的一笔赚", r.get("largest_win")), ("最大的一笔亏", r.get("largest_loss"))):
            if x:
                rows.append([label, usd(x["pnl"], sign=True), f"{x['label']}（{n.day(x['exit_date'])}）"])
        if _dec(r.get("fees")):
            rows.append(["手续费", usd(r["fees"]), ""])
        if r.get("open"):
            rows.append(["还拿着", f"{r['open']} 笔", ""])
        out += t.table([("what", "", "left"), ("value", "", "right"), ("note", "", "left")], rows)
    return "交易", out


def _invest(p: dict, n: Names, base: str, t: _Tables):
    bench = p.get("bench")
    rows = [[r["label"], signed(r.get("gain"), base), pct(r.get("return_pct")),
             pct(r["bench_return_pct"]) if bench and r.get("bench_return_pct") is not None else "",
             pct(r.get("max_drawdown"))] for r in p.get("rows") or []]
    return "投资收益", t.table([("span", "", "left"), ("gain", "涨跌", "right"), ("ret", "收益率", "right"),
                              ("bench", bench or "基准", "right"), ("dd", "最大回撤", "right")], rows)


def _moves(p: dict, n: Names, base: str, t: _Tables):
    from .chat import MOVE_TOPICS
    kind = MOVE_TOPICS.get(p.get("kind") or "", "")
    who = f"{n.account(p['account'])}的" if p.get("account") else ""
    title = f"{n.day(p.get('from'))} 到 {n.day(p.get('to'))} {who}{kind}流水"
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
            what, money = f"取出 {fa}", f"-{famt}"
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
        late = f"{n.day(r['date'])} 的" if r.get("date") and str(r["date"])[:10] != str(p.get("on_date"))[:10] else ""
        rows.append([f"1 {name}", f"{_rate(_dec(r['rate']))} 人民币", late])
    return f"{n.day(p.get('on_date'))} 的汇率", t.table([("cur", "", "left"), ("rate", "合", "right"), ("note", "", "left")], rows)


ANSWERS = {"loans": _loans, "upcoming": _upcoming, "transit": _transit, "accounts": _accounts, "month": _month,
           "trades": _trades, "invest": _invest, "moves": _moves, "rates": _rates}


# ---------- 一轮对话 → 一张卡片 ----------

def savable(drafts: list[dict]) -> list[dict]:
    """能直接存的：还没存、没问题、不是问数的。"""
    return [d for d in drafts if d["kind"] != "answer" and d["status"] == "pending" and not d.get("problems")]


def turn(message: dict, n: Names, find=lambda _id: None) -> dict:
    """对话的一轮（模型那条消息和它的草稿）写成一张卡片。能存的草稿有几张时标上 ①②③，按钮照着写。
    存了、不要了以后按库里现在的样子再调一次，换掉原来那张。"""
    drafts = message.get("drafts") or []
    can = savable(drafts)
    marks = {d["id"]: (MARKS[k] if k < len(MARKS) else f"({k + 1})") + " " for k, d in enumerate(can)} if len(can) > 1 else {}
    tables, elements, answer_titles = _Tables(), [], []
    if (message.get("content") or "").strip():
        elements.append(md(plain(message["content"].strip())))
    for d in drafts:
        if elements:
            elements.append(HR)
        if d["kind"] == "answer":
            title, parts = answer(d, n, tables)
            answer_titles.append(title)
            elements += [md(f"**{plain(title)}**")] + parts
        else:
            elements += draft(d, n, find, marks.get(d["id"], ""), d in can)
    if len(can) > 1:
        ids = [d["id"] for d in can]
        elements.append(HR)
        elements.append(buttons([("全存", "save", ids, "primary"), ("都不要", "drop", ids, "default")]))
    title, color = _header(drafts, can, answer_titles)
    if title and len(answer_titles) == 1 and len(drafts) == 1:  # 只问了一样：标题栏写它，底下不再写一遍
        elements = [e for e in elements if e != md(f"**{plain(answer_titles[0])}**")]
    return card(elements or [md("（模型什么都没说）")], title, color)


def _header(drafts: list[dict], can: list[dict], answer_titles: list[str]) -> tuple[str | None, str]:
    records = [d for d in drafts if d["kind"] != "answer"]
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


def reminders(today: date, due: list[dict], alerts: list[dict]) -> dict:
    """每天早上一张：今天要还要扣、过了日期还没确认的（「这个月」那张表里的），和总览最上面的提醒。都是账本算好的字。"""
    n = Names([], today)
    elements = []
    if due:
        elements.append(md("**要还、要扣的**"))
        elements.append(md("\n".join(
            f"- {plain(n.day(r['due']))} {plain(r['text'])}" + ("（过了还没确认）" if str(r["due"]) < today.isoformat() else "")
            for r in due)))
    if alerts:
        if elements:
            elements.append(HR)
        elements.append(md("\n".join(f"{LEVEL.get(a.get('level'), '🔵')} {plain(a['text'])}" for a in alerts)))
    elements.append(md("在电脑上的「总览」点「已还」「已扣」，或者在这里说一句", size="notation", grey=True))
    red = any(a.get("level") == "red" for a in alerts) or any(str(r["due"]) < today.isoformat() for r in due)
    return card(elements, f"今天的提醒 · {n.day_week(today)}", "red" if red else "orange")
