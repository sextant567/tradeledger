"""QQ 上回的字（方案第 25 节）：对话的一轮（模型说的那句、草稿、问数）写成一条 markdown，和对话页上的卡片写的一样，
能存的草稿底下带「存」「不要」按钮。QQ 不认 HTML，只认 markdown（标题、加粗、列表、表格）。"""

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
MAX_ROWS = 4  # 一条回复里最多给几张草稿各一行「存」「不要」，再多的用「全存」


class Names:
    """草稿里的账户编号写成名称；today 是北京时间的今天（今年的日期不写年）。"""

    def __init__(self, accounts: list[dict], today: date):
        self.accounts = {a["id"]: a for a in accounts}
        self.today = today

    def account(self, aid) -> str:
        if aid is None:
            return "外面"
        a = self.accounts.get(_int(aid))
        return esc(a["name"]) if a else f"账户 {aid}"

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


def esc(text) -> str:
    """名称、备注里的 markdown 记号不让它变成格式。"""
    s = str(text)
    for ch in "\\*_`|#>[]":
        s = s.replace(ch, "\\" + ch)
    return s


def amt(x, cur: str) -> str:
    n = _dec(x)
    return "—" if n is None else calc.money(n, cur)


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


# ---------- 一张草稿 ----------

def draft(d: dict, n: Names, find=lambda _id: None) -> list[str]:
    """一张草稿写成几行：标题（草稿编号 · 是什么 · 名称）、要点、有问题的写着哪里不对。find 按编号找这个会话里的别的草稿（撤销用）。"""
    title, lines, warn = describe(d, n, find)
    out = [f"**草稿 {d['id']} · {title}**"]
    out += [f"- {k}：{v}" for k, v in lines]
    if d.get("problems"):
        out.append("- ⚠️ 没填成：" + "；".join(esc(p) for p in d["problems"]))
    elif warn and d.get("status") == "pending":
        out.append(f"- ⚠️ {warn}")
    status = STATUS.get(d.get("status"))
    if status:
        out.append(f"- {status}")
    return out


STATUS = {"saved": "已经存了", "dropped": "不要了"}


