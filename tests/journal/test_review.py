import json
from datetime import date

import httpx
import pytest

from tests.journal.test_journal import ex

from tradeledger import chat
from tradeledger.journal.journal import build_journal
from tradeledger.journal.review import (
    TOOL_NAME, TradeReview, ask_review, drop_unknown_impacts, load_reviews, render_markdown, review_input, save_review,
)

REVIEW = TradeReview(
    headline="亏损都来自一笔摊低成本。",
    summary="",
    went_well=[{"title": "顺势加仓", "evidence": ["2 笔，净 +$300"], "impact": None, "trades": []}],
    problems=[{"title": "摊低成本", "evidence": ["1 笔，净 -$100", "其余 2 笔都赚"], "impact": -100.0, "trades": ["A"]}],
    rules=[{"rule": "浮亏时不加仓", "check": "「摊低成本」标签 0 笔"}],
    watch=[],
)
# 2026-10-23 以前的格式：evidence 是一段话，rules 是字符串，没有 headline、impact、trades
OLD_REVIEW = {"summary": "这周净亏，主要亏在摊低成本。", "went_well": [{"title": "顺势加仓", "evidence": "2 笔，净 +$300"}],
              "problems": [{"title": "摊低成本", "evidence": "1 笔，净 -$200"}], "rules": ["亏损日的第二天开仓金额不超过中位数。检验：0 笔"],
              "watch": []}


def journal() -> dict:
    executions = [
        ex("2026-10-05", "A", "buy", 10, 100.0), ex("2026-10-06", "A", "buy", 10, 90.0), ex("2026-10-07", "A", "sell", 20, 90.0),  # -100，摊低
        ex("2026-10-08", "B", "buy", 10, 50.0), ex("2026-10-09", "B", "sell", 10, 60.0),   # +100
        ex("2026-10-12", "C", "buy", 10, 20.0), ex("2026-10-14", "C", "sell", 10, 23.0),   # +30
        ex("2026-09-28", "D", "buy", 10, 10.0), ex("2026-09-30", "D", "sell", 10, 9.0),    # 上一段：-10
    ]
    # B、C 写了止损（上线以后开的，没写失效价算违规）
    notes = {"trades": {"C-2026-10-12": {"setup": "突破", "emotion": "平静", "note": "按计划", "stop": 18},
                        "B-2026-10-08": {"stop": 45}}}
    return build_journal(executions, [], {}, date(2026, 10, 14), notes=notes, system_start="2026-10-08")


def test_review_input_summarizes_the_period():
    payload = review_input(journal(), date(2026, 10, 1), date(2026, 10, 14))
    assert payload["period"] == {"from": "2026-10-01", "to": "2026-10-14"}
    assert (payload["stats"]["count"], payload["stats"]["net"], payload["stats"]["win_rate_pct"]) == (3, 30.0, 66.7)
    assert payload["previous_period"]["from"] == "2026-09-17" and payload["previous_period"]["stats"]["net"] == -10.0
    assert payload["before_system"]["count"] == 2  # 2026-10-08 之前平仓的 D 和 A
    assert {r["name"]: r["net"] for r in payload["groups"]["B4 加仓方式"]} == {"摊低成本": -100.0, "一次建仓": 130.0}
    assert [(m["name"], m["source"], m["count"]) for m in payload["mistakes"]] == [("摊低成本", "违规清单", 1)]
    assert payload["without_mistakes"]["net"] == 130.0 and payload["stats"]["avg_r"] == 1.75  # B、C 写了止损：R 2.0、1.5
    assert {r["name"] for r in payload["groups"]["A1 打法"]} == {"突破", "没写打法", "上线前"}
    assert payload["days"] == [{"date": "2026-10-07", "trades": 1, "net": -100.0}, {"date": "2026-10-09", "trades": 1, "net": 100.0},
                               {"date": "2026-10-14", "trades": 1, "net": 30.0}]
    # 逐笔按盈亏绝对值排（A、B 一样大），笔记带上
    assert [t["label"] for t in payload["trades"]][2] == "C"
    rows = {t["label"]: t for t in payload["trades"]}
    assert rows["C"]["note"] == "按计划" and rows["A"]["violations"] == ["摊低成本"] and "violations" not in rows["B"]
    assert rows["B"]["stop"] == "笔记" and rows["A"]["facets"]["scaling"] == "摊低成本"
    assert review_input(journal(), date(2026, 11, 1), date(2026, 11, 7))["stats"]["count"] == 0


LLM = chat.LLM("编的模型", "fake-key", "http://127.0.0.1:9/v1")


