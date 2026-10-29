"""设置页（方案第 20 节）：对话用的一个接口地址、一个 key（不分是哪家的）、默认模型，Polaris 的地址，都存在库里。
key 填了以后不再整个给页面；以前智谱、千问云分开存的升级成一个。key 都是编的，不联网。"""

import json

from fastapi.testclient import TestClient

from ledger import chat, db, polaris
from ledger.server import create_app

KEY = "sk-made-up-0000000000-WXYZ"  # 编的
MODELS = [{"id": "qwen3.7-plus"}, {"id": "deepseek-v4.1-flash"}, {"id": "text-embedding-v4"}]


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def client(tmp_path, **kw):
    return TestClient(create_app(tmp_path / "t.db", static_dir=None, **kw), base_url="http://127.0.0.1:8100")


def test_address_key_and_default_model_on_settings_page(tmp_path, monkeypatch):
    """填了接口地址、key，挑了默认模型才能说话；每句都按库里现在的发，改了不用重启；页面、整页的数、模型下拉里都没有整个 key。"""
    used = []
    monkeypatch.setattr(chat, "ask_model", lambda msgs, tools_, llm: used.append((llm.key, llm.url, llm.model)) or
                        {"role": "assistant", "content": "好"})
    c = client(tmp_path, fetch_models=lambda llm: MODELS)
    r = c.post("/api/chat/send", json={"text": "工资到了"})
    assert r.status_code == 422 and r.json()["detail"] == "还没填模型的接口地址和 key：在「设置」页签里填"
    assert ok(c.get("/api/settings"))["llm"] == {
        "base": None, "has_key": False, "key_tail": None, "reasoning": None, "ready": False, "default": None, "models": [],
        "fetched_at": None, "tried_at": None, "error": None}

    # 贴了整个 …/chat/completions 的去掉这一截
    s = ok(c.put("/api/settings/llm", json={"base": " https://llm.example.com/v1/chat/completions/ ", "key": f"  {KEY}\n"}))
    assert s["llm"]["base"] == "https://llm.example.com/v1" and s["llm"]["key_tail"] == "WXYZ" and s["llm"]["ready"]
    r = c.post("/api/chat/send", json={"text": "工资到了"})
    assert r.status_code == 422 and r.json()["detail"] == "还没挑模型：在「设置」页签挑一个默认模型"
    # 页面存完接着「试一下」，取到了模型列表才能挑默认模型；不在列表里的不让挑
    s = ok(c.post("/api/settings/llm/check", json={}))
    assert s["llm"]["models"] == ["deepseek-v4.1-flash", "qwen3.7-plus"]
    r = c.put("/api/settings/llm/model", json={"model": "text-embedding-v4"})
    assert r.status_code == 422 and "取到的模型里没有 text-embedding-v4" in r.json()["detail"]
    assert ok(c.put("/api/settings/llm/model", json={"model": "qwen3.7-plus"}))["llm"]["default"] == "qwen3.7-plus"
    ok(c.post("/api/chat/send", json={"text": "工资到了"}))
    assert used == [(KEY, "https://llm.example.com/v1/chat/completions", "qwen3.7-plus")]
    for got in (s, c.get("/api/settings"), c.get("/api/summary"), c.get("/api/chat/models"), c.get("/api/monthly")):
        assert KEY[:-4] not in (json.dumps(got) if isinstance(got, dict) else got.text)

    # 同一个网站换个地址，key 不动；以前取的模型列表不算了，默认模型留着
    s = ok(c.put("/api/settings/llm", json={"base": "https://llm.example.com/v2"}))
    assert s["llm"]["has_key"] and s["llm"]["models"] == [] and s["llm"]["default"] == "qwen3.7-plus"
    ok(c.post("/api/chat/send", json={"text": "奖金到了"}))
    assert used[-1] == (KEY, "https://llm.example.com/v2/chat/completions", "qwen3.7-plus")
    # 换了网站 key 也要重新填，原来的 key 不发给别的网站
    r = c.put("/api/settings/llm", json={"base": "https://other.example.com/v1"})
    assert r.status_code == 422 and "key 也要重新填" in r.json()["detail"]
    ok(c.put("/api/settings/llm", json={"base": "https://other.example.com/v1", "key": "sk-made-up-other-00000001"}))
    assert json.loads(db.setting(db.connect(tmp_path / "t.db"), "llm")) == {
        "base": "https://other.example.com/v1", "key": "sk-made-up-other-00000001"}

    # 清掉 key：又说不了话了
    s = ok(c.put("/api/settings/llm", json={"key": None}))
    assert not s["llm"]["has_key"] and s["llm"]["key_tail"] is None and not s["llm"]["ready"]
    assert c.post("/api/chat/send", json={"text": "房租到了"}).status_code == 422 and len(used) == 2


