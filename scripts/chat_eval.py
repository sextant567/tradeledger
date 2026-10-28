"""拿编的库、编的话试对话页签的模型（方案第 19 节）：一句开一个新会话，看填成的草稿对不对、一句几秒。
会真的调模型，发出去的只有 scripts/demo_data.py 编的库和下面编的话，跑一遍几分钱。换平台、换模型以前跑一遍比一比。

用法：uv run python scripts/chat_eval.py                    第一家有 key 的默认模型（key 在 data/llm.json）
      uv run python scripts/chat_eval.py --platform qianwen --model deepseek-v4.1-flash
      --only 到账    只跑句子里有「到账」的；--dir 别的文件夹    llm.json 不在 data/ 的
"""

import argparse
import contextlib
import io
import json
import statistics
import tempfile
import time
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import demo_data
from ledger import chat, db
from ledger.server import to_row

TODAY = date(2026, 10, 28)  # 周三，「昨天」「上周五」都照这天算

# 一句话 → 应该填成的几张草稿：（哪种，要对上的几项）；账户、贷款、定投计划写名字。空的是该问一句、不填
CASES = [
    # 跨境汇款的到账日期：说了到账多少、到了的写上（没说哪天就是汇出那天），说了在路上、一个字没提的空着
    ("今天招行汇了 2 万人民币到汇丰港币，到账 21630 港币",
     [("move", {"on_date": "2026-10-28", "from_account": "招行", "from_currency": "CNY", "from_amount": "20000",
                "to_account": "汇丰港币", "to_currency": "HKD", "to_amount": "21630", "arrived_on": "2026-10-28"})]),
    ("昨天从招行汇 8000 人民币到汇丰港币，到账 8652.4 港币，已经到了",
     [("move", {"on_date": "2026-10-27", "from_account": "招行", "from_amount": "8000",
                "to_account": "汇丰港币", "to_amount": "8652.4", "arrived_on": "2026-10-27"})]),
    ("上周五招行汇到汇丰港币 3 万人民币，到账 32410 港币，这周一到的",
     [("move", {"on_date": "2026-10-23", "from_account": "招行", "from_amount": "30000",
                "to_account": "汇丰港币", "to_amount": "32410", "arrived_on": "2026-10-26"})]),
    ("今天从汇丰港币汇 2000 美元到嘉信，还没到",
     [("move", {"on_date": "2026-10-28", "from_account": "汇丰港币", "from_currency": "USD", "from_amount": "2000",
                "to_account": "嘉信", "to_currency": "USD", "arrived_on": None})]),
    ("从汇丰港币汇 5000 美元到嘉信，汇出行收了 100 港币",
     [("move", {"from_account": "汇丰港币", "from_currency": "USD", "from_amount": "5000", "to_account": "嘉信",
                "arrived_on": None, "fees": [{"kind": "汇出行", "currency": "HKD", "amount": "100"}]})]),
    ("前天招行汇 6000 美元到嘉信，中转行扣了 20 美元，今天到的",
     [("move", {"on_date": "2026-10-26", "from_account": "招行", "from_currency": "USD", "from_amount": "6000",
                "to_account": "嘉信", "to_currency": "USD", "to_amount": "5980", "arrived_on": "2026-10-28", "fees": []})]),
    # 换汇、转账、存取现金
    ("昨天招行换了 3 万 4 人民币，到账 4770 美元",
     [("move", {"on_date": "2026-10-27", "from_account": "招行", "from_currency": "CNY", "from_amount": "34000",
                "to_account": "招行", "to_currency": "USD", "to_amount": "4770"})]),
    ("星展换了 2000 新加坡元成港币，到账 12050",
     [("move", {"from_account": "星展", "from_currency": "SGD", "from_amount": "2000",
                "to_account": "星展", "to_currency": "HKD", "to_amount": "12050"})]),
    ("汇丰港币转了 1 万 2 港币到富途",
     [("move", {"from_account": "汇丰港币", "from_currency": "HKD", "from_amount": "12000",
                "to_account": "富途", "to_currency": "HKD", "to_amount": "12000"})]),
    ("从招行取了 2000 现金",
     [("move", {"from_account": "招行", "from_currency": "CNY", "from_amount": "2000", "to_account": None})]),
    # 收入
    ("工资到了 2 万 1，进招行",
     [("income", {"on_date": "2026-10-28", "to_account": "招行", "to_currency": "CNY", "to_amount": "21000",
                  "income_name": "工资"})]),
    ("上周四发了奖金 1.5w，进招行",
     [("income", {"on_date": "2026-10-22", "to_account": "招行", "to_amount": "15000", "income_name": "奖金"})]),
    # 余额
    ("上个月底：招行 4 万 7，蚂蚁基金 9800",
     [("balances", {"rows": [{"account_id": "招行", "currency": "CNY", "on_date": "2026-09-30", "amount": "47000"},
                             {"account_id": "蚂蚁基金", "currency": "CNY", "on_date": "2026-09-30", "amount": "9800"}]})]),
    # 贷款
    ("消费贷这个月的还了", [("pay_loan", {"loan_id": "消费贷", "period": 8})]),
    ("消费贷今天提前还了 1 万，减少月供",
     [("prepay", {"row": {"loan_id": "消费贷", "paid_on": "2026-10-28", "amount": "10000", "recalc": "reduce"}})]),
    ("车贷这个月还了", []),
    # 定投、股票
    ("沪深300 这个月扣了", [("dca", {"plan_id": "沪深300", "due": "2026-10-08"})]),
    ("富途又买了 100 股腾讯", [("positions", {"rows": [{"account_id": "富途", "symbol": "0700.HK", "quantity": "300"}]})]),
    # 一句两件事、对不上的、问数
    ("工资到了 2 万 3 进招行，顺便换了 1000 美元，花了 7120 人民币",
     [("income", {"to_account": "招行", "to_amount": "23000", "income_name": "工资"}),
      ("move", {"from_account": "招行", "from_currency": "CNY", "from_amount": "7120",
                "to_account": "招行", "to_currency": "USD", "to_amount": "1000"})]),
    ("平安银行转了 3000 到招行", []),
    ("消费贷还欠多少", []),
]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", choices=list(chat.PLATFORMS))
    ap.add_argument("--model", help="没写就是那一家默认的")
    ap.add_argument("--only", help="只跑句子里有这几个字的")
    ap.add_argument("--dir", type=Path, default=chat.SETTINGS_DIR, help="llm.json 在哪个文件夹")
    a = ap.parse_args()

    keys = chat.keys(a.dir)
    platform = a.platform or next(iter(keys), "glm")
    llm = chat.LLM(platform, a.model or chat.PLATFORMS[platform]["model"], keys.get(platform))
    if llm.key is None:
        raise SystemExit(f"没有{llm.name}的 key：在 {a.dir / 'llm.json'} 里写 {chat.EXAMPLE_KEYS}")
    print(f"{llm.name} {llm.model}，今天当 {TODAY}")

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "eval.db"
        with contextlib.redirect_stdout(io.StringIO()):
            demo_data.main(str(path))
        c = db.connect(path)
        data = db.load_all(c)
        names = {"account": {x["name"]: x["id"] for x in data["accounts"]},
                 "loan": {x["name"]: x["id"] for x in data["loans"]},
                 "plan": {x["name"]: x["id"] for x in data["dca_plans"]}}
        cases = [x for x in CASES if not a.only or a.only in x[0]]
        right, secs = 0, []
        for text, want in cases:
            t = time.monotonic()
            try:
                out = chat.reply(c, None, text, lambda m, tools: chat.ask_model(m, tools, llm), to_row, today=TODAY)
            except chat.LLMError as e:
                print(f"✗  --   {text}\n       没回成：{e}")
                continue
            secs.append(time.monotonic() - t)
            bot = out["messages"][1]
            wrong = check([(k, resolve(v, names)) for k, v in want], bot["drafts"])
            if not want and not bot["content"]:
                wrong.append("该问一句或者说一句，什么都没说")
            right += not wrong
            print(f"{'✓' if not wrong else '✗'} {secs[-1]:4.1f}s {text}")
            for w in wrong:
                print(f"       {w}")
            if wrong:
                if bot["content"]:
                    print(f"       它说：{bot['content']}")
                for d in bot["drafts"]:
                    print(f"       它填：{d['kind']} {json.dumps(d['payload'], ensure_ascii=False)}"
                          + (f" 问题：{'；'.join(d['problems'])}" if d["problems"] else ""))
        c.close()
    if secs:
        print(f"\n对的 {right}/{len(cases)}，一句中位 {statistics.median(secs):.1f} 秒（{min(secs):.1f}–{max(secs):.1f}）")