def describe(d: dict, n: Names, find=lambda _id: None) -> tuple[str, list[tuple[str, str]], str | None]:
    """（标题，几行「名目：内容」，提醒）：和对话页上的草稿卡片（Chat.tsx 的 view）写的一样。"""
    p, i = d.get("payload") or {}, d.get("info") or {}
    kind = d.get("kind")
    note = lambda x: [("备注", esc(x))] if x else []
    name = lambda t: f"{t} · {esc(i['name'])}" if i.get("name") else t
    if kind == "move":
        r = p.get("row") or {}
        k = _move_kind(r, n)
        title = MOVE_KINDS.get(k, "流水")
        if r.get("from_currency") != r.get("to_currency") and k in ("transfer", "remit", "deposit", "withdraw"):
            title += "带换汇"
        lines = [("日期", n.day(r.get("on_date"))),
                 ("从", f"{n.account(r.get('from_account'))} {amt(r.get('from_amount'), r.get('from_currency'))}"),
                 ("到", f"{n.account(r.get('to_account'))} {amt(r.get('to_amount'), r.get('to_currency'))}")]
        if rate := deal_rate(r):
            lines.append(("成交汇率", rate))
        fees = r.get("fees") or []
        if fees:
            lines.append(("费用", "、".join(f"{esc(f.get('kind') or '其他')} {amt(f.get('amount'), f.get('currency'))}" for f in fees)))
        if k == "remit":
            lines.append(("到账", n.day(r["arrived_on"]) if r.get("arrived_on") else "在路上"))
        return title, lines + note(r.get("note")), None
    if kind == "income":
        r = p.get("row") or {}
        title = "收入" + (f" · {esc(r['income_name'])}" if r.get("income_name") else "")
        return title, [("日期", n.day(r.get("on_date"))),
                       ("进", f"{n.account(r.get('to_account'))} {amt(r.get('to_amount'), r.get('to_currency'))}")] + note(r.get("note")), None
    if kind == "balances":
        rows = p.get("rows") or []
        lines = [("日期", n.day(rows[0].get("on_date") if rows else None))]
        lines += [(n.account(r.get("account_id")), amt(r.get("amount"), r.get("currency"))) for r in rows]
        return "填余额", lines, None
    if kind == "pay_loan":
        cur = i.get("currency") or "CNY"
        if not p.get("period"):
            return name("还款"), [], None
        same = _dec(p.get("amount")) is not None and _dec(p.get("amount")) == _dec(i.get("planned"))
        lines = [("哪一期", f"第 {p['period']} 期，{n.day(i.get('due'))} 应还"),
                 ("还了", amt(p.get("amount"), cur) + ("（按计划）" if same else f"（计划 {amt(i.get('planned'), cur)}）")),
                 ("还款日", n.day(p.get("paid_on")))]
        if p.get("principal") is not None:
            lines.append(("其中本金", amt(p["principal"], cur)))
        return name("还款"), lines + note(p.get("note")), None
    if kind == "prepay":
        r, cur = p.get("row") or {}, i.get("currency") or "CNY"
        if i.get("payoff"):
            interest = (_dec(r.get("amount")) or 0) - (_dec(r.get("principal")) or 0)
            lines = [("日期", n.day(r.get("paid_on"))), ("剩的本金", amt(r.get("principal"), cur)), ("一共扣了", amt(r.get("amount"), cur))]
            if interest > 0:
                lines.append(("其中利息", amt(interest, cur)))
            assumed = i.get("assumed") or []
            warn = (f"第 {'、'.join(map(str, assumed))} 期还没确认，先按已经按计划还了算；存完去「贷款」确认" if assumed
                    else "扣了多少没说，先按剩的本金写；银行连利息一起扣的，去页面上改一下" if interest <= 0 else None)
            return name("全部还清"), lines + note(r.get("note")), warn
        lines = [("日期", n.day(r.get("paid_on"))), ("金额", amt(r.get("amount"), cur))]
        if r.get("principal") is not None:
            lines.append(("其中本金", amt(r["principal"], cur)))
        lines.append(("之后", "减少月供：剩下的期数不变" if r.get("recalc") == "reduce" else "缩短期限：月供不变，还清为止"))
        return name("提前还款"), lines + note(r.get("note")), None
    if kind == "dca":
        if not p.get("due"):
            return name("定投扣了"), [], None
        return name("定投扣了"), [("哪一期", n.day(p["due"])), ("扣了", amt(p.get("amount"), i.get("currency") or "CNY")),
                                 ("从哪到哪", f"{n.account(i.get('from_account'))} → {n.account(i.get('account_id'))}")], None
    if kind == "dca_skip":
        return name("定投没扣"), [("哪天", n.day_week(p["due"]))] if p.get("due") else [], None
    if kind == "positions":
        rows, before = p.get("rows") or [], i.get("before") or {}
        title = "改持仓" + (f" · {n.account(rows[0].get('account_id'))}" if rows else "")
        lines = [("日期", n.day(rows[0].get("on_date") if rows else None))]
        for r in rows:
            was = before.get(r.get("symbol"))
            text = f"{'没有' if was is None else qty(was) + ' 股'} → {qty(r.get('quantity'))} 股"
            if r.get("avg_cost") is not None:
                text += f"，平均成本 {qty(r['avg_cost'])}"
            lines.append((esc(r.get("symbol")), text))
        return title, lines, None
    if kind == "trade":
        r = p.get("row") or {}
        sell = r.get("side") == "sell"
        title = ("卖了" if sell else "买了") + (f" · {n.account(r.get('account_id'))}" if r.get("account_id") else "")
        money = "—" if r.get("amount") is None else amt(r.get("amount"), r.get("currency"))
        if r.get("amount") is not None and i.get("estimate"):
            money += f"（按 {n.day(i['estimate'].get('date'))} 收盘价估的，照成交记录改一下）"
        lines = [("日期", n.day(r.get("on_date"))),
                 ("哪只", f"{esc(r.get('symbol'))} {qty(r.get('quantity')) + ' 股' if r.get('quantity') is not None else ''}".strip()),
                 ("到手" if sell else "付了", money)]
        if i.get("held") is not None:
            lines.append(("原来", f"{qty(i['held'])} 股"))
        return title, lines + note(r.get("note")), None
    if kind == "arrive":
        if not p.get("move_id"):
            return "汇款到了", [], None
        changed = p.get("to_amount") is not None and _dec(p["to_amount"]) != _dec(i.get("to_amount"))
        lines = [("汇出", f"{n.day(i.get('on_date'))} {n.account(i.get('from_account'))} {amt(i.get('from_amount'), i.get('from_currency'))}"),
                 ("到账", f"{n.day(p.get('arrived_on'))} {n.account(i.get('to_account'))} "
                         f"{amt(p['to_amount'] if changed else i.get('to_amount'), i.get('to_currency'))}")]
        if changed:
            lines.append(("原来记的", amt(i.get("to_amount"), i.get("to_currency"))))
        if p.get("fees"):
            lines.append(("收款行扣了", "、".join(amt(f.get("amount"), f.get("currency")) for f in p["fees"])))
        return "汇款到了", lines, None
    if kind == "dca_change":
        if not p.get("action"):
            return "定投", [], None
        cur = i.get("currency") or "CNY"
        lines = [("原来", f"{_dca_when(i)} {amt(i.get('amount'), cur)}")]
        action = p["action"]
        if action == "pause":
            lines.append(("从哪天起不扣", n.day_week(p.get("from_date"))))
        if action == "stop":
            lines.append(("从哪天起不再扣", n.day_week(p.get("from_date"))))
        if action == "resume":
            lines += [("暂停的", f"{n.day(i.get('paused_on'))} 起"), ("接着扣", n.day_week(p.get("from_date")))]
        if action == "amount":
            lines.append(("改成", f"每期 {amt(p.get('amount'), cur)}，下一次扣起"))
        warn = "暂停的那几天不补记，也不算没扣" if action == "resume" else None
        return name(f"定投{DCA_ACTION.get(action, '')}"), lines, warn
    if kind == "close_account":
        if not p.get("account_id"):
            return name("销户"), [], None
        left = i.get("left") or []
        lines = [("哪天关的", n.day(p.get("closed_on")))]
        if left:
            lines.append(("里面还有", "、".join(amt(r.get("value"), r.get("currency")) for r in left)))
        return name("销户"), lines, "关掉以后这些钱不再算进资产：还在的先转走、记一笔，再关" if left else None
    if kind == "undo":
        t = find(p.get("draft_id")) if p.get("draft_id") is not None else None
        if t is None:
            return "撤销", [], None
        title, lines, _ = describe(t, n, find)
        return f"撤销草稿 {t['id']} · {title}", lines, None
    return "看不懂的一张", [], None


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
    return f"{FREQ.get(freq, '')}的{PLAN_WEEKDAY[day]}" if day is not None and 1 <= day <= 7 else FREQ.get(freq, "")


