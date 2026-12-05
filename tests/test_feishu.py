"""飞书上记账、查账（方案第 26 节）：设置页填 App ID、App Secret（不整个给页面）；单聊里说的走对话，回一张卡片，按钮点了和页面上
点「存」「不要了」一样、回一张按库里现在的样子重画的卡片；「存」「不要」打字也行，当天一个对话、「新对话」开新的；群里的不理；
每天早上 9 点以后推一次提醒。连接：App ID、App Secret 不对停下来，长连接收消息和按钮，改了设置重连。
飞书和模型都是本机编的，不联网；App ID、App Secret、open_id 都是编的。"""

import json
import re
import threading
import time
from datetime import date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from tradeledger import calc, chat, db, feishu, feishu_card, monthly, weekly
from tradeledger.journal import store
from tradeledger.server import create_app
from tests.pgtest import testdb
from tests.conftest import d, rate
from tests.journal.test_journal import SCHWAB_CSV
from tests.journal.test_journal_stats import journal, trade
from tests.test_chat import Model, call, ok, say, tools

APP_ID, SECRET = "cli_a1b2c3d4e5f6a7b8", "made-up-secret-WXYZ"  # 编的
ME = "ou_7444a0000000000000000000000001"
JSON = {"content-type": "application/json"}


@pytest.fixture
def setup(tmp_path):
    model = Model()
    app = create_app(testdb(tmp_path / "t.db"), static_dir=None, ask_llm=model)
    c = TestClient(app, base_url="http://127.0.0.1:8100")
    bot = app.state.feishu.bot
    sent = []
    fake_chat(bot, sent)
    bot.today = lambda: date(2026, 11, 27)
    bot.now = lambda: datetime(2026, 11, 27, 14, 5)
    ok(c.put("/api/settings/feishu", json={"app_id": APP_ID, "secret": SECRET}))
    ids = {"cmb": ok(c.post("/api/accounts", json={"name": "招行", "region": "cn", "kind": "bank"}))["id"],
           "hsbc": ok(c.post("/api/accounts", json={"name": "汇丰", "region": "hk", "kind": "bank"}))["id"]}
    return c, model, bot, sent, ids


def fake_chat(bot, sent, shown=None):
    """手机上的单聊：sent 是一条条消息（（open_id，卡片）），发一条回它的编号；改卡片照编号换掉那一条（「在想」换成回答），
    shown 记下每次发、改的卡片。"""
    def send(open_id, card):
        sent.append((open_id, card))
        if shown is not None:
            shown.append(("send", card))
        return f"om_bot_{len(sent)}"

    def patch(mid, card):
        i = int(mid.removeprefix("om_bot_")) - 1
        sent[i] = (sent[i][0], card)
        if shown is not None:
            shown.append(("patch", card))

    bot.send, bot.patch = send, patch


def says(bot, text, who=ME, mid=None, chat_type="p2p", message_type="text"):
    says.n += 1
    bot.handle({"message_id": mid or f"om_{says.n}", "chat_type": chat_type, "message_type": message_type,
                "content": json.dumps({"text": text}, ensure_ascii=False), "open_id": who})


says.n = 0


def last(sent):
    return sent[-1][1]


def texts(card):
    """卡片上看得到的字：标题、markdown（去掉字的颜色标签：灰的、盈亏的红绿）、表格的表头和格子，一行一个。"""
    out = []
    if card.get("header"):
        out.append(card["header"]["title"]["content"])
    for e in elements(card):
        if e["tag"] == "markdown":
            out.append(re.sub(r"<font color='\w+'>|</font>", "", e["content"]))
        elif e["tag"] == "table":
            out.append(" | ".join(x["display_name"] for x in e["columns"]))
            out += [" | ".join(r[x["name"]] for x in e["columns"]) for r in e["rows"]]
        elif e["tag"] == "chart":  # 横条写成「名字 → 条后面的字」，别的图写一行是什么图
            spec = e["chart_spec"]
            if spec.get("direction") == "horizontal":
                out += [f"{v['name']} → {v['text']}" for v in spec["data"][0]["values"]]
            else:
                out.append(f"（{spec['type']} 图）")
    return out


def charts(card):
    return [e["chart_spec"] for e in elements(card) if e["tag"] == "chart"]


def text_of(card):
    return "\n".join(texts(card))


def elements(card):
    out = []
    for e in card["body"]["elements"]:
        out.append(e)
        for col in e.get("columns") or []:
            if isinstance(col, dict) and col.get("tag") == "column":
                out += col["elements"]
    return out


def buttons(card):
    return [(e["text"]["content"], e["behaviors"][0]["value"]["act"], e["behaviors"][0]["value"]["ids"])
            for e in elements(card) if e["tag"] == "button"]


def click(bot, act, ids):
    return bot.click({"open_id": ME, "value": {"act": act, "ids": ids}, "message_id": "om_card"})


def move(ids, cid="c1", **more):
    return call("record_move", cid, on_date="2026-11-26", from_account=ids["cmb"], from_currency="CNY", from_amount=68000,
                to_account=ids["cmb"], to_currency="USD", to_amount=10000, **more)


def test_settings_keep_secret_off_the_page(tmp_path):
    app = create_app(testdb(tmp_path / "t.db"), static_dir=None)
    c = TestClient(app, base_url="http://127.0.0.1:8100")
    s = ok(c.get("/api/settings"))["feishu"]
    assert (s["app_id"], s["has_secret"], s["user"], s["push"], s["state"]) == (None, False, None, True, "off")
    s = ok(c.put("/api/settings/feishu", json={"app_id": f" {APP_ID} ", "secret": f" {SECRET}\n"}))["feishu"]
    assert (s["app_id"], s["has_secret"], s["secret_tail"]) == (APP_ID, True, "WXYZ")
    for url in ("/api/settings", "/api/summary"):
        assert SECRET not in c.get(url).text
    with app.state.feishu.open_conn() as conn:
        assert "feishu" not in db.load_all(conn)["settings"]
    r = c.put("/api/settings/feishu", json={"secret": "带 空格的"})
    assert r.status_code == 422 and "空格" in r.json()["detail"]
    assert c.put("/api/settings/feishu", json={"app_id": "12345"}).status_code == 422
    assert ok(c.put("/api/settings/base", json={"base": "USD"}))["base"] == "USD"
    assert ok(c.put("/api/settings/feishu", json={"push": False}))["feishu"]["push"] is False
    # 只改本位币、推不推，App Secret 还在
    s = ok(c.get("/api/settings"))
    assert s["feishu"]["has_secret"] and s["base"] == "USD" and s["feishu"]["push"] is False
    # 记下给账房说话的人；换了 App ID（换了一个应用）open_id 不一样了，清掉
    with app.state.feishu.open_conn() as conn:
        feishu.set_user(conn, ME)
    assert ok(c.get("/api/settings"))["feishu"]["user"] == ME[:8]
    assert ok(c.put("/api/settings/feishu", json={"app_id": "cli_0000000000000002"}))["feishu"]["user"] is None
    # 每周的账户：下次什么时候看；今年的放假安排还没取到的，设置页上写一句（先按周六周日算）
    s = ok(c.get("/api/settings"))["feishu"]
    assert re.fullmatch(r"\d\d-\d\d 周[一二三四五六日] (9|20):00", s["week_next"]) and s["holidays_missing"] is True
    year = calc.today_bj().year
    with app.state.feishu.open_conn() as conn:  # 空的是国务院还没发，照样算没取到
        conn.execute("INSERT INTO cn_holidays (year, days, fetched_at) VALUES (%s, '[]', '2026-01-01T00:00:00+08:00')", (year,))
    assert ok(c.get("/api/settings"))["feishu"]["holidays_missing"] is True
    with app.state.feishu.open_conn() as conn:
        conn.execute("UPDATE cn_holidays SET days = %s WHERE year = %s", (json.dumps([{"date": f"{year}-01-01", "off": True}]), year))
    assert ok(c.get("/api/settings"))["feishu"]["holidays_missing"] is False


def test_qq_settings_are_removed_on_upgrade(tmp_path):
    """QQ 换成飞书：库里 QQ 的 AppSecret、当前对话在升级时删掉。"""
    to = testdb(tmp_path / "t.db")
    with db.connect(to) as conn:
        db.set_setting(conn, "qq", json.dumps({"app_id": "1", "secret": "x" * 20}))
        db.set_setting(conn, "qq_chat", "{}")
        conn.execute("DELETE FROM schema_migrations WHERE version = 4")
        db.migrate(conn)
        assert db.setting(conn, "qq") is None and db.setting(conn, "qq_chat") is None
        assert conn.execute("SELECT count(*) FROM settings WHERE key LIKE 'qq%%'").fetchone()[0] == 0


def test_message_becomes_card_and_buttons_save_it(setup):
    c, model, bot, sent, ids = setup
    model.replies.append(tools(move(ids), content="记好了，看一眼"))
    says(bot, "昨天招行换了 6 万 8，到账 1 万美元")
    to, card = sent[-1]
    assert to == ME and card["schema"] == "2.0" and card["config"]["update_multi"] is True
    [chat_row] = ok(c.get("/api/chat"))["chats"]
    assert chat_row["title"] == "飞书 11-27 14:05"
    [draft] = [d for m in ok(c.get(f"/api/chat/{chat_row['id']}"))["messages"] for d in m["drafts"]]
    # 一轮一张卡片：模型说的那句，一张草稿一块（是什么、要点大一号、下面一行灰的），按钮里带着草稿编号
    assert (card["header"]["title"]["content"], card["header"]["template"]) == ("草稿 · 待保存", "blue")
    assert texts(card)[1:] == ["记好了，看一眼", "**换汇**", "**¥68,000.00 → $10,000.00**", "招行 · 昨天 · 1 美元 = 6.8000 人民币"]
    assert buttons(card) == [("保存", "save", [draft["id"]]), ("放弃", "drop", [draft["id"]])]
    assert ok(c.get("/api/summary"))["moves"] == []
    # 记下给账房说话的人，提醒推给他
    assert ok(c.get("/api/settings"))["feishu"]["user"] == ME[:8]
    # 点了「存」：和页面上点「存」一样，回重画的卡片（存了的那块写已保存、按钮没了）；卡片上看得出存了，不再弹提示。
    # 完成的不上色（docs/ui.md 第 6.1 节）：标题栏灰的，「已保存」灰字、不带绿的 ✅
    r = click(bot, "save", [draft["id"]])
    assert "toast" not in r
    new = r["card"]["data"]
    assert (r["card"]["type"], new["header"]["title"]["content"], new["header"]["template"]) == ("raw", "已保存", "grey")
    assert "**换汇**　已保存" in texts(new) and buttons(new) == []
    assert "**换汇**　<font color='grey'>已保存</font>" in [e["content"] for e in elements(new) if e["tag"] == "markdown"]
    [m] = ok(c.get("/api/summary"))["moves"]
    assert (m["kind"], m["to_amount"]) == ("exchange", "10000")
    # 网页上已经存过了（手机上还是那张带按钮的）：照库里重画，卡片上写着已存，不弹提示
    r = click(bot, "save", [draft["id"]])
    assert "toast" not in r and "**换汇**　已保存" in texts(r["card"]["data"])
    # 看不懂的按钮
    assert click(bot, "fly", [draft["id"]])["toast"]["type"] == "error"
    # 同一天接着说，还是这个对话；模型看得到上一句和草稿存了
    model.replies.append(say("好的"))
    says(bot, "刚才那笔对的")
    assert len(ok(c.get("/api/chat"))["chats"]) == 1 and "header" not in last(sent)
    assert any("用户点了「保存」" in (m.get("content") or "") for m in model.sent[-1])


def test_several_drafts_typed_commands_and_problems(setup):
    c, model, bot, sent, ids = setup
    income = call("record_income", "c2", on_date="2026-11-25", to_account=ids["cmb"], currency="CNY", amount=21000,
                  income_name="工资")
    model.replies.append(tools(move(ids), income))
    says(bot, "昨天换了汇，前天工资到了")
    chat_id = ok(c.get("/api/chat"))["chats"][0]["id"]
    a, b = [d["id"] for m in ok(c.get(f"/api/chat/{chat_id}"))["messages"] for d in m["drafts"]]
    card = last(sent)
    assert card["header"]["title"]["content"] == "2 张草稿 · 待保存"
    assert buttons(card) == [("保存①", "save", [a]), ("放弃①", "drop", [a]), ("保存②", "save", [b]), ("放弃②", "drop", [b]),
                             ("全部保存", "save", [a, b]), ("全部放弃", "drop", [a, b])]
    assert "**① 换汇**" in texts(card) and "**② 收入 · 工资**" in texts(card) and "**招行 +¥21,000.00**" in texts(card)
    assert sum(e["tag"] == "hr" for e in card["body"]["elements"]) == 2  # 两块之间、全存那一行上面
    r = click(bot, "drop", [b])
    assert "toast" not in r and "**收入 · 工资**　已放弃" in texts(r["card"]["data"])
    assert [x[0] for x in buttons(r["card"]["data"])] == ["保存", "放弃"]  # 只剩一张能存的，不再标 ①②
    # 自己打「存」：最近那张卡片里还没存的
    says(bot, "存")
    assert text_of(last(sent)) == "已保存：换汇 ¥68,000.00 → $10,000.00"
    says(bot, "存")
    assert text_of(last(sent)) == "没有待保存的草稿；要记什么直接说"
    # 「存 2000」没有这个编号的草稿：是一句话，交给模型
    model.replies.append(say("存到哪个账户？"))
    says(bot, "存 2000")
    assert text_of(last(sent)) == "存到哪个账户？" and model.sent[-1][-1]["content"] == "存 2000"
    # 没填好的草稿没有「存」按钮，标题栏是橙的，打「存」也存不了
    bad = call("record_move", "c3", on_date="2026-11-26", from_account=999, from_currency="CNY", from_amount=1,
               to_account=ids["cmb"], to_currency="CNY", to_amount=1)
    model.replies += [tools(bad), tools(bad), tools(bad)]
    says(bot, "从不存在的账户转一块钱")
    card = last(sent)
    assert "⚠️ 无法保存" in text_of(card) and buttons(card) == []
    assert (card["header"]["title"]["content"], card["header"]["template"]) == ("草稿未填完整", "orange")
    bad_id = max(d["id"] for m in ok(c.get(f"/api/chat/{chat_id}"))["messages"] for d in m["drafts"])
    says(bot, f"存 {bad_id}")
    assert "未填完整" in text_of(last(sent))
    # 两张都点「全存」：一张已经存过了、一张已经说了不要，卡片上都写着，不弹提示
    r = click(bot, "save", [a, b])
    assert "toast" not in r
    assert "**换汇**　已保存" in texts(r["card"]["data"]) and "**收入 · 工资**　已放弃" in texts(r["card"]["data"])


