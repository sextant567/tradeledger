"""对话（方案第 19 节）：在「对话」页签说一句话，交给模型听懂，填成一张或几张草稿；
页面上看了点「存」才写进库，存的时候和对应的对话框一样过字段检查。模型只管听懂这句话，金额、成本、利息还是代码算。

每一轮发给模型的：这个会话里最近说过的话、今天的日期和前后几周的日历、账户（名称、后四位、机构、地区、类型、记法、
用过的币种、持仓的代码）、没还完的贷款（名称、币种、下两期哪天还多少）、定投计划、以前记过的收入名目。
余额、市值、以前的流水不发。

接哪家、用哪个模型（10-28 定的）：key 都放后台一个文件 data/llm.json，{"glm": "智谱的 key", "qianwen": "千问云的 key"}，
有哪家写哪家（不进 git，每次发都重新读，改了不用重启；以前单放的 data/glm.key 还认）。有 key 的那几家，模型在对话页的输入框里挑，
挑的记在库里；每家有哪些模型一天取一次。页面上没有填 key 的地方（10-26 定的）。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

import httpx
from fastapi import HTTPException

from . import calc, db, institutions

# 都是 OpenAI 那样的接口：{base}/chat/completions 说话，{base}/models 有哪些模型。千问云是阿里的，一个 key 能用千问、
# DeepSeek、GLM、Kimi 这些。model 是还没挑过时用的那个
# 10-26 拿编的库、23 句编的话试过智谱的：5.3-flashx 和 5.3-flash 都全对，flashx 一句中位 4.7 秒（flash 6 秒、慢的时候 15 秒），
# 贵一倍多也就一个月几毛钱；免费的 4.7-flash 快（1 秒多）但只对一半多，还常 429
PLATFORMS = {
    "glm": {"name": "智谱", "base": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-5.3-flashx",
            "env": "LEDGER_GLM_KEY"},
    "qianwen": {"name": "千问云", "base": "https://maas.qianwenaiapi.com/compatible-mode/v1", "model": "qwen3.7-plus",
                "env": "LEDGER_QIANWEN_KEY"},
}
SETTINGS_DIR = db.ROOT / "data"  # llm.json（还有以前单放的 glm.key）在这
EXAMPLE_KEYS = '{"glm": "智谱的 key", "qianwen": "千问云的 key"}'
NO_KEY = f"还没配模型的 key：在后台的 data/llm.json 里写 {EXAMPLE_KEYS}（有哪家写哪家，不用重启）"
TIMEOUT = 90
LIST_TIMEOUT = 15
LIST_EVERY, LIST_RETRY = timedelta(days=1), timedelta(hours=1)  # 模型列表一天取一次，没取到的一小时以后再试
HISTORY = 40  # 最近多少条话发给模型
RETRIES = 2  # 填的对不上（没有这个账户、缺了金额）时把问题告诉模型，让它改或者问你，最多几次
CALENDAR_BACK, CALENDAR_AHEAD = 42, 7  # 日历给前 6 周、后 1 周：「上个月底」「上周五」「下周一」都查得到

KIND_NAMES = {"bank": "银行", "broker": "券商", "fund": "基金", "wealth": "理财 / 保险", "other": "其他"}
METHOD_NAMES = {"polaris": "自动同步（从 Polaris 读净值和入金，不填余额、持仓；汇款到这里照常记流水）",
                "holdings": "按持仓（填股数和现金）", "balance": "按余额"}
FREQ_DAYS = "一二三四五六日"
FEE_KINDS = ["汇出行", "电报费", "中转行", "收款行", "其他"]
_CURRENCY_WORDS = {"人民币": "CNY", "元": "CNY", "块": "CNY", "rmb": "CNY", "美元": "USD", "美金": "USD", "港币": "HKD",
                   "港元": "HKD", "欧元": "EUR", "英镑": "GBP", "日元": "JPY", "新加坡元": "SGD", "新币": "SGD",
                   "澳元": "AUD", "加元": "CAD", "澳门元": "MOP"}

Ask = Callable[[list[dict], list[dict]], dict]
Check = Callable[[str, dict], dict]

# 像完整卡号、账号、身份证号的：连着 12 位以上的数字、四位一组空格或横线隔开的三组以上、18 位带 X 结尾的
# （和 db.check_sensitive 一样不存，这里还不发出去；两个金额中间隔个空格「100000 200000」不算）
_CARD = re.compile(r"(?<!\d)\d{4}(?:[ -]\d{4}){2,}(?!\d)|\d{12,}|\d{17}[Xx]")


class LLMError(Exception):
    """模型那边没回成：key 不对、欠费、没联网……页面上照这句话写。"""


# ---------- 接哪家、key、挑哪个模型、调模型 ----------

@dataclass(frozen=True)
class LLM:
    platform: str  # PLATFORMS 里的 glm、qianwen
    model: str
    key: str | None

    @property
    def name(self) -> str:
        return PLATFORMS[self.platform]["name"]

    @property
    def url(self) -> str:
        return PLATFORMS[self.platform]["base"] + "/chat/completions"


def keys(folder: Path = SETTINGS_DIR) -> dict[str, str]:
    """有 key 的那几家：环境变量、data/llm.json、以前单放的 data/glm.key，按这个先后。llm.json 写得不对的报 LLMError（页面上写原因）。"""
    try:
        conf = json.loads((folder / "llm.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        conf = {}
    except ValueError:
        conf = None
    if not isinstance(conf, dict) or not all(isinstance(v, str) for v in conf.values()):
        raise LLMError(f"后台的 data/llm.json 写得不对，照 {EXAMPLE_KEYS} 这样写")
    unknown = sorted(set(conf) - set(PLATFORMS))
    if unknown:
        raise LLMError(f"后台的 data/llm.json 里只认 {'、'.join(PLATFORMS)}，不认 {'、'.join(unknown)}")
    out = {}
    for p, info in PLATFORMS.items():
        k = os.environ.get(info["env"], "").strip() or conf.get(p, "").strip() or _old_key(folder, p)
        if k:
            out[p] = k
    return out


def _old_key(folder: Path, platform: str) -> str:
    # 10-28 以前智谱的 key 单放 data/glm.key，还认；挪进 llm.json 以后可以删掉
    if platform != "glm":
        return ""
    try:
        return (folder / "glm.key").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def chosen(c, folder: Path = SETTINGS_DIR) -> LLM:
    """现在用哪个模型：对话页上挑的（库里 settings 的 chat_model）；没挑过、挑的那家没 key 了，用第一家有 key 的默认那个。
    哪家都没 key 的，key 是 None（发的时候说一句配在哪）。"""
    ks = keys(folder)
    pick = _json_setting(c, "chat_model") or {}
    if pick.get("platform") in ks:
        p = pick["platform"]
        return LLM(p, str(pick.get("model") or PLATFORMS[p]["model"]), ks[p])
    p = next(iter(ks), "glm")
    return LLM(p, PLATFORMS[p]["model"], ks.get(p))


def model_list(c, folder: Path = SETTINGS_DIR) -> dict:
    """对话页的下拉：有 key 的那几家、各家的模型（取到的列表；还没取到的只有默认那个）、现在用的哪个。"""
    now = chosen(c, folder)
    cache = _json_setting(c, "chat_models") or {}
    out = []
    for p in keys(folder):
        got = cache.get(p) or {}
        ids = list(got.get("ids") or [PLATFORMS[p]["model"]])
        if p == now.platform and now.model not in ids:
            ids.insert(0, now.model)
        out.append({"id": p, "name": PLATFORMS[p]["name"], "models": ids, "fetched_at": got.get("at"),
                    "error": got.get("error")})
    return {"current": {"platform": now.platform, "model": now.model} if now.key else None, "platforms": out}


def choose(c, platform: str, model: str, folder: Path = SETTINGS_DIR) -> dict:
    """对话页上挑了一个模型：那家要有 key、模型要在它的列表里，记进库里（以后每句都用它）。返回和 model_list 一样的。"""
    listed = {p["id"]: p["models"] for p in model_list(c, folder)["platforms"]}
    if platform not in listed:
        raise db.Refused(f"还没配{PLATFORMS.get(platform, {}).get('name', platform)}的 key")
    if model not in listed[platform]:
        raise db.Refused(f"{PLATFORMS[platform]['name']}没有 {model} 这个模型")
    db.set_setting(c, "chat_model", json.dumps({"platform": platform, "model": model}))
    return model_list(c, folder)


def refresh_models(c, folder: Path = SETTINGS_DIR, fetch=None, now: datetime | None = None) -> None:
    """有 key 的每家，一天没取过模型列表的去取一次（没取到的一小时以后再试），存进库里；没取到的留着上次的。
    常驻的服务在后台每 5 分钟看一次，打开对话页时也看一次。fetch 是测试换成编好的。"""
    now = now or db.now_bj()
    stamp = now.isoformat(timespec="seconds")
    cache = _json_setting(c, "chat_models") or {}
    changed = False
    for p, k in keys(folder).items():
        old = cache.get(p) or {}
        if old.get("tried") and now - datetime.fromisoformat(old["tried"]) < (LIST_RETRY if old.get("error") else LIST_EVERY):
            continue
        try:
            cache[p] = {"ids": clean_models((fetch or fetch_models)(p, k)), "at": stamp, "tried": stamp, "error": None}
        except LLMError as e:
            cache[p] = {**old, "tried": stamp, "error": str(e)}
        changed = True
    if changed:
        db.set_setting(c, "chat_models", json.dumps(cache, ensure_ascii=False))


def fetch_models(platform: str, key: str, transport: httpx.BaseTransport | None = None) -> list:
    """问一家有哪些模型：GET {base}/models，回的是 OpenAI 那样的 {"data": [{"id", "created"}, …]}。"""
    who = PLATFORMS[platform]["name"]
    try:
        with httpx.Client(timeout=LIST_TIMEOUT, transport=transport) as h:
            r = h.get(PLATFORMS[platform]["base"] + "/models", headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError:
        raise LLMError(f"连不上{who}，模型列表没取到")
    if r.status_code == 401:
        raise LLMError(f"{who}的 key 不对或者过期了")
    if r.status_code != 200:
        raise LLMError(f"{who}的模型列表没取到（{r.status_code}）")
    try:
        items = r.json()["data"]
    except (ValueError, KeyError, TypeError):
        raise LLMError(f"{who}回的模型列表看不懂")
    return items if isinstance(items, list) else []


# 不是拿来说话的（向量、排序、语音、图片、视频、看图、翻译、写代码、角色扮演……）不放进下拉
_NOT_CHAT = re.compile(r"embed|rerank|tts|asr|paraformer|sensevoice|cosyvoice|sambert|speech|audio|realtime|omni|image|"
                       r"video|flux|diffusion|^wan|t2[iv]|i2v|(?:^|[-.])vl(?:[-.]|$)|\b4v|qvq|ocr|(?:^|-)mt(?:-|$)|"
                       r"translat|character|doc|research|gui|coder|math|cog|^tongyi|farui", re.I)
# 带日期的快照（qwen-plus-2025-07-28、deepseek-v4.1-flash-1017、qwen-plus-latest），有不带日期的那个就不另列
_SNAPSHOT = re.compile(r"^(.+?)-(?:\d{4}-\d{2}-\d{2}|\d{8}|\d{4}|latest)$")


def clean_models(items: list) -> list[str]:
    """模型列表整理成下拉里的：只留说话的，快照不另列；同一家的放一起（按字母），每一家里新出的在前。"""
    got: dict[str, int] = {}
    for it in items:
        mid = it.get("id") if isinstance(it, dict) else None
        if isinstance(mid, str) and mid.strip() and not _NOT_CHAT.search(mid):
            got[mid.strip()] = it["created"] if isinstance(it.get("created"), int) else 0
    keep = [m for m in got if not ((s := _SNAPSHOT.match(m)) and s.group(1) in got)]
    keep.sort(reverse=True)  # 同一天出的，名字长的在前：glm-5.3-flashx、glm-5.3-flash、glm-5.3
    keep.sort(key=lambda m: (re.match(r"[a-z]*", m.lower()).group(0), -got[m]))
    return keep


def _json_setting(c, key: str):
    try:
        return json.loads(db.setting(c, key) or "null")
    except ValueError:
        return None


# 挑的模型不认思考的开关（有的关不了、有的没有这个开关）：去掉这几项再发一次，按模型自己的来
_THINKING = ("thinking", "reasoning_effort", "enable_thinking")


def ask_model(messages: list[dict], tools: list[dict], llm: LLM, transport: httpx.BaseTransport | None = None) -> dict:
    """调一次对话补全，返回模型那条消息（content、tool_calls）。"""
    who = llm.name
    body = {"model": llm.model, "messages": messages, "tools": tools, "tool_choice": "auto", **_extra(llm)}
    r = _post(llm, body, transport)
    if r.status_code == 400 and re.search(r"thinking|reasoning|思考", r.text, re.I):
        r = _post(llm, {k: v for k, v in body.items() if k not in _THINKING}, transport)
    if r.status_code != 200:
        raise LLMError(_explain(r, llm))
    try:
        choice = r.json()["choices"][0]
        message = choice["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError(f"{who}回的东西看不懂，再发一次试试")
    reason = choice.get("finish_reason")
    if reason in ("sensitive", "content_filter"):
        raise LLMError(f"{who}说这句话里有它不处理的内容，换个说法再发")
    if reason == "length":
        raise LLMError("模型没说完就停了，再发一次试试")
    if reason in ("network_error", "model_context_window_exceeded"):
        raise LLMError(f"{who}那边出了点问题，再发一次试试；还不行就开个新对话")
    return message


def _post(llm: LLM, body: dict, transport: httpx.BaseTransport | None) -> httpx.Response:
    try:
        with httpx.Client(timeout=TIMEOUT, transport=transport) as h:
            return h.post(llm.url, json=body, headers={"Authorization": f"Bearer {llm.key}"})
    except httpx.TimeoutException:
        raise LLMError(f"{llm.name} {TIMEOUT} 秒都没回，再发一次试试")
    except httpx.HTTPError:
        raise LLMError(f"连不上{llm.name}，看看有没有联网")


def _extra(llm: LLM) -> dict:
    if llm.platform == "qianwen":
        # 千问云关掉思考，快一些；max_tokens 它说旧了，新接的用 max_completion_tokens
        return {"max_completion_tokens": 8192, "enable_thinking": False}
    # 智谱：glm-5.3 系列关不了思考（传 disabled 会报错），让它想得少一点、快一点；别的型号关掉
    if llm.model.startswith("glm-5.3"):
        return {"max_tokens": 8192, "thinking": {"type": "enabled"}, "reasoning_effort": "low"}
    return {"max_tokens": 8192, "thinking": {"type": "disabled"}}


# 出错的说法：智谱的 code 是数字，千问云的是英文，不会撞上
_BAD_KEY = {"InvalidApiKey", "invalid_api_key"}
_ARREARS = {"1113", *(str(n) for n in range(1316, 1322)), "Arrearage", "isv.OUT_OF_SERVICE"}
_QUOTA = {"insufficient_quota", "Throttling.AllocationQuota", "AllocationQuota.FreeTierOnly"}
_NO_MODEL = {"1211", "model_not_found", "ModelNotFound", "AccessDenied.Unpurchased"}
_REFUSED = {"1301", "data_inspection_failed", "DataInspectionFailed"}


def _explain(r: httpx.Response, llm: LLM) -> str:
    try:
        err = r.json().get("error") or {}
    except (ValueError, AttributeError):
        err = {}
    who = llm.name
    code, msg = str(err.get("code") or ""), str(err.get("message") or r.text[:200])
    if r.status_code == 401 or code in _BAD_KEY:
        return f"{who}的 key 不对或者过期了，重新填一个"
    if code in _ARREARS:
        return f"{who}的账户欠费了（或者到了用量上限），充值以后再发"
    if code in _QUOTA:
        return f"{who}的额度用完了（免费的用完了要在控制台开通按量付费）"
    if code in _NO_MODEL or r.status_code == 404:
        return f"{who}没有 {llm.model} 这个模型（或者还没开通）"
    if code in _REFUSED:
        return f"{who}说这句话里有它不处理的内容，换个说法再发"
    if r.status_code == 429:
        return f"{who}那边忙不过来，等一会儿再发"
    return f"{who}出错了（{r.status_code}{'，' + code if code else ''}）：{msg}"


# ---------- 发给模型的规矩、账本的情况、工具 ----------

RULES = """你是一个个人账本里的记账助手。用户用大白话说发生了什么（换汇、汇款、转账、工资到账、还款、定投、月底的余额、买卖股票），你调工具把它填成账本里的记录。填好的是草稿，用户在页面上看一眼、点「存」才记进账本。

