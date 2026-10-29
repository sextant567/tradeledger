"""设置页（方案第 20 节）：对话用的各家的接口地址、key，Polaris 的地址，都存在库里。key 填了以后不再整个给页面；
以前放在后台 llm.json、glm.key 的搬进库里一次。key 都是编的，不联网。"""

import json

from fastapi.testclient import TestClient

from ledger import chat, db, polaris
from ledger.server import create_app

KEY = "sk-made-up-0000000000-WXYZ"  # 编的


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def client(tmp_path, **kw):
    return TestClient(create_app(tmp_path / "t.db", static_dir=None, **kw), base_url="http://127.0.0.1:8100")


def one(s, platform):
    return next(p for p in s["llm"] if p["id"] == platform)


def test_key_and_address_are_filled_on_settings_page(tmp_path, monkeypatch):
    """填了 key 才能说话；每句都按库里现在的接口地址和 key 发，改了不用重启；页面、整页的数、模型下拉里都没有整个 key。"""
    used = []
    monkeypatch.setattr(chat, "ask_model", lambda msgs, tools_, llm: used.append((llm.key, llm.url)) or
                        {"role": "assistant", "content": "好"})
    c = client(tmp_path, fetch_models=lambda llm: [{"id": "glm-5.3-flashx"}])
    r = c.post("/api/chat/send", json={"text": "工资到了"})
    assert r.status_code == 422 and r.json()["detail"] == "还没填模型的 key：在「设置」页签里填"
    s = ok(c.get("/api/settings"))
    assert one(s, "glm") == {"id": "glm", "name": "智谱", "base": "https://open.bigmodel.cn/api/paas/v4",
                             "default_base": "https://open.bigmodel.cn/api/paas/v4", "has_key": False, "key_tail": None,
                             "models": 0, "fetched_at": None, "tried_at": None, "error": None}
    assert [p["name"] for p in s["llm"]] == ["智谱", "千问云"]

    s = ok(c.put("/api/settings/llm/glm", json={"key": f"  {KEY}\n"}))
    assert one(s, "glm")["has_key"] and one(s, "glm")["key_tail"] == "WXYZ" and not one(s, "qianwen")["has_key"]
    ok(c.post("/api/chat/send", json={"text": "工资到了"}))
    assert used == [(KEY, "https://open.bigmodel.cn/api/paas/v4/chat/completions")]
    for got in (s, c.get("/api/settings"), c.get("/api/summary"), c.get("/api/chat/models"), c.get("/api/monthly")):
        assert KEY[:-4] not in (json.dumps(got) if isinstance(got, dict) else got.text)

    # 只改接口地址，key 不动；贴了整个 …/chat/completions 的去掉这一截
    s = ok(c.put("/api/settings/llm/glm", json={"base": " https://open.bigmodel.cn/api/coding/paas/v4/chat/completions/ "}))
    assert one(s, "glm")["base"] == "https://open.bigmodel.cn/api/coding/paas/v4" and one(s, "glm")["has_key"]
    ok(c.post("/api/chat/send", json={"text": "奖金到了"}))
    assert used[-1] == (KEY, "https://open.bigmodel.cn/api/coding/paas/v4/chat/completions")
    # 空着、写回默认的都是用默认的（以后代码里的默认换了跟着换）
    for base in ("", "https://open.bigmodel.cn/api/paas/v4/"):
        ok(c.put("/api/settings/llm/glm", json={"base": "https://example.com/v1"}))
        assert one(ok(c.put("/api/settings/llm/glm", json={"base": base})), "glm")["base"] == chat.PLATFORMS["glm"]["base"]
    assert json.loads(db.setting(db.connect(tmp_path / "t.db"), "llm")) == {"glm": {"key": KEY}}

    # 清掉 key：又说不了话了
    s = ok(c.put("/api/settings/llm/glm", json={"key": None}))
    assert not one(s, "glm")["has_key"] and one(s, "glm")["key_tail"] is None
    assert c.post("/api/chat/send", json={"text": "房租到了"}).status_code == 422 and len(used) == 2