def test_button_save_refused_says_why(setup):
    """点「存」没存成：卡片照库里重画（还是等你存），为什么没存成卡片上看不出来，弹一句。"""
    c, model, bot, sent, ids = setup
    model.replies.append(tools(move(ids)))
    says(bot, "昨天招行换了 6 万 8，到账 1 万美元")
    [draft] = [d for m in ok(c.get(f"/api/chat/{ok(c.get('/api/chat'))['chats'][0]['id']}"))["messages"] for d in m["drafts"]]

    def refuse(conn, i):
        raise db.Refused("招行那天的余额不够")

    bot.save = refuse
    r = click(bot, "save", [draft["id"]])
    assert r["toast"] == {"type": "warning", "content": "保存失败：换汇 ¥68,000.00 → $10,000.00，招行那天的余额不够"}
    assert buttons(r["card"]["data"]) == [("保存", "save", [draft["id"]]), ("放弃", "drop", [draft["id"]])]


def test_new_chat_after_4_quiet_hours_and_on_request(setup):
    """飞书上接着上一句的对话说：离上一句超过 4 小时的、说了「新对话」的，下一句开新的（过了零点不算新的一天）；
    页面上删掉了当前的对话，下一句也开新的。"""
    c, model, bot, sent, ids = setup
    t0 = datetime(2026, 11, 27, 23, 50, tzinfo=db.BJ)
    chats = lambda: ok(c.get("/api/chat"))["chats"]
    model.replies += [say("好")] * 6
    bot.now = lambda: t0
    says(bot, "第一句")
    bot.now = lambda: t0 + timedelta(minutes=20)  # 过了零点
    says(bot, "第二句")
    bot.now = lambda: t0 + timedelta(hours=4, minutes=19)  # 离上一句（00:10）3 小时 59 分
    says(bot, "第三句")
    assert [x["title"] for x in chats()] == ["飞书 11-27 23:50"]
    bot.now = lambda: t0 + timedelta(hours=8, minutes=20)  # 离上一句（04:09）4 小时 1 分
    says(bot, "隔了一夜")
    assert [x["title"] for x in chats()] == ["飞书 11-28 08:10", "飞书 11-27 23:50"]
    says(bot, "新对话")
    assert text_of(last(sent)) == "好，下一句开一个新的对话"
    says(bot, "第四句")
    assert len(chats()) == 3
    # 页面上删掉了当前的对话：下一句开新的
    ok(c.delete(f"/api/chat/{chats()[0]['id']}", headers=JSON))
    says(bot, "删了以后")
    assert len(chats()) == 3
    # 以前按天记的（只有 day，没有 at）：照这个对话最后一次说话的时间算
    conn, cid = bot.open_conn(), chats()[0]["id"]
    db.set_setting(conn, "feishu_chat", json.dumps({"id": cid, "day": "2026-11-27"}))
    assert feishu.current_chat(conn, db.now_bj()) == cid
    assert feishu.current_chat(conn, db.now_bj() + timedelta(hours=5)) is None


def test_groups_pictures_and_repeats(setup):
    c, model, bot, sent, ids = setup
    says(bot, "群里说的", chat_type="group")
    assert sent == [] and model.sent == []
    says(bot, "", message_type="audio")
    assert "语音、视频还认不了" in text_of(last(sent))
    # 飞书 3 秒没回完会再推一次同一句：只回一次
    model.replies.append(say("好"))
    for _ in range(2):
        bot.put({"message_id": "om_same", "chat_type": "p2p", "message_type": "text", "content": '{"text": "一句"}', "open_id": ME})
    for _ in range(100):
        if len(model.sent) == 1 and len(sent) == 2:
            break
        time.sleep(0.02)
    time.sleep(0.1)
    assert len(model.sent) == 1 and len(sent) == 2


def test_thinking_card_while_waiting_then_answer(setup):
    """要等模型的（12-05 加的）：先回一张「在想」，看了哪几块数、看了图、有没填对的一步一步改上去，回好了同一条换成回答，
    聊天里还是一句一张；不用问模型的（「新对话」、存、认不了的）不回「在想」。"""
    c, model, bot, sent, ids = setup
    shown = []
    fake_chat(bot, sent, shown)
    seen = lambda: [(how, text_of(card)) for how, card in shown]

    model.replies += [tools(call("get_accounts", "g1"), call("get_holdings", "g2")), say("招行有 1 万")]
    says(bot, "现在有多少钱")
    answer = "招行有 1 万\n已查看账本：账户、持仓"
    assert seen() == [("send", "⏳ 在想…"), ("patch", "✓ 看了账户、持仓\n⏳ 在想…"), ("patch", answer)]
    assert len(sent) == 1 and text_of(last(sent)) == answer
    # 填的对不上：让模型改
    bad = call("record_move", "c3", on_date="2026-11-26", from_account=999, from_currency="CNY", from_amount=1,
               to_account=ids["cmb"], to_currency="CNY", to_amount=1)
    shown.clear()
    model.replies += [tools(bad), say("从哪个账户转？")]
    says(bot, "转一块钱")
    assert seen() == [("send", "⏳ 在想…"), ("patch", "✓ 有没填对的\n⏳ 在改没填对的…"), ("patch", "从哪个账户转？")]
    # 截图：先看图，看了再想
    bot.fetch = lambda mid, key, kind: (PNG, "image/png")
    bot.see = lambda images: SEEN
    shown.clear()
    model.replies.append(tools(move(ids)))
    sends(bot, "post", {"content": [[{"tag": "img", "image_key": "img_v3_1"}, {"tag": "img", "image_key": "img_v3_2"}]]})
    assert seen()[:2] == [("send", "⏳ 在看图…"), ("patch", "✓ 看了图（2 张）\n⏳ 在想…")]
    assert len(shown) == 3 and buttons(shown[-1][1])[0][:2] == ("保存", "save") and len(sent) == 3
    # 模型出错：「在想」换成为什么
    shown.clear()
    model.replies.append(chat.LLMError("模型那边太忙"))
    says(bot, "工资到了")
    assert seen() == [("send", "⏳ 在想…"), ("patch", "没回成：模型那边太忙")]
    # 不用问模型的：直接回
    shown.clear()
    says(bot, "存")
    says(bot, "新对话")
    sends(bot, "post", {"content": [[{"tag": "img", "image_key": f"img_v3_{i}"} for i in range(5)]]})
    assert [how for how, _ in shown] == ["send"] * 3

    # 「在想」没发成：回答照旧另发一张
    def send(open_id, card):
        if "⏳" in text_of(card):
            raise feishu.SendError("230020 too fast")
        sent.append((open_id, card))
        return "om_x"

    bot.send = send
    n = len(sent)
    model.replies.append(say("好"))
    says(bot, "一句")
    assert [text_of(x) for _, x in sent[n:]] == ["好"]
    # 换成回答没成：另发一张（「在想」那张留着）
    fake_chat(bot, sent)
    bot.patch = lambda mid, card: (_ for _ in ()).throw(feishu.SendError("230099 boom"))
    n = len(sent)
    model.replies.append(say("好"))
    says(bot, "又一句")
    assert [text_of(x) for _, x in sent[n:]] == ["⏳ 在想…", "好"]
    assert ok(c.get("/api/settings"))["feishu"]["last_error"] is None


def test_thinking_card_ticks_while_the_model_is_slow():
    """模型半天没回：隔 HEARTBEAT 秒改一下走了几秒（看得出还在想）；回好了以后不再改。"""
    shown, now = [], [100.0]
    p = feishu.Progress(lambda open_id, card: shown.append(("send", text_of(card))) or "om_1",
                        lambda mid, card: shown.append(("patch", text_of(card))), ME, heartbeat=10, clock=lambda: now[0])
    p.step(None, "在想")
    p.step(None, "在想")  # 什么都没变的不改
    assert shown == [("send", "⏳ 在想…")]
    now[0] = 112.4
    assert wait(lambda: len(shown) == 2)
    assert shown[-1] == ("patch", "⏳ 在想…　12 秒")
    p.step("看了账户", "在想")
    assert shown[-1] == ("patch", "✓ 看了账户\n⏳ 在想…　12 秒")
    p.finish(feishu_card.text_card("好"))
    now[0] = 200.0
    time.sleep(0.2)
    assert shown[-1] == ("patch", "好") and len(shown) == 4
    # 改不了卡片的（patch 是 None）不发「在想」，回答照旧发
    shown.clear()
    q = feishu.Progress(lambda open_id, card: shown.append(("send", text_of(card))) or "om_2", None, ME)
    q.step(None, "在想")
    q.finish(feishu_card.text_card("好"))
    assert shown == [("send", "好")]


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
SEEN = "11-26 招行 换汇 支出 ¥68,000 收入 $10,000"


def sends(bot, message_type, content, mid=None):
    says.n += 1
    bot.handle({"message_id": mid or f"om_{says.n}", "chat_type": "p2p", "message_type": message_type,
                "content": json.dumps(content, ensure_ascii=False), "open_id": ME})


def test_pictures_are_read_then_go_to_the_chat(setup):
    """截图（11-28 加的）：从飞书取下来，看图的模型抄成字，前面写「【图里写的】」，再像一句话那样交给对话；手机上图和字一起发的
    （富文本）字在前面，字是「存」也交给对话、不当成命令；当成文件发的截图也照图看。看不了的回一句为什么，不问模型、什么都不存。"""
    c, model, bot, sent, ids = setup
    got, looked = [], []
    bot.fetch = lambda mid, key, kind: got.append((mid, key, kind)) or (PNG, "image/png")
    bot.see = lambda images: looked.append(images) or SEEN
    model.replies.append(tools(move(ids)))
    sends(bot, "image", {"image_key": "img_v3_a1"}, mid="om_pic")
    assert got == [("om_pic", "img_v3_a1", "image")] and looked == [[(PNG, "image/png")]]
    assert model.sent[-1][-1] == {"role": "user", "content": f"【图里写的】\n{SEEN}"}
    assert buttons(last(sent))[0][:2] == ("保存", "save")
    model.replies.append(say("好"))
    sends(bot, "post", {"title": "", "content": [[{"tag": "text", "text": "存"}, {"tag": "img", "image_key": "img_v3_b"}],
                                                  [{"tag": "img", "image_key": "img_v3_c"}]]})
    assert [k for _, k, _ in got[1:]] == ["img_v3_b", "img_v3_c"] and len(looked[-1]) == 2
    assert model.sent[-1][-1]["content"] == f"存\n\n【图里写的】\n{SEEN}" and text_of(last(sent)) == "好"
    # 按语言包了一层的富文本、只有字的富文本也认
    model.replies.append(say("好"))
    sends(bot, "post", {"zh_cn": {"title": "回单", "content": [[{"tag": "text", "text": "昨天的"}]]}})
    assert model.sent[-1][-1]["content"] == "回单\n昨天的" and len(looked) == 2
    model.replies.append(say("好"))
    sends(bot, "file", {"file_key": "file_v3_d", "file_name": "IMG_0001.PNG"}, mid="om_f")
    assert got[-1] == ("om_f", "file_v3_d", "file") and len(looked) == 3
    [chat_row] = ok(c.get("/api/chat"))["chats"]
    turns = len(ok(c.get(f"/api/chat/{chat_row['id']}"))["messages"])

    # 看不了的：一次太多、格式不认、飞书没给权限、看图的模型出错、语音
    n = len(model.sent)
    sends(bot, "post", {"content": [[{"tag": "img", "image_key": f"img_v3_{i}"} for i in range(5)]]})
    assert text_of(last(sent)) == "一次最多看 4 张图，多的分几次发"
    bot.fetch = lambda mid, key, kind: (b"\0\0\0 ftypheic", "image/heic")
    sends(bot, "image", {"image_key": "img_v3_h"})
    assert "格式看不了" in text_of(last(sent)) and "image/heic" in text_of(last(sent))
    bot.fetch = lambda mid, key, kind: (_ for _ in ()).throw(feishu.Unreadable(feishu.need_scope(NO_SCOPE_MSG)))
    sends(bot, "image", {"image_key": "img_v3_x"})
    assert "im:message:readonly" in text_of(last(sent)) and "新版本" in text_of(last(sent))
    bot.fetch = lambda mid, key, kind: (PNG, "image/png")
    bot.see = lambda images: (_ for _ in ()).throw(chat.LLMError("glm-5.3-flashx 好像看不了图：在「设置」页签挑一个看图的模型"))
    sends(bot, "image", {"image_key": "img_v3_y"})
    assert text_of(last(sent)) == "没看成：glm-5.3-flashx 好像看不了图：在「设置」页签挑一个看图的模型"
    sends(bot, "audio", {"file_key": "file_v3_a", "duration": 2000})
    assert "语音、视频还认不了" in text_of(last(sent))
    assert len(model.sent) == n and len(ok(c.get(f"/api/chat/{chat_row['id']}"))["messages"]) == turns


def file_buttons(card):
    return [(e["text"]["content"], e["behaviors"][0]["value"]) for e in elements(card) if e["tag"] == "button"]


