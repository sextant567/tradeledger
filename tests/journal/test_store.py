"""成交、流水存进 SQLite，导入可以反复做，文件去掉账号再存（方案第 21 节）。"""
import json
from datetime import date

import pytest

from tradeledger import db as ledger_db
from tradeledger.journal import pipeline, schwab, store
from tradeledger.journal.journal import Execution, execution_ids

CSV = (
    '"Transactions  for account Individual ...1234 as of 10/21/2026"\n'
    '"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"\n'
    '"10/17/2026","Sell","NVDA","NVIDIA CORP","10","$220.00","$0.05","$2,199.95"\n'
    '"10/02/2026","Qualified Dividend","MSFT","MICROSOFT CORP","","","","$9.10"\n'
    '"09/15/2026","Buy","NVDA","NVIDIA CORP","10","$200.00","","-$2,000.00"\n')


def export(start: str, end: str, rows: list[tuple[str, str, str]]) -> str:
    return json.dumps({"FromDate": start, "ToDate": end, "BrokerageTransactions": [
        {"Date": day, "Action": action, "Symbol": "", "Description": "", "Quantity": "", "Price": "",
         "Fees & Comm": "", "Amount": amount} for day, action, amount in rows]})


def test_executions_are_deduplicated_across_imports(db, account):
    fills = [
        Execution(date(2026, 10, 17), "NVDA", "sell", 50, 220.0, 0.05, 10999.95, "Sell", "NVIDIA CORP", 2),
        Execution(date(2026, 10, 17), "NVDA", "sell", 50, 220.0, 0.05, 10999.95, "Sell", "NVIDIA CORP", 1),
        Execution(date(2026, 9, 15), "NVDA", "buy", 100, 200.0, 0.0, -20000.0, "Buy", "NVIDIA CORP", 0),
    ]
    fills.append(Execution(date(2026, 10, 10), "NVDA261121C00220000", "buy", 1, 5.2, 0.65, -520.65, "Buy to Open",
                           "CALL NVIDIA CORP", 0, multiplier=100.0))
    ids = execution_ids(fills)
    assert store.save_executions(db, account, fills, ids, "first.csv") == 4
    assert store.save_executions(db, account, fills, ids, "again.csv") == 0  # 同一份文件再导一次不会重复
    saved = store.executions(db, account)
    assert [(e.trade_date, e.side, e.sequence, e.multiplier) for e in saved] == [
        (date(2026, 9, 15), "buy", 0, 1.0), (date(2026, 10, 10), "buy", 0, 100.0),
        (date(2026, 10, 17), "sell", 1, 1.0), (date(2026, 10, 17), "sell", 2, 1.0),
    ]
    assert saved[1].amount == -520.65 and saved[1].fees == 0.65
    # 数照账本的规矩按字符串存
    assert db.execute("SELECT pg_typeof(quantity)::text t FROM executions LIMIT 1").fetchone()["t"] == "text"


def test_import_reads_csv_and_json_once(db, account):
    first = pipeline.add_file(db, account, "schwab.csv", CSV)
    assert (first["files"], first["parsed"], first["added"], first["skipped"]) == (1, 2, 2, {})
    assert (first["flows_parsed"], first["flows_added"], first["coverage"], first["csv_files"]) == (1, 1, [], 1)
    # 同一笔卖出的 JSON 导出，外加一笔新的买入：重复的跳过，新的导入
    both = pipeline.add_file(db, account, "history.json", json.dumps({"BrokerageTransactions": [
        {"Date": "10/20/2026", "Action": "Buy", "Symbol": "AMD", "Description": "ADVANCED MICRO DEVICES", "Quantity": "5",
         "Price": "$150.00", "Fees & Comm": "", "Amount": "-$750.00"},
        {"Date": "10/17/2026", "Action": "Sell", "Symbol": "NVDA", "Description": "NVIDIA CORP", "Quantity": "10",
         "Price": "$220.00", "Fees & Comm": "$0.05", "Amount": "$2,199.95"},
    ]}))
    assert (both["files"], both["parsed"], both["added"]) == (2, 4, 1)
    again = pipeline.import_inbox(db, account)
    assert (again["added"], again["flows_added"]) == (0, 0)
    assert len(store.executions(db, account)) == 3
    assert [(f.flow_date.isoformat(), f.action, f.symbol, f.amount) for f in store.cash_flows(db, account)] == [
        ("2026-10-02", "Qualified Dividend", "MSFT", 9.1)]


