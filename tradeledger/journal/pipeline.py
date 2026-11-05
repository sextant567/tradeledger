"""交易日志的导入和重算（方案第 21 节）：上传的文件 → 成交和资金流水 → 配对、账户逐日净值、进出场和环境 → 存好。

导入只把记录存进库，不联网；重算（update_journal）才取行情。一个账户一份，按账户分开算，不混。
嘉信那条（accounts.method 是 polaris，名字是历史留下的）的净值和累计入金从这里写进 polaris_reads，账本别处照旧读那张表（第 2 节）。
"""
from __future__ import annotations

import hashlib
import logging
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from .. import db
from . import account, brokers, journal_stats, renames, review, store, trade_context, trading_calendar
from .journal import SPLIT, Execution, build_journal, execution_ids, held_symbols, match_trades, parse_option, trade_ids
from .market import NEW_YORK, expected_session, fetch_prices, split_events
from .policy import Policy
from .schwab import ParseResult
from .util import num

log = logging.getLogger(__name__)

BENCHMARK = trade_context.BENCHMARK
US_3M = "^IRX"  # 13 周国债贴现率：无风险利率
CHECK_FROM = "journal_check_from"  # settings 里：汇款对入金从哪天算（sync_reads）


def cache_dir(conn) -> Path:
    """Nasdaq 代码变更这种当天取过不再取的小文件放哪：库的旁边（不进 git）。"""
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    return Path(path).parent / "journal_cache" if path else Path("data/journal_cache")


def account_of(conn, account_id: int) -> dict:
    row = db.get(conn, "accounts", account_id)
    if row is None:
        raise db.NotFound(f"没有编号 {account_id} 的账户")
    return row


def journal_accounts(conn) -> list[dict]:
    """能看交易日志的账户：机构在 brokers.BROKERS 里的（没关掉的，或者已经导入过的）。"""
    out = []
    for a in db.rows(conn, "SELECT * FROM accounts ORDER BY id"):
        broker = brokers.of(a)
        if broker is None:
            continue
        files = conn.execute("SELECT count(*) FROM journal_files WHERE account_id = ?", (a["id"],)).fetchone()[0]
        if a["closed_on"] and not files:
            continue
        built = conn.execute("SELECT built_at FROM journal_cache WHERE account_id = ? AND part = 'journal'", (a["id"],)).fetchone()
        out.append({"id": a["id"], "name": a["name"], "broker": broker.name, "can_import": broker.parse is not None,
                    "files": files, "built_at": built[0] if built else None})
    return out


# ---------- 导入 ----------

def add_file(conn, account_id: int, name: str, text: str) -> dict:
    """存一份上传的导出（去掉账号那几行以后存：账本不存完整账号）再导入。不是这家的格式不存。"""
    acct = account_of(conn, account_id)
    broker = brokers.of(acct)
    if broker is None or broker.parse is None:
        raise db.Refused(f"{acct['name']}的导出还不能导入")
    name = Path(name).name[:120] or "导出"
    try:
        content = broker.clean(name, text) if broker.clean else text
        result = broker.parse(name, content)
    except ValueError as e:
        raise db.Refused(str(e)) from e
    sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    new = store.add_file(conn, account_id, name, sha, content)
    return {"name": name, "new": new, "executions": len(result.executions), "cash_flows": len(result.cash_flows),
            **import_inbox(conn, account_id)}


def delete_file(conn, account_id: int, file_id: int) -> dict:
    """删一份导出：成交和流水都是从文件解析出来的，清掉重新导入剩下的。一份都不剩的，算好的也清掉。"""
    if not store.delete_file(conn, account_id, file_id):
        raise db.NotFound(f"没有第 {file_id} 份文件")
    store.clear_records(conn, account_id)
    out = import_inbox(conn, account_id)
    if not out["files"]:
        store.clear_journal(conn, account_id)
    return out


def inbox_files(conn, account_id: int) -> list[tuple[str, ParseResult]]:
    """存着的导出逐份解析：[(文件名, 解析结果)]。解析不了的记一条警告跳过。"""
    broker = brokers.of(account_of(conn, account_id))
    out = []
    if broker is None or broker.parse is None:
        return out
    for f in store.files(conn, account_id):
        try:
            out.append((f["name"], broker.parse(f["name"], f["content"])))
        except ValueError as e:
            log.warning("跳过 %s：%s", f["name"], e)
    return out