def test_files_ask_which_account_then_import(setup):
    """交易记录的文件（11-28 加的）：不认是哪家的，回一张卡片问是哪个账户的（只有一个也问，还不能导入的写在底下）；点了先把卡片
    换成「在导入」，后台照网页「导入交易记录」导入（去掉账号存下、已经有的跳过），导完换成结果、排一次重算。不经过模型。"""
    c, model, bot, sent, ids = setup
    with bot.open_conn() as conn:
        schwab = db.journal_account(conn)
        db.insert(conn, "accounts", {"name": "AMP", "institution": "amp", "region": "us", "kind": "futures", "method": "balance"})
    files = {"file_v3_csv": SCHWAB_CSV.encode(), "file_v3_bad": b"a,b\n1,2\n", "file_v3_gbk": "日期,动作\n".encode("gbk")}
    got, patched, rebuilt = [], [], []
    bot.fetch = lambda mid, key, kind: got.append((mid, key, kind)) or (files[key], "application/octet-stream")
    bot.patch = lambda mid, card: patched.append((mid, card))
    bot.rebuild = rebuilt.append

    sends(bot, "file", {"file_key": "file_v3_csv", "file_name": "history.csv"}, mid="om_file")
    card = last(sent)
    assert got == [] and model.sent == [] and card["header"]["title"]["content"] == "选择导入账户"
    assert "收到 history.csv，是哪个账户的交易记录？" in text_of(card) and "AMP的导出暂不支持导入" in text_of(card)
    [(label, value)] = file_buttons(card)
    assert schwab["name"] in label
    assert value == {"act": "import", "account": schwab["id"], "msg": "om_file", "file": "file_v3_csv", "name": "history.csv"}
    r = bot.click({"open_id": ME, "value": value, "message_id": "om_card"})
    assert "toast" not in r and "在导入" in text_of(r["card"]["data"]) and file_buttons(r["card"]["data"]) == []
    assert wait(lambda: len(patched) == 1)
    mid, done = patched[0]
    assert mid == "om_card" and done["header"]["title"]["content"] == f"已导入{schwab['name']}"
    assert "history.csv：新增 4 笔成交、2 笔资金流水" in text_of(done) and "在重算交易日志" in text_of(done)
    assert done["header"]["template"] == "grey"  # 导完了：完成不上色
    assert got == [("om_file", "file_v3_csv", "file")] and rebuilt == [schwab["id"]] and model.sent == []
    with bot.open_conn() as conn:
        [f] = store.files(conn, schwab["id"])
    assert f["name"] == "history.csv" and "XXXX-1234" not in f["content"]  # 账号那行去掉了

    # 同一份再传一次：传过了；不是嘉信的、不是 UTF-8 的：没导入，写为什么，不重算
    for key, name, want in (("file_v3_csv", "history.csv", "history.csv：已导入过"), ("file_v3_bad", "x.csv", "不是嘉信"),
                            ("file_v3_gbk", "y.csv", "不是 UTF-8")):
        n = len(patched)
        sends(bot, "file", {"file_key": key, "file_name": name})
        [(_, value)] = file_buttons(last(sent))
        bot.click({"open_id": ME, "value": value, "message_id": "om_card"})
        assert wait(lambda: len(patched) == n + 1)
        assert want in text_of(patched[-1][1])
    assert rebuilt == [schwab["id"]] * 2
    assert (patched[-1][1]["header"]["title"]["content"], patched[-1][1]["header"]["template"]) == ("导入失败", "red")

    # 别的文件认不了；按钮被改过的不认
    sends(bot, "file", {"file_key": "file_v3_pdf", "file_name": "账单.pdf"})
    assert "账单.pdf 认不了" in text_of(last(sent))
    bad = {**value, "file": "../../x"}
    assert bot.click({"open_id": ME, "value": bad, "message_id": "om_card"})["toast"]["type"] == "error"
    assert bot.click({"open_id": ME, "value": {**value, "account": 9999}, "message_id": "om_card"})["toast"]["content"] == "没有这个账户了"


# 11-28 在 r76s 上调真的飞书拿到的报错（链接里的 App ID 换成编的）：取消息里的图、文件要的是读消息的权限，不是 im:resource
NO_SCOPE_MSG = ("Access denied. One of the following scopes is required: [im:message.history:readonly, im:message:readonly, "
                "im:message].应用尚未开通所需的应用身份权限：[im:message.history:readonly, im:message:readonly, im:message]，"
                f"点击链接申请并开通任一权限即可：https://open.feishu.cn/app/{APP_ID}/auth?q=im:message.history:readonly")


def test_link_fetches_pictures_and_files(tmp_path):
    """从飞书取你发的图、文件：GET 消息的 resources，带调用凭证。飞书说缺权限的换个新凭证再试一次（刚开了权限，手里还是旧凭证），
    还缺的照飞书的原话说开哪几个（只读的放前面）；别的写飞书说的；key 不对的不发。"""
    fake = FakeFeishu()

    def png():
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})

    def no_scope():
        return httpx.Response(400, json={"code": 99991672, "msg": NO_SCOPE_MSG})

    fake.files = {"img_ok": png, "img_noscope": no_scope, "img_late": [no_scope, png],
                  "img_gone": lambda: httpx.Response(400, json={"code": 234003, "msg": "File not in msg."})}
    app = create_app(testdb(tmp_path / "t.db"), static_dir=None, feishu_options={"transport": fake.transport()})
    c = TestClient(app, base_url="http://127.0.0.1:8100")
    ok(c.put("/api/settings/feishu", json={"app_id": APP_ID, "secret": SECRET}))
    link = app.state.feishu.link
    tokens = lambda: sum(p.endswith("/tenant_access_token/internal") for _, p, *_ in fake.http)  # noqa: E731
    assert link.resource("om_1", "img_ok", "image") == (PNG, "image/png")
    method, path, params, _, auth = fake.http[-1]
    assert (method, path, params, auth) == ("GET", "/open-apis/im/v1/messages/om_1/resources/img_ok", {"type": "image"},
                                            "Bearer t-made-up")
    assert tokens() == 1
    # 刚开了权限：旧凭证还说缺，换个新的就成了
    assert link.resource("om_1", "img_late", "image") == (PNG, "image/png") and tokens() == 2
    with pytest.raises(feishu.Unreadable) as e:
        link.resource("om_1", "img_noscope", "image")
    assert str(e.value) == ("飞书说账房缺权限：到飞书开放平台「权限管理」里搜，下面开任一个就行：「获取单聊、群组消息」（im:message:readonly）、"
                            "im:message.history:readonly、「获取与发送单聊、群组消息」（im:message）；开了发布一个新版本以后再发")
    assert tokens() == 3
    with pytest.raises(feishu.Unreadable, match=r"从飞书取文件没成（234003 File not in msg\.）"):
        link.resource("om_1", "img_gone", "file")
    n = len(fake.http)
    with pytest.raises(feishu.Unreadable, match="看不懂"):
        link.resource("om_1", "../secret", "file")
    assert len(fake.http) == n


def test_model_errors_and_numbers(setup):
    c, model, bot, sent, ids = setup
    model.replies.append(chat.LLMError("模型那边太忙"))
    says(bot, "工资到了")
    assert text_of(last(sent)) == "没回成：模型那边太忙" and ok(c.get("/api/chat"))["chats"] == []
    says(bot, "卡号 6222 0000 1111 2222")
    assert "卡号" in text_of(last(sent)) and ok(c.get("/api/chat"))["chats"] == []
    # 问数：一个账户的写成表（整列空的不要，飞书会写成「--」），没有按钮；只问了一样，标题栏写它；按原来的币种列，不写「几号填的」。
    # 只是看数、不用操作的标题栏灰的（蓝留给等你点的）
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-20", "amount": "12345.67"}))
    model.replies.append(tools(call("ask_ledger", "q1", topic="accounts")))
    says(bot, "现在有多少钱")
    card = last(sent)
    assert buttons(card) == [] and (card["header"]["title"]["content"], card["header"]["template"]) == ("账户净值", "grey")
    assert texts(card)[1:] == ["账户 | 净值", "招行 | ¥12,345.67"]
    # 名称里的 markdown 记号换成全角的，不变成格式
    box = ok(c.post("/api/accounts", json={"name": "我的*小金库*", "region": "cn", "kind": "bank"}))["id"]
    ok(c.post("/api/balances", json={"account_id": box, "currency": "CNY", "on_date": "2026-11-20", "amount": "100"}))
    model.replies.append(tools(call("ask_ledger", "q2", topic="accounts")))
    says(bot, "再看一下")
    assert "我的*小金库* → ¥100.00" in text_of(last(sent))  # 两个账户画横条；图里是纯文本，原样
    model.replies.append(say("你的*小金库*有钱"))
    says(bot, "怎么样")
    assert text_of(last(sent)) == "你的＊小金库＊有钱"


def test_trades_invest_moves_and_rates(setup, monkeypatch):
    """以前的问数（ask_ledger，模型现在不再调，以前存下的照样画）的另外几类：交易（交易日志里平掉的，和交易页同一个函数）、
    投资、流水、汇率；下一轮的历史里只写给用户看了一张问数卡片，不带数。"""
    c, model, bot, sent, ids = setup
    schwab = ok(c.post("/api/accounts", json={"institution": "schwab"}))["id"]
    data = journal([trade("NVDA-1", "2026-11-03", 800), trade("TSLA-1", "2026-11-10", -300), trade("NVDA-2", "2026-10-20", 50)],
                   as_of="2026-11-26")
    monkeypatch.setattr(chat, "_load_journal", lambda conn, aid: data if aid == schwab else None)

    def ask(text, times=1, **args):
        # 填得不对的模型会被再问两次（chat.RETRIES）：照样填，草稿上写着哪里不对
        model.replies.extend([tools(call("ask_ledger", f"q{says.n}", **args))] * times)
        says(bot, text)
        return texts(last(sent))

    lines = ask("这个月交易怎么样", topic="trades")
    assert lines[:2] == ["交易日志", "**嘉信** · 本月 · 已平仓 2 笔 · 净盈亏 **+$500.00**"] and lines[2] == "指标 | 数值 | 说明"
    # 净盈亏按涨跌上色（红绿只给盈亏）
    assert "<font color='green'>**+$500.00**</font>" in elements(last(sent))[0]["content"]
    # 表底下画每天平仓的盈亏：赚的绿、亏的红（--up-fill、--down-fill）
    [bars] = charts(last(sent))
    assert [(v["x"], v["value"], v["text"], v["dir"]) for v in bars["data"][0]["values"]] == \
        [("11-03", 800, "+$800.00", "up"), ("11-10", -300, "-$300.00", "down")]
    assert bars["color"]["range"] == [feishu_card.UP, feishu_card.DOWN] == ["#03a26b", "#e5484d"]
    assert "每日平仓盈亏（美元）" in lines
    # 一格一数：利润因子单独一行
    assert "胜率 | 50.0% | 盈利 1 笔、亏损 1 笔" in lines and "交易费 | $1.00 | " in lines and any(x.startswith("利润因子 | ") for x in lines)
    assert "最大单笔盈利 | +$800.00 | NVDA · 11-03" in lines and "最大单笔亏损 | -$300.00 | TSLA · 11-10" in lines
    lines = ask("NVDA 一共赚了多少", topic="trades", symbol="nvda", from_date="2026-10-01")
    assert "**嘉信** · 10-01 – 11-27 · 仅 NVDA · 已平仓 2 笔 · 净盈亏 **+$850.00**" in lines
    history = json.dumps(model.sent[-1], ensure_ascii=False)  # 下一轮发给模型的历史里没有上一轮的数
    assert "给用户看了一张问数卡片" in history and "$800" not in history and "800.0" not in history and "NVDA-1" not in history
    assert "招行没有交易日志" in "\n".join(ask("招行的交易", times=3, topic="trades", account=ids["cmb"]))
    assert last(sent)["header"]["template"] == "red"  # 查询失败是出了问题

    ok(c.post("/api/moves", json={"on_date": "2026-11-20", "from_account": ids["cmb"], "from_currency": "CNY",
                                  "from_amount": "68000", "to_account": ids["cmb"], "to_currency": "USD", "to_amount": "10000"}))
    ok(c.post("/api/moves", json={"on_date": "2026-11-15", "to_account": ids["cmb"], "to_currency": "CNY", "to_amount": "21000",
                                  "from_currency": "CNY", "from_amount": "21000", "income_name": "工资"}))
    ok(c.post("/api/moves", json={"on_date": "2026-10-15", "to_account": ids["cmb"], "to_currency": "CNY", "to_amount": "20000",
                                  "from_currency": "CNY", "from_amount": "20000", "income_name": "工资"}))
    lines = ask("这个月的流水", topic="moves")
    assert lines[0] == "本月流水" and "11-20 | 换汇 招行 | ¥68,000.00 → $10,000.00" in lines
    assert "11-15 | 工资 → 招行 | +¥21,000.00" in lines and not any("10-15" in x for x in lines)
    assert lines[1] == "日期 | 摘要 | 金额"  # 没有在途的，状态一列不画
    lines = ask("今年的工资", topic="moves", kind="income", from_date="2026-01-01")
    assert "收入流水" in lines[0] and any("10-15" in x for x in lines) and not any("换汇" in x for x in lines)

    with bot.open_conn() as conn:
        rate(conn, "2026-11-26", "USD", "7.1234")
        rate(conn, "2026-11-26", "HKD", "0.9150")
    lines = ask("现在汇率多少", topic="rates")
    assert lines[0] == "当前汇率" and "1 美元 | 7.1234 人民币" in lines and "1 港币 | 0.9150 人民币" in lines
    assert charts(last(sent)) == []  # 只有一天的不画
    assert "1 欧元 | —" in ask("欧元呢", topic="rates", currency="EUR")  # 未知写「—」
    with bot.open_conn() as conn:  # 近 3 个月的画折线，一种一张；3 个月以前的不画
        rate(conn, "2026-11-20", "USD", "7.1100")
        rate(conn, "2026-08-01", "USD", "7.0000")
    lines = ask("美元最近怎么样", topic="rates", currency="USD")
    [line] = charts(last(sent))
    assert "1 美元兑人民币（近 3 个月）" in lines and line["color"]["range"] == [feishu_card.CAT[0]]
    assert [(v["x"], v["y"], v["text"]) for v in line["data"][0]["values"]] == [("11-20", 7.11, "7.1100 人民币"), ("11-26", 7.1234, "7.1234 人民币")]

    lines = ask("投资收益怎么样", topic="invest")
    assert lines[0] == "投资盈亏" and lines[1].startswith("区间 | 投资盈亏 | 时间加权收益率") and "最大回撤" in lines[1]
    # 页面上的对话里也是同一张问数的卡片
    chat_id = ok(c.get("/api/chat"))["chats"][0]["id"]
    topics = [d["payload"]["topic"] for m in ok(c.get(f"/api/chat/{chat_id}"))["messages"] for d in m["drafts"]]
    assert topics == ["trades", "trades", "trades", "moves", "moves", "rates", "rates", "rates", "invest"]
    assert model.replies == []