# ---------- 问数 ----------

def answer(d: dict, n: Names) -> list[str]:
    """问数的一张：账本算好的数，写成标题和表格（和对话页上的问数卡片一样）。"""
    p, base = d.get("payload") or {}, (d.get("info") or {}).get("base") or "CNY"
    if d.get("problems"):
        return ["**问账本**", "- ⚠️ 没算成：" + "；".join(esc(x) for x in d["problems"])]
    fn = ANSWERS.get(p.get("topic"))
    out = fn(p, n, base) if fn else ["**问账本**", "看不懂问的是什么"]
    missing = p.get("missing") or []
    if missing:
        out.append(f"⚠️ 缺{'、'.join(calc.currency_name(c) for c in missing)}的汇率，折成{calc.currency_name(base)}的数不全")
    return out


def table(head: list[str], rows: list[list[str]], right: set[int] = frozenset()) -> list[str]:
    """markdown 的表；right 是靠右的几列（数）。"""
    cells = lambda r: "| " + " | ".join(str(x).replace("\n", " ") for x in r) + " |"
    return [cells(head), "| " + " | ".join("---:" if k in right else "---" for k in range(len(head))) + " |", *map(cells, rows)]


def _loans(p: dict, n: Names, base: str) -> list[str]:
    rows = p.get("rows") or []
    title = f"**{esc(rows[0]['name'])}还欠多少**" if len(rows) == 1 else "**贷款还欠多少**"
    if not rows:
        return [title, "没有没还完的贷款"]
    body = []
    for r in rows:
        nxt = r.get("next")
        when = (f"下一期 {n.day(nxt['due'])} 应还 {amt(nxt['payment'], r['currency'])}" if nxt else "还清了")
        body.append([esc(r["name"]), amt(r["remaining"], r["currency"]), when, f"{r['done']}/{r['periods']} 期"])
    out = [title, "", *table(["贷款", "还欠", "下一期", "已还"], body, {1})]
    if len(rows) > 1:
        out += ["", f"一共还欠 {base_money(p.get('total_base'), base)}"]
    return out


