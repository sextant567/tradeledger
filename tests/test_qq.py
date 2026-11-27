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
    assert text == "记好了，看一眼\n\n**换汇** `¥68,000` → `$10,000`\n\n> 招行 · 11-26 周四 · 1 美元 = 6.8000 人民币"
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
    assert text == "**净资产 `¥12,346`**\n\n资产 `¥12,346` · 负债 `¥0`\n\n- 招行 `¥12,345.67`，11-20 填的"


def test_dollar_signs_never_pair():
    """一段里有两个 $ 时 QQ 当成公式、两个 $ 都不显示（11-27 众安那行港币、美元都没了符号）：金额连符号括成行内代码，名称、模型说的话里的 $ 写成全角的。"""
    names = qq_text.Names([{"id": 1, "name": "众安银行", "region": "hk"}, {"id": 2, "name": "嘉信 $", "region": "us"}],
                          date(2026, 11, 27))
    top = {"net_worth": "80000", "assets": "80000", "debt": "0", "in_transit": "0"}
    rows = [{"name": "众安银行", "rows": [{"currency": "HKD", "value": "10323.42"}, {"currency": "USD", "value": "456.78"}],
             "value_base": "12700", "updated_on": "2026-11-20", "method": "balance"}]
    text = "\n".join(qq_text.answer({"payload": {"topic": "accounts", "top": top, "rows": rows}, "info": {"base": "USD"}}, names))
    assert "- 众安银行 `HK$10,323.42`、`$456.78`（≈ `$12,700`），11-20 填的" in text and "**净资产 `$80,000`**" in text
    move = {"kind": "move", "payload": {"row": {"from_account": 2, "to_account": 1, "from_currency": "USD", "from_amount": "1000",
                                                "to_currency": "HKD", "to_amount": "7800", "on_date": "2026-11-20"}}}
    body, _ = qq_text.turn({"content": "从 $ 换成 HK$", "drafts": [{**move, "id": 1, "status": "pending"}]}, names)
    assert "嘉信 ＄ `$1,000` → 众安银行 `HK$7,800`" in body and body.startswith("从 ＄ 换成 HK＄")
    assert "$" not in re.sub(r"`[^`]*`", "", body)  # 半角的 $ 都在反引号里
    out = {"kind": "move", "payload": {"row": {"from_account": 1, "from_currency": "HKD", "from_amount": "500",
                                               "to_currency": "HKD", "to_amount": "500", "on_date": "2026-11-20"}}}
    assert qq_text.view(out, names).line() == "取出 众安银行 `-HK$500`"  # 正负号也括在里面
    assert qq_text.view(move, names).line(markdown=False) == "跨境汇款带换汇 嘉信 ＄ $1,000 → 众安银行 HK$7,800"  # 存了的回复是平常的字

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
    assert text.startswith("**嘉信** 平了 2 笔，净盈亏 **`+$500`**\n\n> 11-01 到 11-27 · 交易日志到 11-26\n\n")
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
    assert "**11-01 到 11-27 流水**" in text and "- 11-20 换汇 招行 `¥68,000` → `$10,000`" in text
    assert "- 11-15 工资 招行 `+¥21,000`" in text and "10-15" not in text
    text = ask("今年的工资", topic="moves", kind="income", from_date="2026-01-01")
    assert "收入流水" in text and "10-15" in text and "换汇" not in text

    with bot.open_conn() as conn:
        rate(conn, "2026-11-26", "USD", "7.1234")
        rate(conn, "2026-11-26", "HKD", "0.9150")
    text = ask("现在汇率多少", topic="rates")
    assert "**11-27 的汇率**" in text and "- 1 美元 = **7.1234** 人民币（11-26 的）" in text and "- 1 港币 = **0.9150** 人民币" in text
    text = ask("欧元呢", topic="rates", currency="EUR")
    assert "- 欧元：还没取到" in text

    text = ask("投资收益怎么样", topic="invest")
    assert "**投资收益**" in text and "- 今年 **" in text and "收益率" in text and "最大回撤" in text and "|" not in text
    # 页面上的对话里也是同一张问数的卡片
    chat_id = ok(c.get("/api/chat"))["chats"][0]["id"]
    topics = [d["payload"]["topic"] for m in ok(c.get(f"/api/chat/{chat_id}"))["messages"] for d in m["drafts"]]
    assert topics == ["trades", "trades", "trades", "moves", "moves", "rates", "rates", "invest"]
    assert all(m == [] for m in [model.replies])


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
