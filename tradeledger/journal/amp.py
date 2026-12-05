"""AMP Futures 的月结单（PDF）：逐笔成交、经纪商配好的平仓盈亏、出入金和行情费、月末权益（方案第 21 节、第 5 节「期货」）。

月结单里每笔成交有交易日、单号、交易所、买卖手数、合约、成交价，没有成交时间；单号按成交先后递增，同一天里按单号排先后
（经纪商自己配平仓盈亏也是挨着的单号配在一起）。交易所费、NFA 费、清算费、路由费、佣金按「一天一个合约」合计，按手数摊到
每笔成交上。经纪商配好的平仓盈亏（PURCHASE & SALE）只拿来核对自己按先进先出配的，不当数据用。

上传的是 PDF：先按字的位置读成一行一行的字（read_pdf），买、卖两列只靠位置区分，这里写成 BUY 2、SELL 1；去掉姓名和账号
那几行再存进库（账本不存完整账号），以后照存下的字解析（parse_file），不用再读 PDF。
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from .account import CashFlow
from .journal import Execution
from .schwab import ParseResult

MARK = "# AMP 月结单（按位置读出的字，去掉了姓名和账号）"
MONTH_CODES = {"JAN": "F", "FEB": "G", "MAR": "H", "APR": "J", "MAY": "K", "JUN": "M",
               "JUL": "N", "AUG": "Q", "SEP": "U", "OCT": "V", "NOV": "X", "DEC": "Z"}


@dataclass(frozen=True)
class Spec:
    name: str        # 品种
    exchange: str
    multiplier: float  # 合约乘数：每点多少美元
    tick: float        # 最小变动价位

    @property
    def tick_value(self) -> float:
        return self.multiplier * self.tick


# 常见的 CME 集团合约。不在这里的按月结单的平仓盈亏倒推乘数（parse_file），最小变动价位不知道就不算跳数
CONTRACTS: dict[str, Spec] = {
    "ES": Spec("E-mini 标普 500", "CME", 50, 0.25),
    "MES": Spec("微型标普 500", "CME", 5, 0.25),
    "NQ": Spec("E-mini 纳斯达克 100", "CME", 20, 0.25),
    "MNQ": Spec("微型纳斯达克 100", "CME", 2, 0.25),
    "RTY": Spec("E-mini 罗素 2000", "CME", 50, 0.1),
    "M2K": Spec("微型罗素 2000", "CME", 5, 0.1),
    "YM": Spec("E-mini 道琼斯", "CBOT", 5, 1),
    "MYM": Spec("微型道琼斯", "CBOT", 0.5, 1),
    "GC": Spec("黄金", "COMEX", 100, 0.1),
    "MGC": Spec("微型黄金", "COMEX", 10, 0.1),
    "SI": Spec("白银", "COMEX", 5000, 0.005),
    "SIL": Spec("微型白银", "COMEX", 1000, 0.005),
    "HG": Spec("铜", "COMEX", 25000, 0.0005),
    "CL": Spec("WTI 原油", "NYMEX", 1000, 0.01),
    "MCL": Spec("微型 WTI 原油", "NYMEX", 100, 0.01),
    "NG": Spec("天然气", "NYMEX", 10000, 0.001),
    "6E": Spec("欧元", "CME", 125000, 0.00005),
    "M6E": Spec("微型欧元", "CME", 12500, 0.0001),
    "MBT": Spec("微型比特币", "CME", 0.1, 5),
    "MET": Spec("微型以太坊", "CME", 0.1, 0.5),
}
ALIASES = {"MGC1": "MGC"}  # 月结单里的写法 → 交易所的代码
# 有的合约月结单写全名（E-Mini S&P 500 JUN 26），不写代码：全名（小写）→ 品种代码
NAMES = {"e-mini s&p 500": "ES", "e-mini nasdaq 100": "NQ", "e-mini nasdaq-100": "NQ", "e-mini russell 2000": "RTY",
         "e-mini dow": "YM", "e-mini dow ($5)": "YM", "micro e-mini s&p 500": "MES", "micro e-mini nasdaq-100": "MNQ",
         "micro e-mini nasdaq 100": "MNQ", "micro e-mini russell 2000": "M2K", "micro e-mini dow": "MYM",
         "gold": "GC", "micro gold": "MGC", "crude oil": "CL", "micro crude oil": "MCL", "micro wti crude oil": "MCL"}

# 每天每个合约的几项费用：月结单的写法 → 存的代号
FEE_KEYS = {"exchange": "exchange", "nfa": "nfa", "clearing": "clearing", "cqg trf": "routing", "commission": "commission"}
FEE_NAMES = {"exchange": "交易所费", "nfa": "NFA 费", "clearing": "清算费", "routing": "路由费", "commission": "佣金"}

DATE = r"\d{2}-[A-Z]{3}-\d{2}"
AMOUNT = r"[\d,]+\.\d+"
FILL = re.compile(rf"(?P<date>{DATE}) (?P<number>\d+) (?P<market>\S+) (?P<side>BUY|SELL) (?P<qty>\d+) "
                  rf"(?P<desc>.+?) (?P<price>\d+(?:\.\d+)?) (?P<ccy>[A-Z]{{3}})$")
TOTAL = re.compile(rf"TOTAL(?: BUY (?P<buy>\d+))?(?: SELL (?P<sell>\d+))? EX- (?P<expiry>{DATE})"
                   rf"(?: P&S (?P<ccy>[A-Z]{{3}}) (?P<amount>{AMOUNT}) (?P<dc>DR|CR))?$")
FEE = re.compile(rf"(?P<label>[A-Za-z][A-Za-z .]*?) (?P<ccy>[A-Z]{{3}}) (?P<amount>{AMOUNT}) (?P<dc>DR|CR)$")
PAYMENT = re.compile(rf"(?P<date>{DATE}) (?P<value>{DATE}) Payments (?P<desc>.+?) (?P<reg>\d{{2}}) (?P<ccy>[A-Z]{{3}}) "
                     rf"(?P<amount>{AMOUNT}) (?P<dc>DR|CR)$")
SUMMARY_KEYS = {"ACCOUNT CASH BALANCE": "opening_cash", "PAYMENTS/RECEIPTS": "payments", "REALIZED PROFIT/LOSS": "realized",
                "PREMIUMS": "premiums", "NEW CASH BALANCE": "cash", "OPEN TRADE EQUITY": "open_equity",
                "TOTAL EQUITY": "total_equity", "OPTION MARKET VALUE": "option_value",
                "NET LIQUIDATING VALUE": "equity", "MAINTENANCE MARGIN": "maintenance_margin", "INITIAL MARGIN": "initial_margin"}
SUMMARY = re.compile(rf"(?P<key>{'|'.join(re.escape(k) for k in SUMMARY_KEYS)}) (?P<amount>-?{AMOUNT}) (?P<dc>DR|CR)\b")
DESCRIPTION = re.compile(r"(?P<root>[A-Z0-9]+) [Ff]uture (?P<month>[A-Z]{3}) (?P<year>\d{2})")
NAMED = re.compile(r"(?P<name>.+?) (?P<month>[A-Z]{3}) (?P<year>\d{2})")


def _day(text: str) -> date:
    return datetime.strptime(text, "%d-%b-%y").date()


def _us_day(text: str) -> date:
    return datetime.strptime(text, "%m/%d/%y").date()


def _signed(amount: str, dc: str) -> float:
    value = float(amount.replace(",", ""))
    return value if dc == "CR" else -value


def contract(description: str) -> tuple[str, str] | None:
    """月结单的合约写法 → (代码, 品种代码)：MES Future MAR 26 → MESH26、MES；MGC1 future APR 26 → MGCJ26、MGC；
    E-Mini S&P 500 JUN 26 → ESM26、ES。认不出的是 None。"""
    text = description.strip()
    if found := DESCRIPTION.fullmatch(text):
        root = ALIASES.get(found["root"], found["root"])
    elif (found := NAMED.fullmatch(text)) and found["name"].lower() in NAMES:
        root = NAMES[found["name"].lower()]
    else:
        return None
    if found["month"] not in MONTH_CODES:
        return None
    return f"{root}{MONTH_CODES[found['month']]}{found['year']}", root


# ---------- PDF → 一行一行的字 ----------

def read_pdf(raw: bytes) -> str:
    """按字的位置读出月结单的每一行：同一行的字按横坐标排好、按空隙分词；表头 BUY、SELL 两列下面的数量写成 BUY 2、SELL 1；
    T R A D E S 这种隔开写的标题并成一个词；去掉第一页的姓名和账号、以后每页页眉上的账号。不是 AMP 的月结单抛 ValueError。"""
    from pdfminer.high_level import extract_pages
    from pdfminer.pdfparser import PDFSyntaxError
    from pdfminer.psparser import PSException

    try:
        pages = [_page_lines(page) for page in extract_pages(io.BytesIO(raw))]
    except (PDFSyntaxError, PSException, ValueError, TypeError, KeyError) as e:
        raise ValueError("读不了这个 PDF") from e
    flat = [" ".join(w for w, _, _ in line) for page in pages for line in page]
    if not any(line.startswith("MONTHLY STATEMENT") for line in flat) or not any("AMP" in line and "Introduced" in line for line in flat):
        raise ValueError("看起来不是 AMP 的月结单（PDF）")
    account = _account_number(pages[0])
    out = [MARK]
    columns: tuple[float, float] | None = None
    for number, lines in enumerate(pages, 1):
        out.append(f"=== PAGE {number} ===")
        skip = _private_lines(lines, account) if number == 1 else set()
        for i, words in enumerate(lines):
            if i in skip:
                continue
            texts = [w for w, _, _ in words]
            if "BUY" in texts and "SELL" in texts and "MARKET" in texts:
                columns = (words[texts.index("BUY")][2], words[texts.index("SELL")][2])
            line = _sided(words, columns)
            line = " ".join(w for w in line if w != account)
            if line:
                out.append(line)
    return "\n".join(out) + "\n"


def _chars(obj):
    from pdfminer.layout import LTChar
    if isinstance(obj, LTChar):
        yield obj
    elif hasattr(obj, "__iter__"):
        for child in obj:
            yield from _chars(child)


def _page_lines(page) -> list[list[tuple[str, float, float]]]:
    """一页的字：[[(词, 左, 右)]]，从上到下。纵坐标差 2 以内算同一行，同一行里空隙超过 1.5 断成两个词。"""
    chars = sorted(((page.height - c.y1, c.x0, c.x1, c.get_text()) for c in _chars(page)), key=lambda c: (c[0], c[1]))
    rows: list[list[tuple]] = []
    for c in chars:
        if rows and c[0] - rows[-1][0][0] <= 2:
            rows[-1].append(c)
        else:
            rows.append([c])
    out = []
    for row in rows:
        words: list[list] = []
        for _, x0, x1, text in sorted(row, key=lambda c: c[1]):
            if text.isspace():
                if words and words[-1][0]:
                    words.append(["", x1, x1])
                continue
            if words and words[-1][0] and x0 - words[-1][2] <= 1.5:
                words[-1][0] += text
                words[-1][2] = x1
            elif words and not words[-1][0]:
                words[-1] = [text, x0, x1]
            else:
                words.append([text, x0, x1])
        words = [w for w in words if w[0]]
        if words:
            out.append([tuple(w) for w in _join_spaced(words)])
    return out


def _join_spaced(words: list[list]) -> list[list]:
    """T R A D E S 这种一个字母一个词、字母之间空隙小的，并成一个词。"""
    out: list[list] = []
    for w in words:
        single = len(w[0]) == 1 and w[0].isalpha()
        if single and out and out[-1][3] and w[1] - out[-1][2] < 6:
            out[-1][0] += w[0]
            out[-1][2] = w[2]
        else:
            out.append([w[0], w[1], w[2], single])
    return [w[:3] for w in out]


def _account_number(lines: list[list[tuple]]) -> str:
    """第一页抬头里单独一行的那串数字就是账号。"""
    for words in lines:
        if any(w == "Introduced" for w, _, _ in words):
            break
        if len(words) == 1 and re.fullmatch(r"\d{4,12}", words[0][0]):
            return words[0][0]
    raise ValueError("月结单的抬头里没找到账号，看起来不是 AMP 的月结单")


def _private_lines(lines: list[list[tuple]], account: str) -> set[int]:
    """第一页抬头里「MONTHLY STATEMENT」和账号之间是姓名（可能几行），连账号那行一起去掉。"""
    start = next(i for i, words in enumerate(lines) if words[0][0] == "MONTHLY")
    end = next(i for i, words in enumerate(lines) if len(words) == 1 and words[0][0] == account)
    return set(range(start + 1, end + 1))


def _sided(words: list[tuple], columns: tuple[float, float] | None) -> list[str]:
    """成交行和 TOTAL 行：BUY、SELL 两列下面的数字（右对齐，看右边离哪个表头近）写成 BUY 2、SELL 1。"""
    texts = [w for w, _, _ in words]
    if columns is None or not texts:
        return texts
    fill = len(texts) > 4 and re.fullmatch(DATE, texts[0]) and texts[1].isdigit()
    if not (fill or (texts[0] == "TOTAL" and "EX-" in texts)):
        return texts
    start = 3 if fill else 1
    out, quantities = texts[:start], {}
    i = start
    while i < len(words) and words[i][0].isdigit():
        right = words[i][2]
        quantities["BUY" if abs(right - columns[0]) <= abs(right - columns[1]) else "SELL"] = words[i][0]
        i += 1
    for side in ("BUY", "SELL"):
        if side in quantities:
            out += [side, quantities[side]]
    return out + texts[i:]


# ---------- 存下的字 → 成交、流水、结单 ----------

@dataclass
class _Block:
    """一天一个合约的一组成交：TOTAL 那行收尾，后面跟着这一组的几项费用。"""
    day: date
    fills: list[dict] = field(default_factory=list)
    fees: dict[str, float] = field(default_factory=dict)
    expiry: date | None = None  # TOTAL 那行的到期日，读到了这一组就收尾了


def parse_file(name: str, text: str) -> ParseResult:
    """read_pdf 存下的字 → 成交（费用按手数摊好）、资金流水（入金、出金、行情费）、结单（月末权益、经纪商的平仓盈亏、
    几项费用的明细、每笔在第几页）。不是这种格式抛 ValueError。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != MARK:
        raise ValueError("不是 AMP 的月结单：月结单要传 PDF")
    result = ParseResult()
    blocks: list[_Block] = []
    ps: list[dict] = []
    flows: list[tuple[CashFlow, int]] = []
    summary: dict[str, float] = {}
    period: tuple[date, date] | None = None
    trades_period: tuple[date, date] | None = None
    section, page, day = "", 0, None
    block: _Block | None = None
    ps_lines: list[dict] = []
    for raw in lines[1:]:
        line = raw.strip()
        if m := re.fullmatch(r"=== PAGE (\d+) ===", line):
            page = int(m[1])
            continue
        if m := re.match(rf"TRADES CONFIRMATIONS FROM ({DATE}) TO ({DATE})", line):
            section, trades_period = "trades", (_day(m[1]), _day(m[2]))
            continue
        if line.startswith("PURCHASE & SALE FROM"):  # 每页页眉都有一行，翻页时接着上一页的那一组
            section = "ps"
            continue
        if line.startswith("JOURNAL ENTRIES AS OF"):
            section = "journal"
            continue
        if m := re.match(r"Account Summary from (\d{2}/\d{2}/\d{2}) to (\d{2}/\d{2}/\d{2})", line):
            section, period = "summary", (_us_day(m[1]), _us_day(m[2]))
            continue
        if m := re.match(rf"THE FOLLOWING (?:TRADES HAVE BEEN EXECUTED|PURCHASE & SALE HAVE BEEN MADE) AS OF ({DATE})", line):
            new_day = _day(m[1])
            if new_day != day:
                day, block = new_day, None
            continue
        if section == "trades":
            if m := FILL.fullmatch(line):
                if block is None or block.expiry:
                    block = _Block(_day(m["date"]))
                    blocks.append(block)
                block.fills.append({**m.groupdict(), "page": page})
            elif m := TOTAL.fullmatch(line):
                if block is None:
                    result.warnings.append(f"{name} 第 {page} 页：TOTAL 前面没有成交")
                    continue
                block.expiry = _day(m["expiry"])
                bought = sum(int(f["qty"]) for f in block.fills if f["side"] == "BUY")
                sold = sum(int(f["qty"]) for f in block.fills if f["side"] == "SELL")
                if (bought, sold) != (int(m["buy"] or 0), int(m["sell"] or 0)):
                    result.warnings.append(f"{name} 第 {page} 页：{block.day} 的成交合计和 TOTAL 那行对不上")
            elif (m := FEE.fullmatch(line)) and block is not None and block.expiry:
                key = FEE_KEYS.get(m["label"].strip().rstrip(".").lower(), "other")
                block.fees[key] = block.fees.get(key, 0.0) - _signed(m["amount"], m["dc"])
        elif section == "ps":
            if m := FILL.fullmatch(line):
                ps_lines.append(m.groupdict())
            elif (m := TOTAL.fullmatch(line)) and m["amount"]:
                ps.append(_realized(day, ps_lines, _signed(m["amount"], m["dc"])))
                ps_lines = []
        elif section == "journal":
            if m := PAYMENT.fullmatch(line):
                flows.append((_flow(_day(m["date"]), m["desc"], _signed(m["amount"], m["dc"])), page))
        elif section == "summary":
            if m := SUMMARY.match(line):
                summary[SUMMARY_KEYS[m["key"]]] = _signed(m["amount"], m["dc"])
    if period is None and trades_period is None:
        raise ValueError("月结单里没找到 Account Summary，看不出是哪个月的")
    result.coverage = period or trades_period
    pages, fee_rows, expiries, multipliers = [], [], {}, _multipliers(ps)
    for b in blocks:
        executions = _executions(b, multipliers, result.warnings, name)
        if not executions:
            continue
        if b.expiry:
            expiries[executions[0].symbol] = b.expiry.isoformat()
        for key, value in b.fees.items():
            fee_rows.append({"date": b.day.isoformat(), "symbol": executions[0].symbol, "kind": key, "amount": round(value, 2)})
        result.executions += executions
        pages += [f["page"] for f in b.fills]
    order = sorted(range(len(result.executions)), key=lambda i: (result.executions[i].trade_date, result.executions[i].sequence))
    result.executions = [result.executions[i] for i in order]
    pages = [pages[i] for i in order]
    result.cash_flows = [f for f, _ in flows]
    result.statement = {
        "period": [result.coverage[0].isoformat(), result.coverage[1].isoformat()],
        "summary": summary, "fees": fee_rows, "realized": ps, "expiries": expiries,
        "pages": pages, "flow_pages": [p for _, p in flows], "page_count": page,
    }
    return result


