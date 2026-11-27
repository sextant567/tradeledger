"""QQ 上记账、查账（方案第 25 节）：设置页填 AppID、AppSecret（不整个给页面）、认人；认的人说的走对话，回 markdown 和按钮，
「存 12」「不要 12」和页面上点的一样，当天一个对话、「新对话」开新的；别人说的不理。连接：登录、心跳、断了接着上次的会话、
AppSecret 不对和机器人不能收单聊时停下来。QQ 和模型都是本机编的，不联网；AppID、AppSecret 是编的。"""

import json
import re
import threading
import time
from datetime import date, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from websockets.sync.server import serve

from tradeledger import chat, db, qq, qq_text
from tradeledger.server import create_app
from tests.pgtest import testdb
from tests.conftest import rate
from tests.journal.test_journal_stats import journal, trade
from tests.test_chat import Model, call, ok, say, tools

APP_ID, SECRET = "1000000001", "made-up-secret-WXYZ"  # 编的
OWNER, STRANGER = "OPENID-OWNER-0001", "OPENID-OTHER-0002"
JSON = {"content-type": "application/json"}


@pytest.fixture
def setup(tmp_path):
    model = Model()
    app = create_app(testdb(tmp_path / "t.db"), static_dir=None, ask_llm=model)
    c = TestClient(app, base_url="http://127.0.0.1:8100")
    bot = app.state.qq.bot
    sent = []
    bot.send = lambda openid, msg_id, seq, body: sent.append((openid, msg_id, seq, body))
    bot.today = lambda: date(2026, 11, 27)
    bot.now = lambda: datetime(2026, 11, 27, 14, 5)
    ids = {"cmb": ok(c.post("/api/accounts", json={"name": "招行", "region": "cn", "kind": "bank"}))["id"],
           "hsbc": ok(c.post("/api/accounts", json={"name": "汇丰", "region": "hk", "kind": "bank"}))["id"]}
    return c, model, bot, sent, ids


def says(bot, text, who=OWNER, mid=None):
    says.n += 1
    bot.handle({"id": mid or f"m{says.n}", "author": {"user_openid": who}, "content": text})


says.n = 0


def last(sent):
    return sent[-1][3]


def text_of(body):
    return body["content"] if body["msg_type"] == 0 else body["markdown"]["content"]


def buttons(body):
    return [(b["render_data"]["label"], b["action"]["data"]) for r in body.get("keyboard", {}).get("content", {}).get("rows", [])
            for b in r["buttons"]]


def move(ids, cid="c1", **more):
    return call("record_move", cid, on_date="2026-11-26", from_account=ids["cmb"], from_currency="CNY", from_amount=68000,
                to_account=ids["cmb"], to_currency="USD", to_amount=10000, **more)


def test_settings_keep_secret_off_the_page(setup):
    c, _, _, _, _ = setup
    s = ok(c.get("/api/settings"))["qq"]
    assert (s["app_id"], s["has_secret"], s["owner"], s["base"], s["state"]) == (None, False, None, "CNY", "off")
    s = ok(c.put("/api/settings/qq", json={"app_id": f" {APP_ID} ", "secret": f" {SECRET}\n"}))["qq"]
    assert (s["app_id"], s["has_secret"], s["secret_tail"]) == (APP_ID, True, "WXYZ")
    for url in ("/api/settings", "/api/summary"):
        assert SECRET not in c.get(url).text
    r = c.put("/api/settings/qq", json={"secret": "带 空格的"})
    assert r.status_code == 422 and "空格" in r.json()["detail"]
    assert c.put("/api/settings/qq", json={"app_id": "12/34"}).status_code == 422
    assert ok(c.put("/api/settings/qq", json={"base": "USD"}))["qq"]["base"] == "USD"
    # 只改本位币，AppSecret 还在
    assert ok(c.get("/api/settings"))["qq"]["has_secret"]


def test_owner_is_picked_on_settings_page_and_others_are_ignored(setup):
    c, model, bot, sent, _ = setup
    ok(c.put("/api/settings/qq", json={"app_id": APP_ID, "secret": SECRET}))
    says(bot, "认我，这是我的手机")
    assert sent[-1][:3] == (OWNER, f"m{says.n}", 1) and text_of(last(sent)) == qq.NOT_OWNED
    [x] = ok(c.get("/api/settings"))["qq"]["candidates"]
    assert (x["openid"], x["text"]) == (OWNER, "认我，这是我的手机")
    assert c.post("/api/settings/qq/owner", json={"openid": STRANGER}).status_code == 422
    s = ok(c.post("/api/settings/qq/owner", json={"openid": OWNER}))["qq"]
    assert s["owner"] == OWNER[:8] and s["candidates"] == []
    n = len(sent)
    says(bot, "我也想记账", who=STRANGER)
    assert len(sent) == n and model.sent == [] and ok(c.get("/api/settings"))["qq"]["ignored"] == 1
    # 换了 AppID（换了一个机器人）要重新认
    assert ok(c.put("/api/settings/qq", json={"app_id": "1000000002"}))["qq"]["owner"] is None
    # 换人：清掉
    ok(c.put("/api/settings/qq", json={"app_id": APP_ID}))
    c2 = c.app.state.qq
    with c2.open_conn() as conn:
        qq.set_owner(conn, OWNER)
    assert ok(c.delete("/api/settings/qq/owner", headers=JSON))["qq"]["owner"] is None


