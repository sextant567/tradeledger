"""对话（方案第 19 节）：模型填的变成草稿、点「存」才写进库；填错了告诉模型让它改；下一轮告诉模型上一轮存了没有；
不发卡号；模型没回成什么都不存；会话改名、删掉；挑模型；调模型的请求（只照 OpenAI 的写法）和出错的说法。
模型都是编好的回答，不联网。接口地址、key、默认模型在设置页上填的在 test_settings.py。"""

import json
from datetime import date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from tradeledger import calc, chat, db
from tradeledger.server import create_app, to_row

from .conftest import add, price
from tests.pgtest import testdb


def call(name, cid="c1", **args):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


def tools(*calls, content=""):
    return {"role": "assistant", "content": content, "tool_calls": list(calls)}


def say(text):
    return {"role": "assistant", "content": text}


class Model:
    """编好的模型：一次回一条（回答也可以是看了发过去的话再决定的函数），记下每次发过去的话。"""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent: list[list[dict]] = []

    def __call__(self, msgs, tools_):
        self.sent.append([dict(m) for m in msgs])
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r(msgs) if callable(r) else r


@pytest.fixture
def setup(tmp_path):
    model = Model()
    app = create_app(testdb(tmp_path / "t.db"), static_dir=None, ask_llm=model)
    c = TestClient(app, base_url="http://127.0.0.1:8100")
    ids = {
        "cmb": ok(c.post("/api/accounts", json={"name": "招行", "region": "cn", "kind": "bank", "method": "balance"}))["id"],
        "hsbc": ok(c.post("/api/accounts", json={"name": "汇丰", "region": "hk", "kind": "bank", "method": "balance"}))["id"],
        "futu": ok(c.post("/api/accounts", json={"name": "富途", "region": "hk", "kind": "broker", "method": "holdings"}))["id"],
    }
    return c, model, ids


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def send(c, text, chat_id=None):
    return ok(c.post("/api/chat/send", json={"text": text, "chat_id": chat_id}))


def test_model_is_picked_per_chat(tmp_path, monkeypatch):
    """挑模型的下拉：取到的模型（只留说话的）、默认模型。新开的对话用默认的，对话页上换的只换那一个对话，新对话发第一句以前
    换的记在这个对话上；改了默认模型，没换过的对话跟着用新的。"""
    used, asked = [], []
    items = [{"id": "glm-5.3", "created": 2}, {"id": "glm-5.3-flashx", "created": 2}, {"id": "glm-4.7", "created": 1},
             {"id": "qwen3.7-plus"}, {"id": "deepseek-v4.1-flash"}, {"id": "deepseek-v4.1-flash-1017"},
             {"id": "text-embedding-v4"}, {"id": "wan2.5-t2v"}, {"id": "qwen3-vl-plus"}]
    monkeypatch.setattr(chat, "ask_model", lambda msgs, tools_, llm: used.append(llm.model) or say("好"))
    c = TestClient(create_app(testdb(tmp_path / "t.db"), static_dir=None, fetch_models=lambda llm: asked.append(llm.key) or items),
                   base_url="http://127.0.0.1:8100")
    m = ok(c.get("/api/chat/models"))
    assert not m["ready"] and m["models"] == [] and asked == []
    ok(c.put("/api/settings/llm", json={"base": "https://llm.example.com/v1", "key": "k.1"}))
    m = ok(c.get("/api/chat/models"))
    # 只留说话的模型，带日期的快照有不带日期的就不另列；同一个系列放一起，新出的在前
    assert m["ready"] and m["default"] is None
    assert m["models"] == ["deepseek-v4.1-flash", "glm-5.3-flashx", "glm-5.3", "glm-4.7", "qwen3.7-plus"]
    ok(c.get("/api/chat/models"))
    assert asked == ["k.1"]  # 一天内取过的不再取

    ok(c.put("/api/settings/llm/model", json={"model": "glm-5.3-flashx"}))
    a = send(c, "工资到了")["chat"]
    assert a["model"] is None and used[-1] == "glm-5.3-flashx"
    # 这个对话换一个：以后这个对话里每句都用它，默认模型不变
    assert ok(c.put(f"/api/chat/{a['id']}/model", json={"model": "deepseek-v4.1-flash"}))["model"] == "deepseek-v4.1-flash"
    send(c, "奖金到了", a["id"])
    assert used[-1] == "deepseek-v4.1-flash" and ok(c.get("/api/chat/models"))["default"] == "glm-5.3-flashx"
    # 新对话用默认的；发第一句以前换的记在这个对话上
    b = send(c, "房租到了")["chat"]
    assert b["model"] is None and used[-1] == "glm-5.3-flashx"
    r = ok(c.post("/api/chat/send", json={"text": "利息到了", "model": "qwen3.7-plus"}))
    assert r["chat"]["model"] == "qwen3.7-plus" and used[-1] == "qwen3.7-plus"
    assert [x["model"] for x in ok(c.get("/api/chat"))["chats"]] == ["qwen3.7-plus", None, "deepseek-v4.1-flash"]
    # 改了默认模型：没换过的对话跟着用新的，换过的不变
    ok(c.put("/api/settings/llm/model", json={"model": "glm-4.7"}))
    send(c, "又到了", b["id"])
    assert used[-1] == "glm-4.7"
    send(c, "又到了", a["id"])
    assert used[-1] == "deepseek-v4.1-flash"
    # 不在取到的模型里的不让挑
    for r in (c.put(f"/api/chat/{a['id']}/model", json={"model": "text-embedding-v4"}),
              c.put("/api/settings/llm/model", json={"model": "text-embedding-v4"}),
              c.post("/api/chat/send", json={"text": "到了", "model": "text-embedding-v4"})):
        assert r.status_code == 422 and "取到的模型里没有 text-embedding-v4" in r.json()["detail"]
    assert c.put("/api/chat/999/model", json={"model": "glm-4.7"}).status_code == 404


def test_model_list_is_fetched_once_a_day(tmp_path):
    """模型列表一天取一次；没取到的留着上次的、写上原因，一小时以后再试；设置页上点「试一下」的马上取。"""
    conn = db.connect(testdb(tmp_path / "t.db"))
    chat.save_llm(conn, base="https://llm.example.com/v1", key="g.key")
    calls = []

    def fetch(llm):
        calls.append(llm.key)
        if len(calls) == 2:
            raise chat.LLMError("连不上接口地址，模型列表没取到")
        return [{"id": "glm-5.3-flashx"}, {"id": f"glm-{len(calls)}"}]

    def shown():
        return chat.model_list(conn)

    t0 = datetime(2026, 10, 28, 9, 0, tzinfo=db.BJ)
    for later in (timedelta(0), timedelta(hours=23)):
        chat.refresh_models(conn, fetch, now=t0 + later)
    assert calls == ["g.key"] and shown()["models"] == ["glm-5.3-flashx", "glm-1"] and shown()["error"] is None
    chat.refresh_models(conn, fetch, now=t0 + timedelta(days=1))
    assert len(calls) == 2 and shown()["models"] == ["glm-5.3-flashx", "glm-1"]
    assert shown()["error"] == "连不上接口地址，模型列表没取到" and shown()["fetched_at"] == t0.isoformat()
    chat.refresh_models(conn, fetch, now=t0 + timedelta(days=1, minutes=30))
    assert len(calls) == 2
    chat.refresh_models(conn, fetch, now=t0 + timedelta(days=1, hours=1))
    assert len(calls) == 3 and shown()["models"] == ["glm-5.3-flashx", "glm-3"] and shown()["error"] is None
    # 设置页上点「试一下」：刚取过也马上取；改了 key，以前取的列表不算了
    chat.refresh_models(conn, fetch, now=t0 + timedelta(days=1, hours=1, minutes=1), force=True)
    assert len(calls) == 4 and shown()["models"] == ["glm-5.3-flashx", "glm-4"]
    chat.save_llm(conn, key="g.key2")
    assert shown()["models"] == [] and shown()["fetched_at"] is None


def test_move_becomes_draft_and_is_saved_only_on_click(setup):
    c, model, ids = setup
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-09-30", "amount": "12345.67"}))
    model.replies.append(tools(call("record_move", on_date="2026-10-20", from_account=ids["cmb"], from_currency="CNY",
                                    from_amount=48250, to_account=ids["cmb"], to_currency="usd", to_amount="7,000")))
    out = send(c, "10 月 20 号招行换了 4 万 8250 成 7000 美元")
    user, bot = out["messages"]
    assert user["role"] == "user" and user["content"].startswith("10 月 20 号")
    [d] = bot["drafts"]
    assert d["kind"] == "move" and d["status"] == "pending" and d["problems"] == []
    row = d["payload"]["row"]
    assert (row["from_amount"], row["to_currency"], row["to_amount"], row["on_date"]) == ("48250", "USD", "7000", "2026-10-20")
    assert out["chat"]["title"] == "10 月 20 号招行换了 4 万 8250 成 7000 美元"[:24] + "…"
    # 还没点「存」：库里没有这条流水
    assert ok(c.get("/api/summary"))["moves"] == []
    # 发给模型的：账户、日历有，余额没有
    prompt = model.sent[0][0]["content"]
    assert f"{ids['cmb']}：招行" in prompt and "（今天）" in prompt and "12345.67" not in prompt and "12,345.67" not in prompt
    saved = ok(c.post(f"/api/chat/drafts/{d['id']}/save", json={}))
    assert saved["status"] == "saved" and saved["saved"][0]["table"] == "moves"
    [m] = ok(c.get("/api/summary"))["moves"]
    assert (m["kind"], m["to_amount"]) == ("exchange", "7000")
    assert c.post(f"/api/chat/drafts/{d['id']}/save", json={}).status_code == 409
    [listed] = ok(c.get("/api/chat"))["chats"]
    assert listed["id"] == out["chat"]["id"]


