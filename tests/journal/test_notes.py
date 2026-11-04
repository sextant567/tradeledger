import tomllib

from tradeledger.journal.notes import annotate, parse

TRADE = {"direction": "long", "fills": [["2026-09-01", "buy", 10, 100.0], ["2026-09-02", "buy", 10, 98.0]],
         "pnl": -120.0, "quantity": 20, "multiplier": 1.0, "first_price": 100.0}


def test_parse_notes():
    notes = parse(tomllib.loads('''
[setups]
"突破" = "放量突破 20 日高点"
"回踩" = { rules = "回踩 MA50 企稳" }

[trades."NVDA-2026-09-01"]
setup = "突破"
stop = 95
mistakes = "追高"
mood = "急躁"
'''), "journal/notes.toml")
    assert notes["setups"] == {"突破": "放量突破 20 日高点", "回踩": "回踩 MA50 企稳"}
    assert notes["playbook"]["回踩"]["rules"] == "回踩 MA50 企稳" and notes["playbook"]["突破"]["signal"] is None
    assert notes["trades"]["NVDA-2026-09-01"]["stop"] == 95
    assert len(notes["errors"]) == 1 and "mood" in notes["errors"][0]  # 拼错的字段提醒出来
    assert parse({}) == {"path": None, "setups": {}, "playbook": {}, "trades": {}, "errors": []}


def test_annotate_reward_to_risk_from_the_first_entry():
    note = annotate(TRADE, {"setup": " 突破 ", "stop": 95, "target": 110, "mistakes": "追高", "emotion": "", "note": "开盘追进去"})
    # 首日开仓 100、止损 95：每股风险 5；目标 110 → 风险回报 2。R 由 journal.risk_multiples 按首日仓位算，这里不算
    assert (note["setup"], note["plan_rr"], note["mistakes"], note["emotion"], note["text"]) == (
        "突破", 2.0, ["追高"], None, "开盘追进去")
    assert "r_plan" not in note
    wrong_side = annotate(TRADE, {"stop": 105})
    assert "plan_rr" not in wrong_side and "上方" in wrong_side["problems"][0]
    short = annotate({**TRADE, "direction": "short", "pnl": 50.0}, {"stop": 103, "target": 94})
    assert short["plan_rr"] == 2.0
    assert annotate(None, {"stop": 95})["stop"] == 95  # 持仓中的交易只整理笔记