@pytest.fixture
def owned(setup):
    c, model, bot, sent, ids = setup
    ok(c.put("/api/settings/qq", json={"app_id": APP_ID, "secret": SECRET}))
    with bot.open_conn() as conn:
        qq.set_owner(conn, OWNER)
    return setup


def test_message_becomes_drafts_and_buttons_save_them(owned):
    c, model, bot, sent, ids = owned
    model.replies.append(tools(move(ids), content="记好了，看一眼"))
    says(bot, "昨天招行换了 6 万 8，到账 1 万美元")
    body = last(sent)
    assert body["msg_type"] == 2
    text = text_of(body)
    [chat_row] = ok(c.get("/api/chat"))["chats"]
    assert chat_row["title"] == "QQ 11-27 14:05"
    [draft] = [d for m in ok(c.get(f"/api/chat/{chat_row['id']}"))["messages"] for d in m["drafts"]]
    # 手机上一张草稿一行要点、下面一行灰的细节，不写草稿编号、不用一行行「名目：内容」
    assert text == "记好了，看一眼\n\n**换汇** `¥68,000` → `$10,000`\n\n> 招行 · 昨天 · 1 美元 = 6.8000 人民币"
    assert buttons(body) == [("存", f"存 {draft['id']}"), ("不要", f"不要 {draft['id']}")]
    assert ok(c.get("/api/summary"))["moves"] == []
    # 点了「存」：按钮把「存 12」当成一句发过来
    says(bot, f"存 {draft['id']}")
    assert text_of(last(sent)) == "✅ 存了：换汇 ¥68,000 → $10,000"
    [m] = ok(c.get("/api/summary"))["moves"]
    assert (m["kind"], m["to_amount"]) == ("exchange", "10000")
    says(bot, f"存 {draft['id']}")
    assert text_of(last(sent)) == "已经存过了：换汇 ¥68,000 → $10,000"
    # 同一天接着说，还是这个对话；模型看得到上一句和草稿存了
    model.replies.append(say("好的"))
    says(bot, "刚才那笔对的")
    assert len(ok(c.get("/api/chat"))["chats"]) == 1
    assert any("用户点了「存」" in (m.get("content") or "") for m in model.sent[-1])


def test_several_drafts_typed_commands_and_problems(owned):
    c, model, bot, sent, ids = owned
    income = call("record_income", "c2", on_date="2026-11-25", to_account=ids["cmb"], currency="CNY", amount=21000,
                  income_name="工资")
    model.replies.append(tools(move(ids), income))
    says(bot, "昨天换了汇，前天工资到了")
    chat_id = ok(c.get("/api/chat"))["chats"][0]["id"]
    a, b = [d["id"] for m in ok(c.get(f"/api/chat/{chat_id}"))["messages"] for d in m["drafts"]]
    assert buttons(last(sent)) == [("存①", f"存 {a}"), ("不要①", f"不要 {a}"), ("存②", f"存 {b}"),
                                   ("不要②", f"不要 {b}"), ("全存", f"存 {a} {b}"), ("都不要", f"不要 {a} {b}")]
    assert "**① 换汇** `¥68,000` → `$10,000`" in text_of(last(sent)) and "**② 收入 · 工资** 招行 `+¥21,000`" in text_of(last(sent))
    says(bot, f"不要 {b}")
    assert text_of(last(sent)) == "不要了：收入 · 工资 招行 +¥21,000"
    # 自己打「存」：最近那条回复里还没存的
    says(bot, "存")
    assert text_of(last(sent)) == "✅ 存了：换汇 ¥68,000 → $10,000"
    says(bot, "存")
    assert text_of(last(sent)) == "没有等着存的草稿；要记什么直接说"
    # 「存 2000」没有这个编号的草稿：是一句话，交给模型
    model.replies.append(say("存到哪个账户？"))
    says(bot, "存 2000")
    assert text_of(last(sent)) == "存到哪个账户？" and model.sent[-1][-1]["content"] == "存 2000"
    # 没填好的草稿没有「存」按钮，打「存」也存不了
    bad = call("record_move", "c3", on_date="2026-11-26", from_account=999, from_currency="CNY", from_amount=1,
               to_account=ids["cmb"], to_currency="CNY", to_amount=1)
    model.replies += [tools(bad), tools(bad), tools(bad)]
    says(bot, "从不存在的账户转一块钱")
    body = last(sent)
    assert "⚠️ 没填成" in text_of(body) and "keyboard" not in body
    bad_id = max(d["id"] for m in ok(c.get(f"/api/chat/{ok(c.get('/api/chat'))['chats'][0]['id']}"))["messages"]
                 for d in m["drafts"])
    says(bot, f"存 {bad_id}")
    assert "还没填好" in text_of(last(sent))