- 账户、贷款、定投计划只用下面列出来的编号，不要编。说的对不上、或者有两个都像的，先问是哪个，不要猜
- 金额照用户说的写成数字：「2 万 3」是 23000，「1.5w」是 15000，「三千二」是 3200，「6 万 8」是 68000。不要自己算汇率、利息、手续费；没说的费用不写
- 日期按北京时间，没说就是今天。「昨天」「上周五」「月底」「15 号」照下面的日历查，不要自己推算；月初说「月底的余额」是上个月的最后一天
- 一句话说了几件事就调几次工具，一件事一次
- 缺了非知道不可的（金额、哪个账户）就问一句；能空着的空着
- 调完工具不用把内容再复述一遍；有要用户留意的说一句就行（比如跨境汇款没说到没到，先算在路上）
- 问账本里的数（还欠多少、这个月花了多少），说这里只管记账，数在「总览」「每月」页签
- 用中文，简短，不用 Markdown

流水（record_move）：
- 同一个账户换币种是换汇：从、到写同一个账户，付出、到账写两种货币各多少
- 不同账户之间是转账；跨了地区（内地、香港、美国、新加坡……）是跨境汇款，要写到账日期：
  - 说了哪天到的（「周一到的」「15 号到账」）写那天
  - 说了到账多少（「到账 8650 港币」），或者「到了」「已经到账」，没说哪天的：就是到了，到账日期写和汇出同一天
  - 只有说了「在路上」「还没到」「预计……到」，或者只说汇了多少、到账一个字没提的，才不写（算在路上）