def _upcoming(p: dict, n: Names, base: str) -> list[str]:
    items = p.get("items") or []
    title = f"**{n.day(p.get('from'))} 到 {n.day(p.get('to'))} 要还、要扣的**"
    if not items:
        return [title, "这几天没有要还的贷款、要扣的定投"]
    body = []
    for r in items:
        when = f"{n.day(r['due'])}–{n.day(r['last'])}" if r["kind"] == "dca_daily" else n.day(r["due"])
        what = {"loan": "还款", "dca_daily": "每个交易日", "dca": "定投"}.get(r["kind"], "")
        status = (f"扣了 {r['done_days']}/{r['days']} 天" if r["kind"] == "dca_daily"
                  else ("还了" if r["kind"] == "loan" else "扣了") if r["done"]
                  else "还没确认" if str(r["due"]) < n.today.isoformat() else "")
        body.append([when, f"{esc(r['name'])} {what}", amt(r["amount"], r["currency"]), status])
    return [title, "", *table(["日子", "什么", "金额", ""], body, {2}), "",
            f"一共 {base_money(p.get('total_base'), base)}，还没还、没扣的 {base_money(p.get('left_base'), base)}"]


def _transit(p: dict, n: Names, base: str) -> list[str]:
    rows = p.get("rows") or []
    if not rows:
        return ["**在路上的汇款**", "没有在路上的汇款，都到了"]
    body = [[n.day(r["on_date"]), f"{n.account(r['from_account'])} → {n.account(r['to_account'])}",
             amt(r["from_amount"], r["from_currency"]), "超过 5 个工作日" if r.get("transit_overdue") else ""] for r in rows]
    out = ["**在路上的汇款**", "", *table(["汇出", "从哪到哪", "金额", ""], body, {2})]
    if len(rows) > 1:
        out += ["", f"一共 {base_money(p.get('total_base'), base)}"]
    return out


def _accounts(p: dict, n: Names, base: str) -> list[str]:
    rows, top = p.get("rows") or [], p.get("top")
    one = len(rows) == 1 and not top
    out = [f"**{esc(rows[0]['name'])}现在有多少**" if one else "**账户现在有多少**"]
    if top:
        transit = f"（含在路上的 {base_money(top['in_transit'], base)}）" if _dec(top.get("in_transit")) else ""
        out += [f"- 净资产：{base_money(top['net_worth'], base)}", f"- 资产：{base_money(top['assets'], base)}{transit}",
                f"- 负债：{base_money(top['debt'], base)}"]
    if not rows:
        return out + ["这个账户里没有钱"]
    body = []
    for r in rows:
        money = "、".join(amt(x["value"], x["currency"]) for x in r["rows"])
        if any(x["currency"] != base for x in r["rows"]) and _dec(r.get("value_base")):
            money += f"（≈ {base_money(r['value_base'], base)}）"
        when = f"{n.day(r['updated_on'])} 填的" if r.get("updated_on") and r.get("method") == "balance" else ""
        body.append([esc(r["name"]), money, when + ("，很久没填了" if r.get("stale") else "")])
    return out + ["", *table(["账户", "有多少", ""], body, {1})]