def test_new_chat_each_day_and_on_request(owned):
    c, model, bot, sent, ids = owned
    model.replies += [say("好"), say("好"), say("好"), say("好")]
    says(bot, "第一句")
    says(bot, "第二句")
    assert len(ok(c.get("/api/chat"))["chats"]) == 1
    says(bot, "新对话")
    assert text_of(last(sent)) == "好，下一句开一个新的对话"
    says(bot, "第三句")
    assert len(ok(c.get("/api/chat"))["chats"]) == 2
    bot.today = lambda: date(2026, 11, 28)
    says(bot, "第二天")
    assert len(ok(c.get("/api/chat"))["chats"]) == 3
    # 页面上删掉了当前的对话：下一句开新的
    current = ok(c.get("/api/chat"))["chats"][0]["id"]
    ok(c.delete(f"/api/chat/{current}", headers=JSON))
    model.replies.append(say("好"))
    says(bot, "删了以后")
    assert len(ok(c.get("/api/chat"))["chats"]) == 3


def test_model_errors_and_numbers(owned):
    c, model, bot, sent, ids = owned
    model.replies.append(chat.LLMError("模型那边太忙"))
    says(bot, "工资到了")
    assert text_of(last(sent)) == "没回成：模型那边太忙" and ok(c.get("/api/chat"))["chats"] == []
    says(bot, "卡号 6222 0000 1111 2222")
    assert "卡号" in text_of(last(sent)) and ok(c.get("/api/chat"))["chats"] == []
    says(bot, "")
    assert "图片、语音还认不了" in text_of(last(sent))
    # 问数：账本算的数写成表，没有按钮
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-20", "amount": "12345.67"}))
    model.replies.append(tools(call("ask_ledger", "q1", topic="accounts")))
    says(bot, "现在有多少钱")
    body = last(sent)
    assert "keyboard" not in body
    text = text_of(body)
    # 按原来的币种列，不写「几号填的」；说了以人民币展示才写净资产
    assert text == "**账户现在有多少**\n\n- 招行 `¥12,345.67`"


def test_dollar_signs_never_pair():
    """一段里有两个 $ 时 QQ 当成公式、两个 $ 都不显示（11-27 众安那行港币、美元都没了符号）：金额连符号括成行内代码，名称、模型说的话里的 $ 写成全角的。"""
    names = qq_text.Names([{"id": 1, "name": "众安银行", "region": "hk"}, {"id": 2, "name": "嘉信 $", "region": "us"}],
                          date(2026, 11, 27))
    top = {"net_worth": "80000", "assets": "80000", "debt": "0", "in_transit": "0"}
    rows = [{"name": "众安银行", "rows": [{"currency": "HKD", "value": "10323.42"}, {"currency": "USD", "value": "456.78"}],
             "value_base": "12700", "updated_on": "2026-11-20", "method": "balance"}]
    text = "\n".join(qq_text.answer({"payload": {"topic": "accounts", "top": top, "rows": rows, "converted": False}, "info": {"base": "USD"}}, names))
    assert "- 众安银行 `HK$10,323.42`、`$456.78`" in text and "$" not in re.sub(r"`[^`]*`", "", text)
    # 说了以美元展示：折算的那一格、净资产也括起来
    text = "\n".join(qq_text.answer({"payload": {"topic": "accounts", "top": top, "rows": rows, "converted": True}, "info": {"base": "USD"}}, names))
    assert "- 众安银行 `HK$10,323.42`、`$456.78`（≈ `$12,700`）" in text and "**净资产 `$80,000`**" in text
    assert "$" not in re.sub(r"`[^`]*`", "", text)
    move = {"kind": "move", "payload": {"row": {"from_account": 2, "to_account": 1, "from_currency": "USD", "from_amount": "1000",
                                                "to_currency": "HKD", "to_amount": "7800", "on_date": "2026-11-20"}}}
    body, _ = qq_text.turn({"content": "从 $ 换成 HK$", "drafts": [{**move, "id": 1, "status": "pending"}]}, names)
    assert "嘉信 ＄ `$1,000` → 众安银行 `HK$7,800`" in body and body.startswith("从 ＄ 换成 HK＄")
    assert "$" not in re.sub(r"`[^`]*`", "", body)  # 半角的 $ 都在反引号里
    out = {"kind": "move", "payload": {"row": {"from_account": 1, "from_currency": "HKD", "from_amount": "500",
                                               "to_currency": "HKD", "to_amount": "500", "on_date": "2026-11-20"}}}
    assert qq_text.view(out, names).line() == "取出 众安银行 `-HK$500`"  # 正负号也括在里面
    assert qq_text.no_code(qq_text.view(move, names).line()) == "跨境汇款带换汇 嘉信 ＄ $1,000 → 众安银行 HK$7,800"  # 存了的回复是平常的字