def resolve(v, names: dict):
    """账户、贷款、定投计划的名字换成编的库里的编号。"""
    if isinstance(v, list):
        return [resolve(x, names) for x in v]
    if not isinstance(v, dict):
        return v
    out = {}
    for k, x in v.items():
        kind = "loan" if k == "loan_id" else "plan" if k == "plan_id" else "account" if "account" in k else None
        out[k] = names[kind][x] if kind and isinstance(x, str) else resolve(x, names)
    return out


def check(want: list[tuple[str, dict]], drafts: list[dict]) -> list[str]:
    """几张草稿和要的一张张对上（不管先后）；对不上的说哪一项差在哪。"""
    wrong, left = [], list(drafts)
    # 流水、收入的草稿是 {"row": {...}}，要的直接写那一行的几项
    got = lambda d, fields: d["payload"]["row"] if "row" in d["payload"] and "row" not in fields else d["payload"]
    for kind, fields in want:
        same_kind = [d for d in left if d["kind"] == kind]
        hit = next((d for d in same_kind if not d["problems"] and not diff(fields, got(d, fields))), None)
        if hit:
            left.remove(hit)
        elif same_kind:
            d = same_kind[0]
            left.remove(d)
            wrong.append(f"{kind}：" + "；".join(diff(fields, got(d, fields)) + d["problems"]))
        else:
            wrong.append(f"少了一张 {kind}")
    wrong += [f"多了一张 {d['kind']}" for d in left]
    return wrong


def diff(want, got, at: str = "") -> list[str]:
    if isinstance(want, dict):
        got = got if isinstance(got, dict) else {}
        return [x for k, v in want.items() for x in diff(v, got.get(k), f"{at}.{k}" if at else k)]
    if isinstance(want, list):
        got = got if isinstance(got, list) else []
        if len(want) != len(got):
            return [f"{at} 要 {len(want)} 项，填了 {len(got)} 项"]
        key = lambda x: json.dumps(x, sort_keys=True, default=str)
        return [x for i, (w, g) in enumerate(zip(sorted(want, key=key), sorted(got, key=key)))
                for x in diff(w, g, f"{at}[{i}]")]
    if want is None:
        return [] if got in (None, "") else [f"{at} 该空着，填了 {got}"]
    if _num(want) is not None and _num(got) is not None:
        return [] if _num(want) == _num(got) else [f"{at} 要 {want}，填了 {got}"]
    return [] if str(want) == str(got) else [f"{at} 要 {want}，填了 {got if got not in (None, '') else '空'}"]


def _num(x) -> Decimal | None:
    if isinstance(x, bool) or x is None:
        return None
    try:
        return Decimal(str(x))
    except InvalidOperation:
        return None


if __name__ == "__main__":
    main()