def test_next_turn_tells_model_what_happened_to_drafts(setup):
    c, model, ids = setup
    model.replies.append(tools(call("record_income", "a1", on_date="2026-10-15", to_account=ids["cmb"], currency="CNY",
                                    amount=21000, income_name="工资")))
    first = send(c, "15 号工资到了 2 万 1")
    cid = first["chat"]["id"]
    ok(c.post(f"/api/chat/drafts/{first['messages'][1]['drafts'][0]['id']}/save", json={}))
    model.replies.append(tools(call("record_income", "a2", on_date="2026-10-16", to_account=ids["cmb"], currency="CNY",
                                    amount=3000, income_name="奖金")))
    second = send(c, "16 号奖金 3000", cid)
    tool_msgs = [m for m in model.sent[1] if m["role"] == "tool"]
    assert [(m["tool_call_id"], "已经记进账本" in m["content"]) for m in tool_msgs] == [("a1", True)]
    assert model.sent[1][-1] == {"role": "user", "content": "16 号奖金 3000"}
    ok(c.post(f"/api/chat/drafts/{second['messages'][1]['drafts'][0]['id']}/drop", json={}))
    model.replies.append(say("好的"))
    send(c, "算了", cid)
    notes = {m["tool_call_id"]: m["content"] for m in model.sent[2] if m["role"] == "tool"}
    assert "已经记进账本" in notes["a1"] and "不要了" in notes["a2"]
    # 收入记成从外面进来、带名目的流水
    [m] = ok(c.get("/api/summary"))["moves"]
    assert (m["kind"], m["income_name"], m["from_account"]) == ("deposit", "工资", None)
    whole = ok(c.get(f"/api/chat/{cid}"))
    assert [x["role"] for x in whole["messages"]] == ["user", "assistant"] * 3
    assert [d["status"] for x in whole["messages"] for d in x["drafts"]] == ["saved", "dropped"]


def test_wrong_account_goes_back_to_model(setup):
    c, model, ids = setup
    model.replies += [tools(call("record_move", on_date="2026-10-20", from_account=ids["cmb"], from_currency="CNY",
                                 from_amount=5000, to_account=999, to_currency="CNY", to_amount=5000)),
                      say("你说的工行这里没有，是转到哪个账户？")]
    out = send(c, "从招行转 5000 到工行")
    bot = out["messages"][1]
    assert bot["content"] == "你说的工行这里没有，是转到哪个账户？" and bot["drafts"] == []
    [note] = [m for m in model.sent[1] if m["role"] == "tool"]
    assert "没有编号 999 的账户" in note["content"]
    # 填错的那次不留在会话里：下一轮发给模型的只有说过的话和最后的回答
    model.replies.append(say("好"))
    send(c, "转到汇丰", out["chat"]["id"])
    assert [m["role"] for m in model.sent[2][1:]] == ["user", "assistant", "user"]


def test_keeps_good_drafts_while_fixing_bad_ones(setup):
    c, model, ids = setup
    income = call("record_income", "g1", on_date="2026-10-15", to_account=ids["cmb"], currency="CNY", amount=21000,
                  income_name="工资")
    model.replies += [tools(income, call("record_move", "b1", on_date="2026-10-16", from_account=ids["cmb"],
                                         from_currency="CNY", to_account=ids["hsbc"], to_currency="HKD", to_amount=10000)),
                      # 模型把好的那张又填了一遍，加上改好的
                      tools(income, call("record_move", "b2", on_date="2026-10-16", from_account=ids["cmb"],
                                         from_currency="CNY", from_amount=9150, to_account=ids["hsbc"],
                                         to_currency="HKD", to_amount=10000))]
    out = send(c, "工资 2 万 1 到了，第二天换了 1 万港币汇到汇丰")
    drafts = out["messages"][1]["drafts"]
    assert [d["kind"] for d in drafts] == ["income", "move"] and all(not d["problems"] for d in drafts)
    notes = {m["tool_call_id"]: m["content"] for m in model.sent[1] if m["role"] == "tool"}
    assert "不用再填" in notes["g1"] and "没说付出多少" in notes["b1"]


def test_gives_up_after_retries_and_page_can_fix_it(setup):
    c, model, ids = setup
    bad = tools(call("record_move", on_date="2026-10-16", from_account=ids["cmb"], from_currency="CNY",
                     to_account=ids["hsbc"], to_currency="HKD", to_amount=10000))
    model.replies += [bad, bad, bad]
    [d] = send(c, "换了 1 万港币汇到汇丰")["messages"][1]["drafts"]
    assert d["problems"] == ["没说付出多少"]
    assert len(model.sent) == chat.RETRIES + 1
    assert c.post(f"/api/chat/drafts/{d['id']}/save", json={}).status_code == 422
    fixed = {**d["payload"]["row"], "from_amount": "9150"}
    saved = ok(c.post(f"/api/chat/drafts/{d['id']}/save", json={"payload": {"row": fixed}}))
    assert saved["status"] == "saved" and saved["edited"] and saved["problems"] == []
    [m] = ok(c.get("/api/summary"))["moves"]
    assert (m["kind"], m["from_amount"], m["in_transit"]) == ("remit", "9150", True)


def test_balances_save_together_or_not_at_all(setup):
    c, model, ids = setup
    model.replies.append(tools(call("fill_balances", on_date="2026-09-30", items=[
        {"account": ids["cmb"], "currency": "CNY", "amount": 61200}, {"account": ids["hsbc"], "currency": "HKD", "amount": 8800}])))
    first = send(c, "9 月底：招行 6 万 1200，汇丰 8800 港币")
    [d] = first["messages"][1]["drafts"]
    assert [(r["account_id"], r["amount"]) for r in d["payload"]["rows"]] == [(ids["cmb"], "61200"), (ids["hsbc"], "8800")]
    ok(c.post(f"/api/chat/drafts/{d['id']}/save", json={}))
    model.replies.append(tools(call("fill_balances", on_date="2026-10-31", items=[
        {"account": ids["cmb"], "currency": "CNY", "amount": 60000}, {"account": ids["hsbc"], "currency": "HKD", "amount": 9000}])))
    [d2] = send(c, "10 月底：招行 6 万，汇丰 9000 港币", first["chat"]["id"])["messages"][1]["drafts"]
    # 第二行的币种不对：两行都不存，草稿还在等着改
    bad = {"rows": [d2["payload"]["rows"][0], {**d2["payload"]["rows"][1], "currency": "港"}]}
    assert c.post(f"/api/chat/drafts/{d2['id']}/save", json={"payload": bad}).status_code == 422
    s = ok(c.get("/api/summary"))
    cmb = next(a for a in s["accounts"] if a["id"] == ids["cmb"])
    assert [b["on_date"] for b in cmb["balances"]] == ["2026-09-30"]
    msgs = ok(c.get(f"/api/chat/{first['chat']['id']}"))["messages"]
    assert [d["status"] for m in msgs for d in m["drafts"]] == ["saved", "pending"]


def test_balances_refuses_auto_synced_account(setup):
    c, model, ids = setup
    s = ok(c.get("/api/summary"))
    polaris = next(a for a in s["accounts"] if a["method"] == "polaris")
    model.replies += [tools(call("fill_balances", on_date="2026-09-30",
                                 items=[{"account": polaris["id"], "currency": "USD", "amount": 50000}]))] * 3
    [d] = send(c, "嘉信 5 万美元")["messages"][1]["drafts"]
    assert any("交易日志" in p for p in d["problems"])


def make_data(tmp_path):
    conn = db.connect(testdb(tmp_path / "b.db"))
    a = add(conn, "accounts", name="富途", region="hk", kind="broker", method="holdings")
    fund = add(conn, "accounts", name="基金", region="cn", kind="fund", method="balance")
    bank = add(conn, "accounts", name="工资卡", region="cn", kind="bank", method="balance")
    shut = add(conn, "accounts", name="旧卡", region="cn", kind="bank", method="balance", closed_on="2026-01-01")
    add(conn, "positions", account_id=a["id"], on_date="2026-05-06", symbol="0700.HK", quantity="200")
    loan = add(conn, "loans", name="装修贷", currency="CNY", principal="50000", annual_rate_pct="4.8", months=6,
               first_due="2026-03-10", method="annuity")
    for k in (1, 2, 3):
        p = calc.loan_schedule(loan, [], date(2026, 6, 1))["periods"][k - 1]
        add(conn, "loan_payments", loan_id=loan["id"], period=k, paid_on=p["due"].isoformat(), amount=str(p["payment"]),
            kind="scheduled")
    monthly_plan = add(conn, "dca_plans", account_id=fund["id"], name="某指数基金", amount="800", currency="CNY",
                       from_account=bank["id"], freq="monthly", day=8, start_on="2026-08-01")
    daily_plan = add(conn, "dca_plans", account_id=fund["id"], name="某债券基金", amount="50", currency="CNY",
                     from_account=bank["id"], freq="daily", start_on="2026-10-01")
    return conn, {"futu": a["id"], "fund": fund["id"], "bank": bank["id"], "shut": shut["id"], "loan": loan["id"],
                  "monthly": monthly_plan["id"], "daily": daily_plan["id"]}


def draft(conn, today, name, **args):
    return chat.build(db.load_all(conn), today, call(name, **args), to_row)


def test_pay_loan_defaults_to_first_unconfirmed_period(tmp_path):
    conn, ids = make_data(tmp_path)
    today = date(2026, 6, 12)
    d = draft(conn, today, "pay_loan", loan=ids["loan"])
    assert d["problems"] == [] and d["payload"]["period"] == 4 and d["payload"]["paid_on"] == "2026-06-10"
    assert d["info"]["due"] == "2026-06-10" and d["payload"]["amount"] == d["info"]["planned"]
    assert draft(conn, today, "pay_loan", loan=ids["loan"], period=2)["problems"] == ["装修贷第 2 期已经确认过了"]
    assert draft(conn, today, "pay_loan", loan=ids["loan"], period=9)["problems"] == ["装修贷没有第 9 期"]
    from tradeledger.server import _save_draft
    [ref] = _save_draft(conn, "pay_loan", d["payload"])
    assert db.get(conn, "loan_payments", ref["id"])["period"] == 4


def test_pay_loan_early_counts_today_not_the_due_date(tmp_path):
    """还没到应还日就还了：没说哪天的按今天；说的日子还没到的退回去，提前还款也一样。"""
    conn, ids = make_data(tmp_path)
    today = date(2026, 6, 3)  # 第 4 期应还 06-10
    assert draft(conn, today, "pay_loan", loan=ids["loan"])["payload"]["paid_on"] == "2026-06-03"
    assert draft(conn, today, "pay_loan", loan=ids["loan"], paid_on="2026-06-01")["payload"]["paid_on"] == "2026-06-01"
    assert draft(conn, today, "pay_loan", loan=ids["loan"], paid_on="2026-06-10")["problems"] == [
        "还款日 2026-06-10 还没到：还款记真正还的那天，还了再记"]
    assert draft(conn, today, "prepay_loan", loan=ids["loan"], amount=1000, paid_on="2026-06-04")["problems"] == [
        "日期 2026-06-04 还没到：还款记真正还的那天，还了再记"]