- 中途被扣掉的（比如中转行扣了 15 美元）直接少写到账的金额，不写进费用；另外付的（汇出行手续费、电报费）写进费用；到了以后收款行才扣的，到账写全额，扣的写一项「收款行」费用
- 存现金：从不写；取现金、花到外面：到不写。工资、奖金这类收入用 record_income
- 汇到自动同步的那个账户照常记流水"""


def context(data: dict, today: date) -> str:
    """账本现在的情况，每一轮重新写（加了账户、还了一期都跟着变）。不写余额、市值、以前的流水。"""
    lines = [f"今天是 {today.isoformat()} 周{FREQ_DAYS[today.weekday()]}（北京时间）。", "", "日历："]
    for k in range(-CALENDAR_BACK, CALENDAR_AHEAD + 1):
        d = today + timedelta(days=k)
        lines.append(f"{d.isoformat()} 周{FREQ_DAYS[d.weekday()]}" + ("（今天）" if k == 0 else ""))
    accounts = [a for a in data["accounts"] if not _closed(a, today)]
    lines += ["", "账户（编号：名称｜机构｜地区和类型｜记法｜用过的币种｜持仓）："]
    lines += [_account_line(a, data, today) for a in accounts] or ["（还没有账户）"]
    loans = [x for x in (_loan_line(loan, data, today) for loan in data["loans"]) if x]
    lines += ["", "没还完的贷款（编号：名称｜币种｜没确认的几期）："] + (loans or ["（没有）"])
    # 还清了的只给名字：说到它时能答「已经还清了」，而不是「没有这笔贷款」
    done = [loan["name"] for loan in data["loans"] if not _loan_line(loan, data, today)]
    if done:
        lines.append("已经还清、每一期都确认过的贷款（不用再记还款）：" + "、".join(done))
    plans = [x for x in (_plan_line(p, data, today) for p in data["dca_plans"]) if x]
    lines += ["", "定投计划（编号：买什么｜定投账户｜从哪扣｜每期｜什么时候扣）："] + (plans or ["（没有）"])
    names = sorted({m["income_name"] for m in data["moves"] if m["income_name"]})
    if names:
        lines += ["", "以前记过的收入名目：" + "、".join(names)]
    lines += ["", "币种写三个大写字母：" + "、".join(f"{c} {n}" for c, n in calc.CURRENCY_NAMES.items())]
    return "\n".join(lines)


def _closed(a: dict, today: date) -> bool:
    return bool(a["closed_on"]) and calc.day(a["closed_on"]) <= today


def _account_line(a: dict, data: dict, today: date) -> str:
    inst = institutions.get(a["institution"])
    curs = {b["currency"] for b in data["balances"] if b["account_id"] == a["id"]}
    for m in data["moves"]:
        if m["from_account"] == a["id"]:
            curs.add(m["from_currency"])
        if m["to_account"] == a["id"]:
            curs.add(m["to_currency"])
    curs |= set(inst["currencies"] if inst else [])
    held = _holdings(a["id"], data, today) if a["method"] == "holdings" else {}
    bits = [f"{a['id']}：{a['name']}" + (f"（尾号 {a['last4']}）" if a["last4"] else ""),
            inst["name"] if inst else "—",
            calc.REGION_NAMES[a["region"]] + KIND_NAMES[a["kind"]],
            METHOD_NAMES[a["method"]],
            "、".join(sorted(curs, key=_currency_rank)) or "—"]
    if a["method"] == "holdings":
        bits.append("、".join(s for s, q in held.items() if q > 0) or "没有持仓")
    return "｜".join(bits)


def _currency_rank(c: str):
    return (calc.CURRENCY_RANK.get(c, 9), c)


def _holdings(account_id: int, data: dict, as_of: date) -> dict[str, Decimal]:
    """一个按持仓记的账户在 as_of 那天每个代码的股数（改了持仓存新的一天，用最近一天的）。"""
    out: dict[str, Decimal] = {}
    rows = [p for p in data["positions"] if p["account_id"] == account_id and calc.day(p["on_date"]) <= as_of]
    for p in sorted(rows, key=lambda p: (p["on_date"], p["id"])):
        out[p["symbol"]] = Decimal(p["quantity"])
    return out


def _schedule(loan: dict, data: dict, today: date) -> dict:
    return calc.loan_schedule(loan, [p for p in data["loan_payments"] if p["loan_id"] == loan["id"]], today)


def _loan_line(loan: dict, data: dict, today: date) -> str | None:
    if loan["settled_on"]:
        return None
    s = _schedule(loan, data, today)
    todo = [p for p in s["periods"] if not p["confirmed"]]
    if s["settled"] or not todo:
        return None
    due = "、".join(f"第 {p['period']} 期 {p['due'].isoformat()} 应还 {_amount_text(p['payment'])}" for p in todo[:2])
    return f"{loan['id']}：{loan['name']}｜{calc.CURRENCY_NAMES.get(loan['currency'], loan['currency'])}｜{due}"


def _plan_line(p: dict, data: dict, today: date) -> str | None:
    if p["end_on"] and calc.day(p["end_on"]) < today:
        return None
    names = {a["id"]: a["name"] for a in data["accounts"]}
    if p["freq"] == "daily":
        when = "每个交易日（到了日子自动记；没扣成的那天用 skip_dca）"
    elif p["freq"] == "monthly":
        when = f"每月 {p['day']} 号"
    else:
        when = ("每周" if p["freq"] == "weekly" else "每两周") + f"周{FREQ_DAYS[p['day'] - 1]}"
    if p["freq"] != "daily":
        todo = _dca_todo(p, data, today)
        when += "，没确认的：" + ("、".join(d.isoformat() for d in todo) if todo else "没有")
    if p["paused_on"] and calc.day(p["paused_on"]) <= today:
        when += f"（{p['paused_on']} 起暂停了）"
    src = f"{p['from_account']} {names.get(p['from_account'], '')}" if p["from_account"] else "外面"
    sym = f"（代码 {p['symbol']}）" if p["symbol"] else ""
    return (f"{p['id']}：{p['name']}{sym}｜{p['account_id']} {names.get(p['account_id'], '')}｜{src}｜"
            f"{_amount_text(p['amount'])} {calc.CURRENCY_NAMES.get(p['currency'], p['currency'])}｜{when}")


def _dca_todo(plan: dict, data: dict, today: date) -> list[date]:
    """按月、按周的定投最近两个月里过了日子、还没点「已扣」的期。"""
    done = {m["dca_due"] for m in data["moves"] if m["dca_plan_id"] == plan["id"]}
    return [d for d in calc.dca_dues(plan, today - timedelta(days=62), today) if d.isoformat() not in done]


def _amount_text(x) -> str:
    return f"{Decimal(x):,.2f}"


def _fn(name: str, desc: str, props: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc,
                                             "parameters": {"type": "object", "properties": props, "required": required}}}


def _date(d: str) -> dict:
    return {"type": "string", "description": d + "，写成 2026-01-31 这样"}


def _num(d: str) -> dict:
    return {"type": "number", "description": d}


def _cur(d: str) -> dict:
    return {"type": "string", "description": d + "，三个大写字母"}


def _id(d: str) -> dict:
    return {"type": "integer", "description": d}


_NOTE = {"type": "string", "description": "备注，用户特别交代的才写"}

TOOLS = [
    _fn("record_move", "记一笔流水：换汇、转账、跨境汇款、存现金、取现金。工资、奖金这类收入用 record_income。", {
        "on_date": _date("汇出或换汇那天"),
        "from_account": _id("钱从哪个账户出去（账户编号）；存现金这种从外面进来的不写"),
        "from_currency": _cur("付出的币种"),
        "from_amount": _num("付出多少"),
        "to_account": _id("钱到哪个账户（账户编号）；取现金、花到外面的不写"),
        "to_currency": _cur("到账的币种"),
        "to_amount": _num("到账多少；中途被扣掉的直接少写"),
        "arrived_on": _date("跨境汇款到账那天：说了到账多少或者「到了」、没说哪天的，写和汇出同一天；"
                            "说了在路上、还没到，或者到账一个字没提的才不写（算在路上）"),
        "fees": {"type": "array", "description": "另外付的费用（汇出行手续费、电报费、到了以后收款行扣的）；从金额里直接扣掉的不写",
                 "items": {"type": "object", "properties": {
                     "kind": {"type": "string", "enum": FEE_KINDS, "description": "名目"},
                     "currency": _cur("费用的币种"), "amount": _num("多少")},
                     "required": ["kind", "currency", "amount"]}},
        "note": _NOTE,
    }, ["on_date", "from_currency", "from_amount", "to_currency", "to_amount"]),
    _fn("record_income", "记一笔收入：工资、奖金、房租这类从外面进到账户的钱，记税后到手的。", {
        "on_date": _date("到账那天"),
        "to_account": _id("进哪个账户（账户编号）"),
        "currency": _cur("币种"),
        "amount": _num("到手多少"),
        "income_name": {"type": "string", "description": "名目：工资、奖金、房租收入……以前记过的照用"},
        "note": _NOTE,
    }, ["on_date", "to_account", "currency", "amount", "income_name"]),
    _fn("fill_balances", "填余额：一个或几个账户某天的余额（按持仓记的账户填的是现金）。用户报的是 App 上看到的数，照抄。", {
        "on_date": _date("哪天的余额；「月底」是那个月的最后一天"),
        "items": {"type": "array", "items": {"type": "object", "properties": {
            "account": _id("账户编号"), "currency": _cur("币种"), "amount": _num("余额")},
            "required": ["account", "currency", "amount"]}},
    }, ["on_date", "items"]),
    _fn("pay_loan", "贷款按期还了一期（「已还」）。没说第几期的不写，按最早一期没确认的算；金额、日期和计划一样的不写。", {
        "loan": _id("贷款编号"),
        "period": _id("第几期"),
        "paid_on": _date("实际还款那天"),
        "amount": _num("实际还了多少"),
        "principal": _num("其中本金（银行写了才写）"),
        "note": _NOTE,
    }, ["loan"]),
    _fn("prepay_loan", "提前还款：计划以外多还的本金。", {
        "loan": _id("贷款编号"),
        "paid_on": _date("哪天还的"),
        "amount": _num("一共扣了多少"),
        "principal": _num("其中本金（连利息一起付、银行写了本金多少的才写）"),
        "recalc": {"type": "string", "enum": ["shorten", "reduce"],
                   "description": "之后怎么算：shorten 缩短期限（月供不变，没说就是这个），reduce 减少月供（期数不变）"},
        "note": _NOTE,
    }, ["loan", "paid_on", "amount"]),
    _fn("confirm_dca", "按月、按周扣的定投扣了一期（「已扣」）。每个交易日扣的自动记，不用这个。", {
        "plan": _id("定投计划编号"),
        "due": _date("哪一期（应扣的那天）；没说的不写，按最近一期没确认的算"),
        "amount": _num("实际扣了多少（和计划不一样才写）"),
    }, ["plan"]),
    _fn("skip_dca", "每个交易日扣的定投某一天没扣成（卡里钱不够、暂停申购、限购）。", {
        "plan": _id("定投计划编号"),
        "day": _date("哪天没扣"),
    }, ["plan", "day"]),
    _fn("set_positions", "按持仓记的账户改持仓：买卖以后的股数。", {
        "account": _id("账户编号"),
        "on_date": _date("哪天"),
        "items": {"type": "array", "items": {"type": "object", "properties": {
            "symbol": {"type": "string", "description": "代码，按 Yahoo 的写法：港股 0700.HK，A 股 510300.SS 或 000001.SZ，美股 AAPL"},
            "quantity": _num("现在一共多少股（用户说了总数才写）"),
            "change": _num("这次买了多少写正数、卖了多少写负数（用户说的是买卖才写）")},
            "required": ["symbol"]}},
    }, ["account", "on_date", "items"]),
]


# ---------- 模型填的 → 草稿 ----------

class _Fill:
    """把模型填的一次工具整理成草稿：编号对上账本、金额写成数字、日期按北京时间；对不上的记进 problems。"""

    def __init__(self, data: dict, today: date, check: Check, said: str = ""):
        self.data, self.today, self.check, self.said = data, today, check, said
        self.accounts = {a["id"]: a for a in data["accounts"]}
        self.problems: list[str] = []

    def bad(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    def account(self, v, what: str, required: bool = True) -> int | None:
        if v in (None, "", 0):
            if required:
                self.bad(f"没说{what}")
            return None
        if isinstance(v, str) and not v.strip().isdigit():
            hits = [a for a in self.accounts.values() if a["name"] == v.strip() and not _closed(a, self.today)]
            if len(hits) == 1:
                return hits[0]["id"]
            self.bad(f"{what}「{v}」对不上账户")
            return None
        try:
            a = self.accounts.get(int(v))
        except (TypeError, ValueError):
            a = None
        if a is None:
            self.bad(f"没有编号 {v} 的账户")
            return None
        if _closed(a, self.today):
            self.bad(f"{a['name']}已经关掉了")
        return a["id"]

    def amount(self, v, what: str, required: bool = True, signed: bool = False) -> str | None:
        x = _number(v)
        if x is None:
            if v not in (None, ""):
                self.bad(f"{what}「{v}」不是数")
            elif required:
                self.bad(f"没说{what}")
            return None
        if x < 0 and not signed:
            self.bad(f"{what}不能是负的")
        return _plain_number(x)

    def currency(self, v, what: str) -> str | None:
        s = str(v or "").strip()
        c = (_CURRENCY_WORDS.get(s.lower()) or _CURRENCY_WORDS.get(s) or s).upper()
        if not re.fullmatch(r"[A-Z]{3}", c):
            self.bad(f"没说{what}" if not s else f"{what}「{s}」不认识")
            return None
        return c

    def day(self, v, what: str, default: date | None) -> str | None:
        if v in (None, ""):
            if default is None:
                return None
            return default.isoformat()
        d = _parse_day(str(v), self.today)
        if d is None:
            self.bad(f"{what}「{v}」不是日期")
            return None
        return d.isoformat()

    def note(self, v) -> str | None:
        s = str(v or "").strip()
        return s or None

    def row(self, table: str, body: dict) -> dict:
        """过一遍和页面上一样的字段检查；过不了的照原样留着（页面上「改一下」能改），原因记进 problems。"""
        try:
            return self.check(table, body)
        except HTTPException as e:
            self.bad(str(e.detail))
            return body

    def loan(self, v) -> dict | None:
        loan = next((x for x in self.data["loans"] if str(x["id"]) == str(v)), None)
        if loan is None:
            self.bad(f"没有编号 {v} 的贷款" if v not in (None, "") else "没说哪笔贷款")
        self.named(loan, self.data["loans"])
        return loan

    def plan(self, v) -> dict | None:
        plan = next((x for x in self.data["dca_plans"] if str(x["id"]) == str(v)), None)
        if plan is None:
            self.bad(f"没有编号 {v} 的定投计划" if v not in (None, "") else "没说哪个定投计划")
        self.named(plan, self.data["dca_plans"])
        return plan

    def named(self, picked: dict | None, items: list[dict]) -> None:
        # 话里点了名的贷款、定投计划，模型填成了另一个（「车贷还了」车贷早还清了，它填成消费贷）：退回去让它改或者问
        said = [x for x in items if x["name"] and x["name"] in self.said]
        if picked is not None and said and picked not in said:
            self.bad(f"用户说的是{'、'.join(x['name'] for x in said)}，填成了{picked['name']}")


def _number(v) -> Decimal | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    if isinstance(v, (int, Decimal)):
        return Decimal(v)
    if isinstance(v, float):
        return Decimal(str(v))
    s = re.sub(r"[\s,，]", "", str(v))
    s = re.sub(r"^(HK|S|A|C|JP|MOP)?[$¥￥€£]", "", s)
    mult = Decimal(1)
    if s[-1:] in ("万", "w", "W"):
        s, mult = s[:-1], Decimal(10000)
    try:
        return Decimal(s) * mult
    except InvalidOperation:
        return None


def _plain_number(x: Decimal) -> str:
    s = format(x, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _parse_day(s: str, today: date) -> date | None:
    s = s.strip().replace("/", "-").replace(".", "-")
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s) or re.fullmatch(r"(\d{1,2})-(\d{1,2})", s)
    if not m:
        return None
    nums = [int(x) for x in m.groups()]
    y, mo, d = nums if len(nums) == 3 else [today.year, *nums]
    try:
        out = date(y, mo, d)
    except ValueError:
        return None
    # 只写了月、日的：一月里说「12-30」是去年的
    if len(nums) == 2 and out > today + timedelta(days=60):
        out = out.replace(year=y - 1)
    return out


def _move(x: _Fill, a: dict):
    # 只说了一边（「取了 2000 现金」「存了 5000」）：另一边同币种、同金额，不用为这个再问模型一轮
    a = dict(a)
    for one, other in (("to", "from"), ("from", "to")):
        if a.get(f"{one}_currency") in (None, "") and a.get(f"{other}_currency") not in (None, ""):
            a[f"{one}_currency"] = a[f"{other}_currency"]
            if a.get(f"{one}_amount") in (None, ""):
                a[f"{one}_amount"] = a.get(f"{other}_amount")
        elif a.get(f"{one}_amount") in (None, "") and a.get(f"{one}_currency") == a.get(f"{other}_currency"):
            a[f"{one}_amount"] = a.get(f"{other}_amount")
    body = {"on_date": x.day(a.get("on_date"), "日期", x.today),
            "from_account": x.account(a.get("from_account"), "付出的账户", required=False),
            "from_currency": x.currency(a.get("from_currency"), "付出的币种"),
            "from_amount": x.amount(a.get("from_amount"), "付出多少"),
            "to_account": x.account(a.get("to_account"), "到账的账户", required=False),
            "to_currency": x.currency(a.get("to_currency"), "到账的币种"),
            "to_amount": x.amount(a.get("to_amount"), "到账多少"),
            "arrived_on": x.day(a.get("arrived_on"), "到账日期", None),
            "fees": _fees(x, a.get("fees")), "is_opening": False, "dca_plan_id": None, "dca_due": None,
            "income_name": None, "note": x.note(a.get("note"))}
    return "move", {"row": body if x.problems else x.row("moves", body)}, {}


def _items(v) -> list[dict]:
    return [it for it in v if isinstance(it, dict)] if isinstance(v, list) else []


def _fees(x: _Fill, fees) -> list[dict]:
    out = []
    for f in _items(fees):
        kind = f.get("kind") if f.get("kind") in FEE_KINDS else "其他"
        cur, amt = x.currency(f.get("currency"), f"{kind}费用的币种"), x.amount(f.get("amount"), f"{kind}费用")
        if cur and amt is not None:
            out.append({"kind": kind, "currency": cur, "amount": amt})
    return out


def _income(x: _Fill, a: dict):
    cur, amt = x.currency(a.get("currency"), "币种"), x.amount(a.get("amount"), "到手多少")
    body = {"on_date": x.day(a.get("on_date"), "日期", x.today), "from_account": None, "from_currency": cur,
            "from_amount": amt, "to_account": x.account(a.get("to_account"), "进哪个账户"), "to_currency": cur,
            "to_amount": amt, "arrived_on": None, "fees": [], "is_opening": False, "dca_plan_id": None, "dca_due": None,
            "income_name": x.note(a.get("income_name")), "note": x.note(a.get("note"))}
    return "income", {"row": body if x.problems else x.row("moves", body)}, {}


def _balances(x: _Fill, a: dict):
    on = x.day(a.get("on_date"), "日期", x.today)
    rows, seen = [], set()
    if not _items(a.get("items")):
        x.bad("没说哪个账户、多少")
    for it in _items(a.get("items")):
        before = len(x.problems)
        aid, cur = x.account(it.get("account"), "账户"), x.currency(it.get("currency"), "币种")
        acc = x.accounts.get(aid)
        if acc and acc["method"] == "polaris":
            x.bad(f"{acc['name']}从 Polaris 自动同步，不用填余额")
        if (aid, cur) in seen:
            x.bad(f"{acc['name'] if acc else aid}的{calc.CURRENCY_NAMES.get(cur, cur)}填了两次")
        seen.add((aid, cur))
        body = {"account_id": aid, "currency": cur, "on_date": on, "amount": x.amount(it.get("amount"), "余额"),
                "is_opening": False, "opening_invested": None}
        rows.append(body if len(x.problems) > before else x.row("balances", body))
    return "balances", {"rows": rows}, {}


def _pay_loan(x: _Fill, a: dict):
    loan = x.loan(a.get("loan"))
    if loan is None:
        return "pay_loan", {}, {}
    s = _schedule(loan, x.data, x.today)
    if a.get("period") in (None, ""):
        p = next((p for p in s["periods"] if not p["confirmed"]), None)
        if p is None:
            x.bad(f"{loan['name']}每一期都确认过了")
    else:
        p = next((p for p in s["periods"] if str(p["period"]) == str(a["period"])), None)
        if p is None:
            x.bad(f"{loan['name']}没有第 {a['period']} 期")
        elif p["confirmed"]:
            x.bad(f"{loan['name']}第 {p['period']} 期已经确认过了")
    info = {"name": loan["name"], "currency": loan["currency"]}
    if p is None:
        return "pay_loan", {"loan_id": loan["id"]}, info
    body = {"loan_id": loan["id"], "period": p["period"], "paid_on": x.day(a.get("paid_on"), "还款日", p["due"]),
            "amount": x.amount(a.get("amount"), "实际还了多少", required=False) or _plain_number(p["payment"]),
            "principal": x.amount(a.get("principal"), "其中本金", required=False), "note": x.note(a.get("note"))}
    if not x.problems:
        x.row("loan_payments", {**body, "kind": "scheduled", "recalc": None})
    return "pay_loan", body, {**info, "due": p["due"].isoformat(), "planned": _plain_number(p["payment"])}


def _prepay(x: _Fill, a: dict):
    loan = x.loan(a.get("loan"))
    recalc = a.get("recalc") if a.get("recalc") in ("shorten", "reduce") else "shorten"
    body = {"loan_id": loan["id"] if loan else None, "period": None, "paid_on": x.day(a.get("paid_on"), "日期", x.today),
            "amount": x.amount(a.get("amount"), "金额"), "kind": "prepay", "recalc": recalc, "note": x.note(a.get("note")),
            "principal": x.amount(a.get("principal"), "其中本金", required=False)}
    info = {"name": loan["name"], "currency": loan["currency"]} if loan else {}
    return "prepay", {"row": body if x.problems else x.row("loan_payments", body)}, info


def _dca(x: _Fill, a: dict):
    plan = x.plan(a.get("plan"))
    if plan is None:
        return "dca", {}, {}
    info = {"name": plan["name"], "currency": plan["currency"], "account_id": plan["account_id"],
            "from_account": plan["from_account"]}
    if plan["freq"] == "daily":
        x.bad(f"{plan['name']}每个交易日自动记，不用确认；哪天没扣成说一声")
        return "dca", {"plan_id": plan["id"]}, info
    done = {m["dca_due"] for m in x.data["moves"] if m["dca_plan_id"] == plan["id"]}
    due = x.day(a.get("due"), "哪一期", None)
    if due is None and not x.problems:
        todo = _dca_todo(plan, x.data, x.today)
        if todo:
            due = todo[-1].isoformat()
        else:
            x.bad(f"{plan['name']}最近没有要确认的期")
    elif due is not None:
        d = calc.day(due)
        if d not in calc.dca_dues(plan, d, d):
            x.bad(f"{due} 不是{plan['name']}扣款的日子")
        elif due in done:
            x.bad(f"{plan['name']} {due} 那一期已经确认过了")
    amount = x.amount(a.get("amount"), "实际扣了多少", required=False) or _plain_number(Decimal(plan["amount"]))
    return "dca", {"plan_id": plan["id"], "due": due, "amount": amount}, info


def _dca_skip(x: _Fill, a: dict):
    plan = x.plan(a.get("plan"))
    if plan is None:
        return "dca_skip", {}, {}
    due = x.day(a.get("day"), "哪天", None)
    if plan["freq"] != "daily":
        x.bad(f"{plan['name']}不是每个交易日扣的：那一期没扣就别点「已扣」，不用标")
    elif due is None:
        x.bad("没说哪天没扣")
    else:
        d = calc.day(due)
        if d not in calc.dca_dues(plan, d, d, calc.trading_days(x.data)):
            x.bad(f"{due} {plan['name']}本来就不扣（不是交易日，或者不在计划的日子里）")
        elif any(s["plan_id"] == plan["id"] and s["due"] == due for s in x.data["dca_skips"]):
            x.bad(f"{due} 已经标过没扣了")
    return "dca_skip", {"plan_id": plan["id"], "due": due}, {"name": plan["name"]}


def _positions(x: _Fill, a: dict):
    aid = x.account(a.get("account"), "账户")
    acc = x.accounts.get(aid)
    if acc and acc["method"] != "holdings":
        x.bad(f"{acc['name']}不是按持仓记的，没有持仓")
    on = x.day(a.get("on_date"), "日期", x.today)
    held = _holdings(aid, x.data, calc.day(on)) if aid and on else {}
    rows, before = [], {}
    if not _items(a.get("items")):
        x.bad("没说哪只、多少股")
    for it in _items(a.get("items")):
        sym = str(it.get("symbol") or "").strip().upper()
        if not sym:
            x.bad("有一只没写代码")
            continue
        q = x.amount(it.get("quantity"), f"{sym}的股数", required=False)
        ch = x.amount(it.get("change"), f"{sym}买卖的股数", required=False, signed=True)
        old = held.get(sym)
        if q is None and ch is None:
            x.bad(f"没说{sym}多少股")
            continue
        new = Decimal(q) if q is not None else (old or Decimal(0)) + Decimal(ch)
        if new < 0:
            x.bad(f"{sym}卖得比有的还多（原来 {_plain_number(old or Decimal(0))} 股）")
        before[sym] = _plain_number(old) if old is not None else None
        body = {"account_id": aid, "on_date": on, "symbol": sym, "quantity": _plain_number(new)}
        rows.append(body if x.problems else x.row("positions", body))
    return "positions", {"rows": rows}, {"before": before}


BUILDERS = {"record_move": _move, "record_income": _income, "fill_balances": _balances, "pay_loan": _pay_loan,
            "prepay_loan": _prepay, "confirm_dca": _dca, "skip_dca": _dca_skip, "set_positions": _positions}


def build(data: dict, today: date, call: dict, check: Check, said: str = "") -> dict:
    """模型调的一次工具 → 一张草稿：kind、payload（点「存」时存的）、info（页面上写的名称、计划的数）、problems（存不了的原因）。"""
    name = (call.get("function") or {}).get("name")
    fn = BUILDERS.get(name)
    if fn is None:
        return {"kind": "unknown", "payload": {}, "info": {}, "problems": [f"没有「{name}」这种记录"]}
    raw = call["function"].get("arguments") or "{}"
    try:
        args = raw if isinstance(raw, dict) else json.loads(raw, parse_float=Decimal)
    except ValueError:
        return {"kind": "unknown", "payload": {}, "info": {}, "problems": ["填的内容看不懂"]}
    x = _Fill(data, today, check, said)
    kind, payload, info = fn(x, args if isinstance(args, dict) else {})
    return {"kind": kind, "payload": payload, "info": info, "problems": x.problems}


# ---------- 说一句 ----------

def reply(c, chat_id: int | None, text: str, ask: Ask, check: Check, today: date | None = None) -> dict:
    """说一句：连同这个会话以前的话发给模型，模型回一句话或者填几张草稿，都存进这个会话（没有会话就新开一个）。
    模型那边出了岔子（LLMError）什么都不存，页面上那句话还在输入框里，再发一次就行。"""
    text = text.strip()
    if not text:
        raise db.Refused("先说一句")
    if _CARD.search(text):
        raise db.Refused("这句话里有一串像完整卡号、账号或身份证号的数字，不发出去也不存；账户只说名称或者后四位")
    today = today or calc.today_bj()
    if chat_id is not None and get_chat_row(c, chat_id) is None:
        raise db.NotFound(f"没有编号 {chat_id} 的对话")
    data = db.load_all(c)
    msgs = [{"role": "system", "content": RULES + "\n\n" + context(data, today)}]
    if chat_id is not None:
        msgs += history(c, chat_id)
    msgs.append({"role": "user", "content": text})
    content, calls, drafts = _ask_until_filled(msgs, ask, data, today, check, text)

    now = db.now_bj().isoformat(timespec="seconds")
    with c:
        if chat_id is None:
            chat_id = c.execute("INSERT INTO chats (title, created_at, updated_at) VALUES (?, ?, ?)",
                                (_title(text), now, now)).lastrowid
        else:
            c.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now, chat_id))
        ids = [c.execute("INSERT INTO chat_messages (chat_id, role, content, tool_calls, at) VALUES (?, 'user', ?, NULL, ?)",
                         (chat_id, text, now)).lastrowid]
        ids.append(c.execute("INSERT INTO chat_messages (chat_id, role, content, tool_calls, at) VALUES (?, 'assistant', ?, ?, ?)",
                             (chat_id, content, _dumps(calls) if calls else None, now)).lastrowid)
        for call, d in zip(calls, drafts):
            c.execute("INSERT INTO chat_drafts (message_id, call_id, kind, data, at) VALUES (?, ?, ?, ?, ?)",
                      (ids[1], call["id"], d["kind"],
                       _dumps({"payload": d["payload"], "info": d["info"], "problems": d["problems"]}), now))
    msgs_out = {m["id"]: m for m in get_chat(c, chat_id)["messages"]}
    return {"chat": get_chat_row(c, chat_id), "messages": [msgs_out[i] for i in ids]}


def _ask_until_filled(msgs: list[dict], ask: Ask, data: dict, today: date, check: Check, said: str = ""):
    """问模型；填的对不上（没有这个账户、缺了金额）就把问题告诉它，让它改或者问用户，最多 RETRIES 次。
    填对了的那几张先留着，后面只让它改填错的。返回（要写的话、工具调用、草稿）。"""
    kept: list[tuple[dict, dict]] = []
    for attempt in range(RETRIES + 1):
        m = ask(msgs, TOOLS)
        content = (m.get("content") or "").strip()
        used = {call["id"] for call, _ in kept}
        calls = []
        for i, call in enumerate(m.get("tool_calls") or []):
            calls.append(_clean_call(call, f"call_{attempt}_{i}", used))
            used.add(calls[-1]["id"])
        if not content and not calls and not kept:
            raise LLMError("模型什么都没回，再发一次试试")
        seen = {_same(call) for call, _ in kept}
        # 和前面填好的一模一样的（模型又填了一遍）不再算一张
        built = [(call, None if _same(call) in seen else build(data, today, call, check, said)) for call in calls]
        fresh = [(call, d) for call, d in built if d is not None]
        if not any(d["problems"] for _, d in fresh) or attempt == RETRIES:
            got = kept + fresh
            return content, [call for call, _ in got], [d for _, d in got]
        msgs.append({"role": "assistant", "content": content, "tool_calls": calls})
        for call, d in built:
            msgs.append({"role": "tool", "tool_call_id": call["id"], "content": _retry_note(d)})
        kept += [(call, d) for call, d in fresh if not d["problems"]]
    raise AssertionError("走不到这里")


def _retry_note(d: dict | None) -> str:
    if d is None:
        return "这张前面已经填好了，不用再填"
    if d["problems"]:
        return "没填成：" + "；".join(d["problems"]) + "。改了再调一次，或者问用户"
    return "这张没问题，已经给用户看了，不用再填"


def _clean_call(call: dict, fallback: str, used: set[str]) -> dict:
    fn = call.get("function") if isinstance(call, dict) else None
    fn = fn if isinstance(fn, dict) else {}
    args = fn.get("arguments")
    cid = str(call.get("id") or fallback) if isinstance(call, dict) else fallback
    while cid in used:
        cid += "_"
    return {"id": cid, "type": "function",
            "function": {"name": fn.get("name"),
                         "arguments": args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)}}


def _same(call: dict) -> tuple:
    return call["function"]["name"], call["function"]["arguments"]


def _title(text: str) -> str:
    first = text.strip().splitlines()[0].strip()
    return first if len(first) <= 24 else first[:24] + "…"


def history(c, chat_id: int) -> list[dict]:
    """这个会话最近的话，按模型认的格式：调过的工具后面跟一条它的结果（草稿现在存了没有）。"""
    rows = db.rows(c, "SELECT * FROM (SELECT * FROM chat_messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?) ORDER BY id",
                   (chat_id, HISTORY))
    while rows and rows[0]["role"] != "user":
        rows.pop(0)
    drafts = {(d["message_id"], d["call_id"]): d for d in
              db.rows(c, "SELECT d.* FROM chat_drafts d JOIN chat_messages m ON m.id = d.message_id WHERE m.chat_id = ?", (chat_id,))}
    out = []
    for m in rows:
        calls = json.loads(m["tool_calls"]) if m["tool_calls"] else []
        if m["role"] == "user" or not calls:
            out.append({"role": m["role"], "content": m["content"]})
            continue
        out.append({"role": "assistant", "content": m["content"], "tool_calls": calls})
        for call in calls:
            d = drafts.get((m["id"], call["id"]))
            out.append({"role": "tool", "tool_call_id": call["id"], "content": _status_for_model(d)})
    return out


def _status_for_model(d: dict | None) -> str:
    if d is None:
        return "这张没留下来"
    data = json.loads(d["data"])
    if d["status"] == "saved":
        if data.get("final"):
            return "用户改了以后点了「存」，记进账本的是：" + _dumps(data["final"])
        return "用户点了「存」，已经记进账本"
    if d["status"] == "dropped":
        return "用户点了「不要了」，没记"
    if data.get("problems"):
        return "没填成：" + "；".join(data["problems"])
    return "做成草稿给用户看了，用户还没点「存」"


# ---------- 会话、草稿 ----------

def list_chats(c) -> list[dict]:
    return db.rows(c, "SELECT * FROM chats ORDER BY updated_at DESC, id DESC")


def get_chat_row(c, chat_id: int) -> dict | None:
    rows = db.rows(c, "SELECT * FROM chats WHERE id = ?", (chat_id,))
    return rows[0] if rows else None


def get_chat(c, chat_id: int) -> dict:
    chat = get_chat_row(c, chat_id)
    if chat is None:
        raise db.NotFound(f"没有编号 {chat_id} 的对话")
    msgs = db.rows(c, "SELECT id, role, content, at FROM chat_messages WHERE chat_id = ? ORDER BY id", (chat_id,))
    drafts = db.rows(c, "SELECT d.* FROM chat_drafts d JOIN chat_messages m ON m.id = d.message_id "
                        "WHERE m.chat_id = ? ORDER BY d.id", (chat_id,))
    for m in msgs:
        m["drafts"] = [draft_out(d) for d in drafts if d["message_id"] == m["id"]]
    return {**chat, "messages": msgs}


def rename_chat(c, chat_id: int, title: str) -> dict:
    title = title.strip()
    if not title:
        raise db.Refused("名字不能空着")
    with c:
        if c.execute("UPDATE chats SET title = ? WHERE id = ?", (title[:60], chat_id)).rowcount == 0:
            raise db.NotFound(f"没有编号 {chat_id} 的对话")
    return get_chat_row(c, chat_id)


def delete_chat(c, chat_id: int) -> None:
    with c:
        if c.execute("DELETE FROM chats WHERE id = ?", (chat_id,)).rowcount == 0:
            raise db.NotFound(f"没有编号 {chat_id} 的对话")


def get_draft(c, draft_id: int) -> dict:
    rows = db.rows(c, "SELECT * FROM chat_drafts WHERE id = ?", (draft_id,))
    if not rows:
        raise db.NotFound(f"没有编号 {draft_id} 的草稿")
    return draft_out(rows[0])


def mark_draft(c, draft_id: int, status: str, final: dict | None = None, saved: list[dict] | None = None) -> dict:
    """存了（saved 是记进了哪张表的哪几条；final 是页面上改过的）、不要了。"""
    row = db.rows(c, "SELECT * FROM chat_drafts WHERE id = ?", (draft_id,))[0]
    data = json.loads(row["data"])
    if final is not None:
        data["final"] = final
    with c:
        c.execute("UPDATE chat_drafts SET status = ?, data = ?, saved = ? WHERE id = ?",
                  (status, _dumps(data), _dumps(saved) if saved is not None else None, draft_id))
    return get_draft(c, draft_id)


def draft_out(d: dict) -> dict:
    data = json.loads(d["data"])
    return {"id": d["id"], "kind": d["kind"], "status": d["status"], "payload": data.get("final") or data["payload"],
            "info": data.get("info") or {}, "problems": [] if d["status"] == "saved" else data.get("problems") or [],
            "edited": bool(data.get("final")), "saved": json.loads(d["saved"]) if d["saved"] else None}


def _dumps(x) -> str:
    return json.dumps(x, ensure_ascii=False, default=_json_default)


def _json_default(x):
    # 金额按字符串存（不经过浮点数），日期写 2026-10-26
    if isinstance(x, Decimal):
        return _plain_number(x)
    if isinstance(x, date):
        return x.isoformat()
    raise TypeError(f"存不了 {type(x).__name__}")
