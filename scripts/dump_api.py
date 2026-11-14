"""把全部 GET 接口的结果存成一个 JSON 文件，换库（docs/postgres.md 第 8 节）前后各跑一次比，一个字不变才切过去。

    （sqlite-final 的代码）uv run python scripts/dump_api.py --db data/快照.db --out 旧.json --now 2026-11-14T10:00:00+08:00
    （换库以后的代码）     uv run python scripts/dump_api.py --db "dbname=tradeledger user=tradeledger" --out 新.json --now 同一个
    uv run python scripts/dump_api.py --diff 旧.json 新.json

在进程里起服务（不取数、不起后台、不联网）；「现在」钉在 --now，两边要给同一个。GET 里也会写库（每个交易日的定投记到今天），
所以不直接用给的库：PG 的用 CREATE DATABASE … TEMPLATE 复制一份再跑，跑完删（要能建库，原库那会儿不能有别的连接；
--admin 是建库、删库用的连接串，没写就是同一个用户连 postgres 库）。--diff 只写哪个接口、哪个位置不一样，不打出值（里面是真实的数）。
用完和搬家脚本一起删（第 8 节 6）。
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from psycopg.conninfo import conninfo_to_dict, make_conninfo  # noqa: E402

from tradeledger import calc, db  # noqa: E402
from tradeledger.journal import journal_stats, trend  # noqa: E402

HOST = "http://127.0.0.1:8100"


def freeze(now: datetime) -> None:
    """账本这边的「现在」都从这两个来（交易日志的 GET 只读存好的）。"""
    today = calc.today_bj
    db.now_bj = lambda: now
    calc.today_bj = lambda at=None: today(at or now)


def no_network(*_, **__):
    raise RuntimeError("dump_api 不联网")


def dump(db_target: str, now: datetime) -> dict:
    from tradeledger.server import create_app

    freeze(now)
    app = create_app(db_path=db_target, static_dir=None, auto_refresh=False, journal_background=False,
                     fetch_chart=no_network, fetch_holidays=no_network, fetch_rates=no_network,
                     fetch_models=no_network, ask_llm=no_network, ask_review=no_network)
    out: dict[str, object] = {}
    with TestClient(app, base_url=HOST) as client:
        def get(path: str, **params):
            url = path + ("?" + urlencode(params) if params else "")
            r = client.get(url)
            out[url] = {"status": r.status_code, "body": r.json()}
            return out[url]["body"] if r.status_code == 200 else None

        for base in calc.BASES:
            get("/api/summary", base=base)
            get("/api/invest", base=base)
            monthly = get("/api/monthly", base=base)
            if base == "CNY" and monthly:
                for m in monthly["months"]:
                    for r in m["accounts"]:
                        get("/api/monthly/detail", month=m["month"], account=r["account_id"], currency=r["currency"])
        get("/api/institutions")
        get("/api/settings")
        get("/api/changes", limit=1_000_000)
        chats = get("/api/chat") or {"chats": []}
        for c in chats["chats"]:
            get(f"/api/chat/{c['id']}")

        get("/api/journal/diary")
        for d in get("/api/journal/diary") or []:
            get(f"/api/journal/diary/{d['day']}")
        for a in get("/api/journal/accounts") or []:
            account = a["id"]
            get("/api/journal/files", account=account)
            get("/api/journal/notes", account=account)
            if get("/api/journal", account=account) is None:
                continue
            get("/api/journal/account", account=account)
            get("/api/journal/reviews", account=account)
            get("/api/journal/stats", account=account)
            for part in journal_stats.PARTS:
                get("/api/journal/stats", account=account, tab=part)
            get("/api/journal/stats", account=account, tab="daily", scope="active")
            for period in trend.PERIODS:
                get("/api/journal/trend", account=account, period=period, keys=",".join(sorted(trend.KEYS)))
            trades = get("/api/journal/trades", account=account) or {}
            for t in [*trades.get("trades", []), *trades.get("open_trades", [])]:
                get(f"/api/journal/trades/{t['id']}/chart", account=account)
    return out


@contextlib.contextmanager
def pg_copy(source: str, admin: str | None):
    """source 那个库复制一份（库名后面加 _dump_进程号），给出复制的连接串，用完删。"""
    info = conninfo_to_dict(source)
    name, copy = info["dbname"], f"{info['dbname']}_dump_{os.getpid()}"
    admin = admin or make_conninfo(source, dbname="postgres")
    owner = f' OWNER "{info["user"]}"' if info.get("user") else ""  # 超级用户建的复制也归原来的用户，不然它在里面没有建表的权限
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{copy}" TEMPLATE "{name}"{owner}')
    try:
        yield make_conninfo(source, dbname=copy)
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{copy}" WITH (FORCE)')


def diff(a, b, where: str, out: list[str]) -> None:
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                out.append(f"{where}/{k}：{'只有第二个有' if k not in a else '只有第一个有'}")
            else:
                diff(a[k], b[k], f"{where}/{k}", out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{where}：长度不一样（{len(a)} 和 {len(b)}）")
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{where}[{i}]", out)
    elif a != b or type(a) is not type(b):
        out.append(f"{where}：值不一样" + ("" if type(a) is type(b) else f"（{type(a).__name__} 和 {type(b).__name__}）"))


def compare(first: Path, second: Path) -> int:
    a, b = (json.loads(p.read_text(encoding="utf-8")) for p in (first, second))
    if a["now"] != b["now"]:
        print(f"两次的「现在」不一样：{a['now']}、{b['now']}，比出来的不算数")
    found: list[str] = []
    for url in sorted(set(a["responses"]) | set(b["responses"])):
        if url not in a["responses"] or url not in b["responses"]:
            found.append(f"{url}：{'只有第二个有' if url not in a['responses'] else '只有第一个有'}")
        else:
            diff(a["responses"][url], b["responses"][url], url, found)
    for line in found:
        print(line)
    print(f"{len(a['responses'])} 个接口，{len(found)} 处不一样")
    return 1 if found or a["now"] != b["now"] else 0


def main() -> int:
    if os.environ.get("PYTHONHASHSEED") != "0":
        # 有几处是集合转成列表（比如投资页每组的账户），先后跟着字符串的哈希变；钉住了两次才比得了
        os.execve(sys.executable, [sys.executable, *sys.argv], {**os.environ, "PYTHONHASHSEED": "0"})
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="库的连接串，没写是 TRADELEDGER_DB / 本机的 tradeledger")
    ap.add_argument("--admin", help="建、删复制的那个库用的连接串，没写是同一个用户连 postgres 库")
    ap.add_argument("--out", type=Path, help="写到哪个文件")
    ap.add_argument("--now", type=datetime.fromisoformat, help="钉住的「现在」，带时区；没写用现在（精确到秒）")
    ap.add_argument("--diff", nargs=2, type=Path, metavar=("第一个", "第二个"), help="比两个存好的文件")
    a = ap.parse_args()
    if a.diff:
        return compare(*a.diff)
    if not a.out:
        ap.error("要 --out，或者 --diff")
    now = (a.now or db.now_bj()).replace(microsecond=0)
    if now.tzinfo is None:
        ap.error("--now 要带时区，比如 2026-11-14T10:00:00+08:00")
    with pg_copy(a.db or db.target(), a.admin) as copy:
        responses = dump(copy, now)
    a.out.write_text(json.dumps({"now": now.isoformat(), "responses": responses}, ensure_ascii=False), encoding="utf-8")
    bad = sorted(url for url, r in responses.items() if r["status"] != 200)
    print(f"{len(responses)} 个接口，存到 {a.out}" + (f"；不是 200 的 {len(bad)} 个：{'、'.join(bad)}" if bad else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