def import_inbox(conn, account_id: int) -> dict:
    """导入存着的导出：成交给交易日志，资金流水给账户汇总。可以反复导入，时间范围也可以互相重叠：已经有的跳过。"""
    files = inbox_files(conn, account_id)
    added, parsed, flows_added, flows_parsed, skipped = 0, 0, 0, 0, Counter()
    for name, result in files:
        parsed += len(result.executions)
        added += store.save_executions(conn, account_id, result.executions, execution_ids(result.executions), name)
        flows_parsed += len(result.cash_flows)
        flows_added += store.save_cash_flows(conn, account_id, result.cash_flows, account.cash_flow_ids(result.cash_flows), name)
        skipped.update(result.skipped)
    return {"files": len(files), "parsed": parsed, "added": added, "flows_parsed": flows_parsed,
            "flows_added": flows_added, "skipped": dict(skipped)} | inbox_coverage(files)


def inbox_coverage(files: list[tuple[str, ParseResult]]) -> dict:
    """查记录有没有缺口用的（account.account_view）：coverage 是每份 JSON 导出的起止日期（CSV 没有，csv_files 记有几份 CSV），
    warnings 是解析时发现的问题。"""
    coverage = [result.coverage for _, result in files if result.coverage]
    csv_files = sum(name.lower().endswith(".csv") for name, _ in files)
    warnings = list(dict.fromkeys(w for _, result in files for w in result.warnings))  # 时间范围重叠的几份文件会报同样的问题
    return {"coverage": coverage, "csv_files": csv_files, "warnings": warnings}


def file_rows(conn, account_id: int) -> list[dict]:
    """上传过的文件：名字、什么时候传的、起止日期（JSON 才有）、几笔成交。"""
    broker = brokers.of(account_of(conn, account_id))
    out = []
    for f in store.files(conn, account_id):
        row = {"id": f["id"], "name": f["name"], "uploaded_at": f["uploaded_at"], "from": None, "to": None, "executions": None,
               "cash_flows": None}
        try:
            parsed = broker.parse(f["name"], f["content"]) if broker and broker.parse else None
        except ValueError:
            parsed = None
        if parsed:
            row |= {"executions": len(parsed.executions), "cash_flows": len(parsed.cash_flows)}
            if parsed.coverage:
                row |= {"from": parsed.coverage[0].isoformat(), "to": parsed.coverage[1].isoformat()}
        out.append(row)
    return out


# ---------- 读成交 ----------

def check_renames(conn, account_id: int) -> list[str]:
    """对一遍 Nasdaq 的代码变更记录（一天取一次）：交易过的股票改了代码就记进改代码记录，返回这次新记的旧代码。"""
    today = datetime.now(NEW_YORK).date()
    found = renames.check(store.load_renames(conn), cache_dir(conn), store.executions(conn, account_id), today)
    return [r.old for r in store.add_renames(conn, found, today)]


def load_executions(conn, account_id: int) -> list[Execution]:
    """库里这个账户的全部成交，改过代码的按改代码记录接上：生效日还拿着的仓位记成新代码（renames.apply）；再插上持有过的
    正股、ETF 的拆股（split_executions），交易配对和账户逐日持仓遇到拆股时调整股数；行权、被指派的两边按那天的收盘价
    重新分账（assignment_prices）。"""
    executions = renames.apply(store.executions(conn, account_id), store.load_renames(conn))
    executions = assignment_prices(executions, lambda symbol, day: _as_traded_close(conn, symbol, day))
    return executions + split_executions(conn, executions)


ASSIGNMENT_ACTIONS = {"assigned", "exchange or exercise"}