def test_named_loan_or_plan_must_match_what_was_said(tmp_path):
    """话里点了名的贷款、定投计划，模型填成了另一个（「车贷还了」，它填成别的贷款）：写成问题退回去，让它改或者问。"""
    conn, ids = make_data(tmp_path)
    add(conn, "loans", name="车贷", currency="CNY", principal="36000", annual_rate_pct="3.3", months=12,
        first_due="2026-02-18", method="annuity")
    data = db.load_all(conn)
    pay = call("pay_loan", loan=ids["loan"])
    today = date(2026, 6, 12)
    assert chat.build(data, today, pay, to_row, said="车贷这个月还了")["problems"] == ["用户说的是车贷，填成了装修贷"]
    assert chat.build(data, today, pay, to_row, said="装修贷这个月还了")["problems"] == []
    assert chat.build(data, today, pay, to_row, said="这个月的贷款还了")["problems"] == []
    d = chat.build(data, date(2026, 10, 26), call("confirm_dca", plan=ids["monthly"]), to_row, said="某债券基金扣了")
    assert d["problems"][0] == "用户说的是某债券基金，填成了某指数基金"


def test_dca_confirm_and_skip(tmp_path):
    conn, ids = make_data(tmp_path)
    today = date(2026, 10, 26)
    d = draft(conn, today, "confirm_dca", plan=ids["monthly"])
    assert d["problems"] == [] and d["payload"] == {"plan_id": ids["monthly"], "due": "2026-10-08", "amount": "800"}
    assert draft(conn, today, "confirm_dca", plan=ids["monthly"], due="2026-10-09")["problems"] == ["2026-10-09 不是某指数基金扣款的日子"]
    assert "自动记" in draft(conn, today, "confirm_dca", plan=ids["daily"])["problems"][0]
    from tradeledger.server import _save_draft
    _save_draft(conn, "dca", d["payload"])
    assert draft(conn, today, "confirm_dca", plan=ids["monthly"])["payload"]["due"] == "2026-09-08"
    s = draft(conn, today, "skip_dca", plan=ids["daily"], day="2026-10-23")
    assert s["problems"] == [] and s["payload"] == {"plan_id": ids["daily"], "due": "2026-10-23"}
    assert "本来就不扣" in draft(conn, today, "skip_dca", plan=ids["daily"], day="2026-10-24")["problems"][0]  # 周六


def test_move_with_one_side_fills_the_other(tmp_path):
    conn, ids = make_data(tmp_path)
    today = date(2026, 10, 26)
    cash = draft(conn, today, "record_move", on_date="2026-10-26", from_account=ids["bank"], from_currency="CNY", from_amount=2000)
    assert cash["problems"] == [] and (cash["payload"]["row"]["to_currency"], cash["payload"]["row"]["to_amount"]) == ("CNY", "2000")
    same = draft(conn, today, "record_move", from_account=ids["bank"], from_currency="CNY", from_amount=500,
                 to_account=ids["fund"], to_currency="CNY")
    assert same["problems"] == [] and same["payload"]["row"]["to_amount"] == "500"
    # 换汇两种货币不一样：到账多少还是要说
    fx = draft(conn, today, "record_move", from_account=ids["bank"], from_currency="CNY", from_amount=7000,
               to_account=ids["bank"], to_currency="USD")
    assert fx["problems"] == ["没说到账多少"]


def test_positions_change_adds_to_what_is_held(tmp_path):
    conn, ids = make_data(tmp_path)
    today = date(2026, 10, 26)
    d = draft(conn, today, "set_positions", account=ids["futu"], on_date="2026-10-20",
              items=[{"symbol": "00700.hk", "change": 100}, {"symbol": "AAPL", "quantity": 15, "avg_cost": "180.5"}])
    assert d["problems"] == []
    assert [(r["symbol"], r["quantity"], r["avg_cost"]) for r in d["payload"]["rows"]] == [
        ("0700.HK", "300", None), ("AAPL", "15", "180.5")]
    assert d["info"]["before"] == {"0700.HK": "200", "AAPL": None}
    oversold = draft(conn, today, "set_positions", account=ids["futu"], on_date="2026-10-20",
                     items=[{"symbol": "0700.HK", "change": -300}])
    assert oversold["problems"] == ["0700.HK卖得比有的还多（原来 200 股）"]
    # 记法不分了（10-28）：银行里也能有股票；只有净值从交易日志算的那条不记
    assert draft(conn, today, "set_positions", account=ids["bank"], on_date="2026-10-20",
                 items=[{"symbol": "AAPL", "quantity": 1}])["problems"] == []
    sync = db.polaris_account(conn)["id"]
    assert "交易日志" in draft(conn, today, "set_positions", account=sync, on_date="2026-10-20",
                              items=[{"symbol": "AAPL", "quantity": 1}])["problems"][0]


def test_trade_draft(tmp_path):
    """买了、卖了：代码写五位的也认；没说金额的按之前最近一天的收盘价估，卡片上写是估的；卖的不能比有的多；
    存了以后股数、现金一起变。"""
    conn, ids = make_data(tmp_path)
    today = date(2026, 10, 26)
    price(conn, "2026-10-23", "0700.HK", "HKD", "380")
    d = draft(conn, today, "record_trade", account=ids["futu"], side="buy", symbol="00700.HK", quantity=100,
              amount="38,150", currency="港币")
    assert d["problems"] == [] and d["kind"] == "trade"
    assert {k: d["payload"]["row"][k] for k in ("symbol", "side", "quantity", "amount", "currency", "on_date")} == {
        "symbol": "0700.HK", "side": "buy", "quantity": "100", "amount": "38150", "currency": "HKD", "on_date": "2026-10-26"}
    assert d["info"] == {"held": "200"}
    guess = draft(conn, today, "record_trade", account=ids["bank"], side="buy", symbol="0700.HK", quantity=10)
    assert guess["problems"] == [] and guess["payload"]["row"]["amount"] == "3800"
    assert guess["info"]["estimate"] == {"date": "2026-10-23", "close": "380"}
    assert draft(conn, today, "record_trade", account=ids["bank"], side="buy", symbol="AAPL", quantity=1)["problems"] == [
        "没说花了多少钱"]
    assert draft(conn, today, "record_trade", account=ids["futu"], side="sell", symbol="0700.HK", quantity=300,
                 amount=1)["problems"] == ["0700.HK卖得比有的还多（那天有 200 股）"]


def test_trade_draft_saves_like_the_dialog(setup):
    c, model, ids = setup
    model.replies.append(tools(call("record_trade", account=ids["hsbc"], side="buy", symbol="0005.hk", quantity=400,
                                    amount=25230, currency="HKD", on_date="2026-10-20")))
    out = send(c, "汇丰买了 400 股 0005.HK，一共 25230 港币")
    [d] = out["messages"][-1]["drafts"]
    saved = ok(c.post(f"/api/chat/drafts/{d['id']}/save", json={}))
    assert saved["status"] == "saved" and saved["saved"][0]["table"] == "trades"
    s = ok(c.get("/api/summary"))
    hsbc = next(a for a in s["accounts"] if a["id"] == ids["hsbc"])
    assert hsbc["has_holdings"] and hsbc["trades"][0]["symbol"] == "0005.HK"
    assert {r["currency"]: r["cash"] for r in hsbc["rows"]}["HKD"] == -25230  # 没填过余额：现金按流水和买卖算


def test_context_has_what_the_model_needs_and_no_amounts(tmp_path):
    conn, ids = make_data(tmp_path)
    add(conn, "balances", account_id=ids["bank"], currency="CNY", on_date="2026-10-01", amount="98765.43")
    text = chat.context(db.load_all(conn), date(2026, 6, 12))
    assert "2026-06-12 周五（今天）" in text and "2026-05-01 周五" in text and "2026-06-19 周五" in text
    assert f"{ids['futu']}：富途" in text and "0700.HK" in text
    assert "旧卡" not in text  # 关掉的不给
    assert "第 4 期 2026-06-10 应还" in text and "第 5 期 2026-07-10 应还" in text
    assert "已经还清" not in text
    # 每一期都确认过的只给名字，问到时能说已经还清了
    for k in (4, 5, 6):
        p = calc.loan_schedule(db.get(conn, "loans", ids["loan"]), db.rows(conn, "SELECT * FROM loan_payments"),
                               date(2026, 12, 1))["periods"][k - 1]
        add(conn, "loan_payments", loan_id=ids["loan"], period=k, paid_on=p["due"].isoformat(), amount=str(p["payment"]),
            kind="scheduled")
    later = chat.context(db.load_all(conn), date(2026, 12, 1))
    assert "已经还清、每一期都确认过的贷款（不用再记还款）：装修贷" in later and "第 7 期" not in later
    assert "某指数基金" in text and "每月 8 号" in text and "某债券基金" in text
    assert "98765" not in text and "98,765" not in text


def test_refuses_card_numbers_without_asking_model(setup):
    c, model, ids = setup
    r = c.post("/api/chat/send", json={"text": "从招行转 3000 到 6222 0212 3456 7890 这张卡"})
    assert r.status_code == 422 and "卡号" in r.json()["detail"]
    assert model.sent == [] and ok(c.get("/api/chat"))["chats"] == []
    # 两个金额中间隔个空格不算
    model.replies.append(say("好"))
    send(c, "余额 100000 200000")


def test_model_error_saves_nothing(setup):
    c, model, ids = setup
    model.replies.append(chat.LLMError("连不上智谱，看看有没有联网"))
    r = c.post("/api/chat/send", json={"text": "工资到了 2 万 1"})
    assert r.status_code == 502 and r.json()["detail"] == "连不上智谱，看看有没有联网"
    assert ok(c.get("/api/chat"))["chats"] == []
    model.replies.append({"role": "assistant", "content": "", "tool_calls": []})
    assert c.post("/api/chat/send", json={"text": "嗯"}).status_code == 502


