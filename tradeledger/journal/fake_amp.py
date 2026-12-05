"""编的 AMP 月结单（PDF）：只给测试和检查页面（scripts/demo_data.py）用。排版照 AMP 月结单的样子（每个字放在同样的位置，
买、卖两列只靠位置区分），姓名、账号、成交、价格、费用都是编的。走的是和真的一样的路：PDF → amp.read_pdf → amp.parse_file。"""
from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

NAME, ACCOUNT = "DEMO TRADER", "900123"
SIZE = 6.5  # 字号（和 AMP 的月结单差不多大）
TOP, BOTTOM, STEP = 20.0, 800.0, 7.7  # 每页从上往下写，行距
# Helvetica 的字宽（千分之一字号）：右对齐的数字、隔开写的标题要算准；小写字母只拿来别让两个词挨上
WIDTHS = {**{c: 556 for c in "0123456789"}, ".": 278, ",": 278, "-": 333, "/": 278, ":": 278, "&": 667, " ": 278,
          "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722, "I": 278, "J": 500, "K": 667,
          "L": 556, "M": 833, "N": 722, "O": 778, "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722, "V": 667,
          "W": 944, "X": 667, "Y": 667, "Z": 611}
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


@dataclass(frozen=True)
class Product:
    description: str  # 月结单里的写法，后面接合约月份
    market: str
    level: float      # 编的起始价
    tick: float
    multiplier: float
    fees: tuple[float, float, float, float, float]  # 每边：交易所费、NFA 费、清算费、路由费、佣金（编的）
    digits: int
    months: str       # 合约月份：quarterly、even、monthly


PRODUCTS = {
    "MES": Product("MES Future", "CME", 6100.0, 0.25, 5, (0.35, 0.02, 0.13, 0.10, 0.02), 2, "quarterly"),
    "MNQ": Product("MNQ Future", "CME", 21800.0, 0.25, 2, (0.35, 0.02, 0.13, 0.10, 0.02), 2, "quarterly"),
    "MGC": Product("MGC1 future", "COMEX", 3350.0, 0.1, 10, (0.55, 0.02, 0.20, 0.10, 0.02), 1, "even"),
    "MCL": Product("MCL Future", "NYMEX", 66.0, 0.01, 100, (0.45, 0.02, 0.18, 0.10, 0.02), 2, "monthly"),
    "ES": Product("E-Mini S&P 500", "CME", 6100.0, 0.25, 50, (1.38, 0.02, 0.50, 0.10, 0.25), 5, "quarterly"),
}
WEIGHTS = {"MES": 0.5, "MNQ": 0.2, "MGC": 0.15, "MCL": 0.1, "ES": 0.05}
FEE_LABELS = ("Exchange", "NFA", "Clearing.", "CQG TRF", "Commission")


def width(text: str) -> float:
    return sum(WIDTHS.get(c, 556) for c in text) * SIZE / 1000


def money(x: float) -> str:
    return f"{abs(x):,.2f}"


def dc(x: float) -> str:
    return "CR" if x >= 0 else "DR"


def day_text(d: date) -> str:
    return f"{d.day:02d}-{MONTHS[d.month - 1]}-{d:%y}"


def spaced(text: str) -> str:
    """T R A D E S 这种：字母之间一个空，词之间五个空（Tj 里的空格就是 PDF 里的空白；AMP 的是字母间隔 4、词间隔 12）。"""
    return "     ".join(" ".join(word) for word in text.split(" "))


# ---------- 编交易 ----------

@dataclass
class Fill:
    day: date
    number: int
    root: str
    contract: str  # 合约月份：JUN 26
    expiry: date
    side: str      # BUY / SELL
    qty: int
    price: float


@dataclass
class Book:
    fills: list[Fill] = field(default_factory=list)
    flows: list[tuple[date, str, float]] = field(default_factory=list)  # (日期, 摘要, 金额)


def _third_friday(year: int, month: int) -> date:
    d = date(year, month, 15)
    return d + timedelta(days=(4 - d.weekday()) % 7)


def _contract(root: str, day: date) -> tuple[str, date]:
    """离到期还有一周以上的最近一个合约月份。"""
    kind = PRODUCTS[root].months
    for k in range(0, 15):
        y, m = day.year + (day.month - 1 + k) // 12, (day.month - 1 + k) % 12 + 1
        if (kind == "quarterly" and m % 3) or (kind == "even" and m % 2):
            continue
        expiry = _third_friday(y, m) if kind == "quarterly" else (date(y, m, 1) - timedelta(days=4 if kind == "even" else 12))
        if expiry > day + timedelta(days=7):
            return f"{MONTHS[m - 1]} {y % 100:02d}", expiry
    raise AssertionError("no contract")