def _month(p: dict, n: Names, base: str) -> list[str]:
    c = p.get("components") or {}
    get = lambda k: _dec(c.get(k)) or Decimal(0)
    month = str(p.get("month") or "")
    name = (f"{int(month[5:7])} 月" if month[:4] == str(n.today.year) else f"{month[:4]} 年 {int(month[5:7])} 月") if len(month) >= 7 else month
    out = [f"**{name}的账{'（到 ' + n.day(p.get('to')) + '）' if p.get('partial') else ''}**"]
    items = p.get("income_items") or []
    out.append(f"- 收入：{base_money(get('income'), base)}" + (f"（{'、'.join(esc(i['name']) for i in items)}）" if items else ""))
    if get("other_in"):
        out.append(f"- 其他进来的：{base_money(get('other_in'), base)}")
    out.append(f"- 花销：{base_money(-get('spend'), base)}")
    out.append(f"- 投资涨跌：{signed(get('invest'), base)}")
    out.append(f"- 汇率涨跌：{signed(get('fx'), base)}")
    out.append(f"- 利息和费用：{signed(get('interest') + get('costs'), base)}")
    out.append(f"- 净资产：{signed(p.get('change'), base)}，{'现在' if p.get('partial') else '月底'} {base_money(p.get('net_end'), base)}")
    return out


def _span(p: dict, n: Names) -> str:
    return f"{n.day(p.get('from'))} 到 {n.day(p.get('to'))}"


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


def _trades(p: dict, n: Names, base: str) -> list[str]:
    out = [f"**{_span(p, n)} 平掉的交易{'（只看 ' + esc(p['symbol']) + '）' if p.get('symbol') else ''}**"]
    for r in p.get("rows") or []:
        if r.get("empty"):
            out += ["", f"{esc(r['name'])}：还没有交易日志，先在「设置」页签导入"]
            continue
        out += ["", f"**{esc(r['name'])}**（交易日志到 {n.day(r.get('as_of'))}）"]
        if not r.get("count"):
            out.append("- 这段日子没有平掉的交易" + (f"，还拿着 {r['open']} 笔" if r.get("open") else ""))
            continue
        out.append(f"- 平了 {r['count']} 笔：赚 {r['wins']} 笔、亏 {r['losses']} 笔，胜率 {pct(r.get('win_rate'))}")
        out.append(f"- 净盈亏：{usd(r.get('net'), sign=True)}" + (f"（手续费 {usd(r['fees'])}）" if _dec(r.get("fees")) else ""))
        out.append(f"- 盈亏比 {_ratio(r.get('payoff'))}，利润因子 {_ratio(r.get('profit_factor'))}")
        best, worst = r.get("largest_win"), r.get("largest_loss")
        if best or worst:
            out.append("- " + "；".join(
                f"{label} {esc(t['label'])} {usd(t['pnl'], sign=True)}（{n.day(t['exit_date'])}）"
                for label, t in (("最大的一笔赚", best), ("最大的一笔亏", worst)) if t))
        if r.get("open"):
            out.append(f"- 还拿着 {r['open']} 笔")
    return out


def _invest(p: dict, n: Names, base: str) -> list[str]:
    rows = p.get("rows") or []
    bench = p.get("bench")
    # 手机上表格窄：基准的收益率写在收益率那一格的括号里，不另占一列
    body = [[r["label"], signed(r.get("gain"), base),
             pct(r.get("return_pct")) + (f"（{esc(bench)} {pct(r['bench_return_pct'])}）" if bench and r.get("bench_return_pct") is not None else ""),
             pct(r.get("max_drawdown"))] for r in rows]
    return ["**投资收益**", "", *table(["时间段", "投资涨跌", "收益率", "最大回撤"], body, {1, 2, 3})]