def test_rename_and_delete_chat_keeps_saved_records(setup):
    c, model, ids = setup
    model.replies.append(tools(call("record_income", on_date="2026-10-15", to_account=ids["cmb"], currency="CNY",
                                    amount=21000, income_name="工资")))
    out = send(c, "工资到了")
    cid = out["chat"]["id"]
    ok(c.post(f"/api/chat/drafts/{out['messages'][1]['drafts'][0]['id']}/save", json={}))
    assert ok(c.put(f"/api/chat/{cid}", json={"title": "十月的工资"}))["title"] == "十月的工资"
    ok(c.delete(f"/api/chat/{cid}", headers={"content-type": "application/json"}))
    assert c.get(f"/api/chat/{cid}").status_code == 404
    assert ok(c.get("/api/chat"))["chats"] == []
    assert len(ok(c.get("/api/summary"))["moves"]) == 1
    # 修改记录里只有存进账本的那条流水，对话不记
    assert {x["tbl"] for x in ok(c.get("/api/changes"))} == {"accounts", "moves"}


def test_tools_are_well_formed():
    for t in chat.TOOLS:
        f = t["function"]
        assert set(f["parameters"]["required"]) <= set(f["parameters"]["properties"]), f["name"]
        assert f["name"] in chat.BUILDERS


def mock(handler):
    return httpx.MockTransport(handler)


GLM = chat.LLM("glm-5.3-flashx", "k.1", "https://open.bigmodel.cn/api/paas/v4")
QIANWEN = chat.LLM("qwen3.7-plus", "k.2", "https://maas.qianwenaiapi.com/compatible-mode/v1")
OTHER = chat.LLM("deepseek-v4.1-flash", "k.3", "https://llm.example.com/v1")


def test_vision_model_is_picked_on_settings_page(tmp_path):
    """看图的模型（飞书上发的截图，方案第 26 节）：下拉里先列看着像能看图的（vl、4.6v、ocr……，画图、做视频的不要），说话的也能挑；
    没挑的用默认模型看。"""
    items = [{"id": "glm-5.3-flashx"}, {"id": "glm-4.6v"}, {"id": "glm-5v-turbo"}, {"id": "qwen3.7-plus"}, {"id": "qwen3-vl-plus"},
             {"id": "qwen-vl-ocr"}, {"id": "qwen-vl-ocr-2025-11-20"}, {"id": "wan2.5-i2v-preview"}, {"id": "qwen-image-plus"},
             {"id": "text-embedding-v4"}, {"id": "qwen3-omni-flash"}]
    app = create_app(testdb(tmp_path / "t.db"), static_dir=None, fetch_models=lambda llm: items)
    c = TestClient(app, base_url="http://127.0.0.1:8100")
    ok(c.put("/api/settings/llm", json={"base": "https://llm.example.com/v1", "key": "k.1"}))
    llm = ok(c.post("/api/settings/llm/check", json={}))["llm"]
    assert llm["see"] == ["glm-5v-turbo", "glm-4.6v", "qwen3-vl-plus", "qwen-vl-ocr"] and llm["vision"] is None
    assert "qwen3-vl-plus" not in llm["models"]
    ok(c.put("/api/settings/llm/model", json={"model": "glm-5.3-flashx"}))
    with app.state.feishu.open_conn() as conn:
        assert chat.seeing(conn).model == "glm-5.3-flashx" and chat.seeing(conn).reasoning is None
    assert ok(c.put("/api/settings/llm/vision", json={"model": "qwen3-vl-plus"}))["llm"]["vision"] == "qwen3-vl-plus"
    assert ok(c.put("/api/settings/llm/vision", json={"model": "qwen3.7-plus"}))["llm"]["vision"] == "qwen3.7-plus"  # 说话的也行
    with app.state.feishu.open_conn() as conn:
        assert chat.seeing(conn).model == "qwen3.7-plus" and chat.chosen(conn).model == "glm-5.3-flashx"
    r = c.put("/api/settings/llm/vision", json={"model": "wan2.5-i2v-preview"})
    assert r.status_code == 422 and "取到的模型里没有" in r.json()["detail"]
    assert ok(c.put("/api/settings/llm/vision", json={"model": None}))["llm"]["vision"] is None


def test_pictures_are_copied_into_words():
    """截图交给看图的模型：照 OpenAI 的写法，图写成 data: 地址；抄出来的像卡号的只留后四位；看不了图的（400）说去挑看图的模型。"""
    seen = {}

    def answer(req):
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "content": "11-26 招行 卡号 6222 0000 1111 2222 支出 ¥68,000.00 换汇\n身份证 11010519900101123X"}}]})

    png = b"\x89PNG\r\n\x1a\n" + b"0" * 10
    got = chat.read_images([(png, "image/png"), (b"\xff\xd8\xff" + b"1" * 5, "image/jpeg")], QIANWEN, transport=mock(answer))
    assert got == "11-26 招行 卡号 尾号 2222 支出 ¥68,000.00 换汇\n身份证 尾号 123X"
    body = seen["body"]
    assert seen["url"] == QIANWEN.base + "/chat/completions" and body["model"] == "qwen3.7-plus" and "tools" not in body
    system, user = body["messages"]
    assert system["role"] == "system" and "只写后四位" in system["content"]
    assert [p["type"] for p in user["content"]] == ["image_url", "image_url", "text"]
    assert user["content"][0]["image_url"]["url"] == "data:image/png;base64,iVBORw0KGgowMDAwMDAwMDAw"
    assert user["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    with pytest.raises(chat.LLMError, match="glm-5.3-flashx 好像看不了图.*挑一个看图的模型"):
        chat.read_images([(png, "image/png")], GLM, transport=mock(lambda r: httpx.Response(
            400, json={"error": {"message": "model does not support image input"}})))
    with pytest.raises(chat.LLMError, match="key 不对"):
        chat.read_images([(png, "image/png")], GLM, transport=mock(lambda r: httpx.Response(401, json={})))
    with pytest.raises(chat.LLMError, match="什么都没认出来"):
        chat.read_images([(png, "image/png")], GLM, transport=mock(lambda r: httpx.Response(
            200, json={"choices": [{"finish_reason": "stop", "message": {"content": " "}}]})))


def test_model_request_and_errors():
    seen = {}

    def answer(req):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": "", "tool_calls": [call("record_income")]}}]})

    m = chat.ask_model([{"role": "user", "content": "工资到了"}], chat.TOOLS, GLM, transport=mock(answer))
    assert m["tool_calls"][0]["function"]["name"] == "record_income"
    assert seen["url"] == "https://open.bigmodel.cn/api/paas/v4/chat/completions" and seen["auth"] == "Bearer k.1"
    body = seen["body"]
    assert body["model"] == "glm-5.3-flashx" and body["tool_choice"] == "auto" and len(body["tools"]) == len(chat.TOOLS)
    # 不管接的是哪家都只照 OpenAI 的写法发，不带哪家自己的思考开关
    for llm in (GLM, QIANWEN, OTHER):
        chat.ask_model([], [], llm, transport=mock(answer))
        assert seen["url"] == llm.base + "/chat/completions" and seen["body"]["model"] == llm.model
        assert set(seen["body"]) == {"model", "messages", "tools", "tool_choice", "max_tokens"}
        assert seen["body"]["max_tokens"] == 8192
    # 设置页上挑了少想、多想的带上 OpenAI 的 reasoning_effort
    chat.ask_model([], [], chat.LLM("glm-5.3-flashx", "k.1", GLM.base, "low"), transport=mock(answer))
    assert seen["body"]["reasoning_effort"] == "low"
    # 模型不认（回 400 说到它）：去掉再发一次，按模型自己的来；别的 400 不重发
    bodies = []

    def picky(req):
        bodies.append(json.loads(req.content))
        if "reasoning_effort" in bodies[-1]:
            return httpx.Response(400, json={"error": {"code": "unsupported_parameter",
                                                       "message": "Unsupported parameter: 'reasoning_effort'"}})
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": "好"}}]})
    assert chat.ask_model([], [], chat.LLM("gpt-4.1", "k", OTHER.base, "high"), transport=mock(picky))["content"] == "好"
    assert [b.get("reasoning_effort") for b in bodies] == ["high", None]
    bodies.clear()
    with pytest.raises(chat.LLMError):
        chat.ask_model([], [], OTHER, transport=mock(lambda r: bodies.append(1) or httpx.Response(
            400, json={"error": {"message": "reasoning 不对"}})))
    assert len(bodies) == 1

    def fails(status, code=None, finish=None, llm=OTHER, message="x"):
        def h(req):
            if finish:
                return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {"content": "…"}}]})
            return httpx.Response(status, json={"error": {"code": code, "message": message}})
        with pytest.raises(chat.LLMError) as e:
            chat.ask_model([], [], llm, transport=mock(h))
        return str(e.value)

    # 出错的说法只认 OpenAI 的状态码和 code，别的带上那边回的原话
    assert fails(401, "1000") == "模型的 key 不对或者过期了，在「设置」页签重新填一个"
    assert fails(400, "invalid_api_key") == "模型的 key 不对或者过期了，在「设置」页签重新填一个"
    assert fails(404, "model_not_found") == "接口里没有 deepseek-v4.1-flash 这个模型（或者还没开通），换一个试试"
    assert "额度用完了" in fails(429, "insufficient_quota")
    assert fails(429, "1113", message="您的账户已欠费") == "模型那边太忙或者到了用量上限，等一会儿再发：您的账户已欠费"
    assert fails(400, "1211", message="模型不存在") == "模型出错了（400，1211）：模型不存在"
    assert fails(500, "internal_error") == "模型出错了（500，internal_error）：x"
    assert "不处理的内容" in fails(200, finish="content_filter")
    assert "没说完" in fails(200, finish="length")
    assert "没好好说完（sensitive）" in fails(200, finish="sensitive")

    def down(req):
        raise httpx.ConnectError("no network")
    with pytest.raises(chat.LLMError, match="连不上模型的接口地址"):
        chat.ask_model([], [], OTHER, transport=mock(down))

    # 模型列表：GET {接口地址}/models，OpenAI 那样的列表
    def models(req):
        seen.update(url=str(req.url), auth=req.headers["authorization"])
        return httpx.Response(200, json={"object": "list", "data": [{"id": "glm-5.3-flashx", "created": 1, "owned_by": "z-ai"}]})
    assert chat.fetch_models(GLM, transport=mock(models)) == [{"id": "glm-5.3-flashx", "created": 1, "owned_by": "z-ai"}]
    assert seen["url"] == "https://open.bigmodel.cn/api/paas/v4/models" and seen["auth"] == "Bearer k.1"
    chat.fetch_models(OTHER, transport=mock(models))
    assert seen["url"] == "https://llm.example.com/v1/models" and seen["auth"] == "Bearer k.3"
    with pytest.raises(chat.LLMError, match="key 不对"):
        chat.fetch_models(OTHER, transport=mock(lambda r: httpx.Response(401, json={})))
    with pytest.raises(chat.LLMError, match="模型列表没取到（503）"):
        chat.fetch_models(OTHER, transport=mock(lambda r: httpx.Response(503, text="busy")))
    with pytest.raises(chat.LLMError, match="连不上接口地址"):
        chat.fetch_models(OTHER, transport=mock(down))