def answer(*replies):
    """编好的模型：一次回一条，发过来的请求记下来。"""
    requests, queue = [], list(replies)

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"finish_reason": "tool_calls", "message": queue.pop(0)}]})

    return httpx.MockTransport(handle), requests


def called(arguments: str) -> dict:
    return {"content": None, "tool_calls": [{"function": {"name": TOOL_NAME, "arguments": arguments}}]}


def test_ask_review_sends_the_journal_and_parses_the_review():
    transport, requests = answer(called(REVIEW.model_dump_json()))
    payload = review_input(journal(), date(2026, 10, 1), date(2026, 10, 14))
    assert ask_review(payload, LLM, transport) == REVIEW.model_dump()
    body = requests[0]
    assert "复盘教练" in body["messages"][0]["content"]
    assert "<journal>" in body["messages"][1]["content"] and "摊低成本" in body["messages"][1]["content"]
    assert body["tool_choice"]["function"]["name"] == TOOL_NAME and body["model"] == "编的模型"
    assert set(body) == {"model", "messages", "tools", "tool_choice", "max_tokens"}  # 只照 OpenAI 的写法


def test_ask_review_tries_once_more_when_the_format_is_wrong():
    payload = review_input(journal(), date(2026, 10, 1), date(2026, 10, 14))
    transport, requests = answer(called('{"headline": "只写了一半"}'), {"content": REVIEW.model_dump_json()})  # 第二次写在 content 里也认
    assert ask_review(payload, LLM, transport)["headline"] == REVIEW.headline
    assert "格式不对" in requests[1]["messages"][-1]["content"]
    transport, _ = answer(called("不是 JSON"), called("还不是"))
    with pytest.raises(chat.LLMError, match="格式不对"):
        ask_review(payload, LLM, transport)


def test_save_and_load_reviews(db, account):
    payload = review_input(journal(), date(2026, 10, 1), date(2026, 10, 14))
    doc = {"period": {"from": "2026-10-01", "to": "2026-10-14"}, "generated_at": "2026-10-14T20:00:00-04:00",
           "model": "编的模型", "stats": {"count": 3}, "review": REVIEW.model_dump(), "input": payload}
    save_review(db, account, doc)
    text = render_markdown(doc)  # Markdown 不存，要看时现拼
    assert text.startswith("# 交易复盘 2026-10-01 – 2026-10-14") and "**亏损都来自一笔摊低成本。**" in text
    assert "- **摊低成本**（-$100.00，A）\n  - 1 笔，净 -$100\n  - 其余 2 笔都赚" in text
    assert "- 浮亏时不加仓（检验：「摊低成本」标签 0 笔）" in text
    assert "继续观察" not in text  # 空的部分不写
    assert text.index("## 问题") < text.index("## 做得好的")  # 问题在前
    [loaded] = load_reviews(db, account)
    assert "input" not in loaded and loaded["review"]["headline"] == REVIEW.headline
    # 页面要的两样从输入里取：上一段、基线的整体数字，点到的交易的盈亏
    assert loaded["compare"]["previous"] == {"count": 1, "net": -10.0, "win_rate_pct": 0.0, "profit_factor": 0.0, "avg_r": None}
    assert loaded["compare"]["baseline"]["count"] == 2
    assert loaded["trade_refs"] == {"A": {"count": 1, "pnl": -100.0}}
    save_review(db, account, {**doc, "model": "另一个模型"})  # 同一天重跑覆盖
    assert [r["model"] for r in load_reviews(db, account)] == ["另一个模型"]


def test_old_reviews_still_render_and_load(db, account):
    doc = {"period": {"from": "2026-10-01", "to": "2026-10-14"}, "stats": {"count": 3}, "review": OLD_REVIEW}
    text = render_markdown(doc)
    assert "这周净亏，主要亏在摊低成本。" in text and "**摊低成本**：1 笔，净 -$200" in text
    assert "- 亏损日的第二天开仓金额不超过中位数。检验：0 笔" in text
    save_review(db, account, doc)
    [loaded] = load_reviews(db, account)  # 没存输入的也能读
    assert loaded["compare"] == {"previous": None, "baseline": None} and loaded["trade_refs"] == {}


def test_drop_unknown_impacts_keeps_only_numbers_from_the_input():
    payload = review_input(journal(), date(2026, 10, 1), date(2026, 10, 14))
    result = {"went_well": [{"title": "x", "impact": 130.0}],  # 没有错误标签那组的净盈亏
              "problems": [{"title": "y", "impact": -100.0}, {"title": "z", "impact": -75.0}, {"title": "w", "impact": None}]}
    drop_unknown_impacts(result, payload)
    assert [p["impact"] for p in result["went_well"] + result["problems"]] == [130.0, -100.0, None, None]  # -75 是自己编的