def test_send_failures_show_on_settings_page(setup):
    c, model, bot, sent, ids = setup

    def broken(*_):
        raise feishu.SendError("230002 Bot/User can NOT be out of the chat.")

    bot.send = broken
    model.replies.append(say("好"))
    says(bot, "工资到了")
    assert "消息回复失败" in ok(c.get("/api/settings"))["feishu"]["last_error"]


# ---------- 每天的提醒 ----------

def test_reminders_are_pushed_once_a_morning(setup):
    c, model, bot, sent, ids = setup
    ok(c.post("/api/loans", json={"name": "装修贷", "currency": "CNY", "principal": "48000", "annual_rate_pct": "3.7",
                                  "months": 12, "first_due": "2026-11-27", "method": "annuity", "account_id": ids["cmb"]}))
    service = c.app.state.feishu
    pusher = service.pusher
    pushed = []
    pusher.send = lambda open_id, card: pushed.append((open_id, card))
    pusher.now = lambda: datetime(2026, 11, 27, 9, 1)
    # 还没人给账房说过话：不知道推给谁
    assert pusher.tick() is False and pushed == []
    with service.open_conn() as conn:
        feishu.set_user(conn, ME)
    # 9 点以前不推
    pusher.now = lambda: datetime(2026, 11, 27, 8, 59)
    assert pusher.tick() is False and pushed == []
    pusher.now = lambda: datetime(2026, 11, 27, 9, 1)
    assert pusher.tick() is True
    [(to, card)] = pushed
    text = text_of(card)
    assert to == ME and card["header"]["title"]["content"] == "今日提醒 · 11-27 周五"
    assert "11-27 · 装修贷 第 1 期 · ¥4,080.62" in text.splitlines() and "逾期" not in text
    assert ok(c.get("/api/settings"))["feishu"]["pushed"] == "2026-11-27"
    # 一天一次
    pusher.tried = 0
    assert pusher.tick() is False and len(pushed) == 1
    # 第二天没确认：写过了还没确认，标题栏是红的
    pusher.now = lambda: datetime(2026, 11, 28, 10, 0)
    pusher.tried = 0
    assert pusher.tick() is True
    assert "11-27 · 装修贷 第 1 期 · ¥4,080.62 · 逾期" in texts(pushed[-1][1]) and pushed[-1][1]["header"]["template"] == "red"
    # 关了不推；推不出去的设置页上写原因
    ok(c.put("/api/settings/feishu", json={"push": False}))
    pusher.now, pusher.tried = (lambda: datetime(2026, 11, 29, 9, 30)), 0
    assert pusher.tick() is False and len(pushed) == 2
    ok(c.put("/api/settings/feishu", json={"push": True}))

    def broken(*_):
        raise feishu.SendError("99991400 发得太快")

    pusher.send, pusher.tried = broken, 0
    assert pusher.tick() is False
    s = ok(c.get("/api/settings"))["feishu"]
    assert "提醒推送失败" in s["push_error"] and s["pushed"] == "2026-11-28"


def test_reminder_buttons_record_as_planned(setup):
    """提醒上一行一个按钮：「确认还款」「确认扣款」和网页上点一样按计划记；一笔贷款好几期没确认的那条带「批量确认至上月」，
    到上个月的几期不再一期一行；点了照推的那张重画，办了的灰的打勾，都办了标题栏变灰（完成不上色）；网页上已经点了的不再记；
    以前哪天的那张只回一句；按钮被改过的不认。"""
    c, model, bot, sent, ids = setup
    car = ok(c.post("/api/loans", json={"name": "车贷", "currency": "CNY", "principal": "60000", "annual_rate_pct": "3.6",
                                        "months": 24, "first_due": "2026-07-15", "method": "annuity", "account_id": ids["cmb"]}))
    home = ok(c.post("/api/loans", json={"name": "装修贷", "currency": "CNY", "principal": "48000", "annual_rate_pct": "3.7",
                                         "months": 12, "first_due": "2026-11-27", "method": "annuity", "account_id": ids["cmb"]}))
    plan = ok(c.post("/api/dca_plans", json={"account_id": ids["cmb"], "name": "沪深300", "amount": "1000", "currency": "CNY",
                                             "freq": "monthly", "day": 26, "start_on": "2026-11-01"}))
    pusher = c.app.state.feishu.pusher
    pushed = []
    pusher.send = lambda open_id, card: pushed.append(card)
    pusher.now = lambda: datetime(2026, 11, 27, 9, 1)
    with pusher.open_conn() as conn:
        feishu.set_user(conn, ME)
    assert pusher.tick() is True
    [card] = pushed

    def remind_buttons(card):
        return [(e["text"]["content"], e["behaviors"][0]["value"]) for e in elements(card) if e["tag"] == "button"]

    lines = texts(card)
    # 车贷 7–10 月的几期合成提醒里一条，11-15 那期照旧一行
    assert [x for x in lines if "车贷 第" in x] == [
        "11-15 · 车贷 第 5 期 · ¥2,594.83 · 逾期",
        "🔴 车贷 第 1–5 期逾期"]
    got = remind_buttons(card)
    assert [label for label, _ in got] == ["确认还款", "确认扣款", "确认还款", "批量确认至上月"]
    assert got[1][1] == {"act": "remind", "day": "2026-11-27", "do": {"k": "dca", "id": plan["id"], "due": "2026-11-26"}}
    assert got[3][1]["do"] == {"k": "through", "id": car["id"], "until": "2026-10-31"}
    assert card["header"]["template"] == "red"

    def press(value):
        return bot.click({"open_id": ME, "value": value, "message_id": "om_remind"})

    # 已扣：记一条定投的流水，这一行打勾、没有按钮；卡片上看得出记了，不再弹提示
    out = press(got[1][1])
    assert "toast" not in out
    again = out["card"]["data"]
    assert "✓ 11-26 · 定投 沪深300 · ¥1,000.00" in texts(again)
    assert "<font color='grey'>✓ 11-26 · 定投 沪深300 · ¥1,000.00</font>" in [e["content"] for e in elements(again) if e["tag"] == "markdown"]
    assert [label for label, _ in remind_buttons(again)] == ["确认还款", "确认还款", "批量确认至上月"]
    # 到上个月都按计划还了：7–10 月的 4 期按应还日记上；网页上已经点了「已还」的装修贷再点不重复记
    out = press(got[3][1])
    assert "toast" not in out and "card" in out
    s = ok(c.get("/api/summary"))
    assert {x["name"]: x["confirmed_count"] for x in s["loans"]} == {"车贷": 4, "装修贷": 0}
    ok(c.post(f"/api/loans/{home['id']}/confirm", json={"period": 1}))
    # 网页上已经点过的：不再记，重画的那张上这一行打了勾，不弹提示
    out = press(got[2][1])
    assert "toast" not in out and any(x.startswith("✓") and "装修贷" in x for x in texts(out["card"]["data"]))
    out = press(got[0][1])
    final = out["card"]["data"]
    assert remind_buttons(final) == [] and final["header"]["template"] == "grey"
    assert all(x.startswith(("✓", "今日提醒", "**待确认")) for x in texts(final))
    assert "已按计划还款、扣款的点按钮确认" not in text_of(final)
    # 以前哪天推的那张：只回一句、不重画；按钮被改过的不认
    out = press({"act": "remind", "day": "2026-11-26", "do": {"k": "loan", "id": home["id"], "p": 2}})
    assert out["toast"]["content"] == "已确认" and "card" not in out
    for bad in ({"act": "remind", "day": "2026-11-27", "do": {"k": "loan", "id": "1", "p": 2}},
                {"act": "remind", "day": "2026-11-27", "do": {"k": "through", "id": car["id"], "until": "上个月"}},
                {"act": "remind", "do": {"k": "loan", "id": home["id"], "p": 3}}):
        assert press(bad)["toast"]["content"] == "看不懂这个按钮"


def test_nothing_to_remind_pushes_nothing(setup):
    c, model, bot, sent, ids = setup
    pusher = c.app.state.feishu.pusher
    pushed = []
    pusher.send = lambda open_id, card: pushed.append(card)
    pusher.now = lambda: datetime(2026, 11, 27, 9, 1)
    with pusher.open_conn() as conn:
        feishu.set_user(conn, ME)
    assert pusher.tick() is False and pushed == []
    assert ok(c.get("/api/settings"))["feishu"]["pushed"] == "2026-11-27"


def test_info_alerts_alone_push_nothing(setup):
    """🔵 只是写出来的提醒（现金不够付 3 个月）不推：没什么要做的，天天一样（11-28 定的）；总览上照样写。
    没有能点的按钮，底下不写「点一下」。"""
    c, model, bot, sent, ids = setup
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-01", "amount": "1000"}))
    ok(c.post("/api/loans", json={"name": "装修贷", "currency": "CNY", "principal": "48000", "annual_rate_pct": "3.7",
                                  "months": 12, "first_due": "2026-12-20", "method": "annuity"}))
    with c.app.state.feishu.open_conn() as conn:
        data = db.load_all(conn)
        s = monthly.add_to_summary(calc.build_summary(data, date(2026, 11, 27)), data, date(2026, 11, 27))
        assert any("不足 3 个月" in a["text"] and a["level"] == "info" for a in s["alerts"])  # 总览上有
        due, alerts = feishu.collect(conn, date(2026, 11, 27), "CNY")
    assert due == [] and alerts == []
    pusher = c.app.state.feishu.pusher
    pushed = []
    pusher.send = lambda open_id, card: pushed.append(card)
    pusher.now = lambda: datetime(2026, 11, 27, 9, 1)
    with pusher.open_conn() as conn:
        feishu.set_user(conn, ME)
    assert pusher.tick() is False and pushed == []
    # 有要你做的提醒、没有能点的：推，底下不写「点一下」
    card = feishu_card.reminders(date(2026, 11, 27), [], [{"level": "warn", "text": "定投 沪深300 11-30 要扣 ¥500.00"}])
    assert "点按钮确认" not in text_of(card) and card["header"]["template"] == "orange"
    card = feishu_card.reminders(date(2026, 11, 27), [{"due": "2026-11-27", "text": "装修贷 第 1 期要还 ¥4,084.48",
                                                       "act": {"k": "loan", "id": 1, "p": 1}}], [])
    assert "已按计划还款、扣款的点按钮确认" in text_of(card)


def schwab_file(conn, uploaded_at: str, to: str | None = None, name: str | None = None):
    """嘉信的一份导出（编的）：to 是 JSON 里写的截止日期（MM/DD/YYYY），没有的是 CSV。"""
    schwab = db.journal_account(conn)["id"]
    if to:
        content = json.dumps({"FromDate": "11/01/2026", "ToDate": to, "BrokerageTransactions": []})
    else:
        content = SCHWAB_CSV
    conn.execute("INSERT INTO journal_files (account_id, name, sha256, content, uploaded_at) VALUES (%s, %s, %s, %s, %s)",
                 (schwab, name or ("x.json" if to else "x.csv"), uploaded_at, content, uploaded_at))


def week_buttons(card):
    return [(e["text"]["content"], e["behaviors"][0]["value"]) for e in elements(card) if e["tag"] == "button"]


def test_weekly_pushes_on_rest_days_until_done(setup):
    """每周维护账户（第 28 节）：普通的周末周六 9:00、周日 9:00 和 20:00 各看一次，两套（嘉信按美股，余额按内地）合成一张；
    弄完了的后面不推。周五、9 点以前不推；看过的那次不再推。"""
    c, model, bot, sent, ids = setup
    ok(c.put(f"/api/accounts/{ids['cmb']}", json={"name": "招行", "region": "cn", "kind": "bank", "tags": ["frequent"], "version": 1}))
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-20", "amount": "12345.67"}))
    pusher = c.app.state.feishu.pusher
    pushed = []
    pusher.send = lambda open_id, card: pushed.append(card) or f"om_week{len(pushed)}"

    def at(*when):
        pusher.now, pusher.week_tried = (lambda: datetime(*when)), 0
        return pusher.week_tick()

    assert at(2026, 12, 5, 9, 1) is False  # 还没人给账房说过话
    with pusher.open_conn() as conn:
        feishu.set_user(conn, ME)
    assert at(2026, 12, 4, 9, 1) is False and at(2026, 12, 5, 8, 59) is False and pushed == []
    assert at(2026, 12, 5, 9, 1) is True
    [card] = pushed
    lines = texts(card)
    assert lines[0] == "本周账户核对 · 12-05 周六" and card["header"]["template"] == "blue"  # 等你导入、核对
    assert "**嘉信**" in lines and "未导入 · 待导入至 12-04 周五 收盘" in lines and "在嘉信网站导出交易历史（JSON），发给账房" in lines
    assert "**常用账户 · 账面余额**" in lines and "- 招行 ¥12,345.67" in lines
    [(label, value)] = week_buttons(card)
    assert label == "全部一致" and value["act"] == "week_ok" and value["rows"] == [[ids["cmb"], "CNY", "12345.67"]]
    assert value["spec"]["cn"] == {"since": "2026-11-29", "end": "2026-12-12"} and value["spec"]["us"] == {"target": "2026-12-04"}
    # 同一次看过了不再推；中午服务重启也一样
    assert at(2026, 12, 5, 12, 0) is False and len(pushed) == 1
    # 周日早上：嘉信导了（JSON 写到 12-04），只剩招行
    with pusher.open_conn() as conn:
        schwab_file(conn, "2026-12-05T10:00:00+08:00", "12/04/2026")
    assert at(2026, 12, 6, 9, 30) is True
    lines = texts(pushed[-1])
    assert not any("嘉信" in x for x in lines) and "- 招行 ¥12,345.67" in lines
    # 招行填了：周日晚上不推
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-12-06", "amount": "12000"}))
    assert at(2026, 12, 6, 20, 1) is False and len(pushed) == 2
    # 下周六：上周日填的不算这周的
    assert at(2026, 12, 12, 9, 1) is True
    assert "- 招行 ¥12,000.00" in texts(pushed[-1]) and "已导入至 12-04 周五 · 待导入至 12-11 周五 收盘" in texts(pushed[-1])
    # 设置页上写下次什么时候看
    pusher.now = lambda: datetime(2026, 12, 12, 9, 2)
    assert ok(c.get("/api/settings"))["feishu"]["week_next"] == "12-13 周日 9:00"