def test_trades_invest_moves_and_rates(owned, monkeypatch):
    """第二步加的四类问数：交易（交易日志里平掉的，和交易页同一个函数）、投资、流水、汇率；数只给你看，模型看不到。"""
    c, model, bot, sent, ids = owned
    schwab = ok(c.post("/api/accounts", json={"institution": "schwab"}))["id"]
    data = journal([trade("NVDA-1", "2026-11-03", 800), trade("TSLA-1", "2026-11-10", -300), trade("NVDA-2", "2026-10-20", 50)],
                   as_of="2026-11-26")
    monkeypatch.setattr(chat, "_load_journal", lambda conn, aid: data if aid == schwab else None)

    def ask(text, times=1, **args):
        # 填得不对的模型会被再问两次（chat.RETRIES）：照样填，草稿上写着哪里不对
        model.replies.extend([tools(call("ask_ledger", f"q{says.n}", **args))] * times)
        says(bot, text)
        return text_of(last(sent))

    text = ask("这个月交易怎么样", topic="trades")
    assert text.startswith("**嘉信** 这个月平了 2 笔，净盈亏 **`+$500`**\n\n- 胜率")
    assert "- 胜率 50.0%（赚 1 笔、亏 1 笔）" in text and "- 手续费 `$1`" in text
    assert "- 最大的一笔赚 NVDA `+$800`（11-03）\n- 最大的一笔亏 TSLA `-$300`（11-10）" in text
    text = ask("NVDA 一共赚了多少", topic="trades", symbol="nvda", from_date="2026-10-01")
    assert "，只看 NVDA" in text and "平了 2 笔，净盈亏 **`+$850`**" in text and "（赚 2 笔、亏 0 笔）" in text
    history = json.dumps(model.sent[-1], ensure_ascii=False)  # 下一轮发给模型的历史里没有上一轮的数
    assert "账本算好的数已经给用户看了" in history and "$800" not in history and "800.0" not in history and "NVDA-1" not in history
    text = ask("招行的交易", times=3, topic="trades", account=ids["cmb"])
    assert "招行没有交易日志" in text

    ok(c.post("/api/moves", json={"on_date": "2026-11-20", "from_account": ids["cmb"], "from_currency": "CNY",
                                  "from_amount": "68000", "to_account": ids["cmb"], "to_currency": "USD", "to_amount": "10000"}))
    ok(c.post("/api/moves", json={"on_date": "2026-11-15", "to_account": ids["cmb"], "to_currency": "CNY", "to_amount": "21000",
                                  "from_currency": "CNY", "from_amount": "21000", "income_name": "工资"}))
    ok(c.post("/api/moves", json={"on_date": "2026-10-15", "to_account": ids["cmb"], "to_currency": "CNY", "to_amount": "20000",
                                  "from_currency": "CNY", "from_amount": "20000", "income_name": "工资"}))
    text = ask("这个月的流水", topic="moves")
    assert "**这个月的流水**" in text and "- 11-20 换汇 招行 `¥68,000` → `$10,000`" in text
    assert "- 11-15 工资 招行 `+¥21,000`" in text and "10-15" not in text
    text = ask("今年的工资", topic="moves", kind="income", from_date="2026-01-01")
    assert "收入流水" in text and "10-15" in text and "换汇" not in text

    with bot.open_conn() as conn:
        rate(conn, "2026-11-26", "USD", "7.1234")
        rate(conn, "2026-11-26", "HKD", "0.9150")
    text = ask("现在汇率多少", topic="rates")
    assert "**现在的汇率**" in text and "- 1 美元 = **7.1234** 人民币\n" in text and "- 1 港币 = **0.9150** 人民币" in text
    text = ask("欧元呢", topic="rates", currency="EUR")
    assert "- 欧元：还没取到" in text

    text = ask("投资收益怎么样", topic="invest")
    assert "**投资收益**" in text and "- 今年 **" in text and "收益率" in text and "最大回撤" in text and "|" not in text
    # 页面上的对话里也是同一张问数的卡片
    chat_id = ok(c.get("/api/chat"))["chats"][0]["id"]
    topics = [d["payload"]["topic"] for m in ok(c.get(f"/api/chat/{chat_id}"))["messages"] for d in m["drafts"]]
    assert topics == ["trades", "trades", "trades", "moves", "moves", "rates", "rates", "invest"]
    assert all(m == [] for m in [model.replies])


def new_account(cid, **args):
    # call() 的第一个参数叫 name，和账户的 name 撞了
    return {"id": cid, "type": "function", "function": {"name": "add_account", "arguments": json.dumps(args, ensure_ascii=False)}}