def test_the_same_file_twice_is_one_file_and_other_formats_are_refused(db, account):
    assert pipeline.add_file(db, account, "a.csv", CSV)["new"]
    assert not pipeline.add_file(db, account, "b.csv", CSV)["new"]
    assert len(store.files(db, account)) == 1
    with pytest.raises(ledger_db.Refused, match="不是嘉信"):
        pipeline.add_file(db, account, "notes.csv", "a,b\n1,2\n")
    with pytest.raises(ledger_db.Refused, match="不是嘉信"):
        pipeline.add_file(db, account, "x.json", '{"a": 1}')
    assert len(store.files(db, account)) == 1


def test_files_are_stored_without_the_account_lines(db, account):
    """账本不存完整账号：CSV 去掉表头以前的几行，JSON 只留起止日期和交易记录。"""
    pipeline.add_file(db, account, "a.csv", CSV)
    pipeline.add_file(db, account, "b.json", json.dumps({"FromDate": "10/01/2026", "ToDate": "10/20/2026", "Account": "1234-5678",
                                                         "BrokerageTransactions": []}))
    a, b = store.files(db, account)
    assert "1234" not in a["content"] and a["content"].startswith('"Date"')
    assert "1234" not in b["content"] and set(json.loads(b["content"])) == {"FromDate", "ToDate", "BrokerageTransactions"}
    assert schwab.parse_file("a.csv", a["content"]).executions  # 去掉以后照样解析
    rows = pipeline.file_rows(db, account)
    assert (rows[0]["executions"], rows[0]["from"]) == (2, None)
    assert (rows[1]["from"], rows[1]["to"]) == ("2026-10-01", "2026-10-20")


def test_cash_flows_are_deduplicated_across_overlapping_exports(db, account):
    """每天导出近 7 天：时间范围重叠的几份文件里同一条流水只入库一次，同一天两笔一样的入金都保留。"""
    pipeline.add_file(db, account, "week1.json", export("10/10/2026", "10/16/2026", [
        ("10/15/2026", "MoneyLink Transfer", "$1,000.00"), ("10/15/2026", "MoneyLink Transfer", "$1,000.00")]))
    result = pipeline.add_file(db, account, "week2.json", export("10/14/2026", "10/20/2026", [
        ("10/20/2026", "Credit Interest", "$0.12"),
        ("10/15/2026", "MoneyLink Transfer", "$1,000.00"), ("10/15/2026", "MoneyLink Transfer", "$1,000.00")]))
    assert (result["flows_parsed"], result["flows_added"]) == (5, 1)
    assert sum(f.amount for f in store.cash_flows(db, account)) == pytest.approx(2000.12)
    assert result["coverage"] == [(date(2026, 10, 10), date(2026, 10, 16)), (date(2026, 10, 14), date(2026, 10, 20))]


def test_import_does_not_touch_the_network(db, account, monkeypatch):
    def offline(*args, **kwargs):
        raise AssertionError("导入不该联网")

    monkeypatch.setattr(pipeline, "fetch_prices", offline)
    monkeypatch.setattr(pipeline.renames, "check", offline)
    assert pipeline.add_file(db, account, "a.csv", CSV)["added"] == 2


def test_deleting_a_file_imports_the_rest_again(db, account):
    pipeline.add_file(db, account, "a.csv", CSV)
    pipeline.add_file(db, account, "b.json", json.dumps({"BrokerageTransactions": [
        {"Date": "10/20/2026", "Action": "Buy", "Symbol": "AMD", "Description": "", "Quantity": "5", "Price": "$150.00",
         "Fees & Comm": "", "Amount": "-$750.00"}]}))
    assert len(store.executions(db, account)) == 3
    first, second = store.files(db, account)
    assert pipeline.delete_file(db, account, first["id"])["files"] == 1
    assert [e.symbol for e in store.executions(db, account)] == ["AMD"] and store.cash_flows(db, account) == []
    store.save_journal(db, account, {"as_of": "2026-10-20"})
    assert pipeline.delete_file(db, account, second["id"])["files"] == 0
    assert store.load_journal(db, account) is None  # 一份都不剩：算好的也清掉
    with pytest.raises(ledger_db.NotFound):
        pipeline.delete_file(db, account, second["id"])