def test_settings_refuse_bad_address_and_key(tmp_path):
    c = client(tmp_path)
    for base, says in (("open.bigmodel.cn/api/paas/v4", "写得不对"), ("https://x.example.com/v1?a=1", "写得不对"),
                       ("https://x.example .com/v1", "写得不对"), ("ftp://x.example.com/v1", "写得不对"),
                       ("http://x.example.com/v1", "https://")):
        r = c.put("/api/settings/llm/qianwen", json={"base": base})
        assert r.status_code == 422 and says in r.json()["detail"], base
    # 本机自己起的转发可以 http://
    assert one(ok(c.put("/api/settings/llm/qianwen", json={"base": "http://127.0.0.1:4000/v1"})), "qianwen")["base"] == \
        "http://127.0.0.1:4000/v1"
    for key in ("sk-abc def", "sk-中文", "Bearer sk-abc"):
        r = c.put("/api/settings/llm/qianwen", json={"key": key})
        assert r.status_code == 422 and "多复制" in r.json()["detail"], key
    assert not one(ok(c.get("/api/settings")), "qianwen")["has_key"]
    assert c.put("/api/settings/llm/openai", json={"key": KEY}).status_code == 404
    assert c.post("/api/settings/llm/openai/check", json={}).status_code == 404
    # 改设置也要是本站的 JSON，别的网页借浏览器改不了
    r = c.put("/api/settings/llm/glm", json={"key": KEY}, headers={"origin": "http://evil.example"})
    assert r.status_code == 403


def test_check_fetches_model_list_now(tmp_path):
    """「试一下」：马上取那家的模型列表，取到了写几个，没取到写原因；没填 key 的不去取。"""
    asked = []

    def fetch(llm):
        asked.append((llm.platform, llm.key, llm.root))
        if llm.key == "bad-key":
            raise chat.LLMError("千问云的 key 不对或者过期了")
        return [{"id": "qwen3.7-plus"}, {"id": "deepseek-v4.1-flash"}, {"id": "text-embedding-v4"}]

    c = client(tmp_path, fetch_models=fetch)
    assert one(ok(c.post("/api/settings/llm/qianwen/check", json={})), "qianwen")["models"] == 0 and asked == []
    ok(c.put("/api/settings/llm/qianwen", json={"key": "bad-key", "base": "https://x.example.com/v1"}))
    p = one(ok(c.post("/api/settings/llm/qianwen/check", json={})), "qianwen")
    assert p["error"] == "千问云的 key 不对或者过期了" and p["models"] == 0 and p["tried_at"]
    assert asked == [("qianwen", "bad-key", "https://x.example.com/v1")]
    ok(c.put("/api/settings/llm/qianwen", json={"key": KEY}))
    p = one(ok(c.post("/api/settings/llm/qianwen/check", json={})), "qianwen")
    assert p["error"] is None and p["models"] == 2 and p["fetched_at"]
    # 对话页的下拉跟着是新的列表
    assert ok(c.get("/api/chat/models"))["platforms"][0]["models"] == ["deepseek-v4.1-flash", "qwen3.7-plus"]


def test_old_key_files_move_into_db_once(tmp_path):
    """10-28 以前 key 放在后台的 llm.json（更早智谱的单放 glm.key）：常驻的服务起来时搬进库里一次，以后只认库里的。"""
    old = tmp_path / "old"
    old.mkdir()
    (old / "glm.key").write_text("glm-made-up-000000000001\n")
    (old / "llm.json").write_text('{"qianwen": " qw-made-up-0000000000002 "}')
    with TestClient(create_app(tmp_path / "t.db", static_dir=None, old_keys=old), base_url="http://127.0.0.1:8100") as c:
        s = ok(c.get("/api/settings"))
    assert [(p["id"], p["has_key"], p["key_tail"]) for p in s["llm"]] == [("glm", True, "0001"), ("qianwen", True, "0002")]
    conn = db.connect(tmp_path / "t.db")
    assert chat.config(conn)["qianwen"]["key"] == "qw-made-up-0000000000002"
    # 搬过一次：设置页上清掉的、文件后来又改了的，都不再搬
    chat.save_platform(conn, "glm", key=None)
    (old / "llm.json").write_text('{"glm": "glm-made-up-000000000003"}')
    chat.move_old_keys(conn, old)
    assert chat.config(conn)["glm"]["key"] is None
    # llm.json 里有智谱的就用它的，不用 glm.key；写得不对的不搬，在设置页上重新填
    fresh = db.connect(tmp_path / "u.db")
    chat.move_old_keys(fresh, old)
    assert chat.config(fresh)["glm"]["key"] == "glm-made-up-000000000003"
    (old / "llm.json").write_text("glm: k")
    (old / "glm.key").unlink()
    bad = db.connect(tmp_path / "v.db")
    chat.move_old_keys(bad, old)
    assert [x["key"] for x in chat.config(bad).values()] == [None, None]
    for x in (conn, fresh, bad):
        x.close()
    # 没给 old_keys 的（测试、检查页面用的编的库）起来时不搬
    with TestClient(create_app(tmp_path / "w.db", static_dir=None), base_url="http://127.0.0.1:8100") as c:
        assert not any(p["has_key"] for p in ok(c.get("/api/settings"))["llm"])
    assert db.setting(db.connect(tmp_path / "w.db"), "llm") is None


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