def test_relative_dates_resolve_against_today(setup):
    c, model, ids = setup
    today = calc.today_bj()
    model.replies.append(tools(call("record_income", to_account=ids["cmb"], currency="CNY", amount=100, income_name="其他")))
    [d] = send(c, "今天进了 100")["messages"][1]["drafts"]
    assert d["payload"]["row"]["on_date"] == today.isoformat()
    model.replies.append(tools(call("record_income", on_date=(today - timedelta(days=1)).strftime("%m-%d"),
                                    to_account=ids["cmb"], currency="人民币", amount="1.2万", income_name="奖金")))
    [d] = send(c, "昨天奖金 1.2 万")["messages"][1]["drafts"]
    row = d["payload"]["row"]
    assert (row["on_date"], row["to_currency"], row["to_amount"]) == ((today - timedelta(days=1)).isoformat(), "CNY", "12000")


# ---------- 汇款到了、改和撤销刚才那张、定投和账户的变化、全部还清、问数（10-28 加的） ----------

def first_draft(out):
    return out["messages"][1]["drafts"][0]


def save(c, d, payload=None):
    return ok(c.post(f"/api/chat/drafts/{d['id']}/save", json={} if payload is None else {"payload": payload}))


def drafts_in(c, chat_id):
    return {d["id"]: d for m in ok(c.get(f"/api/chat/{chat_id}"))["messages"] for d in m["drafts"]}


def notes(sent):
    return {m["tool_call_id"]: m["content"] for m in sent if m["role"] == "tool"}


def test_arrived_remittance_is_found_without_telling_the_model_which(setup):
    """汇款到了：模型看不到在路上的有哪几笔，按用户说的找；几笔都像的只告诉它有几笔，让它问；
    找到了补上到账日期、实际到账的金额、收款行另外扣的。"""
    c, model, ids = setup
    a = ok(c.post("/api/moves", json={"on_date": "2026-10-20", "from_account": ids["cmb"], "from_currency": "CNY",
                                      "from_amount": "20000", "to_account": ids["hsbc"], "to_currency": "HKD",
                                      "to_amount": "21600"}))
    ok(c.post("/api/moves", json={"on_date": "2026-10-22", "from_account": ids["cmb"], "from_currency": "CNY",
                                  "from_amount": "8000", "to_account": ids["hsbc"], "to_currency": "HKD", "to_amount": "8640"}))
    model.replies += [tools(call("mark_arrived", "r1", from_account=ids["cmb"], to_account=ids["hsbc"])),
                      say("是哪天汇的那一笔？")]
    out = send(c, "招行汇汇丰的钱到了")
    assert out["messages"][1]["drafts"] == [] and out["messages"][1]["content"] == "是哪天汇的那一笔？"
    note = notes(model.sent[1])["r1"]
    assert "2 笔都对得上" in note and "20000" not in note and "21600" not in note
    model.replies.append(tools(call("mark_arrived", sent_on="2026-10-20", arrived_on="2026-10-23", to_amount=21580, fee=50)))
    d = first_draft(send(c, "20 号那笔，23 号到的，到账 21580，收款行扣了 50", out["chat"]["id"]))
    assert d["kind"] == "arrive" and d["problems"] == []
    assert d["payload"] == {"move_id": a["id"], "version": a["version"], "arrived_on": "2026-10-23", "to_amount": "21580",
                            "fees": [{"kind": "收款行", "currency": "HKD", "amount": "50"}]}
    assert (d["info"]["from_amount"], d["info"]["to_amount"]) == ("20000", "21600")
    save(c, d)
    m = next(m for m in ok(c.get("/api/summary"))["moves"] if m["id"] == a["id"])
    assert (m["arrived_on"], m["to_amount"], m["in_transit"]) == ("2026-10-23", "21580", False)
    assert [(f["kind"], f["amount"]) for f in m["fees"]] == [("收款行", 50)]
    # 剩下的那笔：只说了「到了」也找得到；都到了以后再说，告诉模型没有在路上的
    model.replies.append(tools(call("mark_arrived")))
    save(c, first_draft(send(c, "另一笔也到了", out["chat"]["id"])))
    model.replies += [tools(call("mark_arrived", "r3")), say("在路上的都到了")]
    send(c, "到了", out["chat"]["id"])
    assert "没有在路上的汇款" in notes(model.sent[-1])["r3"]


def test_fixing_a_draft_changes_the_record_instead_of_adding_one(setup):
    """说「刚才那笔不对」：模型照改过的再填一张、写上改的是哪张；存的时候把那张记的撤掉、记这张，账本里还是一条。
    那张还没存的，存这张时那张算不要了。下一轮告诉模型每张的编号、后来改成了哪张。"""
    c, model, ids = setup
    model.replies.append(tools(call("record_income", "i1", on_date="2026-10-15", to_account=ids["cmb"], currency="CNY",
                                    amount=21000, income_name="工资")))
    first = send(c, "15 号工资到了 2 万 1")
    cid, old = first["chat"]["id"], first_draft(first)
    save(c, old)
    model.replies.append(tools(call("record_income", "i2", on_date="2026-10-15", to_account=ids["cmb"], currency="CNY",
                                    amount=22000, income_name="工资", replaces=old["id"])))
    new = first_draft(send(c, "不对，是 2 万 2", cid))
    assert notes(model.sent[1]) == {"i1": f"草稿 {old['id']}：用户点了「存」，已经记进账本"}
    assert new["payload"]["replaces"] == old["id"] and new["problems"] == []
    saved = save(c, new)
    assert [r["op"] for r in saved["saved"]] == ["insert"]  # 只记这张自己写的，撤掉那张的不算
    [m] = ok(c.get("/api/summary"))["moves"]
    assert m["to_amount"] == "22000"
    assert drafts_in(c, cid)[old["id"]]["replaced_by"] == new["id"]
    model.replies.append(tools(call("record_income", "i3", on_date="2026-10-20", to_account=ids["cmb"], currency="CNY",
                                    amount=5000, income_name="奖金")))
    pending = first_draft(send(c, "20 号奖金 5000", cid))
    model.replies.append(tools(call("record_income", "i4", on_date="2026-10-20", to_account=ids["cmb"], currency="CNY",
                                    amount=6000, income_name="奖金", replaces=pending["id"])))
    fixed = first_draft(send(c, "是 6000", cid))
    save(c, fixed)
    gone = drafts_in(c, cid)[pending["id"]]
    assert (gone["status"], gone["replaced_by"]) == ("dropped", fixed["id"])
    assert sorted(m["to_amount"] for m in ok(c.get("/api/summary"))["moves"]) == ["22000", "6000"]
    model.replies.append(say("好"))
    send(c, "好了", cid)
    told = notes(model.sent[-1])
    assert told["i1"] == f"草稿 {old['id']}：存过，后来改成了草稿 {new['id']}"
    assert told["i3"] == f"草稿 {pending['id']}：没存，换成了草稿 {fixed['id']}"
    # 改的不是这个会话里的：退回去
    model.replies += [tools(call("record_income", "i5", on_date="2026-10-20", to_account=ids["cmb"], currency="CNY",
                                 amount=6000, income_name="奖金", replaces=9999)), say("找不到那一张")]
    send(c, "改一下", cid)
    assert "这个会话里没有草稿 9999" in notes(model.sent[-1])["i5"]


def test_fixing_a_loan_payment_keeps_the_same_period(setup):
    """改刚存的还款：按那张存以前的账本查，同一期不算「已经确认过了」，存的时候那一期换成新的金额。"""
    c, model, ids = setup
    loan = ok(c.post("/api/loans", json={"name": "装修贷", "currency": "CNY", "principal": "48000", "annual_rate_pct": "3.7",
                                         "months": 12, "first_due": "2026-03-12", "method": "annuity",
                                         "account_id": ids["cmb"]}))
    model.replies.append(tools(call("pay_loan", "p1", loan=loan["id"])))
    first = send(c, "装修贷这一期还了")
    old = first_draft(first)
    save(c, old)
    model.replies.append(tools(call("pay_loan", "p2", loan=loan["id"], period=old["payload"]["period"], amount=4100,
                                    replaces=old["id"])))
    new = first_draft(send(c, "实际扣了 4100", first["chat"]["id"]))
    assert new["problems"] == [] and new["payload"]["period"] == old["payload"]["period"]
    save(c, new)
    [view] = ok(c.get("/api/summary"))["loans"]
    paid = [p for p in view["schedule"] if p["confirmed"]]
    assert [(p["period"], p["paid"]) for p in paid] == [(old["payload"]["period"], 4100)]