def _moves(p: dict, n: Names, base: str) -> list[str]:
    from .chat import MOVE_TOPICS
    kind = MOVE_TOPICS.get(p.get("kind") or "", "")
    who = f"{n.account(p['account'])}的" if p.get("account") else ""
    title = f"**{_span(p, n)} {who}{kind or ''}流水**"
    rows = p.get("rows") or []
    if not rows:
        return [title, "这段日子没有" + (kind or "流水")]
    body = []
    for r in rows:
        what = ("收入" + (f" · {esc(r['income_name'])}" if r.get("income_name") else "")) if r["kind"] == "income" \
            else MOVE_KINDS.get(r["kind"], "定投" if r["kind"] == "dca" else r["kind"]) + \
            ("带换汇" if r.get("with_fx") and r["kind"] in ("transfer", "remit", "deposit", "withdraw") else "")
        if r.get("in_transit"):
            what += "（在路上）"
        frm = "" if r.get("from_account") is None else f"{n.account(r['from_account'])} {amt(r['from_amount'], r['from_currency'])}"
        to = "" if r.get("to_account") is None else f"{n.account(r['to_account'])} {amt(r['to_amount'], r['to_currency'])}"
        body.append([n.day(r["on_date"]), what, frm, to])
    out = [title, "", *table(["日期", "什么", "从", "到"], body)]
    if p.get("more"):
        out += ["", f"还有 {p['more']} 条，去流水页签看"]
    return out


def _rates(p: dict, n: Names, base: str) -> list[str]:
    out = [f"**{n.day(p.get('on_date'))} 的汇率**"]
    for r in p.get("rows") or []:
        name = calc.currency_name(r["currency"])
        if r.get("rate") is None:
            out.append(f"- {name}：还没取到")
            continue
        late = f"（用的 {n.day(r['date'])} 的）" if r.get("date") and str(r["date"])[:10] != str(p.get("on_date"))[:10] else ""
        out.append(f"- 1 {name} = {_rate(_dec(r['rate']))} 人民币{late}")
    return out


ANSWERS = {"loans": _loans, "upcoming": _upcoming, "transit": _transit, "accounts": _accounts, "month": _month,
           "trades": _trades, "invest": _invest, "moves": _moves, "rates": _rates}


# ---------- 一轮对话 → 一条回复 ----------

def turn(message: dict, n: Names, find=lambda _id: None) -> tuple[str, dict | None]:
    """对话的一轮（模型那条消息和它的草稿）写成一条 markdown 和按钮（没有能存的草稿时按钮是 None）。"""
    parts = []
    if (message.get("content") or "").strip():
        parts.append(esc(message["content"].strip()))
    for d in message.get("drafts") or []:
        parts.append("\n".join(answer(d, n) if d["kind"] == "answer" else draft(d, n, find)))
    text = "\n\n".join(parts) or "（模型什么都没说）"
    return text, keyboard(savable(message.get("drafts") or []))


def savable(drafts: list[dict]) -> list[dict]:
    """能直接存的：还没存、没问题、不是问数的。"""
    return [d for d in drafts if d["kind"] != "answer" and d["status"] == "pending" and not d.get("problems")]


def keyboard(drafts: list[dict]) -> dict | None:
    """按钮：一张一行「存 12」「不要 12」，两张以上多一行「全存」「都不要」。按钮是「指令」，点了把 data 当成一句发过来。"""
    if not drafts:
        return None
    ids = [str(d["id"]) for d in drafts]
    if len(ids) == 1:
        rows = [[("存", f"存 {ids[0]}", 4), ("不要", f"不要 {ids[0]}", 0)]]
    else:
        rows = [[(f"存 {i}", f"存 {i}", 1), (f"不要 {i}", f"不要 {i}", 0)] for i in ids] if len(ids) <= MAX_ROWS else []
        rows.append([("全存", "存 " + " ".join(ids), 4), ("都不要", "不要 " + " ".join(ids), 0)])
    return {"content": {"rows": [{"buttons": [_button(f"{k}-{j}", label, data, style) for j, (label, data, style) in enumerate(row)]}
                                 for k, row in enumerate(rows)]}}


def _button(bid: str, label: str, data: str, style: int) -> dict:
    return {"id": bid, "render_data": {"label": label, "visited_label": label, "style": style},
            "action": {"type": 2, "permission": {"type": 2}, "data": data, "enter": True,
                       "unsupport_tips": f"这个版本的 QQ 点不了按钮，直接回「{data}」"}}