def assignment_prices(executions: list[Execution], close_of) -> list[Execution]:
    """行权、被指派按经济实质分账：券商记成期权按 0 平掉、股票按行权价成交，期权那笔就多赚了（被指派时价内的那部分算到了
    股票上）。改成期权按那天标的收盘价的内在价值平掉（看涨 max(S − K, 0)、看跌 max(K − S, 0)），股票按收盘价 S 成交；两笔
    合计的盈亏不变，现金（amount）不动，账户净值不受影响。close_of(代码, 日期) 是那天的实际收盘价，取不到（缓存里还没有
    这只）的照原样，下次导入再分。"""
    out = list(executions)
    for i, e in enumerate(out):
        option = parse_option(e.symbol)
        if option is None or e.side != "close" or e.action.lower() not in ASSIGNMENT_ACTIONS:
            continue
        spot = close_of(option.underlying, e.trade_date)
        if not spot:
            continue
        intrinsic = max(spot - option.strike, 0.0) if option.right == "C" else max(option.strike - spot, 0.0)
        out[i] = replace(e, price=round(intrinsic, 4))
        shares = e.quantity * 100
        for j, s in enumerate(out):
            if (s.symbol == option.underlying and s.trade_date == e.trade_date and s.action.lower() in ASSIGNMENT_ACTIONS
                    and abs(s.quantity - shares) < 1e-6 and abs(s.price - option.strike) < 1e-6):
                out[j] = replace(s, price=round(spot, 4))
                break
    return out


def _as_traded_close(conn, symbol: str, day: date) -> float | None:
    """实际成交价日线里这只那天的收盘价；还没有时是 None。"""
    cached = store.BarCache(conn).load(renames.tickers(store.load_renames(conn), [symbol])[symbol])
    if cached is None or not len(cached):
        return None
    stamp = pd.Timestamp(day)
    return float(cached["Close"].loc[stamp]) if stamp in cached.index else None


def split_executions(conn, executions: list[Execution]) -> list[Execution]:
    """拆股记录（side 是 SPLIT）：按实际成交价日线里的拆股比例补，从第一笔成交起到现在的都插上（没持仓的那天配对时自然
    跳过）。导出里的拆股行不用（schwab.py 跳过，写进提醒），所以只调一次；日线要先取好（fetch_trade_bars）。Yahoo 会把公司
    分拆也记成拆股，补了哪些在账户页签列出来（account_data 的 splits）。期权不管（拆股后合约代码会变）。"""
    first: dict[str, date] = {}
    for e in executions:
        if e.multiplier == 1 and parse_option(e.symbol) is None and e.side != SPLIT:
            first[e.symbol] = min(first.get(e.symbol, e.trade_date), e.trade_date)
    if not first:
        return []
    cache = store.BarCache(conn)
    tickers = renames.tickers(store.load_renames(conn), first)
    out = []
    for symbol, start in first.items():
        for day, ratio in split_events(cache.load(tickers[symbol])):
            if day > start:
                out.append(Execution(day, symbol, SPLIT, ratio, 0.0, amount=0.0, action="Stock Split",
                                     description=f"拆股 {ratio:g} 比 1" if ratio >= 1 else f"合股 {1 / ratio:g} 合 1",
                                     sequence=-(10**9)))
    return out


# ---------- 账户净值 ----------

def as_traded_closes(conn, windows: dict[str, tuple[date, date]], today: date) -> dict[str, pd.Series]:
    """持有期间每天的实际收盘价（券商的代码 → 按日期索引的价格），取不到的不在结果里，由账户估值退回用成交价。

    日线覆盖到最后持有那天的直接用；过期的期权 Yahoo 已经删了数据，不再去取。这次取过但没取到的记下来，持有期已经结束的
    下次不再重试（数据不会再出现）。都按 Yahoo 的代码，改过代码的用新代码。"""
    cache = store.BarCache(conn)
    missing = cache.missing()
    tickers = renames.tickers(store.load_renames(conn), windows)
    closes, need = {}, []
    for symbol, (_, last) in windows.items():
        cached = cache.load(tickers[symbol])
        option = parse_option(symbol)
        if cached is not None and len(cached) and cached.index[-1].date() >= last:
            closes[symbol] = cached["Close"]
        elif (option and option.expiry < today) or missing.get(tickers[symbol], "") > last.isoformat():
            if cached is not None and len(cached):
                closes[symbol] = cached["Close"]
        else:
            need.append(symbol)
    if need:
        first = min(windows[s][0] for s in need)
        log.info("账户估值：获取 %d 个持仓的实际收盘价…", len(need))
        got = cache.update(sorted({tickers[s] for s in need}), period=f"{today.year - first.year + 1}y")
        for symbol in need:
            df = got.get(tickers[symbol])
            if df is not None and len(df):
                closes[symbol] = df["Close"]
            if df is None or not len(df) or df.index[-1].date() < windows[symbol][1]:
                missing[tickers[symbol]] = today.isoformat()
        cache.save_missing(missing)
    return closes