def test_reasoning_on_settings_page(tmp_path, monkeypatch):
    """想多想少：按模型自己的（不发）、少想、多想（发 reasoning_effort）；每句都按库里现在的发。"""
    used = []
    monkeypatch.setattr(chat, "ask_model", lambda msgs, tools_, llm: used.append(llm.reasoning) or
                        {"role": "assistant", "content": "好"})
    c = client(tmp_path, fetch_models=lambda llm: MODELS)
    ok(c.put("/api/settings/llm", json={"base": "https://llm.example.com/v1", "key": KEY}))
    ok(c.post("/api/settings/llm/check", json={}))
    ok(c.put("/api/settings/llm/model", json={"model": "qwen3.7-plus"}))
    ok(c.post("/api/chat/send", json={"text": "工资到了"}))
    for value in ("low", "high", None):
        assert ok(c.put("/api/settings/llm/reasoning", json={"value": value}))["llm"]["reasoning"] == value
        ok(c.post("/api/chat/send", json={"text": "工资到了"}))
    assert used == [None, "low", "high", None]
    assert c.put("/api/settings/llm/reasoning", json={"value": "medium"}).status_code == 422


def test_settings_refuse_bad_address_and_key(tmp_path):
    c = client(tmp_path)
    for base, says in (("llm.example.com/v1", "写得不对"), ("https://x.example.com/v1?a=1", "写得不对"),
                       ("https://x.example .com/v1", "写得不对"), ("ftp://x.example.com/v1", "写得不对"),
                       ("http://x.example.com/v1", "https://")):
        r = c.put("/api/settings/llm", json={"base": base})
        assert r.status_code == 422 and says in r.json()["detail"], base
    # 本机自己起的转发可以 http://
    assert ok(c.put("/api/settings/llm", json={"base": "http://127.0.0.1:4000/v1"}))["llm"]["base"] == "http://127.0.0.1:4000/v1"
    for key in ("sk-abc def", "sk-中文", "Bearer sk-abc"):
        r = c.put("/api/settings/llm", json={"key": key})
        assert r.status_code == 422 and "多复制" in r.json()["detail"], key
    assert not ok(c.get("/api/settings"))["llm"]["has_key"]
    # 改设置也要是本站的 JSON，别的网页借浏览器改不了
    r = c.put("/api/settings/llm", json={"key": KEY}, headers={"origin": "http://evil.example"})
    assert r.status_code == 403


def test_check_fetches_model_list_now(tmp_path):
    """「试一下」：马上取模型列表，取到了写几个，没取到写原因；接口地址、key 没填好的不去取。"""
    asked = []

    def fetch(llm):
        asked.append((llm.key, llm.base))
        if llm.key == "bad-key":
            raise chat.LLMError("key 不对或者过期了")
        return MODELS

    c = client(tmp_path, fetch_models=fetch)
    ok(c.put("/api/settings/llm", json={"key": "bad-key"}))
    assert ok(c.post("/api/settings/llm/check", json={}))["llm"]["tried_at"] is None and asked == []
    ok(c.put("/api/settings/llm", json={"key": "bad-key", "base": "https://x.example.com/v1"}))
    p = ok(c.post("/api/settings/llm/check", json={}))["llm"]
    assert p["error"] == "key 不对或者过期了" and p["models"] == [] and p["tried_at"]
    assert asked == [("bad-key", "https://x.example.com/v1")]
    ok(c.put("/api/settings/llm", json={"key": KEY}))
    p = ok(c.post("/api/settings/llm/check", json={}))["llm"]
    assert p["error"] is None and p["models"] == ["deepseek-v4.1-flash", "qwen3.7-plus"] and p["fetched_at"]
    # 对话页的下拉跟着是新的列表
    assert ok(c.get("/api/chat/models"))["models"] == ["deepseek-v4.1-flash", "qwen3.7-plus"]