def test_original_currencies_tucked_accounts_and_account_tools(owned):
    """11-27 晚上你要的：问数按原来的币种列，说了「以人民币展示」才折；收起来的账户点了名才列；
    在 QQ 上能加账户、收起来（和页面上一样，点「存」才改）。"""
    c, model, bot, sent, ids = owned

    def ask(text, times=1, **args):
        model.replies.extend([tools(call("ask_ledger", f"q{says.n}", **args))] * times)
        says(bot, text)
        return text_of(last(sent))

    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-20", "amount": "50000"}))
    ok(c.post("/api/balances", json={"account_id": ids["hsbc"], "currency": "HKD", "on_date": "2026-11-20", "amount": "10000"}))
    with bot.open_conn() as conn:
        rate(conn, "2026-11-26", "HKD", "0.9")
    text = ask("现在有多少钱", topic="accounts")
    assert text == "**账户现在有多少**\n\n- 招行 `¥50,000`\n- 汇丰 `HK$10,000`\n\n合计 **`¥50,000` · `HK$10,000`**"
    text = ask("以人民币展示", topic="accounts", show_in="CNY")
    assert text.startswith("**净资产 `¥59,000`**") and "- 汇丰 `HK$10,000`（≈ `¥9,000`）" in text

    model.replies.append(tools(call("edit_account", "e1", account=ids["hsbc"], tucked=True)))
    says(bot, "把汇丰收起来")
    assert text_of(last(sent)) == "**改账户 · 汇丰** 收起来（问数时不列，照样算进资产）"
    says(bot, "存")
    assert text_of(last(sent)) == "✅ 存了：改账户 · 汇丰 收起来（问数时不列，照样算进资产）"
    [hsbc] = [a for a in ok(c.get("/api/summary"))["accounts"] if a["id"] == ids["hsbc"]]
    assert hsbc["tucked"]
    text = ask("现在有多少钱", topic="accounts")
    assert "汇丰" not in text and "- 招行 `¥50,000`" in text
    assert f"{ids['hsbc']}：汇丰｜—｜香港银行，收起来的" in model.sent[-1][0]["content"]  # 模型知道它收起来了
    assert ask("汇丰有多少", topic="accounts", account=ids["hsbc"]) == "**汇丰** `HK$10,000`"
    # 以人民币展示的净资产照样算上收起来的
    assert ask("净资产多少，人民币", topic="accounts", show_in="CNY").startswith("**净资产 `¥59,000`**")

    model.replies.append(tools(new_account("n1", institution="招商银行", name="招行储蓄卡", last4="6222 6789")))
    says(bot, "新开了一张招行卡，尾号 6789")
    text = text_of(last(sent))
    assert text == "**新账户** 招行储蓄卡\n\n> 招商银行 · 内地银行 · 尾号 6789"
    says(bot, "存")
    [new] = [a for a in ok(c.get("/api/summary"))["accounts"] if a["name"] == "招行储蓄卡"]
    assert (new["institution"], new["region"], new["kind"], new["last4"]) == ("cmb", "cn", "bank", "6789")
    # 重名的、没说地区的不能存
    model.replies += [tools(new_account("n2", name="招行", region="cn", kind="bank"))] * 3
    says(bot, "再加一个招行")
    assert "已经有叫招行的账户了" in text_of(last(sent)) and "keyboard" not in last(sent)
    model.replies += [tools(new_account("n3", name="某个账户"))] * 3
    says(bot, "加一个某个账户")
    assert "没说是哪个地区的" in text_of(last(sent))


def fn(name, cid, **args):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


def run(model, bot, sent, text, call_, times=1):
    """模型照这样调一次工具（填得不对的会被再问两次：times=3），机器人回的那条。"""
    model.replies.extend([tools(call_)] * times)
    says(bot, text)
    return last(sent)


def test_new_loan_and_dca_plan(owned):
    """新借的贷款、新开的定投：说一句填成草稿，算好第一期还多少、一共多少利息，点「存」才记。"""
    c, model, bot, sent, ids = owned
    body = run(model, bot, sent, "借了车贷 10 万，年利率 3.6，12 期，12 月 15 号第一期，招行扣",
               fn("add_loan", "l1", loan_name="车贷", principal=100000, rate=3.6, months=12, first_due="2026-12-15", account=ids["cmb"]))
    assert text_of(body) == ("**新贷款** 车贷 `¥100,000`，12 期，年利率 3.6%\n\n"
                             "> 等额本息（没说，先按这个算） · 第一期 12-15 还 `¥8,496.73` · 一共利息 `¥1,960.71` · 2027-11-15 还完 · 从招行扣")
    says(bot, "存")
    [loan] = ok(c.get("/api/summary"))["loans"]
    assert (loan["name"], loan["principal"], loan["months"], loan["method"], loan["account_id"]) == ("车贷", "100000", 12, "annuity", ids["cmb"])
    # 缺了期数的问一句，不能存
    body = run(model, bot, sent, "又借了一笔", fn("add_loan", "l2", loan_name="消费贷", principal=5000, rate=4, first_due="2026-12-20"), times=3)
    assert "没说一共几期" in text_of(body) and "keyboard" not in body

    body = run(model, bot, sent, "开个定投，每月 8 号从招行扣 1000 买沪深300，放在汇丰",
               fn("add_dca_plan", "p1", plan_name="沪深300", account=ids["hsbc"], from_account=ids["cmb"], amount=1000, currency="CNY",
                  freq="monthly", day=8))
    assert text_of(body) == "**新定投 · 沪深300** 每月 8 号 `¥1,000`\n\n> 招行 → 汇丰"
    says(bot, "存")
    [plan] = ok(c.get("/api/summary"))["dca_plans"]
    assert (plan["name"], plan["amount"], plan["freq"], plan["day"], plan["from_account"]) == ("沪深300", "1000", "monthly", 8, ids["cmb"])
    body = run(model, bot, sent, "每周三扣 500", fn("add_dca_plan", "p2", plan_name="标普500", account=ids["hsbc"], amount=500, freq="weekly",
                                                 day=3))
    assert text_of(body).startswith("**新定投 · 标普500** 每周三 `HK$500`")  # 没说币种的按定投账户那个地区的


