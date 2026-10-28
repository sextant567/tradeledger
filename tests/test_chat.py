"""对话（方案第 19 节）：模型填的变成草稿、点「存」才写进库；填错了告诉模型让它改；下一轮告诉模型上一轮存了没有；
不发卡号；智谱没回成什么都不存；会话改名、删掉；调智谱的请求和出错的说法。模型都是编好的回答，不联网。"""

import json
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from ledger import calc, chat, db
from ledger.server import create_app, to_row

from .conftest import add, price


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
def setup(tmp_path, monkeypatch):
    monkeypatch.delenv("LEDGER_GLM_KEY", raising=False)
    model = Model()
    app = create_app(tmp_path / "t.db", static_dir=None, ask_llm=model, key_file=tmp_path / "glm.key")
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


def test_key_is_configured_in_backend(tmp_path, monkeypatch):
    """key 配在后台的文件里，页面上没有填 key 的接口；文件每次都重新读，改了不用重启。"""
    monkeypatch.delenv("LEDGER_GLM_KEY", raising=False)
    key_file = tmp_path / "glm.key"
    used = []
    monkeypatch.setattr(chat, "ask_glm", lambda msgs, tools_, k: used.append(k) or say("好"))
    c = TestClient(create_app(tmp_path / "t.db", static_dir=None, key_file=key_file), base_url="http://127.0.0.1:8100")
    r = c.post("/api/chat/send", json={"text": "工资到了"})
    assert r.status_code == 422 and "data/glm.key" in r.json()["detail"]
    assert ok(c.get("/api/chat")) == {"chats": []} and used == []
    assert c.post("/api/chat/key", json={"key": "x"}).status_code in (404, 405)
    key_file.write_text("old.key\n")
    send(c, "工资到了")
    key_file.write_text("new.key\n")
    send(c, "奖金到了")
    assert used == ["old.key", "new.key"]
    monkeypatch.setenv("LEDGER_GLM_KEY", "env.key")
    send(c, "房租到了")
    assert used[-1] == "env.key"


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
    assert any("自动同步" in p for p in d["problems"])


def make_data(tmp_path):
    conn = db.connect(tmp_path / "b.db")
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
    from ledger.server import _save_draft
    [ref] = _save_draft(conn, "pay_loan", d["payload"])
    assert db.get(conn, "loan_payments", ref["id"])["period"] == 4


def test_dca_confirm_and_skip(tmp_path):
    conn, ids = make_data(tmp_path)
    today = date(2026, 10, 26)
    d = draft(conn, today, "confirm_dca", plan=ids["monthly"])
    assert d["problems"] == [] and d["payload"] == {"plan_id": ids["monthly"], "due": "2026-10-08", "amount": "800"}
    assert draft(conn, today, "confirm_dca", plan=ids["monthly"], due="2026-10-09")["problems"] == ["2026-10-09 不是某指数基金扣款的日子"]
    assert "自动记" in draft(conn, today, "confirm_dca", plan=ids["daily"])["problems"][0]
    from ledger.server import _save_draft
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
    # 记法不分了（10-28）：银行里也能有股票；只有自动同步的那条不记
    assert draft(conn, today, "set_positions", account=ids["bank"], on_date="2026-10-20",
                 items=[{"symbol": "AAPL", "quantity": 1}])["problems"] == []
    sync = db.polaris_account(conn)["id"]
    assert "自动同步" in draft(conn, today, "set_positions", account=sync, on_date="2026-10-20",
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


def glm(handler):
    return httpx.MockTransport(handler)


def test_glm_request_and_errors():
    seen = {}

    def answer(req):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": "", "tool_calls": [call("record_income")]}}]})

    m = chat.ask_glm([{"role": "user", "content": "工资到了"}], chat.TOOLS, "k.1", transport=glm(answer))
    assert m["tool_calls"][0]["function"]["name"] == "record_income"
    assert seen["url"] == chat.URL and seen["auth"] == "Bearer k.1"
    body = seen["body"]
    assert body["model"] == "glm-5.3-flashx" and body["tool_choice"] == "auto" and len(body["tools"]) == len(chat.TOOLS)
    assert body["thinking"] == {"type": "enabled"} and body["reasoning_effort"] == "low"
    other = {}
    chat.ask_glm([], [], "k", model="glm-4.7-flash",
                 transport=glm(lambda r: other.update(json.loads(r.content)) or httpx.Response(
                     200, json={"choices": [{"finish_reason": "stop", "message": {"content": "好"}}]})))
    assert other["thinking"] == {"type": "disabled"} and "reasoning_effort" not in other

    def fails(status, code=None, finish=None):
        def h(req):
            if finish:
                return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {"content": "…"}}]})
            return httpx.Response(status, json={"error": {"code": code, "message": "x"}})
        with pytest.raises(chat.LLMError) as e:
            chat.ask_glm([], [], "k", transport=glm(h))
        return str(e.value)

    assert "key 不对" in fails(401, "1000")
    assert "欠费" in fails(429, "1113")
    assert "忙不过来" in fails(429, "1302")
    assert "没有 glm-5.3-flashx 这个模型" in fails(400, "1211")
    assert "没说完" in fails(200, finish="length")

    def down(req):
        raise httpx.ConnectError("no network")
    with pytest.raises(chat.LLMError, match="联网"):
        chat.ask_glm([], [], "k", transport=glm(down))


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