def book(seed: int = 5, start: date = date(2026, 6, 1), end: date = date(2026, 11, 30), quiet: tuple[str, ...] = ("2026-09",)) -> Book:
    """编几个月的日内交易：一天 1 到 6 笔，MES 最多，也有 MNQ、MGC、MCL、ES；有加仓、分批平仓、多空反手、隔夜的。
    quiet 里的月份不交易、不出入金（给「缺月结单」用）。"""
    rng = random.Random(seed)
    out = Book()
    levels = {r: p.level for r, p in PRODUCTS.items()}
    number = 30_000_000
    days = [d.date() for d in pd.bdate_range(start, end) if d.strftime("%Y-%m") not in quiet]
    out.flows.append((days[0], f"ACH REQ Deposit {days[0].month}/{days[0].day}/{days[0].year}", 6000.0))
    carry: list[tuple] = []  # 隔夜的：(合约, 方向, 手数, 开仓价)
    for i, d in enumerate(days):
        for r in levels:
            levels[r] *= 1 + rng.gauss(0.0004, 0.009)
        if d.day <= 3 and not any(f[0].month == d.month and "CQG" in f[1] for f in out.flows):
            out.flows.append((d, f"{MONTHS[d.month - 1].title()}{d:%y} CQG CME NonPro Level 1 Bundled", -15.0))
        if i == len(days) // 2:
            out.flows.append((d, f"ACH Sent{d.month}/{d.day}/{d.year}", -2500.0))
        if i == len(days) * 3 // 4:
            out.flows.append((d, f"ACH REQ Deposit {d.month}/{d.day}/{d.year}", 1500.0))
        for root, side, qty, price in carry:  # 昨天留下的，开盘平掉
            number += rng.randrange(50, 900)
            p = PRODUCTS[root]
            exit_ = _round(price + (1 if side == "BUY" else -1) * rng.gauss(4, 12) * p.tick, p)
            out.fills.append(Fill(d, number, root, *_contract(root, d), "SELL" if side == "BUY" else "BUY", qty, exit_))
        carry = []
        if rng.random() > 0.5:
            continue
        for _ in range(rng.choice([1, 1, 2, 2, 3, 4, 6])):
            root = rng.choices(list(WEIGHTS), weights=list(WEIGHTS.values()))[0]
            p = PRODUCTS[root]
            contract, expiry = _contract(root, d)
            side = rng.choice(["BUY", "SELL"])
            other = "SELL" if side == "BUY" else "BUY"
            qty = rng.choices([1, 2, 3], weights=[7, 2, 1])[0]
            entry = _round(levels[root] * (1 + rng.gauss(0, 0.002)), p)
            sign = 1 if side == "BUY" else -1
            move = rng.gauss(-1.5, 22) if rng.random() < 0.52 else rng.gauss(14, 10) * rng.choice([1, -1])
            exit_ = _round(entry + sign * move * p.tick, p)
            legs = [(side, qty, entry)]
            shape = rng.random()
            if shape < 0.12 and qty == 1:  # 加仓
                legs.append((side, 1, _round(entry - sign * rng.randrange(2, 12) * p.tick, p)))
                legs.append((other, 2, exit_))
            elif shape < 0.22 and qty >= 2:  # 分批平仓
                legs.append((other, 1, _round(entry + sign * rng.randrange(2, 10) * p.tick, p)))
                legs.append((other, qty - 1, exit_))
            elif shape < 0.28:  # 反手：平掉的同时开反向，再平
                legs.append((other, qty * 2, exit_))
                legs.append((side, qty, _round(exit_ + sign * rng.gauss(0, 12) * p.tick, p)))
            elif shape < 0.31 and d.weekday() < 4 and i + 1 < len(days) and days[i + 1].month == d.month:  # 拿过夜
                number += rng.randrange(50, 900)
                out.fills.append(Fill(d, number, root, contract, expiry, side, qty, entry))
                carry.append((root, side, qty, entry))
                break  # 拿着过夜的这天不再做别的
            else:
                legs.append((other, qty, exit_))
            for s, q, price in legs:
                number += rng.randrange(50, 900)
                out.fills.append(Fill(d, number, root, contract, expiry, s, q, price))
    return out