def test_weekly_last_call_and_late_start(setup):
    """服务 9:00 没在跑的当天补；过了 20:00 才起来的只推最后一遍，标题写「今天最后一遍」；CSV 看是不是收盘以后传的。"""
    c, model, bot, sent, ids = setup
    pusher = c.app.state.feishu.pusher
    pushed = []
    pusher.send = lambda open_id, card: pushed.append(card)
    with pusher.open_conn() as conn:
        feishu.set_user(conn, ME)
        schwab_file(conn, "2026-12-05T03:00:00+08:00")  # 周五收盘（北京时间周六 5 点）以前传的 CSV：不算
    pusher.now = lambda: datetime(2026, 12, 6, 21, 0)
    assert pusher.week_tick() is True
    [card] = pushed
    assert texts(card)[0] == "本周账户核对 · 12-06 周日（今日最后一次）"
    pusher.week_tried = 0
    assert pusher.week_tick() is False  # 周日早上那次过了，不补
    with pusher.open_conn() as conn:
        schwab_file(conn, "2026-12-05T06:00:00+08:00", name="y.csv")
        parts = weekly.collect(conn, db.load_all(conn), date(2026, 12, 6), {"day": "2026-12-06", "us": {"target": "2026-12-04"}})
    assert parts["schwab"]["done"]


def test_rest_days_follow_two_calendars(conn):
    """内地按放假和调休（不按交易日：调休上班的周六交易所也不开）；嘉信按美股：周五、周一休市的连着周末算一段，周中单休的不算。"""
    days = [{"date": f"2026-10-0{d}", "off": True} for d in range(1, 9)] + \
           [{"date": "2026-09-27", "off": False}, {"date": "2026-10-10", "off": False}, {"date": "2026-12-12", "off": False}]
    conn.execute("INSERT INTO cn_holidays (year, days, fetched_at) VALUES (2026, %s, '2026-11-01T00:00:00+08:00')", (json.dumps(days),))
    cal = weekly.calendar(conn)
    B = weekly.Break
    # 国庆（编的）：10-01 到 10-08 一段；10-10 周六调休上班，那个周末只有 10-11
    assert weekly.break_of(cal, "cn", date(2026, 10, 3)) == B(date(2026, 10, 1), date(2026, 10, 8))
    assert weekly.break_of(cal, "cn", date(2026, 10, 10)) is None
    assert weekly.break_of(cal, "cn", date(2026, 10, 11)) == B(date(2026, 10, 11), date(2026, 10, 11))
    assert not cal.cn_open(date(2026, 10, 10))  # 交易所那天不开：按交易日算就错了
    # 美股照常开，嘉信那套在国庆中间那个周末
    assert weekly.break_of(cal, "us", date(2026, 10, 1)) is None
    assert weekly.break_of(cal, "us", date(2026, 10, 3)) == B(date(2026, 10, 3), date(2026, 10, 4))
    # 美股周一休市（2027-01-18）、周五休市（耶稣受难日 2027-03-26）；感恩节（2026-11-26 周四）周中单休不算
    assert weekly.break_of(cal, "us", date(2027, 1, 16)) == B(date(2027, 1, 16), date(2027, 1, 18))
    assert weekly.break_of(cal, "us", date(2027, 3, 26)) == B(date(2027, 3, 26), date(2027, 3, 28))
    assert weekly.last_trading_day(cal, B(date(2027, 3, 26), date(2027, 3, 28))) == date(2027, 3, 25)
    assert weekly.break_of(cal, "us", date(2026, 11, 26)) is None
    # 推的时间点：只休一天的没有最后一天的 9:00
    at = lambda *x: datetime(*x, tzinfo=calc.BJ)  # noqa: E731
    assert [(n, t.strftime("%m-%d %H")) for n, t in weekly.slots(B(date(2026, 10, 11), date(2026, 10, 11)))] == \
        [("first", "10-11 09"), ("last_pm", "10-11 20")]
    assert weekly.current(cal, "cn", at(2026, 10, 11, 19, 59)) == (B(date(2026, 10, 11), date(2026, 10, 11)), "first")
    assert weekly.current(cal, "cn", at(2026, 10, 3, 9, 0)) is None  # 国庆中间几天不推
    assert weekly.current(cal, "cn", at(2026, 10, 8, 9, 0))[1] == "last_am"
    # 调休上班的周六（编的 12-12）：只有嘉信；下次看是 12-12 9:00
    assert weekly.current(cal, "cn", at(2026, 12, 12, 9, 1)) is None
    assert weekly.current(cal, "us", at(2026, 12, 12, 9, 1))[1] == "first"
    assert weekly.next_push(cal, at(2026, 12, 7, 10, 0)) == at(2026, 12, 12, 9, 0)
    # 上一段休息结束以后填过的算这周填过；下周要扣的算到下一段休息的第一天
    spec = weekly.spec_for(cal, {"cn": weekly.break_of(cal, "cn", date(2026, 10, 11))}, date(2026, 10, 11))
    assert spec["cn"] == {"since": "2026-10-08", "end": "2026-10-17"}


def test_weekly_card_blocks_and_all_match(setup):
    """常用账户按流水算的数（有股票的只算现金），「都对上了」：没填过、数没变的记成今天的余额，填过的不再记，
    补记了流水、数变了的写新的数再对一下；要扣的不够、中转剩着钱、还没销户的一起写。"""
    c, model, bot, sent, ids = setup
    ant = ok(c.post("/api/accounts", json={"name": "余额宝", "region": "cn", "kind": "fund", "tags": ["frequent", "emergency"]}))["id"]
    wise = ok(c.post("/api/accounts", json={"name": "Wise", "region": "other", "kind": "other", "tags": ["transit"]}))["id"]
    old = ok(c.post("/api/accounts", json={"name": "老银行", "region": "cn", "kind": "bank", "tags": ["to_close"]}))["id"]
    for aid in (ids["cmb"], ids["hsbc"]):
        a = ok(c.get("/api/summary"))["accounts"]
        row = next(x for x in a if x["id"] == aid)
        ok(c.put(f"/api/accounts/{aid}", json={**{k: row[k] for k in ("name", "region", "kind")}, "tags": ["frequent"], "version": row["version"]}))
    for aid, cur, amount in ((ids["cmb"], "CNY", "5000"), (ids["hsbc"], "HKD", "800"), (ant, "CNY", "3000"),
                             (wise, "USD", "120"), (old, "CNY", "200")):
        ok(c.post("/api/balances", json={"account_id": aid, "currency": cur, "on_date": "2026-11-20", "amount": amount}))
    ok(c.post("/api/loans", json={"name": "房贷", "currency": "CNY", "principal": "960000", "annual_rate_pct": "3.1",
                                  "months": 360, "first_due": "2026-12-09", "method": "annuity", "account_id": ids["cmb"]}))
    today = date(2026, 12, 5)
    bot.today = lambda: today
    with c.app.state.feishu.open_conn() as conn:
        spec = {"day": "2026-12-05", "cn": {"since": "2026-11-29", "end": "2026-12-12"}}
        parts = weekly.collect(conn, db.load_all(conn), today, spec)
    spec["rows"] = [[r["account_id"], r["currency"]] for r in parts["rows"]]
    card = feishu_card.weekly_card(spec, parts)
    text = text_of(card)
    assert "- 招行 ¥5,000.00\n- 汇丰 HK$800.00\n- 余额宝 ¥3,000.00" in text
    assert "扣款余额不足" not in text and "房贷" not in text  # 够的不写
    assert "- Wise $120.00 · 11-20 起无变动" in text and "待销户：老银行（剩余 ¥200.00）" in text
    # 点以前：汇丰的港币在网页上填过了；余额宝补记了一笔流水
    ok(c.post("/api/balances", json={"account_id": ids["hsbc"], "currency": "HKD", "on_date": "2026-12-05", "amount": "790"}))
    ok(c.post("/api/moves", json={"on_date": "2026-12-04", "from_account": ant, "from_currency": "CNY", "from_amount": "100",
                                  "to_currency": "CNY", "to_amount": "100"}))
    [(_, value)] = week_buttons(card)
    r = bot.click({"open_id": ME, "value": json.loads(json.dumps(value)), "message_id": "om_week"})
    assert "toast" not in r
    redrawn = r["card"]["data"]
    text = text_of(redrawn)
    assert "- 招行 ¥5,000.00 · 已记录" in text and "- 汇丰 HK$790.00 · 已更新" in text
    assert "- 余额宝 ¥2,900.00 · ⚠️ 账面余额已变动 · 原 ¥3,000.00 · 未记录" in text
    assert "✅" not in json.dumps(redrawn, ensure_ascii=False)  # 完成的灰字、不带绿的勾
    [(_, value2)] = week_buttons(redrawn)
    assert value2["rows"] == [[ant, "CNY", "2900.00"]]
    with c.app.state.feishu.open_conn() as conn:
        got = {(x["account_id"], x["currency"]): d(x["amount"]) for x in db.rows(conn, "SELECT * FROM balances WHERE on_date = '2026-12-05'")}
    assert got == {(ids["cmb"], "CNY"): d("5000"), (ids["hsbc"], "HKD"): d("790")}
    r = bot.click({"open_id": ME, "value": json.loads(json.dumps(value2)), "message_id": "om_week"})
    done = r["card"]["data"]
    assert week_buttons(done) == [] and done["header"]["template"] == "orange"  # 只剩中转账户余额未清（Wise）：要处理
    # 要扣的不够：招行只剩 ¥3,000
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-12-05", "amount": "3000"}))
    with c.app.state.feishu.open_conn() as conn:
        parts = weekly.collect(conn, db.load_all(conn), today, spec)
    [short] = parts["short"]
    text = text_of(feishu_card.weekly_card(spec, parts))
    assert "**扣款余额不足 · 截至 12-12 周六**" in text
    assert "- 招行 · 待扣款 ¥4,099.36（房贷 12-09 ¥4,099.36） · 账面余额 ¥3,000.00 · 差额 ¥1,099.36" in text
    # 应急金：现金够付几个月只算打了它的
    s = ok(c.get("/api/summary"))
    assert s["cash"]["word"] == "应急金" and d(s["cash"]["amount"]) == d("2900")
    # 看不懂的按钮
    for bad in ({"act": "week_ok"}, {"act": "week_ok", "spec": {"day": "x", "cn": {}}, "rows": [[ids["cmb"], "CNY", "1"]]},
                {"act": "week_ok", "spec": {"day": "2026-12-05"}, "rows": [[ids["cmb"], "CNY", "1"]]},
                {"act": "week_ok", "spec": spec, "rows": [["x", "CNY", "1"]]}):
        assert bot.click({"open_id": ME, "value": bad, "message_id": "om_x"})["toast"]["type"] == "error"


def test_importing_schwab_redraws_the_weekly_card(setup):
    """飞书上导入了嘉信的记录：最近那张每周的卡片上嘉信那块改成导到了。"""
    c, model, bot, sent, ids = setup
    pusher = c.app.state.feishu.pusher
    pusher.send = lambda open_id, card: "om_week1"
    pusher.now = lambda: datetime(2026, 12, 5, 9, 1)
    with pusher.open_conn() as conn:
        feishu.set_user(conn, ME)
    assert pusher.week_tick() is True
    patched = []
    bot.patch = lambda mid, card: patched.append((mid, card))
    bot.today = lambda: date(2026, 12, 5)
    with pusher.open_conn() as conn:
        schwab_file(conn, "2026-12-05T10:00:00+08:00", "12/04/2026")
        schwab = db.journal_account(conn)["id"]
    bot.week_imported(ids["cmb"])
    assert patched == []  # 不是嘉信
    bot.week_imported(schwab)
    [(mid, card)] = patched
    assert mid == "om_week1" and texts(card)[1:] == ["**嘉信**", "✓ 已导入至 12-04 周五"] and card["header"]["template"] == "grey"


def month_end_buttons(card):
    return [(e["text"]["content"], e["behaviors"][0]["value"]["act"], e["behaviors"][0]["value"])
            for e in elements(card) if e["tag"] == "button"]


def press(bot, card):
    [(_, _, value)] = month_end_buttons(card)
    return bot.click({"open_id": ME, "value": json.loads(json.dumps(value)), "message_id": "om_check"})