def fetch_trade_bars(conn, account_id: int) -> None:
    """先把交易过的标的的日线取好：拆股比例、行权那天的收盘价都从日线读（load_executions），取晚了第一次重算股数就不对。
    这里只看日期，配对还没算上拆股也不碍事。取不到的这次补不上，不影响别的。"""
    raw = renames.apply(store.executions(conn, account_id), store.load_renames(conn))
    if not raw:
        return
    names = {e.symbol: e.description for e in raw if e.description}
    try:
        trade_context.fetch_bars(conn, cache_dir(conn), match_trades(raw), names, expected_session())
    except Exception as e:  # noqa: BLE001
        log.warning("交易过的标的的日线没取到：%s: %s", type(e).__name__, e)


def account_data(conn, account_id: int, executions: list[Execution], flows: list[account.CashFlow], imported: dict,
                 policy: Policy) -> dict:
    """账户页签的数据：从开户第一条记录起逐日算净值，存进库里的账户快照。

    交易日按交易日历，净值不靠基准：基准和账户规矩里要比的几组、无风险利率（13 周国库券，^IRX 的贴现率换成债券等价收益率）
    取不到只少对比线和夏普。持仓的实际收盘价走日线缓存，只有还拿着的、或者缓存不够新的才联网取。净值不从记录倒推的券商
    （期货）这里不算。"""
    broker = brokers.of(account_of(conn, account_id))
    if not executions and not flows or (broker and not broker.records_equity):
        return {}
    mixes = [{BENCHMARK: 1.0}, *policy.comparisons, policy.benchmark]
    symbols = list(dict.fromkeys([BENCHMARK, *(s for mix in mixes for s in mix), US_3M]))
    first = min([e.trade_date for e in executions] + [f.flow_date for f in flows])
    days = trading_calendar.sessions_in(first, expected_session())
    if not days:
        return {}
    got = fetch_prices(symbols, start=first - timedelta(days=7))
    benchmark = got[BENCHMARK]["Close"] if BENCHMARK in got else None
    if benchmark is None:
        log.warning("拿不到基准 %s 的行情，净值照算，这次没有对比线", BENCHMARK)
    windows = account.held_windows(executions, days)
    closes = as_traded_closes(conn, windows, days[-1])
    archived = account.archived_marks(store.snapshots(conn, account_id))
    history = account.account_history(executions, flows, days, closes, benchmark, archived=archived)
    changed = store.save_snapshots(conn, account_id, history)
    log.info("账户快照：%d 个交易日，这次改了 %d 天", len(history), changed)
    panel, notes = account.benchmark_panel(days, {s: df["Close"] for s, df in got.items() if s != US_3M}, mixes)
    rates = got[US_3M]["Close"].reindex(pd.DatetimeIndex([pd.Timestamp(d) for d in days])).ffill() if US_3M in got else None
    return account.account_view(history, flows, executions, benchmark=BENCHMARK,
                                coverage=imported.get("coverage", []), csv_files=imported.get("csv_files", 0),
                                warnings=[*imported.get("warnings", []), *notes],
                                riskfree={d.date().isoformat(): num(account.bill_yield(v)) for d, v in rates.items()
                                          if not pd.isna(v)} if rates is not None else None,
                                benchmarks=panel, primary=policy.benchmark_text, core=policy.core,
                                splits=[[e.trade_date.isoformat(), e.symbol, e.quantity]
                                        for e in sorted(executions, key=lambda e: e.trade_date) if e.side == SPLIT])


# ---------- 重算 ----------