def test_diary_and_trade_notes(owned, monkeypatch):
    """交易日记照原话接在那天后面；交易笔记按代码找那一笔，接在以前的笔记后面，存完排一次重算。"""
    c, model, bot, sent, ids = owned
    body = run(model, bot, sent, "日记：今天追高了 NVDA，下次等回调", fn("write_diary", "d1", text="今天追高了 NVDA\n下次等回调"))
    assert text_of(body) == "**记日记**\n\n> 今天追高了 NVDA\n> 下次等回调"
    says(bot, "存")
    day = ok(c.get("/api/journal/diary/2026-11-27"))
    body = run(model, bot, sent, "再记一句", fn("write_diary", "d2", text="收盘前别再开新仓", on_date="2026-11-27"))
    assert "接在那天的日记后面" in text_of(body)
    says(bot, "存")
    doc = ok(c.get("/api/journal/diary/2026-11-27"))["body"]
    assert [x["content"][0]["text"] for x in doc["content"]] == ["今天追高了 NVDA", "下次等回调", "收盘前别再开新仓"]
    assert day["body"]["content"] == doc["content"][:2]

    schwab = ok(c.post("/api/accounts", json={"institution": "schwab"}))["id"]
    data = journal([trade("NVDA-1", "2026-11-20", 300, entry="2026-11-18"), trade("NVDA-2", "2026-11-10", -50)], as_of="2026-11-26")
    monkeypatch.setattr(chat, "_load_journal", lambda conn, aid: data if aid == schwab else None)
    rebuilt = []
    monkeypatch.setattr("tradeledger.journal.pipeline.update_journal", lambda conn, aid: rebuilt.append(aid))
    body = run(model, bot, sent, "NVDA 那笔是追高，有点急", fn("note_trade", "t1", symbol="nvda", note="追高了", mistakes=["追高"], emotion="急躁"))
    assert text_of(body) == ("**交易笔记 · NVDA**\n\n- 笔记：追高了\n- 犯的错：追高\n- 情绪：急躁\n\n> 11-18 开 · 11-20 平 · 嘉信")
    says(bot, "存")
    assert rebuilt == [schwab]
    body = run(model, bot, sent, "11-10 那笔 NVDA 止损设 120", fn("note_trade", "t2", symbol="NVDA", on_date="2026-11-10", stop=120,
                                                                note="止损太近"))
    says(bot, "存")
    notes = ok(c.get(f"/api/journal/notes?account={schwab}"))["notes"]
    assert notes["NVDA-1"]["note"] == "追高了" and notes["NVDA-1"]["mistakes"] == ["追高"] and notes["NVDA-1"]["emotion"] == "急躁"
    assert notes["NVDA-2"]["stop"] == 120 and notes["NVDA-2"]["note"] == "止损太近"
    body = run(model, bot, sent, "NVDA 再补一句", fn("note_trade", "t3", symbol="NVDA", note="下次等回调"))
    says(bot, "存")
    assert ok(c.get(f"/api/journal/notes?account={schwab}"))["notes"]["NVDA-1"]["note"] == "追高了\n下次等回调"
    body = run(model, bot, sent, "TSLA 那笔", fn("note_trade", "t4", symbol="TSLA", note="好"), times=3)
    assert "交易日志里没找到TSLA 的交易" in text_of(body)


def test_ai_review_runs_only_when_started(owned, monkeypatch):
    """AI 复盘：草稿上写这段平了几笔，点「开始复盘」才发给模型，结论回在 QQ 上、写在草稿上。"""
    c, model, bot, sent, ids = owned
    schwab = ok(c.post("/api/accounts", json={"institution": "schwab"}))["id"]
    data = journal([trade("NVDA-1", "2026-11-24", 300), trade("TSLA-1", "2026-11-25", -100)], as_of="2026-11-26")
    monkeypatch.setattr(chat, "_load_journal", lambda conn, aid: data if aid == schwab else None)
    asked = []

    def review(conn, account_id, ask, model_name, start, end):
        asked.append((account_id, start.isoformat(), end.isoformat()))
        return {"stats": {"count": 2}, "review": {"headline": "追高太多", "summary": "这周两笔，一赚一亏",
                                                   "problems": [{"title": "追高"}], "went_well": [], "rules": [{"rule": "等回调再进"}]}}

    monkeypatch.setattr("tradeledger.journal.pipeline.trade_review", review)
    with bot.open_conn() as conn:
        chat.save_llm(conn, base="https://llm.example.com/v1", key="k-made-up")
        db.set_setting(conn, "chat_model", "m-1")
    body = run(model, bot, sent, "复盘一下这周", fn("ai_review", "r1"))
    assert text_of(body).startswith("**AI 复盘 · 嘉信** 11-20 到 11-26 平掉的 2 笔")
    assert "点「开始复盘」才把这段交易的代码、盈亏、标签和笔记发给模型" in text_of(body)
    assert buttons(body)[0][0] == "开始复盘" and asked == []
    says(bot, buttons(body)[0][1])
    assert asked == [(schwab, "2026-11-20", "2026-11-26")]
    reply = last(sent)
    assert reply["msg_type"] == 2 and text_of(reply).startswith("✅ 复盘好了\n\n**追高太多**\n\n这周两笔，一赚一亏")
    assert "问题：\n\n- 追高" in text_of(reply) and "下一段可以试的：\n\n- 等回调再进" in text_of(reply)
    chat_id = ok(c.get("/api/chat"))["chats"][0]["id"]
    [d] = [d for m in ok(c.get(f"/api/chat/{chat_id}"))["messages"] for d in m["drafts"] if d["kind"] == "review"]
    assert d["status"] == "saved" and d["result"]["headline"] == "追高太多"