def test_two_accounts_are_kept_apart(db, account):
    """同一笔成交可以出现在两个账户里，各算各的。"""
    other = ledger_db.insert(db, "accounts", {"name": "嘉信二号", "institution": "schwab", "region": "us", "kind": "broker",
                                              "method": "balance"})["id"]
    pipeline.add_file(db, account, "a.csv", CSV)
    pipeline.add_file(db, other, "a.csv", CSV)
    assert len(store.executions(db, account)) == len(store.executions(db, other)) == 2
    pipeline.delete_file(db, other, store.files(db, other)[0]["id"])
    assert store.executions(db, other) == [] and len(store.executions(db, account)) == 2


def test_amp_cannot_be_imported_yet(db):
    amp = ledger_db.insert(db, "accounts", {"name": "AMP", "institution": "amp", "region": "us", "kind": "futures",
                                            "method": "balance"})["id"]
    with pytest.raises(ledger_db.Refused, match="暂不支持导入"):
        pipeline.add_file(db, amp, "amp.csv", "a,b\n")
    row = next(a for a in pipeline.journal_accounts(db) if a["id"] == amp)
    assert not row["can_import"] and row["broker"] == "AMP"


def test_bar_cache_roundtrip_and_incremental_update(db, monkeypatch):
    import pandas as pd

    from tradeledger.journal import market
    days = pd.bdate_range("2026-01-01", periods=30)
    frame = pd.DataFrame({"Open": 10.0, "High": 11.0, "Low": 9.0, "Close": 10.0, "Volume": 100.0, "Split": 1.0}, index=days)
    cache = store.BarCache(db)
    cache.save("ABC", frame.iloc[:20])
    loaded = cache.load("ABC")
    assert len(loaded) == 20 and loaded.index[0] == days[0] and list(loaded.columns) == list(frame.columns)
    assert cache.load("NOPE") is None
    seen = []

    def fetch(symbols, **window):
        seen.append(window)
        return {"ABC": frame.iloc[15:]}

    monkeypatch.setattr(market, "fetch_prices", fetch)
    got = cache.update(["ABC"], start=days[0].date())
    assert len(got["ABC"]) == 30 and seen[0]["start"] > days[0].date()  # 只拉最近几天接上
    assert len(cache.load("ABC")) == 30
    # Yahoo 回头改了历史：整段重下
    changed = frame.assign(Close=frame["Close"] * 1.5)
    monkeypatch.setattr(market, "fetch_prices", lambda symbols, **window: {"ABC": changed})
    assert cache.update(["ABC"], start=days[0].date())["ABC"]["Close"].iloc[0] == 15.0
    cache.save_missing({"XYZ": "2026-10-20"})
    assert cache.missing() == {"XYZ": "2026-10-20"}


def test_bar_cache_keeps_bars_from_the_first_trade_on(db, account, monkeypatch):
    """日线每只只存第一笔成交那天起的（所有账户，期权的也算到标的上）；以前存的整段历史 prune 删掉；后来导入了更早的成交，
    缓存的开头晚了，整段从新的第一笔成交起重下。第一笔成交在周末的（编的），下一个交易日的日线就算接上了。"""
    import pandas as pd

    from tradeledger.journal import market
    days = pd.bdate_range("2026-03-02", periods=30)
    frame = pd.DataFrame({"Open": 10.0, "High": 11.0, "Low": 9.0, "Close": 10.0, "Volume": 100.0, "Split": 1.0}, index=days)
    store.BarCache(db).save("ABC", frame)  # 还没有成交时存的：整段
    store.BarCache(db).save("DEF", frame)

    def buy(day, symbol: str, multiplier: float = 1.0) -> list[Execution]:
        fills = [Execution(day, symbol, "buy", 1, 10.0, 0.0, -10.0, "Buy", "", 0, multiplier=multiplier)]
        store.save_executions(db, account, fills, execution_ids(fills), "x.csv")
        return fills

    buy(days[10].date(), "ABC")
    buy(days[12].date(), "DEF")
    buy(days[5].date(), "DEF260619C00010000", multiplier=100.0)  # DEF 的期权更早：DEF 从这天起
    cache = store.BarCache(db)
    assert cache.first_days() == {"ABC": days[10].date(), "DEF": days[5].date(), "DEF260619C00010000": days[5].date()}
    assert cache.prune() == 10 + 5
    assert cache.load("ABC").index[0] == days[10] and cache.load("DEF").index[0] == days[5]
    assert cache.save("ABC", frame).index[0] == days[10] and len(cache.load("ABC")) == 20
    assert not cache.starts_late("ABC", cache.load("ABC"))

    buy(days[3].date(), "ABC")  # 后来导入了更早的成交
    cache, seen = store.BarCache(db), []
    assert cache.starts_late("ABC", cache.load("ABC"))

    def fetch(symbols, **window):
        seen.append(window)
        return {"ABC": frame}

    monkeypatch.setattr(market, "fetch_prices", fetch)
    assert cache.update(["ABC"], start=days[20].date())["ABC"].index[0] == days[3]
    assert seen == [{"as_traded": True, "start": days[3].date()}] and cache.load("ABC").index[0] == days[3]

    buy(date(2026, 2, 28), "GHI")  # 周六
    cache = store.BarCache(db)
    assert not cache.starts_late("GHI", frame) and cache.starts_late("GHI", frame.iloc[1:])