def test_undo_saved_draft(setup, tmp_path):
    """撤销刚存的：记进账本的那几条按修改记录倒回去；撤销过的再撤告诉模型；存了以后在页面上又改过的撤销不了；
    以前存的（只记了是哪张表的哪一条）也撤得了。"""
    c, model, ids = setup
    withdraw = dict(on_date="2026-10-21", from_account=ids["cmb"], from_currency="CNY", to_currency="CNY")
    model.replies.append(tools(call("record_move", "m1", **withdraw, from_amount=3000, to_amount=3000)))
    first = send(c, "21 号招行取了 3000 现金")
    cid, old = first["chat"]["id"], first_draft(first)
    save(c, old)
    model.replies.append(tools(call("undo_saved", "u1", draft=old["id"])))
    u = first_draft(send(c, "撤销刚才那笔", cid))
    assert (u["kind"], u["payload"], u["problems"]) == ("undo", {"draft_id": old["id"]}, [])
    save(c, u)
    assert ok(c.get("/api/summary"))["moves"] == []
    assert drafts_in(c, cid)[old["id"]]["undone_by"] == u["id"]
    model.replies += [tools(call("undo_saved", "u2", draft=old["id"])), say("那笔已经撤销了")]
    send(c, "撤销", cid)
    assert "已经撤销了" in notes(model.sent[-1])["u2"]
    # 存了以后在页面上又改过：撤销不了
    model.replies.append(tools(call("record_move", "m2", **withdraw, from_amount=2000, to_amount=2000)))
    d = first_draft(send(c, "又取了 2000", cid))
    save(c, d)
    [m] = ok(c.get("/api/summary"))["moves"]
    body = {k: m[k] for k in ("on_date", "from_account", "from_currency", "from_amount", "to_account", "to_currency",
                              "to_amount", "arrived_on", "is_opening", "income_name")}
    ok(c.put(f"/api/moves/{m['id']}", json={**body, "fees": [], "note": "页面上改的", "version": m["version"]}))
    model.replies.append(tools(call("undo_saved", "u3", draft=d["id"])))
    r = c.post(f"/api/chat/drafts/{first_draft(send(c, '撤销刚才那笔', cid))['id']}/save", json={})
    assert r.status_code == 409 and "页面上又改过" in r.json()["detail"]
    # 以前存的草稿：saved 里只有表和编号
    model.replies.append(tools(call("record_move", "m3", **withdraw, from_amount=500, to_amount=500)))
    legacy = first_draft(send(c, "取了 500", cid))
    saved = save(c, legacy)["saved"]
    conn = db.connect(testdb(tmp_path / "t.db"))
    conn.execute("UPDATE chat_drafts SET saved = %s WHERE id = %s",
                 (json.dumps([{"table": "moves", "id": saved[0]["id"]}]), legacy["id"]))
    conn.commit()
    model.replies.append(tools(call("undo_saved", "u4", draft=legacy["id"])))
    save(c, first_draft(send(c, "撤销刚才那笔", cid)))
    assert [m["from_amount"] for m in ok(c.get("/api/summary"))["moves"]] == ["2000"]


def test_fixing_and_undoing_a_trade(setup):
    """改刚存的买卖：按那张存以前的股数查（卖的改多了，不把原来卖掉的算成没有了），存的时候那条换成新的；撤销把那条删掉。"""
    c, model, ids = setup
    sell = dict(account=ids["hsbc"], side="sell", symbol="0005.HK", currency="HKD", on_date="2026-10-22")
    model.replies.append(tools(call("record_trade", "t1", account=ids["hsbc"], side="buy", symbol="0005.HK", quantity=400,
                                    amount=25230, currency="HKD", on_date="2026-10-20")))
    first = send(c, "20 号汇丰买了 400 股 0005.HK，一共 25230 港币")
    cid = first["chat"]["id"]
    save(c, first_draft(first))
    model.replies.append(tools(call("record_trade", "t2", **sell, quantity=300, amount=19500)))
    sold = first_draft(send(c, "22 号卖了 300 股，到手 19500 港币", cid))
    save(c, sold)
    model.replies.append(tools(call("record_trade", "t3", **sell, quantity=400, amount=26000, replaces=sold["id"])))
    fixed = first_draft(send(c, "不对，400 股全卖了，到手 26000", cid))
    assert fixed["problems"] == [] and fixed["payload"]["replaces"] == sold["id"]
    assert [r["op"] for r in save(c, fixed)["saved"]] == ["insert"]

    def trades():
        hsbc = next(a for a in ok(c.get("/api/summary"))["accounts"] if a["id"] == ids["hsbc"])
        return sorted((t["side"], str(t["quantity"]), str(t["amount"])) for t in hsbc["trades"])

    assert trades() == [("buy", "400", "25230"), ("sell", "400", "26000")]
    model.replies.append(tools(call("undo_saved", "u1", draft=fixed["id"])))
    save(c, first_draft(send(c, "撤销刚才那笔", cid)))
    assert trades() == [("buy", "400", "25230")]


def test_dca_pause_resume_change_amount(setup):
    """定投暂停（没说哪天按明天）、恢复（原来的到暂停前一天结束，恢复那天起新记一个，暂停那段不补、不算没确认）、
    撤销恢复、改金额；已经暂停的再说暂停告诉模型。"""
    c, model, ids = setup
    today = calc.today_bj()
    tomorrow, back = (today + timedelta(days=1)).isoformat(), (today + timedelta(days=40)).isoformat()
    plan = ok(c.post("/api/dca_plans", json={"account_id": ids["futu"], "name": "某红利基金", "amount": "600", "currency": "HKD",
                                             "from_account": ids["hsbc"], "freq": "monthly", "day": 5,
                                             "start_on": (today - timedelta(days=90)).isoformat()}))
    plans = lambda: {p["id"]: p for p in ok(c.get("/api/summary"))["dca_plans"]}
    model.replies.append(tools(call("change_dca", "c1", plan=plan["id"], action="pause")))
    first = send(c, "某红利基金先停了")
    cid, d = first["chat"]["id"], first_draft(first)
    assert (d["payload"]["action"], d["payload"]["from_date"], d["problems"]) == ("pause", tomorrow, [])
    save(c, d)
    assert plans()[plan["id"]]["paused_on"] == tomorrow
    model.replies.append(tools(call("change_dca", "c2", plan=plan["id"], action="resume", from_date=back)))
    r = first_draft(send(c, "恢复", cid))
    save(c, r)
    now = plans()
    [new] = [p for p in now.values() if p["id"] != plan["id"]]
    assert (now[plan["id"]]["paused_on"], now[plan["id"]]["end_on"]) == (None, today.isoformat())
    assert (new["start_on"], new["amount"], new["day"], new["paused_on"], new["name"]) == (back, "600", 5, None, "某红利基金")
    model.replies.append(tools(call("undo_saved", "c3", draft=r["id"])))
    save(c, first_draft(send(c, "撤销刚才那张", cid)))
    assert [(p["id"], p["paused_on"], p["end_on"]) for p in plans().values()] == [(plan["id"], tomorrow, None)]
    model.replies.append(tools(call("change_dca", "c4", plan=plan["id"], action="amount", amount=800)))
    a = first_draft(send(c, "改成每月 800", cid))
    assert (a["payload"]["from_date"], a["payload"]["amount"]) == (None, "800")
    save(c, a)
    assert plans()[plan["id"]]["amount"] == "800"
    model.replies += [tools(call("change_dca", "c5", plan=plan["id"], action="pause")), say("已经暂停了")]
    send(c, "停了", cid)
    assert f"某红利基金已经暂停了（{tomorrow} 起）" in notes(model.sent[-1])["c5"]


def test_close_account_shows_what_is_left(setup):
    """销户：卡片上写着这个账户还有多少（关掉以后不再算进资产，只给用户看）；存了从那天起关掉。"""
    c, model, ids = setup
    ok(c.post("/api/balances", json={"account_id": ids["hsbc"], "currency": "HKD", "on_date": "2026-10-01", "amount": "317.45"}))
    model.replies.append(tools(call("close_account", account=ids["hsbc"])))
    d = first_draft(send(c, "汇丰销户了"))
    today = calc.today_bj().isoformat()
    assert d["payload"]["closed_on"] == today and d["info"]["left"] == [{"currency": "HKD", "value": "317.45"}]
    assert "317.45" not in json.dumps(model.sent[0], ensure_ascii=False)
    save(c, d)
    acc = next(a for a in ok(c.get("/api/summary"))["accounts"] if a["id"] == ids["hsbc"])
    assert (acc["closed_on"], acc["closed"]) == (today, True)


def test_prepay_all_pays_off_what_is_left(tmp_path):
    """一次性全部还清：其中本金是那天剩的（那天以前到期没确认的几期按计划还了算），没说扣了多少的按本金写；
    说的比剩的本金少的退回去；存了以后还清。"""
    conn, ids = make_data(tmp_path)
    late = draft(conn, date(2026, 6, 20), "prepay_loan", loan=ids["loan"], all=True)
    assert late["problems"] == [] and late["info"]["assumed"] == [4]
    today = date(2026, 6, 5)
    d = draft(conn, today, "prepay_loan", loan=ids["loan"], all=True)
    row = d["payload"]["row"]
    assert d["problems"] == [] and d["info"]["payoff"] and d["info"]["assumed"] == []
    assert row["principal"] == row["amount"] == d["info"]["left"] and calc.D(row["principal"]) > 0
    assert draft(conn, today, "prepay_loan", loan=ids["loan"], all=True, amount=1000)["problems"] == \
        ["说的是全部还清，可金额比剩的本金少；问用户是不是只还了一部分"]
    from tradeledger.server import _save_draft
    _save_draft(conn, "prepay", {"row": {**row, "amount": str(calc.D(row["principal"]) + calc.D("35.20"))}})
    s = calc.loan_schedule(db.get(conn, "loans", ids["loan"]), db.rows(conn, "SELECT * FROM loan_payments"), today)
    assert s["settled"] and s["prepays"][0]["interest"] == calc.D("35.20")
    assert draft(conn, today, "prepay_loan", loan=ids["loan"], all=True)["problems"] == ["装修贷已经还清了"]