def load_journal(conn, account_id: int) -> dict:
    """按库里已有的成交，取持仓现价，算出交易日志页的全部数据（不写库、不导入）。"""
    check_renames(conn, account_id)
    imported = inbox_coverage(inbox_files(conn, account_id))
    fetch_trade_bars(conn, account_id)
    executions, flows = load_executions(conn, account_id), store.cash_flows(conn, account_id)
    trades = match_trades(executions)
    held = held_symbols(trades, datetime.now(NEW_YORK).date())
    prices = fetch_prices(held, period="1mo") if held else {}
    today = max((df.index[-1].date() for df in prices.values()), default=date.today())
    policy = Policy()  # 第一版不做账户规矩的页面，违规的线都用默认值
    equity = account_data(conn, account_id, executions, flows, imported, policy)
    last_prices = {s: float(df["Close"].iloc[-1]) for s, df in prices.items()}
    data = journal_data(conn, account_id, executions, last_prices, today, equity, policy)
    return {**data, "ledger": ledger_part(executions, equity)}


def ledger_part(executions: list[Execution], equity: dict) -> dict:
    """账本的每月拆投资涨跌要的（方案第 22 节）：有事的那些天，各代码的盈亏和收入（account.py 的 daily）、手续费、落袋。
    落袋按卖出那天记，卖一半记一半（Trade.realized_by_date），这里加回手续费，手续费单算。"""
    fees: dict[str, float] = defaultdict(float)
    for e in executions:
        fees[e.trade_date.isoformat()] += e.fees
    realized: dict[str, float] = defaultdict(float)
    for t in match_trades(executions):
        for day, value in t.realized_by_date.items():
            realized[day.isoformat()] += value
    daily = {row[0]: row for row in equity.get("daily") or []}
    out = []
    for d in sorted(set(daily) | set(realized) | set(fees)):
        _, moves, income = daily.get(d, (d, [], []))
        row = {"date": d, "moves": [m[:2] for m in moves], "income": income, "fees": num(fees.get(d, 0.0)),
               "realized": num(realized.get(d, 0.0) + fees.get(d, 0.0))}
        if row["moves"] or row["income"] or row["fees"] or row["realized"]:
            out.append(row)
    # 还拿着的：代码 → 数量、成本（先进先出的批次），投资页的合并持仓用；基准（SPY，含分红）每天的价，「同样的出入金都买基准」用
    held = [[t.symbol, sum(lot[0] for lot in t.lots), sum(lot[0] * lot[1] for lot in t.lots) * t.multiplier]
            for t in match_trades(executions) if not t.closed]
    series = equity.get("series") or []
    return {"days": out, "open": held, "benchmark": [[r[0], r[7]] for r in series], "benchmark_name": equity.get("benchmark")}


def journal_data(conn, account_id: int, executions: list[Execution], last_prices: dict[str, float], today: date, equity: dict,
                 policy: Policy) -> dict:
    """交易日志页的数据：成交配对、账户汇总（equity，account_data 算好的）、每笔交易的进出场质量和入场环境（要取行情）、
    交易笔记、AI 复盘存档。"""
    trades = match_trades(executions)
    try:
        context = trade_context.gather(conn, cache_dir(conn), trades, trade_ids(trades), today,
                                       names={e.symbol: e.description for e in executions if e.description})
    except Exception as e:  # noqa: BLE001  行情取不到不影响交易日志的其他部分
        log.warning("交易日志的进出场和环境数据没算出来：%s: %s", type(e).__name__, e)
        context = {"note": f"这次没有取到行情，进出场和环境的数据缺失（{type(e).__name__}）"}
    return build_journal(executions, [], last_prices, today, account=equity, context=context,
                         notes=store.load_notes(conn, account_id), reviews=review.load_reviews(conn, account_id),
                         policy=policy)


def write_journal(conn, account_id: int, data: dict) -> str:
    """存交易日志的数据：页面上不筛选时的统计一起算好存进去，页面只负责显示。返回 built_at。"""
    return store.save_journal(conn, account_id, journal_stats.attach(data))


def update_journal(conn, account_id: int) -> dict:
    """重算交易日志：按库里已有的成交重写交易日志的数据，不导入、不跑 AI。嘉信那条顺带更新账本里的净值和累计入金。"""
    data = load_journal(conn, account_id)
    built = write_journal(conn, account_id, data)
    sync = sync_reads(conn, account_id, data.get("account") or {})
    return {"built_at": built, "as_of": data.get("as_of"), "sync": sync}


