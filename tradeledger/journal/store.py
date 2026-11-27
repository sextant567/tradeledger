"""交易日志存库（方案第 21 节）：成交、资金流水、账户快照、改代码记录、行业和财报日、日线，都在 data/tradeledger.db。

成交、流水、快照按账户分开（account_id）。成交和流水的金额、数量照账本的规矩按字符串存（Decimal 的写法），读出来转成
浮点数，交易日志的计算都是浮点数。日线是行情不是账，按浮点数存（REAL）。
笔记和交易策略走 db.py 的增改删（trade_notes、setups，带版本、记修改记录），这里只读。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta

import pandas as pd

from .. import db
from . import market, renames, trading_calendar
from .account import CashFlow
from .journal import Execution, parse_option
from .market import SPLIT_COLUMN
from .notes import parse_setup
from .renames import Rename

log = logging.getLogger(__name__)


def _now() -> str:
    return db.now_bj().isoformat(timespec="seconds")


def _dumps(data) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _text(x: float | None) -> str | None:
    return None if x is None else repr(float(x))


# ---------- 成交和资金流水 ----------

def save_executions(conn: db.Connection, account_id: int, executions: list[Execution], ids: list[str], source: str) -> int:
    """存进库，已经有的跳过（id 是成交的指纹，journal.execution_ids）。返回新增了几笔。"""
    stamp, added = _now(), 0
    with conn.transaction():
        for e, id_ in zip(executions, ids):
            added += conn.execute(
                """INSERT INTO executions (account_id, id, trade_date, sequence, symbol, side, quantity, price, fees, amount,
                                           action, description, multiplier, source, imported_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (account_id, id_, e.trade_date.isoformat(), e.sequence, e.symbol, e.side, _text(e.quantity), _text(e.price),
                 _text(e.fees), _text(e.amount), e.action, e.description, _text(e.multiplier), source, stamp)).rowcount
    return added


def executions(conn: db.Connection, account_id: int) -> list[Execution]:
    rows = conn.execute("SELECT * FROM executions WHERE account_id = %s ORDER BY trade_date, sequence", (account_id,))
    return [Execution(date.fromisoformat(r["trade_date"]), r["symbol"], r["side"], float(r["quantity"]), float(r["price"]),
                      float(r["fees"]), None if r["amount"] is None else float(r["amount"]), r["action"],
                      r["description"] or "", r["sequence"], float(r["multiplier"])) for r in rows]