def test_looking_at_numbers_then_answering(setup):
    """看数（agent）：get_ 开头的工具把账本算好的数回给模型（和页面同一套函数，默认给概要、点了名才给明细），用户看不到这些；
    模型看了再说。看过的数不能存、不能丢；下一轮的历史里只写看过哪块、不带数，模型那一轮说的话放在结果后面。"""
    c, model, ids = setup
    today = calc.today_bj()
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-10-01", "amount": "15000"}))
    ok(c.post("/api/loans", json={"name": "装修贷", "currency": "CNY", "principal": "48000", "annual_rate_pct": "3.7",
                                  "months": 12, "first_due": "2026-03-12", "method": "annuity", "account_id": ids["cmb"]}))
    ok(c.post("/api/moves", json={"on_date": today.isoformat(), "from_account": ids["cmb"], "from_currency": "CNY",
                                  "from_amount": "1000", "to_account": ids["hsbc"], "to_currency": "HKD", "to_amount": "1080"}))
    model.replies += [tools(call("get_loans", "q1")), say("装修贷还欠 48000，下一期是第 1 期")]
    first = ok(c.post("/api/chat/send", json={"text": "贷款还欠多少", "base": "USD"}))
    cid, d = first["chat"]["id"], first_draft(first)
    assert (d["kind"], d["payload"]["what"], d["info"]["base"]) == ("look", "get_loans", "USD")
    [loan] = d["payload"]["data"]["rows"]
    assert (loan["name"], loan["remaining"], loan["next"]["period"]) == ("装修贷", 48000, 1)
    assert "schedule" not in d["payload"]["data"]  # 没点名哪一笔，不给每期的计划
    # 算好的数回给了模型，它看了才说
    assert len(model.sent) == 2 and "48000" in notes(model.sent[1])["q1"]
    assert first["messages"][1]["content"] == "装修贷还欠 48000，下一期是第 1 期"
    assert c.post(f"/api/chat/drafts/{d['id']}/save", json={}).status_code == 409
    assert c.post(f"/api/chat/drafts/{d['id']}/drop", json={}).status_code == 409

    # 点了名的给明细：这一笔每期的计划，这个账户最近的流水
    model.replies += [tools(call("get_loans", "q2", loan=loan["loan_id"]), call("get_accounts", "q3", account=ids["cmb"])), say("好")]
    out = send(c, "装修贷每期还多少，招行呢", cid)
    history = model.sent[2]
    i = next(k for k, m in enumerate(history) if m["role"] == "tool")
    assert history[i]["content"].startswith(f"草稿 {d['id']}：看过贷款的数") and "48000" not in history[i]["content"]
    assert history[i + 1] == {"role": "assistant", "content": "装修贷还欠 48000，下一期是第 1 期"}
    sched, acc = [x["payload"]["data"] for x in out["messages"][1]["drafts"]]
    assert [p["period"] for p in sched["schedule"]] == list(range(1, 13))
    [row] = acc["rows"]
    assert row["name"] == "招行" and [(r["currency"], r["value"]) for r in row["rows"]] == [("CNY", 14000)]
    # 10-01 填的，今天又转出去了：上次更新是今天（算上之后的流水），上次填余额还是 10-01
    assert (row["updated_on"], row["filled_on"]) == (today.isoformat(), "2026-10-01")
    assert [(e["amount"], e["role"]) for e in acc["detail"]["recent"]][:1] == [(-1000, "out")]

    model.replies += [tools(call("get_transit", "q4"), call("get_upcoming", "q5"), call("get_month", "q6")), say("好")]
    t, up, mon = [x["payload"]["data"] for x in send(c, "在路上的、这个月要还的、这个月花了多少", cid)["messages"][1]["drafts"]]
    assert [(r["from_amount"], r["to_account"]) for r in t["rows"]] == [("1000", ids["hsbc"])]
    assert up["from"] == today.replace(day=1).isoformat() and [i["kind"] for i in up["items"]] == ["loan"]
    assert mon["month"] == calc.month_key(today) and set(mon["components"]) >= {"income", "spend"}
    # 看不成的告诉模型为什么，它改了再看，或者照实说
    model.replies += [tools(call("get_month", "q7", month="2020-01")), say("那时候还没开始记")]
    send(c, "2020 年 1 月呢", cid)
    assert "没看成" in notes(model.sent[-1])["q7"] and "没有 2020-01 的账" in notes(model.sent[-1])["q7"]


def test_holdings_and_cards_the_model_lays_out(tmp_path):
    """持仓（和投资页的合并持仓同一个函数）。模型用 show 排的卡片：数照单位存；在这一句看过的账本数里找得到的（照抄、按写的
    位数四舍五入一样）对上，找不到的（自己算的合计）标出来；卡片不能存；show 以后不再问模型；块写错了告诉模型让它改。"""
    path = testdb(tmp_path / "t.db")
    conn = db.connect(path)
    model = Model()
    c = TestClient(create_app(path, static_dir=None, ask_llm=model), base_url="http://127.0.0.1:8100")
    futu = ok(c.post("/api/accounts", json={"name": "富途", "region": "hk", "kind": "broker"}))["id"]
    ok(c.post("/api/positions", json={"account_id": futu, "on_date": "2026-10-01", "symbol": "0700.HK", "quantity": "200",
                                      "avg_cost": "350"}))
    price(conn, "2026-10-02", "0700.HK", "HKD", "380.004")
    model.replies += [tools(call("get_holdings", "h1")), tools(call("show", "s1", title="持仓", blocks=[
        {"type": "text", "text": "只有腾讯一只"},
        {"type": "table", "columns": ["代码", "股数", "市值", "赚了"],
         "rows": [["0700.HK", {"value": 200, "unit": "股"}, {"value": 76000.80, "unit": "hkd"}, {"value": 6001, "unit": "HKD"}]]},
        {"type": "bar", "title": "市值", "unit": "HKD", "items": [{"label": "0700.HK", "value": 76001}, {"label": "合计", "value": 76100}]},
        {"type": "line", "title": "股价", "unit": "HKD", "series": [{"name": "0700.HK", "points": [{"x": "10-02", "y": 380}]}]}]))]
    out = ok(c.post("/api/chat/send", json={"text": "目前的持仓"}))
    look, card = out["messages"][1]["drafts"]
    [h] = look["payload"]["data"]["rows"]
    assert (h["key"], h["quantity"], h["value"], h["cost"]) == ("0700.HK", 200, 76000.8, 70000)
    assert len(model.sent) == 2  # show 以后不再问
    assert (card["kind"], card["payload"]["title"]) == ("card", "持仓")
    text, table, bars, line = card["payload"]["blocks"]
    assert text == {"type": "text", "text": "只有腾讯一只"}
    assert table["rows"][0][0] == {"text": "0700.HK"}
    assert [(x["value"], x["unit"], x["ok"]) for x in table["rows"][0][1:]] == \
        [("200", "股", True), ("76000.8", "HKD", True), ("6001", "HKD", True)]  # 6000.8 按写的位数是 6001
    assert [(i["value"]["value"], i["value"]["ok"]) for i in bars["items"]] == [("76001", True), ("76100", False)]
    # 持仓里没给股价：380 在看过的数里找不到，也标出来
    assert line["series"][0]["points"] == [{"x": "10-02", "y": {"value": "380", "unit": "HKD", "ok": False}}]
    assert c.post(f"/api/chat/drafts/{card['id']}/save", json={}).status_code == 409

    # 块写错了：告诉模型哪里不对，它改了再画
    model.replies += [tools(call("show", "s2", blocks=[{"type": "pie", "items": []}])),
                      tools(call("show", "s3", blocks=[{"type": "table", "columns": ["a", "b"], "rows": [["x"]]}])),
                      tools(call("show", "s4", blocks=[{"type": "text", "text": "饼图画不了"}]))]
    out = send(c, "画个饼图", out["chat"]["id"])
    assert "type 只能是" in notes(model.sent[-2])["s2"] and "每一行要和列名一样多格" in notes(model.sent[-1])["s3"]
    [card] = out["messages"][1]["drafts"]
    assert card["payload"]["blocks"] == [{"type": "text", "text": "饼图画不了"}] and card["problems"] == []


def test_a_few_months_and_more_kinds_of_charts(setup):
    """几个月的账一个月一行（近半年每月花了多少）；卡片能画几组柱子（叠起来、并排）、进度条（贷款本金已还多少）；
    贷款给本金已还多少，进度条上的数照抄对得上。"""
    c, model, ids = setup
    today = calc.today_bj()
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-09-01", "amount": "15000"}))
    ok(c.post("/api/loans", json={"name": "装修贷", "currency": "CNY", "principal": "48000", "annual_rate_pct": "3.7",
                                  "months": 12, "first_due": "2026-03-12", "method": "annuity", "account_id": ids["cmb"]}))
    ok(c.post("/api/loans/1/confirm", json={"period": 1}))
    months = []
    m = date(2026, 9, 1)
    while m <= today:
        months.append(calc.month_key(m))
        m = calc.add_months(m, 1)
    def looked(msgs, cid):  # 模型看到的账本算好的数
        return json.loads(notes(msgs)[cid].split("：", 1)[1])

    def lay_out(msgs):
        rows, [loan] = looked(msgs, "q1")["rows"], looked(msgs, "q2")["rows"]
        return tools(call("show", "s1", title="这几个月", blocks=[
            {"type": "column", "title": "净资产从哪来", "unit": "CNY", "stack": True, "series": [
                {"name": "花销", "points": [{"x": r["month"], "y": r["components"]["spend"]} for r in rows]},
                {"name": "收入", "points": [{"x": r["month"], "y": r["components"]["income"]} for r in rows]}]},
            {"type": "column", "title": "并排", "unit": "CNY", "series": [{"name": "月底", "points": [{"x": "9月", "y": 123.45}]}]},
            {"type": "progress", "title": "本金已还", "unit": "CNY", "items": [
                {"label": "装修贷", "value": loan["paid_principal"], "total": 48000}]}]))

    model.replies += [tools(call("get_month", "q1", from_month="2026-09"), call("get_loans", "q2")), lay_out]
    out = send(c, "这几个月净资产怎么变的，贷款还了多少")
    mon, loans, card = out["messages"][1]["drafts"]
    data = mon["payload"]["data"]
    assert [r["month"] for r in data["rows"]] == months and (data["from"], data["to"]) == ("2026-09", months[-1])
    assert set(data["rows"][0]["components"]) == {"income", "other_in", "spend", "invest", "fx", "interest", "costs"}
    [row] = loans["payload"]["data"]["rows"]
    assert row["paid_principal"] == round(48000 - row["remaining"], 2) and 0 < row["paid_principal"] < 48000
    stacked, side, bars = card["payload"]["blocks"]
    assert (stacked["type"], stacked["stack"], [s["name"] for s in stacked["series"]]) == ("column", True, ["花销", "收入"])
    assert all(p["y"]["ok"] for s in stacked["series"] for p in s["points"])
    assert side["stack"] is False and side["series"][0]["points"] == [{"x": "9月", "y": {"value": "123.45", "unit": "CNY", "ok": False}}]
    [item] = bars["items"]
    assert item["label"] == "装修贷" and item["value"]["ok"] and item["total"] == {"value": "48000", "unit": "CNY", "ok": True}

    # 只说到哪个月的按它往前 6 个月，还没开始记的那几个月说一声；先后写反了、进度条一共是 0、柱子没给点的告诉模型
    model.replies += [tools(call("get_month", "q3", to_month=months[-1]), call("get_month", "q4", from_month="2026-11", to_month="2026-10")),
                      tools(call("show", "s2", blocks=[{"type": "progress", "items": [{"label": "a", "value": 1, "total": 0}]},
                                                       {"type": "column", "series": [{"name": "a", "points": []}]}])),
                      say("好")]
    out = send(c, "近半年", out["chat"]["id"])
    got = notes(model.sent[-2])
    assert "以前还没开始记" in got["q3"] and "比到 2026-10 还晚" in got["q4"]
    assert "total 要大于 0" in notes(model.sent[-1])["s2"] and "柱子：series 写" in notes(model.sent[-1])["s2"]