def test_change_old_records(owned):
    """改、删以前记的：只有一条对得上才填；对上好几条的列给你看（模型看不到），让它问你。"""
    c, model, bot, sent, ids = owned
    ok(c.post("/api/moves", json={"on_date": "2026-11-20", "from_account": ids["cmb"], "from_currency": "CNY", "from_amount": "68000",
                                  "to_account": ids["cmb"], "to_currency": "USD", "to_amount": "10000"}))
    ok(c.post("/api/moves", json={"on_date": "2026-11-21", "from_account": ids["cmb"], "from_currency": "CNY", "from_amount": "5000",
                                  "to_account": ids["hsbc"], "to_currency": "HKD", "to_amount": "5400", "arrived_on": "2026-11-21"}))
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-20", "amount": "50000"}))
    body = run(model, bot, sent, "删掉招行那笔", fn("change_record", "x1", what="move", action="delete", account=ids["cmb"]), times=3)
    text = text_of(body)
    assert "对得上 2 条流水" in text and "- 11-20 换汇 招行 `¥68,000` → `$10,000`" in text and "- 11-21 招行 `¥5,000` → 汇丰 `HK$5,400`" in text
    assert text.startswith("**删掉流水**")
    assert "68,000" not in json.dumps(model.sent[-1], ensure_ascii=False)  # 对上的是哪几条模型看不到

    body = run(model, bot, sent, "11-20 那笔换汇其实是 6 万 9",
               fn("change_record", "x2", what="move", action="edit", on_date="2026-11-20", amount=68000, new_from_amount=69000))
    assert text_of(body) == "**改流水**\n\n- 11-20 换汇 招行 `¥68,000` → `$10,000`\n- 付出 `¥68,000` → `¥69,000`"
    says(bot, "存")
    moves = {m["on_date"]: m for m in ok(c.get("/api/summary"))["moves"]}
    assert moves["2026-11-20"]["from_amount"] == "69000"

    body = run(model, bot, sent, "删掉 11-21 那笔", fn("change_record", "x3", what="move", action="delete", on_date="2026-11-21"))
    assert text_of(body) == "**删掉流水** 11-21 招行 `¥5,000` → 汇丰 `HK$5,400`"
    says(bot, "存")
    assert [m["on_date"] for m in ok(c.get("/api/summary"))["moves"]] == ["2026-11-20"]
    # 撤销刚才那张：删掉的放回来
    model.replies.append(tools(call("undo_saved", "u1", draft=int(buttons(body)[0][1].split()[1]))))
    says(bot, "撤销刚才删的")
    says(bot, "存")
    assert sorted(m["on_date"] for m in ok(c.get("/api/summary"))["moves"]) == ["2026-11-20", "2026-11-21"]

    body = run(model, bot, sent, "招行 11-20 的余额其实是 51000",
               fn("change_record", "x4", what="balance", action="edit", account=ids["cmb"], on_date="2026-11-20", new_amount=51000))
    assert text_of(body) == "**改余额**\n\n- 11-20 招行 余额 `¥50,000`\n- 金额 `¥50,000` → `¥51,000`"
    says(bot, "存")
    [b] = [b for a in ok(c.get("/api/summary"))["accounts"] if a["id"] == ids["cmb"] for b in a["balances"]]
    assert b["amount"] == "51000"


def test_account_purpose_reopen_and_month_confirm(owned):
    c, model, bot, sent, ids = owned
    body = run(model, bot, sent, "汇丰是定投用的", fn("edit_account", "a1", account=ids["hsbc"], purpose="dca"))
    assert text_of(body) == "**改账户 · 汇丰** 用途改成长期定投"
    says(bot, "存")
    run(model, bot, sent, "汇丰销户了", fn("close_account", "a2", account=ids["hsbc"]))
    says(bot, "存")
    body = run(model, bot, sent, "汇丰又开了", fn("edit_account", "a3", account=ids["hsbc"], reopen=True))
    assert text_of(body) == "**改账户 · 汇丰** 重新打开"
    says(bot, "存")
    [hsbc] = [a for a in ok(c.get("/api/summary"))["accounts"] if a["id"] == ids["hsbc"]]
    assert (hsbc["purpose"], hsbc["closed_on"]) == ("dca", None)

    # 每月的存档和现在算的不一样：认现在的
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-09-30", "amount": "25000"}))
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-10-31", "amount": "30000"}))
    body = run(model, bot, sent, "确认 10 月的账", fn("accept_month", "m1", month="2026-10"), times=3)
    assert "2026-10 还没存档" in text_of(body)
    with bot.open_conn() as conn:
        conn.execute("INSERT INTO monthly_archive (month, base, body, archived_at) VALUES (%s, 'CNY', %s, %s)",
                     ("2026-10", json.dumps({"net_end": "20000", "change": "0", "opening": "0", "components": {"income": "0", "spend": "0"}}),
                      "2026-11-05T10:00:00+08:00"))
    body = run(model, bot, sent, "确认 10 月的账", fn("accept_month", "m2", month="2026-10"))
    assert text_of(body).startswith("**确认 10 月的账** 月底净资产按现在算的变了 `+¥10,000`")
    assert buttons(body)[0][0] == "确认"
    says(bot, "存")
    assert text_of(last(sent)).startswith("✅ 存了：确认 10 月的账")
    with bot.open_conn() as conn:
        saved = json.loads(conn.execute("SELECT body FROM monthly_archive WHERE month = '2026-10' AND base = 'CNY'").fetchone()[0])
    assert saved["net_end"].startswith("30000")


