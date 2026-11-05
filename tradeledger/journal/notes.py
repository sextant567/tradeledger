"""交易笔记：你给交易写的 setup、计划止损和目标价、犯的错、情绪和笔记，存在库里的 trade_notes，
交易记录里点开一笔按交易编号（代码-开仓日，见 journal.trade_ids）写；setups 表里是你的交易策略（Playbook）和规则。
交易日志页按 setup、手工错误标签和情绪分组统计；写了计划止损的交易按它算真正的 R（journal.risk_multiples，按首日仓位的
初始风险），没写的没有 R。评分和已复盘也存在 trade_notes，但不算写过笔记（store.load_notes 分开读）。

setup 可以只写一句规则，也可以写全：系统认得出信号的（signal）、计划拿多久（hold_days）、止损怎么定（stop）、
单笔风险（risk_pct）、对应哪份研究（research），打法页（playbook.py）按这些找今天的信号、跟踪影子组合、
持仓卡（positions.py）按 hold_days 提醒时间止损。还拿着的交易可以写持仓卡：为什么拿（thesis）、看错的条件
（invalidation）、计划拿到哪天（hold_until）、下次复查（review）。
"""
from __future__ import annotations

from datetime import date

from .util import div, num

FIELDS = {"setup", "stop", "target", "mistakes", "emotion", "note", "thesis", "invalidation", "hold_until", "review"}
CARD_DATES = ("hold_until", "review")  # 持仓卡里的日期
SETUP_FIELDS = {"rules", "signal", "hold_days", "stop", "risk_pct", "research", "entry", "exit"}
# 系统认得出的信号（playbook.py 按它找今天的信号、建影子组合）；不写就只按笔记统计
SIGNALS = {"followup": "财报后跟踪升级", "index_rsi2": "指数 RSI(2) 超卖"}
# 止损怎么定：财报前的收盘价（缺口回补）、交易计划的失效价、几倍 ATR、不设（按时间出场）
STOP_RULES = {"pre_earnings_close": "财报前的收盘价", "plan": "交易计划的失效价", "none": "不设，按时间出场"}


def parse(raw: dict, shown: str = "交易笔记") -> dict:
    """笔记（[setups] 和 [trades."编号"]）整理成 {"setups": {名字: 规则}, "playbook": {名字: 整理好的字段（parse_setup）},
    "trades", "errors"}；库里读出来的也是这个样子（store.load_notes）。"""
    errors = []
    setups, playbook = {}, {}
    for name, rules in (raw.get("setups") or {}).items():
        spec, problems = parse_setup(str(name), rules)
        errors += [f"{shown} 里的 setup「{name}」{p}" for p in problems]
        setups[str(name)] = spec["rules"]
        playbook[str(name)] = spec
    trades = {}
    for key, note in (raw.get("trades") or {}).items():
        if not isinstance(note, dict):
            errors.append(f"{shown} 里的 trades.{key} 应该是一个表（[trades.\"{key}\"]）")
            continue
        unknown = sorted(set(note) - FIELDS)
        if unknown:
            errors.append(f"{shown} 里 {key} 的字段 {'、'.join(unknown)} 不认识，可用的有：{'、'.join(sorted(FIELDS))}")
        trades[str(key)] = note
    return {"path": None, "setups": setups, "playbook": playbook, "trades": trades, "errors": errors}