def test_months_before_the_books_were_full_say_so(setup):
    """汇丰 10-18 才开始记（大笔新记的）：看 10 月以前的账告诉模型那时候还有没记的账户，月底净资产不全；10 月以后的不说。"""
    c, model, ids = setup
    ok(c.post("/api/balances", json={"account_id": ids["cmb"], "currency": "CNY", "on_date": "2026-06-30", "amount": "15000"}))
    ok(c.post("/api/balances", json={"account_id": ids["hsbc"], "currency": "CNY", "on_date": "2026-10-18", "amount": "90000"}))
    model.replies += [tools(call("get_month", "q1", from_month="2026-07", to_month="2026-11"), call("get_month", "q2", month="2026-08"),
                            call("get_month", "q3", month="2026-11"), call("get_month", "q4", from_month="2026-10")), say("好")]
    send(c, "这几个月净资产怎么变的")
    got = notes(model.sent[-1])
    assert "2026-10 以前还有没开始记的账户" in got["q1"] and "2026-10 以前还有没开始记的账户" in got["q2"]
    assert "没开始记的账户" not in got["q3"] and "没开始记的账户" not in got["q4"]


def test_overview_trend_starts_when_the_books_are_full(tmp_path):
    """看总览、问账户（飞书画近 12 个月的净资产）的走势和总览页一样从记全的那个月起：汇丰 10-18 才开始记（大笔新记的），
    以前的月份不给，看总览时 note 写为什么；一直是全的不截、不写。"""
    conn = db.connect(testdb(tmp_path / "t.db"))
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    hsbc = add(conn, "accounts", name="汇丰", region="hk", kind="bank", method="balance")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-06-30", amount="15000", is_opening=True)
    today = date(2026, 12, 5)
    look = lambda: chat.build(db.load_all(conn), today, call("get_overview"), check=lambda *_: {})["payload"]["data"]
    ask = lambda: chat.build(db.load_all(conn), today, call("ask_ledger", topic="accounts"), check=lambda *_: {})["payload"]
    got = look()
    assert [r["month"] for r in got["trend"]][:2] == ["2026-06", "2026-07"] and "note" not in got
    add(conn, "balances", account_id=hsbc["id"], currency="CNY", on_date="2026-10-18", amount="90000", is_opening=True)
    got = look()
    assert [r["month"] for r in got["trend"]] == ["2026-10", "2026-11", "2026-12"]
    assert got["note"].startswith("trend 从 2026-10 起：那以前还有没开始记的账户")
    assert [r["month"] for r in ask()["trend"]] == ["2026-10", "2026-11", "2026-12"]
    conn.close()


def test_overview_gives_total_gain(tmp_path):
    """看总览带上总盈亏（和总览页 12-05 加的那块一样）：各账户从开户起赚亏的合计，拆成投资和汇率，收起来的也算；
    没有一个账户有赚亏的不给。投进去、拿回来的合计不给。"""
    conn = db.connect(testdb(tmp_path / "t.db"))
    cmb = add(conn, "accounts", name="招行", region="cn", kind="bank", method="balance")
    add(conn, "balances", account_id=cmb["id"], currency="CNY", on_date="2026-06-30", amount="15000", is_opening=True)
    today = date(2026, 12, 5)
    look = lambda: chat.build(db.load_all(conn), today, call("get_overview"), check=lambda *_: {})["payload"]["data"]
    assert "total_gain" not in look()  # 银行里没有股票：不算赚亏
    gone = add(conn, "accounts", name="以前亏掉的", region="cn", kind="other", method="balance", tags=["archived"])
    add(conn, "balances", account_id=gone["id"], currency="CNY", on_date="2026-10-01", amount="0", is_opening=True,
        opening_invested="15000")
    fund = add(conn, "accounts", name="基金", region="cn", kind="fund", method="balance")
    add(conn, "balances", account_id=fund["id"], currency="CNY", on_date="2026-10-01", amount="10000", is_opening=True,
        opening_invested="8000")
    got = look()["total_gain"]
    assert (got["gain"], got["investment_gain"], got["fx_gain"]) == (-13000, -13000, 0)
    assert "put_in" not in got and "fx_unrealized" in got["note"]
    conn.close()


def test_several_loan_periods_paid_as_planned_at_once(setup):
    """「到上个月都按计划还了」：一次填成一张，列的是到那天为止还没确认的几期，存了按应还日、计划的金额记；能撤销；
    账本的情况里写着过了应还日还没确认的有几期；和金额一起说的、到那天没有没确认的退回去。"""
    c, model, ids = setup
    today = calc.today_bj()
    last_month_end = today.replace(day=1) - timedelta(days=1)
    loan = ok(c.post("/api/loans", json={"name": "装修贷", "currency": "CNY", "principal": "48000", "annual_rate_pct": "3.7",
                                         "months": 24, "first_due": "2026-01-12", "method": "annuity", "account_id": ids["cmb"]}))
    model.replies += [tools(call("pay_loan", loan=loan["id"], until=last_month_end.isoformat()))]
    out = send(c, "装修贷到上个月都按计划还了")
    assert "过了应还日还没确认的一共" in model.sent[-1][0]["content"]
    d = first_draft(out)
    dues = {k + 1: calc.add_months(date(2026, 1, 12), k) for k in range(24)}
    late = [k for k, due in dues.items() if due <= last_month_end]
    assert d["kind"] == "pay_through" and d["problems"] == []
    assert [x["period"] for x in d["payload"]["periods"]] == late
    saved = save(c, d)
    assert saved["status"] == "saved"
    pays = ok(c.get("/api/summary"))["loans"][0]["schedule"]
    assert [x["period"] for x in pays if x["confirmed"]] == late
    assert ok(c.get("/api/summary"))["loans"][0]["confirmed_count"] == len(late)
    # 撤销：记的那几期都删掉
    model.replies.append(tools(call("undo_saved", draft=d["id"])))
    save(c, first_draft(send(c, "撤销刚才那张", out["chat"]["id"])))
    assert ok(c.get("/api/summary"))["loans"][0]["confirmed_count"] == 0
    # 带了金额的、到那天没有要确认的退回去
    model.replies += [tools(call("pay_loan", "c2", loan=loan["id"], until="2025-12-31", amount=3000)), say("好")]
    send(c, "去年的也都还了，每期 3000", out["chat"]["id"])
    got = notes(model.sent[-1])["c2"]
    assert "不写第几期、金额" in got and "到 2025-12-31 为止没有还没确认的" in got


def test_arrival_amount_close_to_recorded_still_matches(setup):
    """用户说的「到账 21580」模型填进了汇了多少：和当时记的到账金额差不到 3% 也算这一笔，当成实际到账；差远了的对不上。"""
    c, model, ids = setup
    a = ok(c.post("/api/moves", json={"on_date": "2026-10-20", "from_account": ids["cmb"], "from_currency": "CNY",
                                      "from_amount": "20000", "to_account": ids["hsbc"], "to_currency": "HKD",
                                      "to_amount": "21600"}))
    model.replies.append(tools(call("mark_arrived", from_account=ids["cmb"], amount=21580)))
    d = first_draft(send(c, "招行汇汇丰的到了，到账 21580"))
    assert d["problems"] == [] and (d["payload"]["move_id"], d["payload"]["to_amount"]) == (a["id"], "21580")
    model.replies += [tools(call("mark_arrived", "x2", amount=30000)), say("是哪一笔？")]
    send(c, "3 万那笔到了")
    assert "在路上的 1 笔里没有对得上的" in notes(model.sent[-1])["x2"]


def test_arrived_said_but_left_empty_by_model_is_filled(setup):
    """跨境汇款说了「到账 21630 港币」「已经到账」，模型没填到账日期的，照规矩算汇出那天到了；说了在路上的、同一个地区转账的不管。"""
    c, model, ids = setup
    remit = dict(on_date="2026-10-27", from_account=ids["cmb"], from_currency="CNY", from_amount=20000,
                 to_account=ids["hsbc"], to_currency="HKD", to_amount=21630)
    for text, want in (("昨天招行汇了 2 万到汇丰，到账 21630 港币", "2026-10-27"), ("昨天招行汇汇丰 2 万，已经到账", "2026-10-27"),
                       ("昨天招行汇了 2 万到汇丰，到账 21630 港币，还在路上", None), ("昨天招行汇了 2 万到汇丰", None)):
        model.replies.append(tools(call("record_move", **remit)))
        assert first_draft(send(c, text))["payload"]["row"]["arrived_on"] == want, text
    model.replies.append(tools(call("record_move", on_date="2026-10-27", from_account=ids["hsbc"], from_currency="HKD",
                                    from_amount=1000, to_account=ids["futu"], to_currency="HKD", to_amount=1000)))
    assert first_draft(send(c, "汇丰转了 1000 到富途，到账 1000"))["payload"]["row"]["arrived_on"] is None


def test_arrival_day_said_overrides_what_the_model_left(setup):
    """汇款到了：话里说了「昨天到了」「前天到账」，模型没写到账日期（会当成今天）、或者写成了别的，照说的那天；
    说了两个日子的照模型填的；只说「到了」的是今天。"""
    c, model, ids = setup
    today = calc.today_bj()
    day = lambda n: (today - timedelta(days=n)).isoformat()
    ok(c.post("/api/moves", json={"on_date": day(5), "from_account": ids["cmb"], "from_currency": "CNY", "from_amount": "20000",
                                  "to_account": ids["hsbc"], "to_currency": "HKD", "to_amount": "21600"}))
    for text, args, want in (("招行汇汇丰的钱昨天到了", {}, day(1)), ("前天到账的，招行汇汇丰那笔", {"arrived_on": day(0)}, day(2)),
                             ("招行汇汇丰那笔今天到账了", {"arrived_on": day(1)}, day(0)), ("招行汇汇丰的到了", {}, day(0)),
                             ("大前天到了一半，昨天到了剩下的", {"arrived_on": day(3)}, day(3)),
                             ("昨天去银行问了，招行汇汇丰那笔还是到了", {"arrived_on": day(0)}, day(0))):
        model.replies.append(tools(call("mark_arrived", from_account=ids["cmb"], **args)))
        assert first_draft(send(c, text))["payload"]["arrived_on"] == want, text