def test_old_per_platform_settings_become_one(tmp_path):
    """10-28 晚上那版智谱、千问云分开存的：升级时留现在用的那家（对话页上挑过、还有 key 的；没挑过的先智谱后千问云），
    接口地址没改过的写上那家默认的，挑的模型（没挑过的是那家默认的）成了默认模型；哪家都没 key 的清掉。"""
    def old(name, **settings):
        path = tmp_path / f"{name}.db"
        with db.connect(path) as conn:
            conn.execute("DELETE FROM schema_migrations WHERE version = 16")
            for k, v in settings.items():
                db.set_setting(conn, k, json.dumps(v))
        conn.close()
        conn = db.connect(path)
        got = {k: db.setting(conn, k) for k in ("llm", "chat_model", "chat_models")}
        conn.close()
        return {**got, "llm": json.loads(got["llm"]) if got["llm"] else None}

    keys = {"glm": {"key": "glm-made-up-000000000001", "base": "https://open.bigmodel.cn/api/coding/paas/v4"},
            "qianwen": {"key": "qw-made-up-0000000000002"}}
    lists = {"glm": {"ids": ["glm-5.3-flashx"], "at": "2026-10-28T09:00:00+08:00"},
             "qianwen": {"ids": ["deepseek-v4.1-flash", "qwen3.7-plus"], "at": "2026-10-28T10:00:00+08:00"}}
    got = old("picked", llm=keys, chat_model={"platform": "qianwen", "model": "deepseek-v4.1-flash"}, chat_models=lists)
    assert got["llm"] == {"base": "https://maas.qianwenaiapi.com/compatible-mode/v1", "key": "qw-made-up-0000000000002"}
    assert got["chat_model"] == "deepseek-v4.1-flash" and json.loads(got["chat_models"]) == lists["qianwen"]
    got = old("not-picked", llm=keys)
    assert got["llm"] == keys["glm"] and got["chat_model"] == "glm-5.3-flashx" and got["chat_models"] is None
    got = old("picked-no-key", llm={"glm": keys["glm"]}, chat_model={"platform": "qianwen", "model": "qwen3.7-plus"},
              chat_models=lists)
    assert got["llm"] == keys["glm"] and got["chat_model"] == "glm-5.3-flashx"
    assert old("no-key", llm={"glm": {"base": "https://x.example.com/v1"}}, chat_model={"platform": "glm"}) == \
        {"llm": None, "chat_model": None, "chat_models": None}
    assert old("fresh") == {"llm": None, "chat_model": None, "chat_models": None}


def test_polaris_address_on_settings_page(tmp_path, monkeypatch):
    """Polaris 的地址：没改过读默认的；改了读改的；不读的嘉信用上次读到的数，标题下面不再挂着读不到。存完点「试一下」马上读一次。"""
    read = []

    def fake(u):
        read.append(u)
        if "8001" in u:
            raise ConnectionError("连不上")
        return {"day": "2026-10-23", "equity": "50000", "deposits": "40000", "history": []}

    monkeypatch.setattr(polaris, "fetch_account", fake)
    monkeypatch.setattr(polaris, "DEFAULT_URL", "http://127.0.0.1:8000/api/journal/account")
    c = client(tmp_path)
    p = ok(c.get("/api/settings"))["polaris"]
    assert p == {"url": "http://127.0.0.1:8000/api/journal/account", "default": "http://127.0.0.1:8000/api/journal/account",
                 "custom": False, "read_at": None, "error": None, "closed": False}
    p = ok(c.post("/api/settings/polaris/check", json={}))["polaris"]
    assert read == ["http://127.0.0.1:8000/api/journal/account"] and p["read_at"] and p["error"] is None

    p = ok(c.put("/api/settings/polaris", json={"url": "http://127.0.0.1:8001/api/journal/account"}))["polaris"]
    assert p["url"] == "http://127.0.0.1:8001/api/journal/account" and p["custom"]
    p = ok(c.post("/api/settings/polaris/check", json={}))["polaris"]
    assert read[-1].startswith("http://127.0.0.1:8001") and "用上次的数" in p["error"]
    assert ok(c.get("/api/summary"))["polaris_error"]

    p = ok(c.put("/api/settings/polaris", json={"off": True}))["polaris"]
    assert p["url"] is None
    p = ok(c.post("/api/settings/polaris/check", json={}))["polaris"]
    assert len(read) == 2 and p["error"] is None and ok(c.get("/api/summary"))["polaris_error"] is None

    # 空着、写回默认的都是用默认的
    for u in ("", "http://127.0.0.1:8000/api/journal/account"):
        p = ok(c.put("/api/settings/polaris", json={"url": u}))["polaris"]
        assert p["url"] == "http://127.0.0.1:8000/api/journal/account" and not p["custom"]
    for u in ("127.0.0.1:8000", "file:///etc/passwd", "http://127.0.0.1:8000/a b"):
        r = c.put("/api/settings/polaris", json={"url": u})
        assert r.status_code == 422 and "写得不对" in r.json()["detail"], u