def sync_reads(conn, account_id: int, equity: dict) -> dict | None:
    """净值从交易日志算的那条（嘉信）：交易日志算出的逐日净值和累计入金写进 polaris_reads，账本别处照旧读那张表。同一种数只留一个来源：
    写的时候把以前从 Polaris 读到的删掉（手填的留着）。

    记录要从开户起连续才算得对。以前读到的数比这次的第一天还早，说明这次没从开户导起，不换（只写明原因）。账本里还没有
    以前的数（新库）就没有日子可比，净值算成过负数的也算没从开户导起（开头的入金不在里面，现金少算了），同样不写：账本继续用原来的数。

    汇款对入金（transfers.py）还是从开始用账本那天算：那以前券商之间来回转的钱没记成流水，对不上是正常的。那一天记在
    settings 的 journal_check_from（以前读 Polaris 的第一天，没读过的是这次的最后一天），之前的来源写 history，不拿来对。"""
    acct = account_of(conn, account_id)
    series = equity.get("series") or []
    if acct["method"] != "polaris" or not series:
        return None
    first = series[0][0]
    earliest = conn.execute("SELECT min(day) FROM polaris_reads WHERE source IN ('polaris', 'history')").fetchone()[0]
    if earliest and earliest < first:
        return {"synced": False, "first": first, "earliest": earliest}
    negative = None if earliest else next((row[0] for row in series if row[1] < 0), None)
    if negative:
        return {"synced": False, "first": first, "negative": negative}
    stamp = db.now_bj().isoformat(timespec="seconds")
    check_from = db.setting(conn, CHECK_FROM)
    if not check_from:
        check_from = conn.execute("SELECT min(day) FROM polaris_reads WHERE source = 'polaris'").fetchone()[0] or series[-1][0]
        db.set_setting(conn, CHECK_FROM, check_from)
    with conn:
        conn.execute("DELETE FROM polaris_reads WHERE source IN ('polaris', 'history', 'journal')")
        conn.executemany("INSERT INTO polaris_reads (fetched_at, day, equity, deposits, source) VALUES (?, ?, ?, ?, ?)",
                         [(stamp, row[0], repr(float(row[1])), repr(float(row[3])), "history" if row[0] < check_from else "journal")
                          for row in series])
    return {"synced": True, "days": len(series), "last": series[-1][0]}


def latest_read(conn) -> dict | None:
    r = conn.execute("SELECT * FROM polaris_reads ORDER BY day DESC, id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def due_accounts(conn, now: datetime | None = None) -> list[int]:
    """后台每个美股交易日收盘后重算一次的账户：导入过、这份算好的数据还没到最近一个已收盘的交易日。"""

    closed = trading_calendar.last_closed_session(now).isoformat()
    out = []
    for r in db.rows(conn, "SELECT DISTINCT account_id FROM journal_files"):
        data = store.load_journal(conn, r["account_id"])
        if data is None or (data.get("as_of") or "") < closed:
            out.append(r["account_id"])
    return out


# ---------- AI 复盘 ----------

def trade_review(conn, account_id: int, ask, model: str | None, start: date | None = None, end: date | None = None,
                 days: int = 7) -> dict:
    """AI 复盘：[start, end] 之间平仓的交易交给模型复盘（ask，review.ask_review），存档后刷新这个账户的交易日志。

    不给日期时复盘截至最新数据日的 days 天。只用存好的数据，不重算、不取行情。返回存下的复盘。"""
    data = store.load_journal(conn, account_id)
    if data is None:
        raise db.Refused("这个账户还没有交易日志的数据，先导入")
    end = end or date.fromisoformat(data["as_of"])
    start = start or end - timedelta(days=days - 1)
    if start > end:
        raise db.Refused("开始的日子比结束的晚")
    payload = review.review_input(data, start, end)
    if not payload["stats"]["count"]:
        raise db.Refused(f"{start} 到 {end} 没有平仓的交易，没有可复盘的")
    result = ask(payload)
    doc = {"period": payload["period"], "generated_at": datetime.now(NEW_YORK).isoformat(timespec="seconds"), "model": model,
           "stats": payload["stats"], "review": review.drop_unknown_impacts(result, payload), "input": payload}
    review.save_review(conn, account_id, doc)
    data["reviews"] = review.load_reviews(conn, account_id)
    store.update_journal_body(conn, account_id, data)
    return doc