def test_all_match_records_month_end_balances(setup):
    """以前推过的月初那张点「都对上了」（12-05 起不推了）：还没填过、按流水算的数没变的记成 11-30 的余额；填过的不再记；中间补记了流水、数变了的不记，
    卡片上写新的数，按钮只带它再对一下。记了的第二天不再推。"""
    c, model, bot, sent, ids = setup
    bot.today = lambda: date(2026, 12, 1)
    ant = ok(c.post("/api/accounts", json={"name": "余额宝", "region": "cn", "kind": "fund"}))["id"]
    for aid, cur, amount in ((ids["cmb"], "CNY", "12345.67"), (ids["hsbc"], "HKD", "800"), (ids["hsbc"], "USD", "50"), (ant, "CNY", "3000")):
        ok(c.post("/api/balances", json={"account_id": aid, "currency": cur, "on_date": "2026-11-10", "amount": amount}))
    with c.app.state.feishu.open_conn() as conn:
        rows = monthly.month_end_rows(db.load_all(conn), date(2026, 12, 1), date(2026, 11, 30))
    card = feishu_card.month_end_card(date(2026, 11, 30), [r for r in rows if not r["filled"]])  # 以前推过的那几张
    assert "- 汇丰 HK$800.00\n- 汇丰 $50.00\n- 余额宝 ¥3,000.00" in text_of(card)
    # 点以前：汇丰的港币在网页上填过了；余额宝补记了一笔 11-25 的流水
    ok(c.post("/api/balances", json={"account_id": ids["hsbc"], "currency": "HKD", "on_date": "2026-11-30", "amount": "790"}))
    ok(c.post("/api/moves", json={"on_date": "2026-11-25", "from_account": ant, "from_currency": "CNY", "from_amount": "100",
                                  "to_currency": "CNY", "to_amount": "100"}))
    r = press(bot, card)
    assert "toast" not in r  # 记了几个、哪个变了，卡片上一行一行写着
    redrawn = r["card"]["data"]
    text = text_of(redrawn)
    assert "- 招行 ¥12,345.67 · 已记录" in text and "- 汇丰 $50.00 · 已记录" in text
    assert "- 汇丰 HK$800.00 · 已更新" in text
    assert "- 余额宝 ¥2,900.00 · ⚠️ 账面余额已变动 · 原 ¥3,000.00 · 未记录" in text
    [(_, _, value)] = month_end_buttons(redrawn)
    assert value["rows"] == [[ant, "CNY", "2900.00"]]
    with c.app.state.feishu.open_conn() as conn:
        bals = {(r["account_id"], r["currency"]): d(r["amount"])
                for r in db.rows(conn, "SELECT account_id, currency, amount FROM balances WHERE on_date = '2026-11-30'")}
    assert bals == {(ids["cmb"], "CNY"): d("12345.67"), (ids["hsbc"], "USD"): d("50"), (ids["hsbc"], "HKD"): d("790")}
    # 再点一次重画的：余额宝也记了，卡片灰了（完成不上色）、没有按钮；改余额在网页的「账户」
    r = press(bot, redrawn)
    assert "toast" not in r
    done = r["card"]["data"]
    assert done["header"]["title"]["content"] == "11 月末余额 · 已核对" and done["header"]["template"] == "grey"
    assert month_end_buttons(done) == [] and "修改到网页「账户」" in text_of(done)
    # 原来那张再点：都填过了，什么都不记
    r = press(bot, card)
    assert "toast" not in r and "- 招行 ¥12,345.67 · 已更新" in text_of(r["card"]["data"])
    with c.app.state.feishu.open_conn() as conn:
        assert all(r["filled"] for r in monthly.month_end_rows(db.load_all(conn), date(2026, 12, 2), date(2026, 11, 30)))
        assert len(db.rows(conn, "SELECT id FROM balances WHERE on_date = '2026-11-30'")) == 4
    # 看不懂的按钮
    for value in ({"act": "month_end_ok"}, {"act": "month_end_ok", "month_end": "2026-11-29", "rows": [[ids["cmb"], "CNY", "1"]]},
                  {"act": "month_end_ok", "month_end": "2026-12-31", "rows": [[ids["cmb"], "CNY", "1"]]},
                  {"act": "month_end_ok", "month_end": "2026-11-30", "rows": [["x", "CNY", "1"]]}):
        assert bot.click({"open_id": ME, "value": value, "message_id": "om_x"})["toast"]["type"] == "error"


def test_month_end_card_says_cash_only_for_accounts_with_stocks():
    rows = [{"account_id": 1, "name": "富途", "currency": "HKD", "amount": "1234.5", "cash_word": "现金"},
            {"account_id": 2, "name": "汇丰", "currency": "USD", "amount": "300", "cash_word": None}]
    text = text_of(feishu_card.month_end_card(date(2026, 11, 30), rows))
    assert "- 富途的现金（不含股票） HK$1,234.50\n- 汇丰 $300.00" in text


# ---------- 连接 ----------

class FakeFeishu:
    """本机假的飞书：开放接口（调用凭证、发消息）用 httpx 的 MockTransport；长连接换成 session，
    连上以后照 script 推几句话、点几个按钮，再等着断开。"""

    def __init__(self, token_code=0, scripts=()):
        self.token_code, self.scripts = token_code, list(scripts)
        self.http, self.sessions, self.clicks = [], [], []
        self.files: dict[str, httpx.Response] = {}  # 你发的图、文件：key → 飞书回的

    def transport(self):
        def handle(request: httpx.Request):
            body = json.loads(request.content or b"{}")
            self.http.append((request.method, request.url.path, dict(request.url.params), body,
                              request.headers.get("authorization")))
            if "/resources/" in request.url.path:  # 一个 key 一个函数（每次新的回答）；几个的一次用掉一个
                got = self.files[request.url.path.rsplit("/", 1)[1]]
                return (got.pop(0) if isinstance(got, list) else got)()
            if request.url.path.endswith("/tenant_access_token/internal"):
                if self.token_code:
                    return httpx.Response(200, json={"code": self.token_code, "msg": "app secret invalid"})
                return httpx.Response(200, json={"code": 0, "tenant_access_token": "t-made-up", "expire": 7200})
            return httpx.Response(200, json={"code": 0, "data": {"message_id": "om_sent"}})
        return httpx.MockTransport(handle)

    def session(self, conf, on_message, on_card, alive, set_state):
        self.sessions.append(conf["app_id"])
        set_state("on")
        script = self.scripts.pop(0) if self.scripts else None
        if script:
            script(on_message, on_card, self)
        while alive():
            time.sleep(0.02)