@pytest.mark.parametrize("yahoo_split, ratio, closes", [(0.0, 1.0, [10.0, 11.0, 12.0, 13.0]),
                                                        (2.0, 2.0, [20.0, 22.0, 24.0, 13.0])])
def test_bar_filled_from_minutes_has_a_split_ratio_and_can_be_stored(db, monkeypatch, yahoo_split, ratio, closes):
    """收盘后 Yahoo 偶尔把当天的日线只给成交量、价格是空的，用 1 分钟线补（fill_bar）。补的这行也要有拆股比例：没有的话存日线
    报 NOT NULL，整次重算没成。比例用空日线那行自带的：当天正好拆股时，前面几天的价格已经按它还原了，两边要对得上。"""
    import pandas as pd

    from tradeledger.journal import market
    days = pd.bdate_range(end=market.expected_session(), periods=4)

    def download(symbols, **kw):
        prices = [10.0, 11.0, 12.0, None]
        frame = pd.DataFrame({"Open": prices, "High": prices, "Low": prices, "Close": prices, "Volume": 100.0,
                              "Dividends": 0.0, "Stock Splits": [0.0, 0.0, 0.0, yahoo_split]}, index=days, dtype=float)
        return pd.concat({s: frame for s in symbols}, axis=1)

    def fill_bar(symbol, day, volume):
        return pd.DataFrame({"Open": [13.0], "High": [13.0], "Low": [13.0], "Close": [13.0], "Volume": [volume]},
                            index=pd.DatetimeIndex([pd.Timestamp(day)]))

    monkeypatch.setattr(market.yf, "download", download)
    monkeypatch.setattr(market, "fill_bar", fill_bar)
    cache = store.BarCache(db)
    cache.save("ABC", cache.fetch(["ABC"], period="5y")["ABC"])
    loaded = cache.load("ABC")
    assert loaded["Close"].tolist() == closes
    assert loaded["Split"].tolist() == [1.0, 1.0, 1.0, ratio]


def test_yahoo_is_asked_three_at_a_time_with_a_pause(monkeypatch):
    """批量取数最多 3 只一批，批和批之间隔 1 秒。"""
    import pandas as pd

    from tradeledger.journal import market
    batches, pauses = [], []

    def download(symbols, **kw):
        batches.append((list(symbols), kw["threads"]))
        index = pd.bdate_range("2026-01-01", periods=3)
        columns = pd.MultiIndex.from_product([symbols, ["Open", "High", "Low", "Close", "Volume"]])
        return pd.DataFrame(1.0, index=index, columns=columns)

    monkeypatch.setattr(market.yf, "download", download)
    monkeypatch.setattr(market, "sleep", pauses.append)
    got = market.fetch_prices(["A", "B", "C", "D", "E", "F", "G"], period="1mo")
    assert sorted(got) == ["A", "B", "C", "D", "E", "F", "G"]
    assert [len(b) for b, _ in batches] == [3, 3, 1] and {t for _, t in batches} == {3}
    assert pauses == [1.0, 1.0]