def _realized(day: date | None, lines: list[dict], amount: float) -> dict:
    """经纪商配好的一组平仓：哪天、哪个合约、盈亏；点数（卖出价 × 手数 − 买入价 × 手数）用来倒推不认识的合约的乘数。"""
    points = sum(float(f["price"]) * int(f["qty"]) * (1 if f["side"] == "SELL" else -1) for f in lines)
    found = contract(lines[0]["desc"]) if lines else None
    return {"date": day.isoformat() if day else None, "symbol": found[0] if found else (lines[0]["desc"] if lines else ""),
            "root": found[1] if found else "", "amount": round(amount, 2), "points": round(points, 6)}


def _multipliers(ps: list[dict]) -> dict[str, float]:
    """不认识的品种：按经纪商配好的平仓盈亏 ÷ 点数倒推合约乘数。"""
    out: dict[str, float] = {}
    for r in ps:
        if r["root"] and r["root"] not in CONTRACTS and abs(r["points"]) > 1e-9 and r["root"] not in out:
            out[r["root"]] = round(r["amount"] / r["points"], 6)
    return out


def _executions(b: _Block, multipliers: dict[str, float], warnings: list[str], name: str) -> list[Execution]:
    """一组成交 → Execution：这一组的几项费用按手数摊到每笔，分到分，最后一笔补零头。"""
    total_fees = round(sum(b.fees.values()), 2)
    quantity = sum(int(f["qty"]) for f in b.fills)
    out, left = [], total_fees
    for i, f in enumerate(b.fills):
        found = contract(f["desc"])
        if found is None:
            warnings.append(f"{name}：认不出合约「{f['desc']}」，这笔成交没导入")
            return []
        symbol, root = found
        spec = CONTRACTS.get(root)
        multiplier = spec.multiplier if spec else multipliers.get(root)
        if multiplier is None:
            warnings.append(f"{name}：不认识的品种 {root}，月结单里也推不出乘数，按 1 算")
            multiplier = 1.0
        fee = left if i == len(b.fills) - 1 else round(total_fees * int(f["qty"]) / quantity, 2)
        left = round(left - fee, 2)
        out.append(Execution(b.day, symbol, "buy" if f["side"] == "BUY" else "sell", float(f["qty"]), float(f["price"]),
                             fees=fee, amount=None, action="Buy" if f["side"] == "BUY" else "Sell",
                             description=f"{f['desc']} · {f['market']}", sequence=int(f["number"]), multiplier=multiplier))
    return out


def _flow(day: date, description: str, amount: float) -> CashFlow:
    """日记账（JOURNAL ENTRIES）的一条：入金、出金、行情费，别的照记。"""
    text = description.lower()
    if "deposit" in text and amount > 0:
        action = "Deposit"
    elif amount < 0 and ("ach sent" in text or "withdraw" in text or "wire" in text):
        action = "Withdrawal"
    elif "cqg" in text or "level 1" in text or "market data" in text:
        action = "Market Data Fee"
    else:
        action = "Other"
    return CashFlow(day, action, amount, "", re.sub(r"\s+", " ", description).strip())