def wait(cond, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def live(tmp_path, fake, model=None):
    app = create_app(testdb(tmp_path / "t.db"), static_dir=None, ask_llm=model or Model(), feishu_start=True,
                     feishu_options={"transport": fake.transport(), "session": fake.session})
    return app, TestClient(app, base_url="http://127.0.0.1:8100")


def test_wrong_secret_stops_until_settings_change(tmp_path):
    fake = FakeFeishu(token_code=10014)
    app, c = live(tmp_path, fake)
    with c:
        assert ok(c.get("/api/settings"))["feishu"]["state"] == "off"
        ok(c.put("/api/settings/feishu", json={"app_id": APP_ID, "secret": SECRET}))
        assert wait(lambda: ok(c.get("/api/settings"))["feishu"]["state"] == "stopped")
        s = ok(c.get("/api/settings"))["feishu"]
        assert "App ID 和 App Secret" in s["error"] and fake.sessions == []
        # 改对了马上再连
        fake.token_code = 0
        ok(c.put("/api/settings/feishu", json={"secret": SECRET + "2"}))
        assert wait(lambda: ok(c.get("/api/settings"))["feishu"]["state"] == "on")
        assert fake.sessions == [APP_ID]
    # 取凭证发的是填的 App ID 和 App Secret，别的地方都用凭证
    method, path, _, body, _ = fake.http[0]
    assert (method, path, body["app_id"]) == ("POST", "/open-apis/auth/v3/tenant_access_token/internal", APP_ID)


def test_long_connection_delivers_messages_and_clicks(tmp_path):
    model = Model()
    results = {}

    def script(on_message, on_card, fake):
        on_message({"message_id": "om_1", "chat_type": "p2p", "message_type": "text",
                    "content": json.dumps({"text": "昨天换了汇"}, ensure_ascii=False), "open_id": ME})
        # 先发一张「在想」，回好了改同一条（PATCH）换成回答
        assert wait(lambda: any(m == "PATCH" for m, *_ in fake.http))
        [(_, _, params, body, auth)] = [h for h in fake.http if h[1].endswith("/messages")]
        results["thinking"] = text_of(json.loads(body["content"]))
        [(_, path, _, patched, _)] = [h for h in fake.http if h[0] == "PATCH"]
        assert path == "/open-apis/im/v1/messages/om_sent"
        card = json.loads(patched["content"])
        results["sent"] = (params, body["receive_id"], body["msg_type"], auth)
        results["click"] = on_card({"open_id": ME, "value": buttons(card)[0] and {"act": "save", "ids": buttons(card)[0][2]},
                                    "message_id": "om_sent"})

    fake = FakeFeishu(scripts=[script])
    app, c = live(tmp_path, fake, model)
    with c:
        cmb = ok(c.post("/api/accounts", json={"name": "招行", "region": "cn", "kind": "bank"}))["id"]
        model.replies.append(tools(call("record_move", "c1", on_date="2026-11-26", from_account=cmb, from_currency="CNY",
                                        from_amount=68000, to_account=cmb, to_currency="USD", to_amount=10000)))
        ok(c.put("/api/settings/feishu", json={"app_id": APP_ID, "secret": SECRET}))
        assert wait(lambda: "click" in results)
        assert results["sent"] == ({"receive_id_type": "open_id"}, ME, "interactive", "Bearer t-made-up")
        assert results["thinking"] == "⏳ 在想…"
        assert "toast" not in results["click"] and results["click"]["card"]["type"] == "raw"
        assert len(ok(c.get("/api/summary"))["moves"]) == 1
        s = ok(c.get("/api/settings"))["feishu"]
        assert (s["state"], s["running"], s["user"]) == ("on", True, ME[:8])
        # 改了 App ID：断开，按新的再连
        ok(c.put("/api/settings/feishu", json={"app_id": "cli_0000000000000002"}))
        assert wait(lambda: fake.sessions == [APP_ID, "cli_0000000000000002"])


def test_sdk_events_become_plain_dicts():
    """飞书 SDK 推来的事件（照飞书文档的样子编的）换成账本自己的 dict；按钮回调回的 dict 原样交回去。"""
    got = []
    handler = feishu.sdk_handler(got.append, lambda d: (got.append(d), {"toast": {"type": "success", "content": "存了"}})[1])
    head = {"event_id": "e1", "create_time": "1", "token": "", "app_id": APP_ID, "tenant_key": "t"}
    handler._do_without_validation(json.dumps({"schema": "2.0", "header": {**head, "event_type": "im.message.receive_v1"}, "event": {
        "sender": {"sender_id": {"open_id": ME}, "sender_type": "user"},
        "message": {"message_id": "om_1", "chat_id": "oc_1", "chat_type": "p2p", "message_type": "text",
                    "content": json.dumps({"text": "在吗"}, ensure_ascii=False)}}}).encode())
    r = handler._do_without_validation(json.dumps({"schema": "2.0", "header": {**head, "event_id": "e2", "event_type": "card.action.trigger"},
                                                   "event": {"operator": {"open_id": ME}, "token": "c-x",
                                                             "action": {"tag": "button", "value": {"act": "save", "ids": [3]}},
                                                             "context": {"open_message_id": "om_9", "open_chat_id": "oc_1"}}}).encode())
    assert got == [{"message_id": "om_1", "chat_type": "p2p", "message_type": "text", "content": '{"text": "在吗"}', "open_id": ME},
                   {"open_id": ME, "value": {"act": "save", "ids": [3]}, "message_id": "om_9"}]
    assert (r.toast.type, r.toast.content) == ("success", "存了")


# ---------- 机器人还能做的（方案第 25 节 11-27 晚上那张表，搬到飞书上） ----------

def fn(tool, cid, **args):
    # call() 的第一个参数叫 name，和账户的 name 撞了
    return {"id": cid, "type": "function", "function": {"name": tool, "arguments": json.dumps(args, ensure_ascii=False)}}


def run(model, bot, sent, text, call_, times=1):
    """模型照这样调一次工具（填得不对的会被再问两次：times=3），账房回的那张卡片。"""
    model.replies.extend([tools(call_)] * times)
    says(bot, text)
    return last(sent)


def test_original_currencies_archived_accounts_and_account_tools(setup):
    """问数按原来的币种列，说了「以人民币展示」才折；归档的账户点了名才列；能加账户、打标签（点「存」才改）。"""
    c, model, bot, sent, ids = setup

    def ask(text, **args):
        return texts(run(model, bot, sent, text, call("ask_ledger", f"q{says.n}", **args)))

    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-20", "amount": "50000"}))
    ok(c.post("/api/balances", json={"account_id": ids["hsbc"], "currency": "HKD", "on_date": "2026-11-20", "amount": "10000"}))
    with bot.open_conn() as conn:
        rate(conn, "2026-11-26", "HKD", "0.9")
    # 两个以上的画横条（长短按折成人民币的比），条后面写原来的币种
    assert ask("现在有多少钱", topic="accounts") == ["账户净值", "招行 → ¥50,000.00", "汇丰 → HK$10,000.00",
                                                   "合计 **¥50,000.00 · HK$10,000.00**"]
    [bars] = charts(last(sent))
    assert [v["value"] for v in bars["data"][0]["values"]] == [50000, 9000]
    assert bars["color"]["range"] == feishu_card.CAT[:2]  # 账户按余额排第几用分类色（docs/ui.md 第 6.3 节）
    lines = ask("以人民币展示", topic="accounts", show_in="CNY")
    assert lines[0] == "净资产 ¥59,000" and "汇丰 → ¥9,000" in lines

    card = run(model, bot, sent, "把汇丰收起来", call("edit_account", "e1", account=ids["hsbc"], add_tags=["archived"]))
    assert texts(card)[1:] == ["**编辑账户 · 汇丰**", "**添加「归档」**"]
    says(bot, "存")
    assert text_of(last(sent)) == "已保存：编辑账户 · 汇丰 添加「归档」"
    lines = ask("现在有多少钱", topic="accounts")
    assert not any("汇丰" in x for x in lines) and "招行 | ¥50,000.00" in lines
    assert f"{ids['hsbc']}：汇丰｜—｜香港银行，标签：归档" in model.sent[-1][0]["content"]  # 模型知道它归档了
    assert ask("汇丰有多少", topic="accounts", account=ids["hsbc"]) == ["汇丰净值", "账户 | 净值", "汇丰 | HK$10,000.00"]
    assert ask("净资产多少，人民币", topic="accounts", show_in="CNY")[0] == "净资产 ¥59,000"  # 照样算上归档的
    # 设成常用：归档自动去掉
    card = run(model, bot, sent, "汇丰常用", call("edit_account", "e2", account=ids["hsbc"], add_tags=["frequent"]))
    assert texts(card)[1:] == ["**编辑账户 · 汇丰**", "**添加「常用」；移除「归档」**"]
    # 状态最多一个：待销户也换掉归档
    card = run(model, bot, sent, "汇丰要销户了", call("edit_account", "e3", account=ids["hsbc"], add_tags=["to_close"]))
    assert texts(card)[1:] == ["**编辑账户 · 汇丰**", "**添加「待销户」；移除「归档」**"]

    card = run(model, bot, sent, "新开了一张招行卡，尾号 6789",
               fn("add_account", "n1", institution="招商银行", name="招行储蓄卡", last4="6222 6789"))
    assert texts(card)[1:] == ["**新增账户**", "**招行储蓄卡**", "招商银行 · 内地银行 · 尾号 6789"]
    says(bot, "存")
    [new] = [a for a in ok(c.get("/api/summary"))["accounts"] if a["name"] == "招行储蓄卡"]
    assert (new["institution"], new["region"], new["kind"], new["last4"]) == ("cmb", "cn", "bank", "6789")
    # 重名的、没说地区的不能存
    card = run(model, bot, sent, "再加一个招行", fn("add_account", "n2", name="招行", region="cn", kind="bank"), times=3)
    assert "已经有叫招行的账户了" in text_of(card) and buttons(card) == []
    card = run(model, bot, sent, "加一个某个账户", fn("add_account", "n3", name="某个账户"), times=3)
    assert "没说是哪个地区的" in text_of(card)


def test_new_loan_and_dca_plan(setup):
    """新借的贷款、新开的定投：算好第一期还多少、一共多少利息，点「存」才记。"""
    c, model, bot, sent, ids = setup
    card = run(model, bot, sent, "借了车贷 10 万，年利率 3.6，12 期，12 月 15 号第一期，招行扣",
               fn("add_loan", "l1", loan_name="车贷", principal=100000, rate=3.6, months=12, first_due="2026-12-15", account=ids["cmb"]))
    assert texts(card)[1:] == ["**新增贷款**", "**车贷 ¥100,000.00，12 期，年利率 3.60%**",
                               "等额本息（默认） · 首期 12-15 应还 ¥8,496.73 · 利息合计 ¥1,960.71 · 2027-11-15 结清 · 扣款账户 招行"]
    says(bot, "存")
    [loan] = ok(c.get("/api/summary"))["loans"]
    assert (loan["name"], loan["principal"], loan["months"], loan["method"], loan["account_id"]) == ("车贷", "100000", 12, "annuity", ids["cmb"])
    card = run(model, bot, sent, "又借了一笔", fn("add_loan", "l2", loan_name="消费贷", principal=5000, rate=4, first_due="2026-12-20"),
               times=3)
    assert "没说一共几期" in text_of(card) and buttons(card) == []

    card = run(model, bot, sent, "开个定投，每月 8 号从招行扣 1000 买沪深300，放在汇丰",
               fn("add_dca_plan", "p1", plan_name="沪深300", account=ids["hsbc"], from_account=ids["cmb"], amount=1000, currency="CNY",
                  freq="monthly", day=8))
    assert texts(card)[1:] == ["**新增定投计划 · 沪深300**", "**每月 8 号 ¥1,000.00**", "招行 → 汇丰"]
    says(bot, "存")
    [plan] = ok(c.get("/api/summary"))["dca_plans"]
    assert (plan["name"], plan["amount"], plan["freq"], plan["day"], plan["from_account"]) == ("沪深300", "1000", "monthly", 8, ids["cmb"])
    card = run(model, bot, sent, "每周三扣 500", fn("add_dca_plan", "p2", plan_name="标普500", account=ids["hsbc"], amount=500, freq="weekly",
                                                 day=3))
    assert "**每周三 HK$500.00**" in texts(card)  # 没说币种的按定投账户那个地区的


def test_diary_and_trade_notes(setup, monkeypatch):
    """交易日记照原话接在那天后面；交易笔记按代码找那一笔，接在以前的笔记后面，存完排一次重算。"""
    c, model, bot, sent, ids = setup
    card = run(model, bot, sent, "日记：今天追高了 NVDA，下次等回调", fn("write_diary", "d1", text="今天追高了 NVDA\n下次等回调"))
    assert texts(card)[1:] == ["**日记**", "今天追高了 NVDA\n下次等回调"]
    says(bot, "存")
    card = run(model, bot, sent, "再记一句", fn("write_diary", "d2", text="收盘前别再开新仓", on_date="2026-11-27"))
    assert "追加到当日日记" in text_of(card)
    says(bot, "存")
    doc = ok(c.get("/api/journal/diary/2026-11-27"))["body"]
    assert [x["content"][0]["text"] for x in doc["content"]] == ["今天追高了 NVDA", "下次等回调", "收盘前别再开新仓"]

    schwab = ok(c.post("/api/accounts", json={"institution": "schwab"}))["id"]
    data = journal([trade("NVDA-1", "2026-11-20", 300, entry="2026-11-18"), trade("NVDA-2", "2026-11-10", -50)], as_of="2026-11-26")
    monkeypatch.setattr(chat, "_load_journal", lambda conn, aid: data if aid == schwab else None)
    rebuilt = []
    monkeypatch.setattr("tradeledger.journal.pipeline.update_journal", lambda conn, aid: rebuilt.append(aid))
    card = run(model, bot, sent, "NVDA 那笔是追高，有点急", fn("note_trade", "t1", symbol="nvda", note="追高了", mistakes=["追高"], emotion="急躁"))
    assert texts(card)[1:] == ["**交易笔记 · NVDA**", "- 笔记：追高了\n- 错误：追高\n- 情绪：急躁", "11-18 开仓 · 11-20 平仓 · 嘉信"]
    says(bot, "存")
    assert rebuilt == [schwab]
    run(model, bot, sent, "NVDA 再补一句", fn("note_trade", "t3", symbol="NVDA", note="下次等回调"))
    says(bot, "存")
    assert ok(c.get(f"/api/journal/notes?account={schwab}"))["notes"]["NVDA-1"]["note"] == "追高了\n下次等回调"
    card = run(model, bot, sent, "TSLA 那笔", fn("note_trade", "t4", symbol="TSLA", note="好"), times=3)
    assert "交易日志里没找到TSLA 的交易" in text_of(card)


def test_ai_review_runs_only_when_started(setup, monkeypatch):
    """AI 复盘：卡片上写这段平了几笔，点「开始复盘」才发给模型；飞书 3 秒不等，先回一句，后台跑完把结论接在这张卡片上。"""
    c, model, bot, sent, ids = setup
    schwab = ok(c.post("/api/accounts", json={"institution": "schwab"}))["id"]
    data = journal([trade("NVDA-1", "2026-11-24", 300), trade("TSLA-1", "2026-11-25", -100)], as_of="2026-11-26")
    monkeypatch.setattr(chat, "_load_journal", lambda conn, aid: data if aid == schwab else None)
    asked, patched = [], []

    def review(conn, account_id, ask, model_name, start, end):
        asked.append((account_id, start.isoformat(), end.isoformat()))
        return {"stats": {"count": 2}, "review": {"headline": "追高太多", "summary": "这周两笔，一赚一亏",
                                                   "problems": [{"title": "追高"}], "went_well": [], "rules": [{"rule": "等回调再进"}]}}

    monkeypatch.setattr("tradeledger.journal.pipeline.trade_review", review)
    with bot.open_conn() as conn:
        chat.save_llm(conn, base="https://llm.example.com/v1", key="k-made-up")
        db.set_setting(conn, "chat_model", "m-1")
    card = run(model, bot, sent, "复盘一下这周", fn("ai_review", "r1"))
    assert texts(card)[1:4] == ["**AI 复盘 · 嘉信**", "**11-20 – 11-26 已平仓 2 笔**", "点「开始复盘」后才把这段时间交易的代码、盈亏、标签和笔记发给模型"]
    label, act, draft_ids = buttons(card)[0]
    assert (label, act) == ("开始复盘", "save") and asked == []
    bot.patch = lambda message_id, card: patched.append((message_id, card))
    r = bot.click({"open_id": ME, "value": {"act": act, "ids": draft_ids}, "message_id": "om_review"})
    assert r == {"toast": {"type": "info", "content": "在复盘，要一会儿，好了结论接在这张卡片上"}}
    assert wait(lambda: patched)
    assert asked == [(schwab, "2026-11-20", "2026-11-26")]
    [(message_id, new)] = patched
    text = text_of(new)
    assert message_id == "om_review" and new["header"]["title"]["content"] == "已保存" and buttons(new) == []
    assert "**追高太多**\n这周两笔，一赚一亏\n问题：\n- 追高\n下期规则：\n- 等回调再进" in text
    chat_id = ok(c.get("/api/chat"))["chats"][0]["id"]
    [d] = [d for m in ok(c.get(f"/api/chat/{chat_id}"))["messages"] for d in m["drafts"] if d["kind"] == "review"]
    assert d["status"] == "saved" and d["result"]["headline"] == "追高太多"


def test_change_old_records(setup):
    """改、删以前记的：只有一条对得上才填；对上好几条的列给你看（模型看不到），让它问你。"""
    c, model, bot, sent, ids = setup
    ok(c.post("/api/moves", json={"on_date": "2026-11-20", "from_account": ids["cmb"], "from_currency": "CNY", "from_amount": "68000",
                                  "to_account": ids["cmb"], "to_currency": "USD", "to_amount": "10000"}))
    ok(c.post("/api/moves", json={"on_date": "2026-11-21", "from_account": ids["cmb"], "from_currency": "CNY", "from_amount": "5000",
                                  "to_account": ids["hsbc"], "to_currency": "HKD", "to_amount": "5400", "arrived_on": "2026-11-21"}))
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-20", "amount": "50000"}))
    card = run(model, bot, sent, "删掉招行那笔", fn("change_record", "x1", what="move", action="delete", account=ids["cmb"]), times=3)
    text = text_of(card)
    assert texts(card)[1] == "**删除流水**" and "对得上 2 条流水" in text
    assert "- 11-20 换汇 招行 ¥68,000.00 → $10,000.00" in text and "- 11-21 招行 ¥5,000.00 → 汇丰 HK$5,400.00" in text
    assert "68,000" not in json.dumps(model.sent[-1], ensure_ascii=False)  # 对上的是哪几条模型看不到

    card = run(model, bot, sent, "11-20 那笔换汇其实是 6 万 9",
               fn("change_record", "x2", what="move", action="edit", on_date="2026-11-20", amount=68000, new_from_amount=69000))
    assert texts(card)[1:3] == ["**编辑流水**", "- 11-20 换汇 招行 ¥68,000.00 → $10,000.00\n- 转出金额 ¥68,000.00 → ¥69,000.00"]
    says(bot, "存")
    assert {m["on_date"]: m for m in ok(c.get("/api/summary"))["moves"]}["2026-11-20"]["from_amount"] == "69000"

    card = run(model, bot, sent, "删掉 11-21 那笔", fn("change_record", "x3", what="move", action="delete", on_date="2026-11-21"))
    assert texts(card)[1:3] == ["**删除流水**", "**11-21 招行 ¥5,000.00 → 汇丰 HK$5,400.00**"]
    says(bot, "存")
    assert [m["on_date"] for m in ok(c.get("/api/summary"))["moves"]] == ["2026-11-20"]
    # 撤销刚才那张：删掉的放回来
    model.replies.append(tools(call("undo_saved", "u1", draft=buttons(card)[0][2][0])))
    says(bot, "撤销刚才删的")
    says(bot, "存")
    assert sorted(m["on_date"] for m in ok(c.get("/api/summary"))["moves"]) == ["2026-11-20", "2026-11-21"]

    card = run(model, bot, sent, "招行 11-20 的余额其实是 51000",
               fn("change_record", "x4", what="balance", action="edit", account=ids["cmb"], on_date="2026-11-20", new_amount=51000))
    assert texts(card)[1:3] == ["**编辑余额**", "- 11-20 招行 余额 ¥50,000.00\n- 金额 ¥50,000.00 → ¥51,000.00"]
    says(bot, "存")
    [b] = [b for a in ok(c.get("/api/summary"))["accounts"] if a["id"] == ids["cmb"] for b in a["balances"]]
    assert b["amount"] == "51000"


def test_account_reopen_and_month_confirm(setup):
    c, model, bot, sent, ids = setup
    run(model, bot, sent, "汇丰销户了", fn("close_account", "a2", account=ids["hsbc"]))
    says(bot, "存")
    card = run(model, bot, sent, "汇丰又开了", fn("edit_account", "a3", account=ids["hsbc"], reopen=True))
    assert texts(card)[1:] == ["**编辑账户 · 汇丰**", "**恢复账户**"]
    says(bot, "存")
    [hsbc] = [a for a in ok(c.get("/api/summary"))["accounts"] if a["id"] == ids["hsbc"]]
    assert hsbc["closed_on"] is None

    # 每月的存档和现在算的不一样：认现在的
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-09-30", "amount": "25000"}))
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-10-31", "amount": "30000"}))
    card = run(model, bot, sent, "确认 10 月的账", fn("accept_month", "m1", month="2026-10"), times=3)
    assert "2026-10 还没存档" in text_of(card)
    with bot.open_conn() as conn:
        conn.execute("INSERT INTO monthly_archive (month, base, body, archived_at) VALUES (%s, 'CNY', %s, %s)",
                     ("2026-10", json.dumps({"net_end": "20000", "change": "0", "opening": "0", "components": {"income": "0", "spend": "0"}}),
                      "2026-11-05T10:00:00+08:00"))
    card = run(model, bot, sent, "确认 10 月的账", fn("accept_month", "m2", month="2026-10"))
    assert texts(card)[1:3] == ["**确认 10 月账目**", "**月末净资产重算后变动 +¥10,000**"] and buttons(card)[0][0] == "确认"
    r = click(bot, "save", buttons(card)[0][2])
    assert "toast" not in r and "**确认 10 月账目**　已确认" in texts(r["card"]["data"])
    with bot.open_conn() as conn:
        saved = json.loads(conn.execute("SELECT body FROM monthly_archive WHERE month = '2026-10' AND base = 'CNY'").fetchone()[0])
    assert saved["net_end"].startswith("30000")


def test_answers_draw_charts(setup):
    """问数能画的画成飞书卡片的图（方案第 26 节「问数画什么」）：净资产走势、每月的账、贷款已还多少。
    图里的字（条后面的、点上去看到的）都是这边写好的，飞书的图不跑 JS。"""
    c, model, bot, sent, ids = setup

    def ask(text, **args):
        card = run(model, bot, sent, text, call("ask_ledger", f"q{says.n}", **args))
        return texts(card), charts(card)

    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-09-10", "amount": "30000"}))
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-20", "amount": "50000"}))
    lines, [trend] = ask("现在有多少钱", topic="accounts")
    assert lines == ["账户净值", "账户 | 净值", "招行 | ¥50,000.00", "近 3 个月净资产（折人民币）", "（area 图）"]
    assert [(v["x"], v["y"], v["text"]) for v in trend["data"][0]["values"]] == \
        [("9月", 3.0, "¥30,000"), ("10月", 3.0, "¥30,000"), ("11月", 5.0, "¥50,000")]
    assert trend["axes"][1]["label"]["formatter"] == "¥{label}万"
    assert ask("招行有多少", topic="accounts", account=ids["cmb"])[1] == []  # 点名问的一个账户不画走势

    ok(c.post("/api/moves", json={"on_date": "2026-11-15", "to_account": ids["cmb"], "to_currency": "CNY", "to_amount": "21000",
                                  "from_currency": "CNY", "from_amount": "21000", "income_name": "工资"}))
    lines, [month] = ask("这个月的账", topic="month", month="2026-11")
    bars = month["data"][0]["values"]
    assert [b["name"] for b in bars] == ["收入", "支出（轧差）", "投资盈亏", "汇兑盈亏", "利息与费用"] and bars[0]["text"] == "+¥21,000"
    # 收支不是盈亏，不用红绿：一类一种颜色，和网页的收支归因一样（docs/ui.md 第 6.3、6.4 节）
    cat, debt = feishu_card.CAT, feishu_card.DEBT
    assert month["seriesField"] == "k" and month["color"]["range"] == [cat[0], cat[4], cat[1], cat[2], debt[2]]
    assert feishu_card.UP not in month["color"]["range"] and feishu_card.DOWN not in month["color"]["range"]
    assert lines[-1] == "收入类别：工资" and not any(" | " in x for x in lines)  # 表换成了图

    ok(c.post("/api/loans", json={"name": "装修贷", "currency": "CNY", "principal": "48000", "annual_rate_pct": "3.7",
                                  "months": 12, "first_due": "2026-12-27", "method": "annuity", "account_id": ids["cmb"]}))
    lines, [loans] = ask("贷款还欠多少", topic="loans")
    # 一格一数：应还日、下期应还分两列
    assert "贷款 | 剩余本金 | 应还日 | 下期应还 | 已还期数" in lines and "装修贷 | ¥48,000.00 | 12-27 | ¥4,080.62 | 0/12 期" in lines
    assert "本金还款进度" in lines
    assert [(v["name"], v["value"], v["text"]) for v in loans["data"][0]["values"]] == [("装修贷", 0, "已还 0.0%")]
    assert loans["axes"][1]["max"] == 100 and loans["barBackground"] == {"visible": True}
    assert loans["color"]["range"] == [feishu_card.DEBT[0]]  # 贷款用负债的石板灰


def test_cards_the_model_lays_out(setup):
    """模型看了数、用 show 排的卡片：一段话、表（照单位写）、横条、折线；找不到出处的数带 ※，底下一行说是模型算的；
    看过哪几块写在最底下一行灰的；没有按钮，标题栏写卡片的标题。"""
    c, model, bot, sent, ids = setup
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-11-20", "amount": "12345.67"}))
    model.replies += [tools(call("get_accounts", "q1")), tools(call("show", "s1", title="账户", blocks=[
        {"type": "text", "text": "招行最多"},
        {"type": "table", "columns": ["账户", "有多少"],
         "rows": [["招行", {"value": 12345.67, "unit": "CNY"}], ["合计", {"value": 99999, "unit": "CNY"}]]},
        {"type": "bar", "title": "各账户", "unit": "CNY", "items": [{"label": "招行", "value": 12345.67}]},
        {"type": "line", "title": "走势", "unit": "CNY",
         "series": [{"name": "招行", "points": [{"x": "10月", "y": 12000}, {"x": "11月", "y": 12345.67}]}]}]))]
    says(bot, "各账户有多少")
    card = last(sent)
    assert buttons(card) == [] and (card["header"]["title"]["content"], card["header"]["template"]) == ("账户", "grey")
    lines = texts(card)
    assert "招行最多" in lines and "账户 | 有多少" in lines and "招行 | ¥12,345.67" in lines and "合计 | ¥99,999.00 ※" in lines
    assert "※ 模型计算，账本无此数" in lines and lines[-1] == "已查看账本：账户"
    bar, line = charts(card)
    assert [(v["name"], v["text"]) for v in bar["data"][0]["values"]] == [("招行", "¥12,345.67")]
    assert [(v["x"], v["text"]) for v in line["data"][0]["values"]] == [("10月", "¥12,000.00 ※"), ("11月", "¥12,345.67")]
    # 没有负数的横条是并列的，用 --cat-1，不用涨跌；线按先后用分类色
    assert bar["color"]["range"] == [feishu_card.CAT[0]] and line["color"]["range"] == [feishu_card.CAT[0]]


def test_grouped_columns_and_progress_bars():
    """模型排的几组柱子（叠起来的 x 是一个字段、并排的是两个）和进度条（条后面写百分之几，点上去看做了多少、一共多少）。"""
    n = feishu_card.Names([], date(2026, 11, 27))

    def y(v, unit="CNY"):
        return {"value": v, "unit": unit, "ok": True}

    payload = {"title": "这几个月", "blocks": [
        {"type": "column", "title": "净资产从哪来", "unit": "CNY", "stack": True, "series": [
            {"name": "收入", "points": [{"x": "2026-10", "y": y("20000")}]}, {"name": "花销", "points": [{"x": "2026-10", "y": y("-14000")}]}]},
        {"type": "column", "title": "收益率", "unit": "%", "stack": False, "series": [
            {"name": "嘉信", "points": [{"x": "10月", "y": y("2.5", "%")}]}, {"name": "富途", "points": [{"x": "10月", "y": y("-1", "%")}]}]},
        {"type": "progress", "title": "本金已还", "unit": "CNY", "items": [
            {"label": "装修贷", "value": y("12000"), "total": y("48000")}, {"label": "车贷", "value": y("0"), "total": y("80000")}]}]}
    card = feishu_card.turn({"content": "", "drafts": [{"id": 1, "kind": "card", "status": "pending", "payload": payload, "info": {}}]}, n)
    stacked, side, bars = charts(card)
    assert (stacked["xField"], stacked["stack"], stacked["seriesField"]) == ("x", True, "s")
    assert [(v["s"], v["value"]) for v in stacked["data"][0]["values"]] == [("收入", 20000), ("花销", -14000)]
    assert (side["xField"], side["stack"], side["axes"][1]["label"]["formatter"]) == (["x", "s"], False, "{label}%")
    assert stacked["color"] == {"type": "ordinal", "domain": ["收入", "花销"], "range": feishu_card.CAT[:2]}
    assert [(v["name"], v["value"], v["text"], v["tip"]) for v in bars["data"][0]["values"]] == \
        [("装修贷", 25.0, "25.0%", "¥12,000.00 / ¥48,000.00"), ("车贷", 0.0, "0.0%", "¥0.00 / ¥80,000.00")]
    assert bars["axes"][1]["max"] == 100 and bars["tooltip"]["visible"] is True
    assert "本金已还" in texts(card)


def test_chart_pieces():
    """问数的图：投资收益两条线（第一个点是这段开始，写成前一个月）、交易超过 60 天的按周加、一张卡片最多 5 张图、
    以前存的问数里没有画图要的那一串的不画。"""
    n = feishu_card.Names([], date(2026, 11, 27))

    def card(*payloads):
        drafts = [{"id": k, "kind": "answer", "status": "pending", "payload": p, "info": {"base": "CNY"}} for k, p in enumerate(payloads)]
        return feishu_card.turn({"content": "", "drafts": drafts}, n)

    invest = {"topic": "invest", "bench": "标普 500", "rows": [{"label": "今年", "gain": 100, "return_pct": 2.0, "bench_return_pct": 3.0,
                                                               "max_drawdown": -1}],
              "series": [{"month": "2026-01", "ret": 0, "bench": 0}, {"month": "2026-01", "ret": 1.5, "bench": 2.25},
                         {"month": "2026-02", "ret": 2.0, "bench": None}]}
    got = card(invest)
    [line] = charts(got)
    assert [(v["x"], v["s"], v["text"]) for v in line["data"][0]["values"]] == \
        [("25-12", "时间加权收益率", "0.0%"), ("1月", "时间加权收益率", "+1.5%"), ("2月", "时间加权收益率", "+2.0%"),
         ("25-12", "标普 500", "0.0%"), ("1月", "标普 500", "+2.2%")]
    assert "时间加权收益率与标普 500（今年）" in texts(got) and line["legends"]["visible"]
    assert line["color"]["range"] == [feishu_card.CAT[0], feishu_card.NEUTRAL]  # 基准中性
    assert "今年 | +¥100 | +2.0% | +3.0% | -1.0%" in texts(got)  # 盈亏、收益率带正负号

    days = [{"day": (date(2026, 1, 5) + timedelta(days=k)).isoformat(), "pnl": 10} for k in range(70)]
    trades = {"topic": "trades", "from": "2026-01-01", "to": "2026-11-27",
              "rows": [{"name": "嘉信", "count": 70, "net": 700, "wins": 70, "losses": 0, "win_rate": 100, "days": days}]}
    got = card(trades)
    [weeks] = charts(got)
    assert "每周平仓盈亏（美元，按周一记）" in texts(got) and len(weeks["data"][0]["values"]) == 10
    assert weeks["data"][0]["values"][0] == {"x": "01-05", "value": 70.0, "text": "+$70.00", "dir": "up", "k": "0"}

    month = {"topic": "month", "month": "2026-10", "components": {"income": 100, "spend": 50}, "change": 50, "net_end": 1000}
    got = card(*[month] * 6)  # 第 6 张写成表
    assert len(charts(got)) == 5 and "收入 | +¥100 | " not in texts(got) and "收入 | +¥100" in texts(got)

    old = [{"topic": "accounts", "rows": [{"name": "招行", "value_base": 1, "rows": [{"currency": "CNY", "value": 1}]}],
            "top": {"net_worth": 1, "assets": 1, "debt": 0}},
           {"topic": "loans", "rows": [{"name": "车贷", "currency": "CNY", "remaining": 1, "done": 1, "periods": 2}]},
           {"topic": "rates", "on_date": "2026-11-27", "rows": [{"currency": "USD", "rate": 7, "date": "2026-11-27"}]},
           {"topic": "invest", "rows": []}]
    assert charts(card(*old)) == []


def test_answer_tables_follow_terms():
    """问数的几张表照 docs/ui.md、docs/terms.md 写：在途的状态一列（超过 5 个工作日的写超时，不写在日期后面）；
    到期的状态是逾期、今天到期、未到期，每个交易日扣的定投按期数；结清了的贷款下期应还写「—」；
    净资产变动按涨跌上色，收入不上红绿；空的写「暂无数据」。"""
    n = feishu_card.Names([{"id": 1, "name": "招行", "region": "cn"}, {"id": 2, "name": "汇丰", "region": "hk"}], date(2026, 11, 27))

    def one(payload):
        d = {"id": 1, "kind": "answer", "status": "pending", "payload": payload, "info": {"base": "CNY"}}
        return feishu_card.turn({"content": "", "drafts": [d]}, n)

    transit = {"topic": "transit", "rows": [
        {"on_date": "2026-11-10", "from_account": 1, "to_account": 2, "from_amount": 5000, "from_currency": "CNY", "transit_overdue": True},
        {"on_date": "2026-11-26", "from_account": 1, "to_account": 2, "from_amount": 800, "from_currency": "CNY"}],
        "totals": {"CNY": 5800}, "total_base": 5800}
    got = one(transit)
    assert (got["header"]["title"]["content"], got["header"]["template"]) == ("在途", "grey")
    assert texts(got)[1:4] == ["汇出日 | 转出方 → 转入方 | 金额 | 状态", "11-10 | 招行 → 汇丰 | ¥5,000.00 | 超时",
                               "11-26 | 招行 → 汇丰 | ¥800.00 | 在途"]
    assert texts(one({"topic": "transit", "rows": []}))[1:] == ["暂无数据"]

    upcoming = {"topic": "upcoming", "from": "2026-11-01", "to": "2026-11-30", "items": [
        {"kind": "loan", "name": "车贷", "due": "2026-11-15", "currency": "CNY", "amount": 2594.83, "done": False},
        {"kind": "loan", "name": "房贷", "due": "2026-11-20", "currency": "CNY", "amount": 4099.36, "done": True},
        {"kind": "dca", "name": "沪深300", "due": "2026-11-27", "currency": "CNY", "amount": 1000, "done": False},
        {"kind": "dca", "name": "标普500", "due": "2026-11-28", "currency": "CNY", "amount": 500, "done": False},
        {"kind": "dca_daily", "name": "纳指", "due": "2026-11-02", "last": "2026-11-30", "days": 21, "done_days": 19,
         "currency": "USD", "amount": 210}], "totals": {"CNY": 8194.19, "USD": 210}, "lefts": {"CNY": 4094.83, "USD": 20}}
    lines = texts(one(upcoming))
    assert lines[0] == "本月到期" and lines[1] == "到期日 | 项目 | 金额 | 状态"
    assert lines[2:7] == ["11-15 | 车贷还款 | ¥2,594.83 | 逾期", "11-20 | 房贷还款 | ¥4,099.36 | 已还",
                          "11-27 | 沪深300定投 | ¥1,000.00 | 今天到期", "11-28 | 标普500定投 | ¥500.00 | 未到期",
                          "11-02 – 11-30 | 纳指定投（每个交易日） | $210.00 | 已扣款 19/21 期"]
    assert lines[7] == "合计 ¥8,194.19 · $210.00 · 未还款、未扣款 **¥4,094.83 · $20.00**"

    loans = {"topic": "loans", "rows": [{"name": "车贷", "currency": "CNY", "remaining": 0, "principal": 60000, "done": 24,
                                         "periods": 24, "next": None}]}
    assert "车贷 | ¥0.00 | — | — | 24/24 期" in texts(one(loans))

    month = {"topic": "month", "month": "2026-10", "components": {"income": 100, "spend": 50}, "change": -50, "net_end": 1000}
    got = one(month)
    assert texts(got)[0] == "10 月账目" and texts(got)[1] == "净资产变动 **-¥50** · 期末净资产 ¥1,000"
    assert "<font color='red'>**-¥50**</font>" in elements(got)[0]["content"]
    assert texts(got)[2] == "收入 → +¥100"