def _round(x: float, p: Product) -> float:
    return round(round(x / p.tick) * p.tick, 6)


# ---------- 排版成月结单 ----------

class Page:
    def __init__(self):
        self.pages: list[list[tuple[float, float, str]]] = []
        self.y = BOTTOM

    def new(self, header: list[list[tuple[float, str, bool]]]) -> None:
        self.pages.append([])
        self.y = TOP
        for line in header:
            self.line(line, keep=True)

    def line(self, segments: list[tuple[float, str, bool]], keep: bool = False, gap: float = 0.0) -> bool:
        """一行：[(x, 字, 右对齐)]。写不下返回 False（调用的人翻页、补页眉再写）。"""
        if not keep and self.y + gap > BOTTOM:
            return False
        self.y += gap
        for x, text, right in segments:
            self.pages[-1].append((x - width(text) if right else x, self.y, text))
        self.y += STEP
        return True


def statement(book_: Book, month: str) -> bytes | None:
    """一个月的月结单（PDF）；这个月没有成交、出入金也照出一份（只有账户汇总）。"""
    y, m = map(int, month.split("-"))
    first = date(y, m, 1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    fills = [f for f in book_.fills if first <= f.day <= last]
    flows = [f for f in book_.flows if first <= f[0] <= last]
    opening = _cash_before(book_, first)
    out = Page()
    stamp = day_text(last)
    count = [0]

    def page_header() -> list:
        count[0] += 1
        if count[0] == 1:
            return [[(216, "MONTHLY STATEMENT", False)], [], [], [], [], [(384, NAME, False)], [(384, ACCOUNT, False)], [], [],
                    [(199, "Introduced By: AMP Trading", False)], [(510, f"PAGE : {count[0]}", False)], []]
        return [[(27, stamp, False), (384, ACCOUNT, False)], [(510, f"PAGE : {count[0]}", False)], []]

    def write(segments, repeat):
        if not out.line(segments):
            out.new(page_header() + repeat())
            out.line(segments)

    out.new(page_header())
    realized_total, fee_total = 0.0, 0.0
    blocks = _blocks(fills)
    if fills:
        heading = [(107, spaced("TRADES CONFIRMATIONS FROM") + f"     {day_text(first)}     T O     {day_text(last)}", False)]
        columns = [(18, "DATE", False), (60, "NUMBER", False), (107, "MARKET", False), (161, "BUY", False), (203, "SELL", False),
                   (237, "CONTRACT DESCRIPTION", False), (426, "TRADE PRICE", False), (480, "CCY", False), (510, "DEBIT/CREDIT", False)]
        state = {"day": None}
        repeat = lambda: [heading] + ([[(10, f"THE FOLLOWING TRADES HAVE BEEN EXECUTED AS OF {day_text(state['day'])}", False)], columns]
                                      if state["day"] else [])  # noqa: E731
        write(heading, repeat)
        buy_x, sell_x = 161 + width("BUY") + 4, 203 + width("SELL") + 8
        for (d, root, contract), group in blocks:
            p = PRODUCTS[root]
            if d != state["day"]:
                state["day"] = d
                write([(10, f"THE FOLLOWING TRADES HAVE BEEN EXECUTED AS OF {day_text(d)}", False)], repeat)
                write(columns, repeat)
            for f in sorted(group, key=lambda f: f.price):
                write([(10, day_text(d), False), (69, str(f.number), False), (102, p.market, False),
                       (buy_x if f.side == "BUY" else sell_x, str(f.qty), True), (237, f"{p.description} {contract}", False),
                       (464, f"{f.price:.{p.digits}f}", True), (480, "USD", False)], repeat)
            bought = sum(f.qty for f in group if f.side == "BUY")
            sold = sum(f.qty for f in group if f.side == "SELL")
            write([(10, "TOTAL", False), (buy_x, str(bought), True), (sell_x, str(sold), True), (237, "EX-", False),
                   (254, day_text(group[0].expiry), False)], repeat)
            sides = bought + sold
            for label, per in zip(FEE_LABELS, p.fees):
                fee = round(per * sides, 2)
                fee_total += fee
                write([(405, label, False), (480, "USD", False), (556, money(fee), True), (560, "DR", False)], repeat)
            for label, side in (("LONG", "BUY"), ("SHORT", "SELL")):
                rows = [f for f in group if f.side == side]
                if rows:
                    avg = sum(f.price * f.qty for f in rows) / sum(f.qty for f in rows)
                    write([(325, "AVERAGE", False), (359, label, False), (451, f"{avg:.5f}", True)], repeat)
        realized = _realized(book_, first, last)
        if realized:
            heading = [(136, spaced("PURCHASE & SALE FROM") + f"     {first:%m/%d/%y}     T O     {last:%m/%d/%y}", False)]
            columns = [(18, "DATE", False), (48, "TRADE NUMBER", False), (107, "MARKET", False), (153, "BUY", False),
                       (191, "SELL", False), (222, "CONTRACT DESCRIPTION", False), (417, "TRADE PRICE", False), (480, "CCY", False),
                       (510, "DEBIT/CREDIT", False)]
            state = {"day": None}
            repeat = lambda: [heading] + ([[(10, f"THE FOLLOWING PURCHASE & SALE HAVE BEEN MADE AS OF {day_text(state['day'])}", False)], columns]
                                          if state["day"] else [])  # noqa: E731
            write(heading, repeat)
            buy_x, sell_x = 153 + width("BUY") + 9, 191 + width("SELL") + 4
            for (d, root, contract), (amount, group) in realized.items():
                p = PRODUCTS[root]
                if d != state["day"]:
                    state["day"] = d
                    write([(10, f"THE FOLLOWING PURCHASE & SALE HAVE BEEN MADE AS OF {day_text(d)}", False)], repeat)
                    write(columns, repeat)
                for f in group:
                    write([(10, day_text(f.day), False), (69, str(f.number), False), (102, p.market, False),
                           (buy_x if f.side == "BUY" else sell_x, str(f.qty), True), (222, f"{p.description} {contract}", False),
                           (464, f"{f.price:.{p.digits}f}", True), (480, "USD", False)], repeat)
                bought = sum(f.qty for f in group if f.side == "BUY")
                write([(10, "TOTAL", False), (buy_x, str(bought), True), (sell_x, str(bought), True), (222, "EX-", False),
                       (239, day_text(group[0].expiry), False), (392, "P&S", False), (480, "USD", False),
                       (556, money(amount), True), (560, dc(amount), False)], repeat)
                realized_total += amount
    by_day = defaultdict(list)
    for d, text, amount in flows:
        by_day[d].append((text, amount))
    for d, rows in sorted(by_day.items()):
        heading = [(195, spaced("JOURNAL ENTRIES AS OF") + f"     {day_text(d)}", False)]
        write(heading, lambda: [])
        write([(23, "DATE", False), (52, "VALUE DATE", False), (107, "PAYMENTS TYPE", False), (216, "DESCRIPTION", False),
               (430, "REG", False), (447, "CCY", False), (501, "DEBIT/CREDIT", False)], lambda: [])
        for text, amount in rows:
            write([(14, day_text(d), False), (60, day_text(d), False), (107, "Payments", False), (216, text, False), (430, "01", False),
                   (447, "USD", False), (539, money(amount), True), (543, dc(amount), False)], lambda: [])
        total = sum(a for _, a in rows)
        write([(14, "TOTAL", False), (430, "01", False), (447, "USD", False), (539, money(total), True), (543, dc(total), False)], lambda: [])
    payments = sum(a for _, _, a in flows)
    cash = round(opening + payments + realized_total - fee_total, 2)
    summary = [[(136, f"Account Summary from {first:%m/%d/%y} to {last:%m/%d/%y}", False)],
               [(18, "Processed exchanges : NYMEX,COMEX,CME", False)], [(18, "Non-processed exchanges :", False)],
               [(195, "Reg. USD", False), (296, "BASE CURRENCY USD", False)],
               [(18, "SPOT RATE", False), (249, "1.00000000000000", True), (371, "1.00000000000000", True)]]
    values = [("ACCOUNT CASH BALANCE", opening), ("PAYMENTS/RECEIPTS", payments), ("REALIZED PROFIT/LOSS", realized_total),
              ("PREMIUMS", 0.0), ("NEW CASH BALANCE", cash), ("OPEN TRADE EQUITY", 0.0), ("TOTAL EQUITY", cash),
              ("OPTION MARKET VALUE", 0.0), ("NET LIQUIDATING VALUE", cash), ("MAINTENANCE MARGIN", 0.0), ("INITIAL MARGIN", 0.0)]
    for label, value in values:
        if label == "PAYMENTS/RECEIPTS" and not flows:
            continue
        summary.append([(18, label, False), (254, money(value), True), (258, dc(value), False), (375, money(value), True),
                        (380, dc(value), False)])
    for i, line in enumerate(summary):
        if not out.line(line, gap=STEP * 2 if i == 0 else 0.0):
            out.new(page_header())
            out.line(line)
    return _pdf(out.pages)


def _blocks(fills: list[Fill]) -> list[tuple[tuple, list[Fill]]]:
    groups: dict[tuple, list[Fill]] = defaultdict(list)
    for f in fills:
        groups[(f.day, f.root, f.contract)].append(f)
    return sorted(groups.items(), key=lambda kv: (kv[0][0], min(f.number for f in kv[1])))


def _realized(book_: Book, first: date, last: date) -> dict[tuple, tuple[float, list[Fill]]]:
    """按先进先出（单号先后）算每天每个合约平掉的盈亏（不扣费）：{(日期, 品种, 合约月份): (盈亏, 当天那个合约的成交)}。"""
    lots: dict[tuple, list] = defaultdict(list)
    out: dict[tuple, list] = {}
    for f in sorted(book_.fills, key=lambda f: (f.day, f.number)):
        key = (f.root, f.contract)
        sign = 1 if f.side == "BUY" else -1
        left = f.qty
        gained = 0.0
        while left and lots[key] and (lots[key][0][0] > 0) != (sign > 0):
            q, price = lots[key][0]
            take = min(left, abs(q))
            gained += (f.price - price) * take * (1 if q > 0 else -1) * PRODUCTS[f.root].multiplier
            left -= take
            lots[key][0][0] = q - take * (1 if q > 0 else -1)
            if lots[key][0][0] == 0:
                lots[key].pop(0)
        if left:
            lots[key].append([sign * left, f.price])
        if first <= f.day <= last and left != f.qty:
            row = out.setdefault((f.day, f.root, f.contract), [0.0, []])
            row[0] += gained
    for (d, root, contract), row in out.items():
        row[1] = [f for f in book_.fills if f.day == d and f.root == root and f.contract == contract]
        row[0] = round(row[0], 2)
    return {k: (v[0], v[1]) for k, v in sorted(out.items(), key=lambda kv: (kv[0][0], min(f.number for f in kv[1][1])))}


def _cash_before(book_: Book, day: date) -> float:
    """day 以前的现金：出入金 + 平仓盈亏 − 交易费用（月结单的期初）。"""
    flows = sum(a for d, _, a in book_.flows if d < day)
    realized = sum(v[0] for v in _realized(book_, date.min, day - timedelta(days=1)).values())
    fees = sum(round(per * sum(f.qty for f in group), 2) for (d, root, _), group in _blocks(book_.fills) if d < day
               for per in PRODUCTS[root].fees)
    return round(flows + realized - fees, 2)


def statements(seed: int = 5, start: date = date(2026, 6, 1), end: date = date(2026, 11, 30),
               quiet: tuple[str, ...] = ("2026-09",)) -> list[tuple[str, bytes]]:
    """编的几份月结单：[(文件名, PDF)]，文件名照 AMP 下载的样子；quiet 的月份没有交易，也不出月结单（页面上提示缺这个月）。"""
    b = book(seed, start, end, quiet)
    out = []
    month = start.replace(day=1)
    while month <= end:
        key = month.strftime("%Y-%m")
        if key not in quiet:
            out.append((f"{key}-01_MonthlyStatement.pdf", statement(b, key)))
        month = (month + timedelta(days=32)).replace(day=1)
    return out


# ---------- 写成 PDF ----------

def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf(pages: list[list[tuple[float, float, str]]], height: float = 841.0) -> bytes:
    """最简单的 PDF：A4，一种字体（Helvetica），每个词按 (左, 从上往下的位置) 摆好。"""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for words in pages:
        stream = f"BT /F1 {SIZE:g} Tf\n" + "".join(f"1 0 0 1 {x:.2f} {height - y - SIZE:.2f} Tm ({_escape(t)}) Tj\n" for x, y, t in words) + "ET"
        objects.append(f"<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 {height:g}] /Resources << /Font << /F1 3 0 R >> >> "
                       f"/Contents {len(objects)} 0 R >>")
        kids.append(len(objects))
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out