def save_cash_flows(conn: db.Connection, account_id: int, flows: list[CashFlow], ids: list[str], source: str) -> int:
    stamp, added = _now(), 0
    with conn.transaction():
        for f, id_ in zip(flows, ids):
            added += conn.execute(
                """INSERT INTO cash_flows (account_id, id, flow_date, action, symbol, description, amount, source, imported_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (account_id, id_, f.flow_date.isoformat(), f.action, f.symbol, f.description, _text(f.amount), source, stamp)).rowcount
    return added


def cash_flows(conn: db.Connection, account_id: int) -> list[CashFlow]:
    rows = conn.execute("SELECT * FROM cash_flows WHERE account_id = %s ORDER BY flow_date, seq", (account_id,))
    return [CashFlow(date.fromisoformat(r["flow_date"]), r["action"], float(r["amount"]), r["symbol"] or "", r["description"] or "")
            for r in rows]


def clear_records(conn: db.Connection, account_id: int) -> None:
    """删掉一份导出以后重新导入用：成交和流水都是从上传的文件来的，能重新解析出来。"""
    with conn.transaction():
        conn.execute("DELETE FROM executions WHERE account_id = %s", (account_id,))
        conn.execute("DELETE FROM cash_flows WHERE account_id = %s", (account_id,))


# ---------- 上传的文件 ----------

def add_file(conn: db.Connection, account_id: int, name: str, sha: str, content: str) -> bool:
    """存一份（content 已经去掉账号那几行）。一模一样的已经有了返回 False。"""
    with conn.transaction():
        return conn.execute(
            "INSERT INTO journal_files (account_id, name, sha256, content, uploaded_at) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT DO NOTHING", (account_id, name, sha, content, _now())).rowcount > 0


def files(conn: db.Connection, account_id: int) -> list[dict]:
    return db.rows(conn, "SELECT * FROM journal_files WHERE account_id = %s ORDER BY id", (account_id,))


def delete_file(conn: db.Connection, account_id: int, file_id: int) -> bool:
    with conn.transaction():
        return conn.execute("DELETE FROM journal_files WHERE id = %s AND account_id = %s", (file_id, account_id)).rowcount > 0


# ---------- 账户快照 ----------

def snapshots(conn: db.Connection, account_id: int) -> list[dict]:
    """每个交易日一行：{"date", "equity", "cash", "net_deposits", "positions"}，按日期。"""
    rows = conn.execute("SELECT * FROM account_snapshots WHERE account_id = %s ORDER BY day", (account_id,))
    return [{"date": r["day"], "equity": r["equity"], "cash": r["cash"], "net_deposits": r["net_deposits"],
             "positions": json.loads(r["positions"])} for r in rows]


def save_snapshots(conn: db.Connection, account_id: int, history: list[dict]) -> int:
    """account.account_history 的每一天存一行（没变的不改写），history 里没有的日子删掉（开户第一条记录变了才会有）。
    返回改了几天。"""
    stamp, changed = _now(), 0
    days = [row["date"] for row in history]
    with conn.transaction():
        have = {r["day"]: (r["equity"], r["cash"], r["net_deposits"], r["positions"])
                for r in conn.execute("SELECT * FROM account_snapshots WHERE account_id = %s ORDER BY day", (account_id,))}
        for row in history:
            values = (row["equity"], row["cash"], row["net_deposits"], _dumps(row["positions"]))
            if have.get(row["date"]) != values:
                conn.execute(
                    """INSERT INTO account_snapshots (account_id, day, equity, cash, net_deposits, positions, updated_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (account_id, day) DO UPDATE SET equity = excluded.equity, cash = excluded.cash,
                           net_deposits = excluded.net_deposits, positions = excluded.positions, updated_at = excluded.updated_at""",
                    (account_id, row["date"], *values, stamp))
                changed += 1
        for day in set(have) - set(days):
            conn.execute("DELETE FROM account_snapshots WHERE account_id = %s AND day = %s", (account_id, day))
            changed += 1
    return changed


# ---------- 改过代码的股票 ----------

def load_renames(conn: db.Connection) -> dict[str, Rename]:
    return {r["old"]: Rename(r["old"], r["new"], date.fromisoformat(r["effective"]) if r["effective"] else None,
                             r["name"] or "", r["source"] or "")
            for r in conn.execute("SELECT * FROM symbol_renames ORDER BY old")}


def add_renames(conn: db.Connection, found: list[Rename], today: date) -> list[Rename]:
    """自动找到的记进去，已经有的不动。返回真记下的。"""
    added = []
    with conn.transaction():
        for r in found:
            cur = conn.execute(
                "INSERT INTO symbol_renames (old, new, effective, name, source, added) VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT DO NOTHING",
                (r.old, r.new, r.effective.isoformat() if r.effective else None, r.name, r.source, today.isoformat()))
            if cur.rowcount:
                added.append(r)
    return added


# ---------- 笔记和交易策略（读） ----------

def load_notes(conn: db.Connection, account_id: int) -> dict:
    """{"trades": {编号: 写过的字段}, "scores": {编号: 评分和已复盘}, "setups": {名字: 规则}, "playbook": {名字: 整理好的字段}}，
    build_journal 要的样子。只打了分、标了已复盘的那行不算写过笔记。"""
    trades, scores = {}, {}
    for r in conn.execute("SELECT * FROM trade_notes WHERE account_id = %s ORDER BY id", (account_id,)):
        note = {k: r[k] for k in ("setup", "stop", "target", "emotion", "note") if r[k] not in (None, "")}
        for k in ("stop", "target"):
            if k in note:
                note[k] = float(note[k])
        mistakes = json.loads(r["mistakes"] or "[]")
        if mistakes:
            note["mistakes"] = mistakes
        if note:
            trades[r["trade_id"]] = note
        if r["rating"] is not None or r["reviewed"]:
            scores[r["trade_id"]] = {"rating": r["rating"], "reviewed": bool(r["reviewed"])}
    setups, playbook = load_setups(conn)
    return {"path": None, "setups": setups, "playbook": playbook, "trades": trades, "scores": scores, "errors": []}


def load_setups(conn: db.Connection) -> tuple[dict, dict]:
    """交易策略：({名字: 规则}, {名字: 整理好的字段})。"""
    setups, playbook = {}, {}
    for r in conn.execute("SELECT * FROM setups ORDER BY position, id"):
        raw = {k: r[k] for k in ("rules", "hold_days", "stop", "risk_pct", "entry", "exit") if r[k] not in (None, "")}
        if "risk_pct" in raw:
            raw["risk_pct"] = float(raw["risk_pct"])
        spec, _ = parse_setup(r["name"], raw)
        setups[r["name"]] = spec["rules"]
        playbook[r["name"]] = spec
    return setups, playbook


# ---------- AI 复盘 ----------

def save_review(conn: db.Connection, account_id: int, doc: dict) -> None:
    with conn.transaction():
        conn.execute(
            """INSERT INTO trade_reviews (account_id, period_end, period_start, model, body, updated_at) VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (account_id, period_end) DO UPDATE SET period_start = excluded.period_start, model = excluded.model,
                   body = excluded.body, updated_at = excluded.updated_at""",
            (account_id, doc["period"]["to"], doc["period"]["from"], doc.get("model"), _dumps(doc), _now()))


def reviews(conn: db.Connection, account_id: int, limit: int | None = None) -> list[dict]:
    """复盘的整份（含输入），新的在前。"""
    rows = conn.execute("SELECT body FROM trade_reviews WHERE account_id = %s ORDER BY period_end DESC LIMIT %s",
                        (account_id, -1 if limit is None else limit))
    return [json.loads(r["body"]) for r in rows]


# ---------- 算好的交易日志 ----------

SPLIT_PARTS = ("stats", "account_view", "ledger")  # 只有某几个页签（ledger 是账本的每月）用的部分，各存一行，不用跟着整份一起读


def save_journal(conn: db.Connection, account_id: int, data: dict) -> str:
    """整体重写，只留最新的一份。几行记着同一个 built_at，接口据此认出是同一次写的（对不上就现算）。返回 built_at。"""
    built = datetime.now().astimezone().isoformat(timespec="seconds")
    with conn.transaction():
        for key in SPLIT_PARTS:
            if key in data:
                _put_part(conn, account_id, key, built, data[key])
        _put_part(conn, account_id, "journal", built, {k: v for k, v in data.items() if k not in SPLIT_PARTS} | {"built_at": built})
    return built


def _put_part(conn: db.Connection, account_id: int, part: str, built: str, body) -> None:
    conn.execute(
        """INSERT INTO journal_cache (account_id, part, built_at, body) VALUES (%s, %s, %s, %s)
           ON CONFLICT (account_id, part) DO UPDATE SET built_at = excluded.built_at, body = excluded.body""",
        (account_id, part, built, _dumps(body)))


def load_journal(conn: db.Connection, account_id: int) -> dict | None:
    r = conn.execute("SELECT body FROM journal_cache WHERE account_id = %s AND part = 'journal'", (account_id,)).fetchone()
    return json.loads(r["body"]) if r else None


def load_part(conn: db.Connection, account_id: int, part: str, built: str | None):
    """拆出去存的一部分：和 journal 同一次写的才用（built 是 journal 的 built_at），否则是 None。"""
    r = conn.execute("SELECT built_at, body FROM journal_cache WHERE account_id = %s AND part = %s", (account_id, part)).fetchone()
    return json.loads(r["body"]) if r and built and r["built_at"] == built else None


def update_journal_body(conn: db.Connection, account_id: int, data: dict) -> None:
    """只改 journal 那一行（AI 复盘存完放进去），built_at 不变，拆出去的几份还算同一次写的。"""
    with conn.transaction():
        conn.execute("UPDATE journal_cache SET body = %s WHERE account_id = %s AND part = 'journal'",
                     (_dumps(data), account_id))


def clear_journal(conn: db.Connection, account_id: int) -> None:
    with conn.transaction():
        conn.execute("DELETE FROM journal_cache WHERE account_id = %s", (account_id,))
        conn.execute("DELETE FROM account_snapshots WHERE account_id = %s", (account_id,))


# ---------- 标的的类别 ----------

def profiles(conn: db.Connection) -> dict[str, dict]:
    """Yahoo 代码 → {"type", "name", "missing", "country"}。"""
    return {r["symbol"]: {"type": r["type"], "name": r["name"], "missing": r["missing_on"], "country": r["country"]}
            for r in conn.execute("SELECT * FROM symbol_profiles ORDER BY symbol")}


def save_profile(conn: db.Connection, symbol: str, *, type: str | None = None,  # noqa: A002
                 name: str | None = None, missing: str | None = None, country: str | None = None) -> None:
    """取不到的（missing）只记哪天没取到，以前取到的类别、所在国留着。"""
    with conn.transaction():
        conn.execute(
            """INSERT INTO symbol_profiles (symbol, type, name, missing_on, country) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (symbol) DO UPDATE SET type = COALESCE(excluded.type, symbol_profiles.type),
                   name = COALESCE(excluded.name, symbol_profiles.name), missing_on = excluded.missing_on,
                   country = COALESCE(excluded.country, symbol_profiles.country)""",
            (symbol, type, name, missing, country))


# ---------- 实际成交价日线 ----------

BARS_MISSING = "journal_bars_missing"  # settings 里：取过没取到的 {代码: 哪天取的}


class BarCache:
    """实际成交价日线（journal_bars）：账户估值、拆股调整、行权那天的收盘价共用。每只只存第一笔成交那天起的（first_days）：
    估值从持有起、拆股看第一笔成交以后的、行权在持有期间，更早的哪儿都不用（11-27 起，以前存的是整段历史，prune 删掉）。
    第一次从那天起下载，之后只拉最近几天接上。

    分红不影响实际成交价，拆股有 Split 列；新旧数据重叠的几天对不上时（Yahoo 回头改过历史），重新下载这只的全部历史。
    已经不交易的代码不删：Yahoo 往往会删掉退市的历史，期权过期就没有了。
    """

    OVERLAP_DAYS = 10  # 增量更新时往回多拉几天，用来核对
    TOLERANCE = 5e-4   # 重叠日的收盘价相差超过 0.05%，说明改过历史
    STALE_DAYS = 30    # 比最新的缓存落后一个月以上，直接重新下载
    BATCH = 50
    PAUSE = 5.0        # 没拿到的隔多少秒再试

    def __init__(self, conn: db.Connection):
        self.conn = conn
        self._first: dict[str, date] | None = None

    def first_days(self) -> dict[str, date]:
        """Yahoo 代码 → 所有账户里这只第一笔成交那天：正股按自己，期权按合约和标的各算一次，改过代码的算在新代码上。"""
        if self._first is None:
            renamed, first = load_renames(self.conn), {}
            for r in self.conn.execute("SELECT symbol, min(trade_date) AS day FROM executions GROUP BY symbol"):
                day, option = date.fromisoformat(r["day"]), parse_option(r["symbol"])
                symbols = [r["symbol"], option.underlying] if option else [r["symbol"]]
                for ticker in renames.tickers(renamed, symbols).values():
                    first[ticker] = min(first.get(ticker, day), day)
            self._first = first
        return self._first

    def starts_late(self, symbol: str, df: pd.DataFrame) -> bool:
        """日线的第一根比这只第一笔成交晚，中间隔着交易日（后来导入了更早的成交）：要往前补。"""
        since = self.first_days().get(symbol)
        return since is not None and trading_calendar.busday_count(since, df.index[0].date()) > 0

    def prune(self) -> int:
        """删掉每只第一笔成交那天以前的日线，返回删了几行。"""
        with self.conn.transaction():
            return sum(self.conn.execute("DELETE FROM journal_bars WHERE symbol = %s AND day < %s",
                                         (symbol, day.isoformat())).rowcount for symbol, day in self.first_days().items())

    def fetch(self, symbols: list[str], **window) -> dict[str, pd.DataFrame]:
        return market.fetch_prices(symbols, as_traded=True, **window)

    def load(self, symbol: str) -> pd.DataFrame | None:
        rows = self.conn.execute("SELECT day, open, high, low, close, volume, split FROM journal_bars WHERE symbol = %s ORDER BY day",
                                 (symbol,)).fetchall()
        if not rows:
            return None
        return pd.DataFrame([tuple(r)[1:] for r in rows], index=pd.DatetimeIndex([r[0] for r in rows]),
                            columns=["Open", "High", "Low", "Close", "Volume", SPLIT_COLUMN], dtype=float)

    def save(self, symbol: str, df: pd.DataFrame) -> pd.DataFrame:
        """整只重写，只存第一笔成交那天起的；返回存下的那段。"""
        since = self.first_days().get(symbol)
        if since is not None:
            df = df[df.index >= pd.Timestamp(since)]
        splits = df[SPLIT_COLUMN] if SPLIT_COLUMN in df else pd.Series(1.0, index=df.index)
        rows = [(symbol, d.date().isoformat(), float(o), float(h), float(l), float(c), float(v), float(s))
                for d, o, h, l, c, v, s in zip(df.index, df["Open"], df["High"], df["Low"], df["Close"], df["Volume"], splits)]
        with self.conn.transaction():
            self.conn.execute("DELETE FROM journal_bars WHERE symbol = %s", (symbol,))
            self.conn.cursor().executemany("INSERT INTO journal_bars (symbol, day, open, high, low, close, volume, split) "
                                  "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)", rows)
        return df

    def missing(self) -> dict[str, str]:
        return json.loads(db.setting(self.conn, BARS_MISSING) or "{}")

    def save_missing(self, missing: dict[str, str]) -> None:
        db.set_setting(self.conn, BARS_MISSING, _dumps(missing))

    def update(self, symbols: list[str], start: date) -> dict[str, pd.DataFrame]:
        """更新并返回这些代码的日线，start 是调用的这边最早要哪天。没有缓存、比最新的落后一个月以上、开头比第一笔成交晚的
        完整下载，从这几只的第一笔成交和 start 里最早的那天起。这次没拿到但缓存里有的，用缓存（记警告）。"""
        cached = {s: df for s in symbols if (df := self.load(s)) is not None and len(df)}
        newest = max((df.index[-1] for df in cached.values()), default=None)
        incremental = [s for s, df in cached.items()
                       if newest - df.index[-1] <= timedelta(days=self.STALE_DAYS) and not self.starts_late(s, df)]
        full = [s for s in symbols if s not in incremental]
        readjusted: list[str] = []
        result: dict[str, pd.DataFrame] = {}
        if incremental:
            start = min(cached[s].index[-1] for s in incremental) - timedelta(days=self.OVERLAP_DAYS)
            recent = self._fetch(incremental, start=start.date())
            for s in incremental:
                new = recent.get(s)
                if new is None:
                    result[s] = cached[s]
                elif _readjusted(cached[s], new, self.TOLERANCE):
                    readjusted.append(s)
                else:
                    result[s] = self.save(s, pd.concat([cached[s][cached[s].index < new.index[0]], new]))
        if readjusted:
            start = min(cached[s].index[0] for s in readjusted)  # 从缓存的第一天开始重下，存着的历史不会丢
            self._store(readjusted, self._fetch(readjusted, start=start.date()), cached, result)
        if full:
            first = self.first_days()
            since = min([start, *(first[s] for s in full if s in first)])
            self._store(full, self._fetch(full, start=since), cached, result)
        log.info("日线：增量更新 %d 只，改过历史的重下 %d 只，完整下载 %d 只",
                 len(incremental) - len(readjusted), len(readjusted), len(full))
        return result

    def _store(self, symbols: list[str], got: dict[str, pd.DataFrame], cached: dict, result: dict) -> None:
        for s in symbols:
            if s in got:
                result[s] = self.save(s, got[s])
            elif s in cached:
                result[s] = cached[s]

    def _fetch(self, symbols: list[str], **window) -> dict[str, pd.DataFrame]:
        """分批下载，没拿到的隔一会儿再试两次（Yahoo 经常限流或个别批次超时）。"""
        got: dict[str, pd.DataFrame] = {}
        for i in range(0, len(symbols), self.BATCH):
            chunk = symbols[i:i + self.BATCH]
            for attempt in range(3):
                got.update(self.fetch(chunk, **window))
                chunk = [s for s in chunk if s not in got]
                if not chunk or attempt == 2:
                    break
                time.sleep(self.PAUSE * (attempt + 1))
        return got


def _readjusted(old: pd.DataFrame, new: pd.DataFrame, tolerance: float) -> bool:
    common = old.index.intersection(new.index)
    if not len(common):
        return True  # 没有重叠的日子，无法核对，当作需要重新下载
    ratio = new.loc[common, "Close"] / old.loc[common, "Close"]
    return bool(((ratio - 1).abs() > tolerance).any())