def parse_setup(name: str, raw) -> tuple[dict, list[str]]:
    """一个 setup：只写一句规则的，或者 [setups."名字"] 写成表的。返回 (整理好的字段, 写错的地方)，写错的字段不用。"""
    spec = {"name": name, "rules": "", "signal": None, "hold_days": None, "stop": None, "risk_pct": None,
            "research": None, "entry": None, "exit": None}
    if not isinstance(raw, dict):
        return {**spec, "rules": str(raw)}, []
    problems = []
    unknown = sorted(set(raw) - SETUP_FIELDS)
    if unknown:
        problems.append(f"的字段 {'、'.join(unknown)} 不认识，可用的有：{'、'.join(sorted(SETUP_FIELDS))}")
    spec["rules"] = str(raw.get("rules") or "")
    for key in ("research", "entry", "exit"):
        spec[key] = _text(raw.get(key))
    signal = _text(raw.get("signal"))
    if signal and signal not in SIGNALS:
        problems.append(f"的 signal 只能是 {'、'.join(SIGNALS)}，写的是 {signal}")
    else:
        spec["signal"] = signal
    hold = raw.get("hold_days")
    if hold is not None:
        if isinstance(hold, bool) or not isinstance(hold, int) or not 1 <= hold <= 500:
            problems.append(f"的 hold_days 要写 1 到 500 的整数（交易日），写的是 {hold!r}")
        else:
            spec["hold_days"] = hold
    stop = _text(raw.get("stop"))
    if stop and stop not in STOP_RULES and not _atr_stop(stop):
        problems.append(f"的 stop 只能是 {'、'.join(STOP_RULES)} 或 atr:倍数（例如 atr:3），写的是 {stop}")
    else:
        spec["stop"] = stop
    risk = raw.get("risk_pct")
    if risk is not None:
        if isinstance(risk, bool) or not isinstance(risk, (int, float)) or not 0 < risk <= 10:
            problems.append(f"的 risk_pct 要写 0 到 10 之间的数（账户的百分之几），写的是 {risk!r}")
        else:
            spec["risk_pct"] = float(risk)
    return spec, problems


def _atr_stop(text: str) -> float | None:
    """atr:3 → 3.0；不是这种写法时是 None。"""
    if not text.startswith("atr:"):
        return None
    try:
        value = float(text[4:])
    except ValueError:
        return None
    return value if 0 < value <= 20 else None


def stop_text(stop: str | None) -> str | None:
    """setup 的 stop 写成页面上的话。"""
    if not stop:
        return None
    multiple = _atr_stop(stop)
    return f"{multiple:g} 倍 ATR" if multiple else STOP_RULES.get(stop, stop)


def annotate(trade: dict | None, raw: dict) -> dict:
    """一条笔记整理成页面用的字段。trade 是交易日志里的一笔（带首日开仓均价 first_price），写了计划止损和目标时算计划的
    风险回报比：plan_rr = |目标 − 首日开仓价| ÷ |首日开仓价 − 计划止损|。R 由 journal.risk_multiples 按止损算。"""
    mistakes = raw.get("mistakes") or []
    note = {
        "setup": _text(raw.get("setup")),
        "stop": num(raw.get("stop"), 4),
        "target": num(raw.get("target"), 4),
        "mistakes": [str(m).strip() for m in ([mistakes] if isinstance(mistakes, str) else mistakes) if str(m).strip()],
        "emotion": _text(raw.get("emotion")),
        "text": _text(raw.get("note")),
        "thesis": _text(raw.get("thesis")),
        "invalidation": _text(raw.get("invalidation")),
        **{key: _day(raw.get(key)) for key in CARD_DATES},
        "problems": [],
    }
    entry = (trade or {}).get("first_price")
    if trade is None or note["stop"] is None or not entry:
        return note
    sign = 1 if trade["direction"] == "long" else -1
    risk = sign * (entry - note["stop"])
    if risk <= 0:
        note["problems"].append(f"计划止损 {note['stop']:g} 在首日开仓价 {entry:g} 的{'上方' if sign > 0 else '下方'}，算不了 R")
        return note
    if note["target"] is not None:
        reward = sign * (note["target"] - entry)
        note["plan_rr"] = num(div(reward, risk)) if reward > 0 else None
    return note


def _text(value) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _day(value) -> str | None:
    """持仓卡里的日期：TOML 的日期或者 2026-12-18 这样的文字，整理成 ISO 文字；写错的是 None。"""
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        return None