def test_send_failures_show_on_settings_page(owned):
    c, model, bot, sent, ids = owned

    def broken(*_):
        raise qq.SendError("40034128 被动回复超时")

    bot.send = broken
    model.replies.append(say("好"))
    says(bot, "工资到了")
    assert "被动回复超时" in ok(c.get("/api/settings"))["qq"]["last_error"]


# ---------- 连接 ----------

class FakeQQ:
    """本机假的 QQ：HTTP 接口（调用凭证、连接地址、回消息）用 httpx 的 MockTransport，WebSocket 起在本机一个端口上。
    script 是每次连上以后做的事（一个函数一次连接）。"""

    def __init__(self, scripts, token_reply=None):
        self.scripts, self.token_reply = list(scripts), token_reply
        self.http, self.ws = [], []
        self.server = serve(self._ws, "127.0.0.1", 0)
        self.port = self.server.socket.getsockname()[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def transport(self):
        def handle(request: httpx.Request):
            self.http.append((request.method, request.url.path, request.headers.get("authorization"),
                              json.loads(request.content) if request.content else None))
            if request.url.path == "/app/getAppAccessToken":
                return httpx.Response(200, json=self.token_reply or {"access_token": "tok-1", "expires_in": "7200"})
            if request.url.path == "/gateway":
                return httpx.Response(200, json={"url": f"ws://127.0.0.1:{self.port}/websocket/"})
            return httpx.Response(200, json={"id": "ROBOT1.0_x"})
        return httpx.MockTransport(handle)

    def _ws(self, ws):
        script = self.scripts.pop(0) if self.scripts else (lambda ws, first: time.sleep(5))
        ws.send(json.dumps({"op": 10, "d": {"heartbeat_interval": 200}}))
        first = json.loads(ws.recv())
        self.ws.append(first)
        script(ws, first)

    def close(self):
        self.server.shutdown()


def wait_for(cond, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_link_logs_in_resumes_and_stops_when_hopeless(tmp_path):
    got, beats = [], []

    def first(ws, hello):
        ws.send(json.dumps({"op": 0, "s": 1, "t": "READY", "d": {"session_id": "sess-1", "user": {"username": "管家"}}}))
        ws.send(json.dumps({"op": 0, "s": 2, "t": "C2C_MESSAGE_CREATE", "d": {"id": "m1", "author": {"user_openid": OWNER},
                                                                            "content": "你好"}}))
        end = time.time() + 0.6
        while time.time() < end:  # 收几次心跳
            try:
                beats.append(json.loads(ws.recv(timeout=0.3)))
            except TimeoutError:
                pass
        ws.close(4009, "timeout")

    def second(ws, resume):
        ws.send(json.dumps({"op": 0, "s": 3, "t": "RESUMED", "d": ""}))
        time.sleep(0.3)
        ws.close(4014, "intents")

    fake = FakeQQ([first, second])
    conn = db.connect(testdb(tmp_path / "t.db"))
    qq.save(conn, app_id=APP_ID, secret=SECRET)
    link = qq.Link(lambda: db.connect(testdb(tmp_path / "t.db")), got.append, base="http://qq.test", transport=fake.transport())
    try:
        link.start()
        assert wait_for(lambda: link.status()["state"] == "stopped")
        status = link.status()
        assert "4014" in status["error"] and "单聊" in status["error"] and status["bot"] == "管家"
        identify, resume = fake.ws
        assert identify == {"op": 2, "d": {"token": "QQBot tok-1", "intents": 1 << 25, "shard": [0, 1], "properties": {}}}
        assert resume == {"op": 6, "d": {"token": "QQBot tok-1", "session_id": "sess-1", "seq": 2}}
        assert got == [{"id": "m1", "author": {"user_openid": OWNER}, "content": "你好"}]
        assert beats and all(b == {"op": 1, "d": 2} for b in beats)
        token_calls = [h for h in fake.http if h[1] == "/app/getAppAccessToken"]
        assert token_calls[0][3] == {"appId": APP_ID, "clientSecret": SECRET} and len(token_calls) == 1
        assert ("GET", "/gateway", "QQBot tok-1", None) in fake.http
        # 回消息：带着那句的 msg_id
        link.send(OWNER, "m1", 1, {"msg_type": 0, "content": "收到"})
        assert fake.http[-1] == ("POST", f"/v2/users/{OWNER}/messages", "QQBot tok-1",
                                 {"msg_type": 0, "content": "收到", "msg_id": "m1", "msg_seq": 1})
    finally:
        link.stop()
        fake.close()
        conn.close()


def test_link_waits_for_settings_and_reports_bad_secret(tmp_path):
    fake = FakeQQ([], token_reply={"code": 100016, "message": "invalid secret"})
    conn = db.connect(testdb(tmp_path / "t.db"))
    link = qq.Link(lambda: db.connect(testdb(tmp_path / "t.db")), lambda d: None, base="http://qq.test", transport=fake.transport())
    try:
        link.start()
        assert wait_for(lambda: link.status()["state"] == "off") and fake.http == []
        qq.save(conn, app_id=APP_ID, secret=SECRET)
        link.reconnect()
        assert wait_for(lambda: link.status()["state"] == "stopped")
        assert link.status()["error"] == "AppSecret 不对" and fake.ws == []
    finally:
        link.stop()
        fake.close()
        conn.close()
