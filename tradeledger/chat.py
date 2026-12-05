"""对话（方案第 19 节）：在「对话」页签说一句话，交给模型听懂，填成一张或几张草稿；
页面上看了点「存」才写进库，存的时候和对应的对话框一样过字段检查。模型只管听懂这句话，金额、成本、利息还是代码算。

每一轮发给模型的：这个会话里最近说过的话、今天的日期和前后几周的日历、账户（名称、后四位、机构、地区、类型、
用过的币种、持仓的代码）、没还完的贷款（名称、币种、下两期哪天还多少）、定投计划、以前记过的收入名目。
余额、市值、以前的流水不发。

接哪个模型（10-28 夜里改的，方案第 20 节）：接口地址和 key 在「设置」页签上填一个，不分是哪家的，存在库里 settings 的 llm
（库不进 git；页面上只给看 key 的最后 4 位）。那个接口有哪些模型一天取一次；设置页上挑默认模型，新开的对话用它，
对话页的输入框里能给这一个对话换一个（记在 chats 的 model）。想多想少也在设置页上挑（settings 的 chat_reasoning）。
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Callable
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from . import calc, db, institutions, ledger, monthly
from . import tags as account_tags

# 接口都照 OpenAI 的写法：{接口地址}/chat/completions 说话，{接口地址}/models 有哪些模型，不管接的是哪家（智谱、千问云……
# 兼容 OpenAI 的都行），也不带哪家自己的参数。
# 10-26 拿编的库、23 句编的话试过智谱的：5.3-flashx 和 5.3-flash 都全对，flashx 一句中位 4.7 秒（flash 6 秒、慢的时候 15 秒），
# 贵一倍多也就一个月几毛钱；免费的 4.7-flash 快（1 秒多）但只对一半多，还常 429
NO_KEY = "还没填模型的接口地址和 key：在「设置」页签里填"
NO_MODEL = "还没挑模型：在「设置」页签挑一个默认模型"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}  # 接口地址只有本机的（自己起的转发）可以用 http://，别的 key 不能明着发
TIMEOUT = 90
MAX_TOKENS = 8192  # 一句最多回多少 token（想的也算在里面），草稿用不了这么多
# 想多想少：设置页上挑的，发 OpenAI 的 reasoning_effort；没挑的（按模型自己的）不发。完全不想 OpenAI 的写法里没有统一的开关
REASONING = {"low": "低", "high": "高"}
LIST_TIMEOUT = 15
LIST_EVERY, LIST_RETRY = timedelta(days=1), timedelta(hours=1)  # 模型列表一天取一次，没取到的一小时以后再试
HISTORY = 40  # 最近多少条话发给模型
RETRIES = 2  # 填的对不上（没有这个账户、缺了金额）时把问题告诉模型，让它改或者问你，最多几次
STEPS = 6  # 一句话最多问模型几次：看了数再说（可以连着看几块）、填错了的让它改
CALENDAR_BACK, CALENDAR_AHEAD = 42, 7  # 日历给前 6 周、后 1 周：「上个月底」「上周五」「下周一」都查得到

KIND_NAMES = {"bank": "银行", "broker": "券商", "futures": "期货", "fund": "基金", "wealth": "理财 / 保险", "other": "其他"}
SYNC_NOTE = "净值和入金从交易日志算（不填余额、不记持仓和买卖；汇款到这里照常记流水）"
FREQ_DAYS = "一二三四五六日"
FEE_KINDS = ["汇出行", "电报费", "中转行", "收款行", "其他"]
DCA_ACTIONS = {"pause": "暂停", "resume": "恢复", "stop": "停掉", "amount": "改金额"}
LOAN_METHODS = {"annuity": "等额本息", "linear": "等额本金", "interest_only": "先息后本"}
PLAN_FREQS = {"monthly": "每月", "weekly": "每周", "biweekly": "每两周", "daily": "每个交易日"}
RECORDS = {"move": ("moves", "流水"), "balance": ("balances", "余额"), "trade": ("trades", "买卖")}  # 能改、删以前记的哪几种
REGION_CURRENCY = {"cn": "CNY", "hk": "HKD", "us": "USD", "sg": "SGD"}
TOPICS = {"loans": "贷款", "upcoming": "待还款和待扣款", "transit": "在途汇款", "accounts": "账户", "month": "月度账目",
          "trades": "交易", "invest": "投资", "moves": "流水", "rates": "汇率"}
# 问流水时能只看哪一种（income 是带名目的进账，dca 是定投扣的；不说的不列定投和期初）
MOVE_TOPICS = {"exchange": "换汇", "transfer": "转账", "remit": "跨境汇款", "deposit": "存入", "withdraw": "取出",
               "income": "收入", "dca": "定投"}
MOVES_SHOWN = 30  # 问流水时最多列几条（新的在前），再多的去流水页签看
_CURRENCY_WORDS = {"人民币": "CNY", "元": "CNY", "块": "CNY", "rmb": "CNY", "美元": "USD", "美金": "USD", "港币": "HKD",
                   "港元": "HKD", "欧元": "EUR", "英镑": "GBP", "日元": "JPY", "新加坡元": "SGD", "新币": "SGD",
                   "澳元": "AUD", "加元": "CAD", "澳门元": "MOP"}

Ask = Callable[[list[dict], list[dict]], dict]
Check = Callable[[str, dict], dict]
# 一句话问到哪了（飞书上回好之前那张「在想」的卡片用，第 26 节）：（刚做完的一步或 None，这会儿在做的）
Progress = Callable[[str | None, str], None]

# 像完整卡号、账号、身份证号的：连着 12 位以上的数字、四位一组空格或横线隔开的三组以上、18 位带 X 结尾的
# （和 db.check_sensitive 一样不存，这里还不发出去；两个金额中间隔个空格「100000 200000」不算）
# 话里说了到了（到账多少、已经到账），或者说了还在路上
_ARRIVED = re.compile(r"到账\s*(?:了|[$¥￥]|\d|[一二两三四五六七八九十])|已经?到账")
_NOT_YET = re.compile(r"在路上|还没到|没到账|未到|预计")
# 汇款到了：话里说了哪天到的（「昨天到了」「前天到账」），模型没写到账日期、或者写成了别的（没写会当成今天）：照说的那天
_ARRIVED_DAY = re.compile(r"(大前天|前天|昨天|今天)(?:就|已经|刚|才)?到(?:了|的|账|帐)")
_DAYS_AGO = {"今天": 0, "昨天": 1, "前天": 2, "大前天": 3}
_CARD = re.compile(r"(?<!\d)\d{4}(?:[ -]\d{4}){2,}(?!\d)|\d{12,}|\d{17}[Xx]")


class LLMError(Exception):
    """模型那边没回成：key 不对、欠费、没联网……页面上照这句话写。"""


# ---------- 接口地址、key、挑哪个模型、调模型 ----------

@dataclass(frozen=True)
class LLM:
    model: str | None
    key: str | None
    base: str | None  # 接口地址，设置页上填的
    reasoning: str | None = None  # REASONING 里的 low、high；None 是按模型自己的

    @property
    def url(self) -> str:
        return f"{self.base}/chat/completions"


def config(c) -> dict:
    """设置页上填的：{"base": 接口地址, "key": key}，没填的是 None。"""
    got = _json_setting(c, "llm")
    got = got if isinstance(got, dict) else {}
    return {k: v if isinstance(v := got.get(k), str) and v else None for k in ("base", "key")}


def save_llm(c, **changes) -> None:
    """设置页上改接口地址、key，带了哪项改哪项，空着是清掉。换了网站（接口地址的域名变了）key 也要跟着重新填，
    原来那家的 key 不发给别的网站。改了以后以前取的模型列表不算了，设置页存完马上「试一下」重取；默认模型留着。"""
    now = config(c)
    if "base" in changes:
        base = clean_base(changes["base"])
        if base and now["key"] and "key" not in changes and _host(base) != _host(now["base"]):
            raise db.Refused("换了接口地址的网站，key 也要重新填（原来的 key 不发给别的网站）")
        now["base"] = base
    if "key" in changes:
        now["key"] = clean_key(changes["key"])
    db.set_setting(c, "llm", json.dumps({k: v for k, v in now.items() if v}))
    db.set_setting(c, "chat_models", None)


def _host(base: str | None) -> str | None:
    return urlsplit(base).hostname if base else None


def clean_base(text: str | None) -> str | None:
    """接口地址：去掉前后的空格和末尾的 /，贴了整个 …/chat/completions 的去掉这一截；空着是清掉。
    要 https:// 的，key 不能明着发出去；只有本机的（自己起的转发）可以 http://。"""
    t = re.sub(r"/chat/completions$", "", (text or "").strip().rstrip("/")).rstrip("/")
    if not t:
        return None
    u = urlsplit(t)
    if re.search(r"\s", t) or len(t) > 300 or u.query or u.fragment or not u.hostname or u.scheme not in ("http", "https"):
        raise db.Refused("接口地址写得不对：要 https:// 开头，像 https://…/v1")
    if u.scheme == "http" and u.hostname not in LOCAL_HOSTS:
        raise db.Refused("接口地址要 https:// 开头（不然 key 是明着发出去的），只有本机的可以 http://")
    return t


def clean_key(text: str | None) -> str | None:
    """key：去掉前后的空格，空着是清掉；中间有空格、中文的多半是多复制了别的，不存。"""
    t = (text or "").strip()
    if not t:
        return None
    if len(t) > 400 or not t.isascii() or not t.isprintable() or re.search(r"\s", t):
        raise db.Refused("key 里有空格、中文或者别的字，看看是不是多复制了")
    return t


def default_model(c) -> str | None:
    return db.setting(c, "chat_model") or None


def reasoning(c) -> str | None:
    got = db.setting(c, "chat_reasoning")
    return got if got in REASONING else None


def set_reasoning(c, value: str | None) -> None:
    """设置页上挑想多想少：low、high，None 是按模型自己的。每句都按库里现在的发。"""
    if value is not None and value not in REASONING:
        raise db.Refused("思考强度只有模型默认、低、高")
    db.set_setting(c, "chat_reasoning", value)


def vision_model(c) -> str | None:
    """看图的模型（飞书上发图，方案第 26 节）：没挑的用默认模型看。"""
    return db.setting(c, "chat_vision_model") or None


def set_vision_model(c, model: str | None) -> None:
    """设置页上挑看图的模型：要在取到的里（看图的、说话的都行）；None 是和默认模型一样。"""
    if model is not None and model not in (*model_list(c)["see"], *model_list(c)["models"], vision_model(c)):
        raise db.Refused(f"取到的模型里没有 {model}")
    db.set_setting(c, "chat_vision_model", model)


def model_list(c) -> dict:
    """挑模型的下拉（对话页的输入框、设置页的默认模型、看图的模型）：填没填好接口地址和 key、默认模型、取到的模型、
    看图的模型（vision，没挑的是 None）和看着像能看图的（see）、上次取的时候、没取到的原因。
    取到的列表里没有默认模型的（换了接口地址），下拉里照样列上它。"""
    conf = config(c)
    got = _json_setting(c, "chat_models")
    got = got if isinstance(got, dict) else {}
    return {"ready": bool(conf["base"] and conf["key"]), "default": default_model(c), "models": list(got.get("ids") or []),
            "vision": vision_model(c), "see": list(got.get("see") or []),
            "fetched_at": got.get("at"), "tried_at": got.get("tried"), "error": got.get("error")}


def llm_view(c) -> dict:
    """设置页上的：接口地址、填没填 key（只给最后 4 位，整个的不出库），再加上挑模型的下拉要的。"""
    k = config(c)["key"]
    return {"base": config(c)["base"], "has_key": k is not None, "key_tail": k[-4:] if k and len(k) >= 16 else None,
            "reasoning": reasoning(c), **model_list(c)}


def _check_model(c, model: str, also: str | None = None) -> None:
    if model not in (*model_list(c)["models"], default_model(c), also):
        raise db.Refused(f"取到的模型里没有 {model}")


def set_default_model(c, model: str) -> None:
    """设置页上挑默认模型：新开的对话、没换过模型的对话都用它。要在取到的模型里。"""
    _check_model(c, model)
    db.set_setting(c, "chat_model", model)


def pick_model(c, chat_id: int, model: str) -> dict:
    """对话页上给这一个对话换模型（记在 chats 的 model），以后这个对话里每句都用它；默认模型不变。返回这个对话。"""
    chat = get_chat_row(c, chat_id)
    if chat is None:
        raise db.NotFound(f"没有编号 {chat_id} 的对话")
    _check_model(c, model, chat["model"])
    with c.transaction():
        c.execute("UPDATE chats SET model = %s WHERE id = %s", (model, chat_id))
    return get_chat_row(c, chat_id)


def chosen(c, model: str | None = None) -> LLM:
    """说话用哪个：这个对话换过的（model），没换过的用默认模型；想多想少按设置页上挑的。
    接口地址、key、模型没填的是 None（发的时候说一句填在哪）。"""
    conf = config(c)
    return LLM(model or default_model(c), conf["key"], conf["base"], reasoning(c))


def seeing(c) -> LLM:
    """看图用哪个：设置页上挑的看图的模型，没挑的用默认模型；只是照图抄字，不带想多想少。"""
    conf = config(c)
    return LLM(vision_model(c) or default_model(c), conf["key"], conf["base"])


def refresh_models(c, fetch=None, now: datetime | None = None, force: bool = False) -> None:
    """接口地址、key 填好了的，一天没取过模型列表的去取一次（没取到的一小时以后再试），存进库里；没取到的留着上次的。
    常驻的服务在后台每 5 分钟看一次，打开对话页时也看一次。force：设置页上点了「试一下」，不管多久以前取过都马上取。
    fetch 是测试换成编好的。"""
    now = now or db.now_bj()
    llm = chosen(c)
    if not (llm.base and llm.key):
        return
    old = _json_setting(c, "chat_models")
    old = old if isinstance(old, dict) else {}
    wait = LIST_RETRY if old.get("error") else LIST_EVERY
    if not force and old.get("tried") and now - datetime.fromisoformat(old["tried"]) < wait:
        return
    stamp = now.isoformat(timespec="seconds")
    try:
        items = (fetch or fetch_models)(llm)
        got = {"ids": clean_models(items), "see": see_models(items), "at": stamp, "tried": stamp, "error": None}
    except LLMError as e:
        got = {**old, "tried": stamp, "error": str(e)}
    db.set_setting(c, "chat_models", json.dumps(got, ensure_ascii=False))


def fetch_models(llm: LLM, transport: httpx.BaseTransport | None = None) -> list:
    """问接口有哪些模型：GET {接口地址}/models，回的是 OpenAI 那样的 {"data": [{"id", "created"}, …]}。"""
    try:
        with httpx.Client(timeout=LIST_TIMEOUT, transport=transport) as h:
            r = h.get(f"{llm.base}/models", headers={"Authorization": f"Bearer {llm.key}"})
    except httpx.HTTPError:
        raise LLMError("连不上接口地址，模型列表没取到")
    if r.status_code == 401:
        raise LLMError("key 不对或者过期了")
    if r.status_code != 200:
        raise LLMError(f"模型列表没取到（{r.status_code}），看看接口地址对不对")
    try:
        items = r.json()["data"]
    except (ValueError, KeyError, TypeError):
        raise LLMError("回的模型列表看不懂，看看接口地址对不对")
    return items if isinstance(items, list) else []


# 不是拿来说话的（向量、排序、语音、图片、视频、看图、翻译、写代码、角色扮演……）不放进下拉
_NOT_CHAT = re.compile(r"embed|rerank|tts|asr|paraformer|sensevoice|cosyvoice|sambert|speech|audio|realtime|omni|image|"
                       r"video|flux|diffusion|^wan|t2[iv]|i2v|(?:^|[-.])vl(?:[-.]|$)|\b4v|qvq|ocr|(?:^|-)mt(?:-|$)|"
                       r"translat|character|doc|research|gui|coder|math|cog|^tongyi|farui", re.I)
# 带日期的快照（qwen-plus-2025-07-28、deepseek-v4.1-flash-1017、qwen-plus-latest），有不带日期的那个就不另列
_SNAPSHOT = re.compile(r"^(.+?)-(?:\d{4}-\d{2}-\d{2}|\d{8}|\d{4}|latest)$")


# 看着像能看图的（qwen3-vl-plus、qwen-vl-ocr、glm-4.6v、glm-5v-turbo、qvq-max……）：看图的模型的下拉先列这些，再列说话的
# （有的说话的模型也看得了图）；画图、做视频、语音的不要
_SEE = re.compile(r"(?:^|[-.])vl(?:[-.]|$)|\d(?:\.\d+)?v(?:[-.]|$)|qvq|ocr|vision", re.I)
_NOT_SEE = re.compile(r"embed|rerank|tts|asr|speech|audio|realtime|omni|image|video|flux|diffusion|^wan|t2[iv]|i2v", re.I)


def see_models(items: list) -> list[str]:
    """模型列表里看着像能看图的，整理的样子和 clean_models 一样。"""
    return clean_models(items, lambda mid: bool(_SEE.search(mid)) and not _NOT_SEE.search(mid))


def clean_models(items: list, keep_if: Callable[[str], bool] | None = None) -> list[str]:
    """模型列表整理成下拉里的：只留说话的（keep_if 换成别的挑法），快照不另列；同一家的放一起（按字母），每一家里新出的在前。"""
    keep_if = keep_if or (lambda mid: not _NOT_CHAT.search(mid))
    got: dict[str, int] = {}
    for it in items:
        mid = it.get("id") if isinstance(it, dict) else None
        if isinstance(mid, str) and mid.strip() and keep_if(mid.strip()):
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


def ask_model(messages: list[dict], tools: list[dict], llm: LLM, transport: httpx.BaseTransport | None = None,
              tool_choice: str | dict = "auto", max_tokens: int = MAX_TOKENS, timeout: float = TIMEOUT) -> dict:
    """调一次对话补全，返回模型那条消息（content、tool_calls）。只照 OpenAI 的写法发，不管接的是哪家。
    挑了想多想少的带上 reasoning_effort；模型不认（回 400 说到它）的去掉再发一次，按模型自己的来。
    tool_choice、max_tokens、timeout：AI 复盘要指定调哪个工具、写得长、等得久；对话都用默认的。"""
    body = {"model": llm.model, "messages": messages, "tools": tools, "tool_choice": tool_choice, "max_tokens": max_tokens}
    if llm.reasoning:
        body["reasoning_effort"] = llm.reasoning
    r = _post(llm, body, transport, timeout)
    if llm.reasoning and r.status_code == 400 and re.search(r"reasoning", r.text, re.I):
        r = _post(llm, {k: v for k, v in body.items() if k != "reasoning_effort"}, transport, timeout)
    if r.status_code != 200:
        raise LLMError(_explain(r, llm))
    try:
        choice = r.json()["choices"][0]
        message = choice["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError("模型回的东西看不懂，再发一次试试")
    reason = choice.get("finish_reason")
    if reason == "content_filter":
        raise LLMError("模型说这句话里有它不处理的内容，换个说法再发")
    if reason == "length":
        raise LLMError("模型没说完就停了，再发一次试试")
    if reason not in (None, "stop", "tool_calls", "function_call"):
        raise LLMError(f"模型没好好说完（{reason}），再发一次试试；还不行就换个说法、开个新对话")
    return message


# ---------- 看图（飞书上发的截图，方案第 26 节）：看图的模型先把图里的字抄出来，抄的字再像一句话那样交给对话 ----------

SEE_RULES = """用户在记账，发来截图（银行、券商 App 的交易明细、转账或汇款的回单、账单、持仓……）。把图里和记账有关的字照原样抄出来：
- 日期时间、金额和币种、收入还是支出、对方、摘要或用途、账户名称、余额、汇率、手续费；代码、股数、成交价
- 表格、明细一行一条，照图里的先后
- 卡号、账号、身份证号只写后四位
- 看不清的写「看不清」，不要猜、不要算、不要加自己的话
图里和记账无关的，一句话说图里是什么。只用纯文本，不用 Markdown。"""
SEE_TOKENS = 4096
IMAGE_MARK = "【图里写的】"  # 抄的字前面写这个，发给对话、存进会话；RULES 里说了它是什么


def read_images(images: list[tuple[bytes, str]], llm: LLM, transport: httpx.BaseTransport | None = None) -> str:
    """几张图（字节，image/png 这类）交给看图的模型抄成字；只照 OpenAI 的写法发（image_url 写成 data: 地址）。
    抄出来的像卡号的一串只留后四位。看不了图的模型（回 400）说一句去设置页挑看图的模型。"""
    parts = [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(raw).decode()}"}}
             for raw, mime in images]
    body = {"model": llm.model, "max_tokens": SEE_TOKENS,
            "messages": [{"role": "system", "content": SEE_RULES},
                         {"role": "user", "content": [*parts, {"type": "text", "text": "把图里和记账有关的字抄出来"}]}]}
    r = _post(llm, body, transport)
    if r.status_code == 400:
        raise LLMError(f"{llm.model} 好像看不了图（{_explain(r, llm)}）：在「设置」页签挑一个看图的模型")
    if r.status_code != 200:
        raise LLMError(_explain(r, llm))
    try:
        choice = r.json()["choices"][0]
        text = (choice["message"].get("content") or "").strip()
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise LLMError("看图的模型回的东西看不懂，再发一次试试")
    if choice.get("finish_reason") == "content_filter":
        raise LLMError("看图的模型说图里有它不处理的内容")
    if not text:
        raise LLMError("看图的模型什么都没认出来，再发一次试试")
    return mask_numbers(text)


def mask_numbers(text: str) -> str:
    """像完整卡号、账号、身份证号的一串只留后四位（「尾号 1234」）：账本不存完整的号。"""
    return _MASK.sub(lambda m: f"尾号 {re.sub(r'[^0-9Xx]', '', m.group(0))[-4:]}", text)


_MASK = re.compile(r"(?<!\d)\d{17}[Xx]|" + _CARD.pattern)  # 身份证末位的 X 一起算进去


def _post(llm: LLM, body: dict, transport: httpx.BaseTransport | None, timeout: float = TIMEOUT) -> httpx.Response:
    try:
        with httpx.Client(timeout=timeout, transport=transport) as h:
            return h.post(llm.url, json=body, headers={"Authorization": f"Bearer {llm.key}"})
    except httpx.TimeoutException:
        raise LLMError(f"模型 {timeout:g} 秒都没回，再发一次试试")
    except httpx.HTTPError:
        raise LLMError("连不上模型的接口地址，看看有没有联网")


def _explain(r: httpx.Response, llm: LLM) -> str:
    """出错的说法：只认 OpenAI 的状态码和 code；别的把那边回的原话带上（国内几家回的多半是中文）。"""
    try:
        err = r.json().get("error") or {}
    except (ValueError, AttributeError):
        err = {}
    err = err if isinstance(err, dict) else {"message": str(err)}
    code, msg = str(err.get("code") or ""), str(err.get("message") or r.text[:200])
    if r.status_code == 401 or code == "invalid_api_key":
        return "模型的 key 不对或者过期了，在「设置」页签重新填一个"
    if r.status_code == 404 or code == "model_not_found":
        return f"接口里没有 {llm.model} 这个模型（或者还没开通），换一个试试"
    if code == "insufficient_quota":
        return "模型的额度用完了，充值或者开通按量付费以后再发"
    if r.status_code == 429:
        return f"模型那边太忙或者到了用量上限，等一会儿再发：{msg}"
    return f"模型出错了（{r.status_code}{'，' + code if code else ''}）：{msg}"


# ---------- 发给模型的规矩、账本的情况、工具 ----------

RULES = """你是一个个人账本里的记账助手。用户用大白话说发生了什么（换汇、汇款、转账、工资到账、还款、定投、月底的余额、买卖股票），你调工具把它填成账本里的记录。填好的是草稿，用户在页面上看一眼、点「保存」才记进账本。

- 账户、贷款、定投计划只用下面列出来的编号，不要编。说的对不上、或者有两个都像的，先问是哪个，不要猜
- 金额照用户说的写成数字：「2 万 3」是 23000，「1.5w」是 15000，「三千二」是 3200，「6 万 8」是 68000。不要自己算汇率、利息、手续费；没说的费用不写
- 日期按北京时间，没说就是今天。「昨天」「上周五」「月底」「15 号」照下面的日历查，不要自己推算；月初说「月底的余额」是上个月的最后一天
- 一句话说了几件事就调几次工具，一件事一次
- 缺了非知道不可的（金额、哪个账户）就问一句；能空着的空着。贷款还了一期、定投扣了一期，没说哪天、多少的就是按计划，
  不用问
- 记账的工具调完不用把内容再复述一遍；有要用户留意的说一句就行（比如跨境汇款没说到没到，先算在路上）
- 话里「【图里写的】」后面是用户发的截图，看图的模型照图抄的字。用户没说要做什么的：交易明细、回单照着记（几笔填几张），
  余额照着填余额，看不出要记什么、写着「看不清」的地方问用户，不要猜

问账本里的数（有多少、还欠多少、要还要扣的、持仓、收入花销、投资收益、交易、流水、汇率……）：
- 先用 get_ 开头的工具看：一个工具管一块，默认给概要，点了名（账户、贷款、月份、日期）才给明细；要几块的一次调几个，
  看了还缺的再调。看到的数用户看不到，是给你回答用的
- 看完了回答：先用一两句话说结论；有三个以上的数、要比大小、看走势的，再用 show 排一张卡片给用户看。
  卡片上的数照看到的结果抄，带上单位（币种、%、股）；不要自己加减乘除、换算货币，要折成一种货币的，看的时候写 base；
  实在要算的（两个数的差、几项的合计）卡片上会标成「模型算的」
- 卡片上能画图就画图（用户多半在手机上看，图比表一眼看得清），表只放图画不了的明细、放在图下面：
  - 比几样多少（各账户、各只、各类、各地区）：横条 bar，从大到小，最多 15 条；币种不一样的用折成一种货币的数（*_base）
  - 按天、按月的多少（每天的盈亏、每月的花销）：柱子 column；几样按月一起比（每月的收入和花销）用 column 的 series；
    几块加起来是一个数的（净资产每月的涨跌从哪来：收入、花销、投资涨跌……）series 叠起来，stack 写 true
  - 走势（净资产、汇率、收益率）：折线 line，几条一起比的放在一张
  - 还了多少、做完多少（贷款的本金已还多少）：进度条 progress
  - 一样东西有好几个数的（持仓的股数、市值、成本、赚了多少；账户的几种货币）：先把最要紧的那个数画成横条，
    明细的表（5 列以内）放在图下面
  - 只放问到的，一张卡片 1 到 3 块。用户没说以哪种货币展示的，表里按原来的币种列
- 账户列表里标着归档、中转的，用户点了名才看
- 问的账本里没有、工具给不了的，直说查不到，不要拿相近的凑
- 用中文，简短，不用 Markdown

贷款、定投计划（新开的）：
- 新借了一笔贷款用 add_loan：借了多少、年利率（写 3.6 就是年利率 3.6%）、几期、第一期哪天还、还款方式（等额本息、等额本金、
  先息后本，没说的不写）、从哪个账户扣；缺了借多少、利率、期数、第一期哪天的问一句
- 新开了一个定投用 add_dca_plan：买什么、定投账户、每期多少、多久扣一次（每月几号、每周几、每个交易日）、从哪个账户扣

交易日志：
- 记交易日记（这一天的想法、感受、复盘）用 write_diary，照用户说的原话写，不要改写、不要总结
- 给某一笔交易记笔记（为什么做、打法、犯了什么错、情绪、止损、目标价）用 note_trade：写代码，说了哪天的写日子
- 要 AI 复盘一段时间的交易用 ai_review；发出去以前用户要点「开始」

改、删以前记的（不是这个会话里的）：
- 以前记的流水、余额、买卖记错了、要删掉用 change_record：写清楚是哪一条（哪天、哪个账户、多少），账本去找
  （你看不到以前的流水；对上了好几条、一条都没对上的账本会告诉你，再问用户）。这个会话里刚记的照下面用 replaces、undo_saved
- 认某个月现在算的账（每月页上存档和现在算的不一样）用 accept_month

改、撤销（历史里每张草稿的结果都写着编号，比如「草稿 12」）：
- 用户说刚才哪一张不对（金额、日期、账户，或者记错了种类）：照改过的重新调一次工具、填完整，replaces 写那张的编号；
  存过的那张会一起改掉，不会多出一条
- 用户要撤销、删掉刚才存的那张：调 undo_saved；还没存的不用撤销，让用户点「放弃」
- 只能改、撤销这个会话里的；以前别处记的让用户去页面上改

流水（record_move）：
- 同一个账户换币种是换汇：从、到写同一个账户，付出、到账写两种货币各多少
- 不同账户之间是转账；跨了地区（内地、香港、美国、新加坡……）是跨境汇款，要写到账日期：
  - 说了哪天到的（「周一到的」「15 号到账」）写那天
  - 说了到账多少（「到账 8650 港币」），或者「到了」「已经到账」，没说哪天的：就是到了，到账日期写和汇出同一天
  - 只有说了「在路上」「还没到」「预计……到」，或者只说汇了多少、到账一个字没提的，才不写（算在路上）
- 中途被扣掉的（比如中转行扣了 15 美元）直接少写到账的金额，不写进费用；另外付的（汇出行手续费、电报费）写进费用；到了以后收款行才扣的，到账写全额，扣的写一项「收款行」费用
- 存现金：从不写；取现金、花到外面：到不写。工资、奖金这类收入用 record_income
- 汇到净值从交易日志算的那个账户照常记流水

汇款到了（mark_arrived）：以前记的跨境汇款在路上，现在到了。用户说的汇出账户、收款账户、哪天汇的、汇了多少照写，
账本用它找是哪一笔（你看不到在路上的有哪几笔，对不上、有几笔都像的账本会告诉你，再问用户）；实际到账多少、
到了以后收款行另外扣的分开写；到账日期照说的写（「昨天到了」「周一到的」照日历查），只说「到了」的写今天

定投、账户、贷款的变化：
- 定投暂停、恢复、停掉、改每期的金额用 change_dca；「先停了」是暂停，说了不定投了、取消了才是停掉；没说从哪天起的不写（按明天）
- 账户销户、不用了用 close_account
- 新开了一个账户、要记一个新账户用 add_account；改名、打标签去标签（常用、归档、中转、工资卡、应急金、待销户；
  「不用了」「收起来」是归档，账户还要留着）、改尾号、改备注、重新打开关掉的账户用 edit_account
- 发工资、记收入没说进哪个账户的，进标着工资卡的那个
- 贷款一次性全部还清用 prepay_loan，all 写 true；银行一共扣了多少写 amount，没说就不写，剩的本金账本自己算
- 一笔贷款好几期都按计划还了（「到上个月都还了」「之前的都按计划还了」，刚开始用补以前的）：调一次 pay_loan、写 until，
  不要一期一期调；金额、日子和计划不一样的那几期一期一期说

股票（银行、券商的账户都能买）：
- 这次买了、卖了多少股用 record_trade：买的金额是一共付了多少（含佣金、印花税这些），卖的是扣完费用到手多少；用户没说金额的不写
- 用户说的是现在一共有多少股（和 App 对一下、以前就有的）用 set_positions，App 上的平均成本说了才写
- 代码：港股写 0700.HK（五位的 00700.HK 也行），A 股上海 510300.SS、深圳 000001.SZ，美股 AAPL；只说了名字、对不上代码的先问"""


def context(data: dict, today: date) -> str:
    """账本现在的情况，每一轮重新写（加了账户、还了一期都跟着变）。不写余额、市值、以前的流水。"""
    lines = [f"今天是 {today.isoformat()} 周{FREQ_DAYS[today.weekday()]}（北京时间）。", "", "日历："]
    for k in range(-CALENDAR_BACK, CALENDAR_AHEAD + 1):
        d = today + timedelta(days=k)
        lines.append(f"{d.isoformat()} 周{FREQ_DAYS[d.weekday()]}" + ("（今天）" if k == 0 else ""))
    accounts = [a for a in data["accounts"] if not _closed(a, today)]
    lines += ["", "账户（编号：名称｜机构｜地区和类型｜用过的币种｜现在的持仓）："]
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
    words = account_tags.words(a)
    kind = calc.REGION_NAMES[a["region"]] + KIND_NAMES[a["kind"]] + (f"，标签：{words}" if words else "")
    bits = [f"{a['id']}：{a['name']}" + (f"（尾号 {a['last4']}）" if a["last4"] else ""),
            inst["name"] if inst else "—",
            kind + ("，" + SYNC_NOTE if a["method"] == "journal" else ""),
            "、".join(sorted(curs, key=_currency_rank)) or "—"]
    if a["method"] != "journal":
        bits.append("、".join(s for s, q in _holdings(a["id"], data, today).items() if q > 0) or "没有")
    return "｜".join(bits)


def _currency_rank(c: str):
    return (calc.CURRENCY_RANK.get(c, 9), c)


def _holdings(account_id: int, data: dict, as_of: date) -> dict[str, Decimal]:
    """一个账户在 as_of 那天每只股票有多少股：最近一次改持仓填的，加减那以后的买卖（calc.holdings_book）。"""
    book = calc.holdings_book(account_id, calc.index(data), None, as_of)
    return {s: h["quantity"] for s, h in sorted(book.items())}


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
    late = [p for p in todo if p["due"] < today]
    if len(late) > 2:
        due += f"（过了应还日还没确认的一共 {len(late)} 期：第 {late[0]['period']}–{late[-1]['period']} 期）"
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
    src = f"{p['from_account']} {names.get(p['from_account'], '')}" if p["from_account"] else "外部"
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
_SYMBOL = {"type": "string", "description": "代码：港股 0700.HK（00700.HK 也行），A 股 510300.SS 或 000001.SZ，美股 AAPL"}
_BASE = {"type": "string", "enum": list(calc.BASES), "description":
         "合计、占比折成哪种货币算（结果里 *_base 的数是折成它的）；用户说了以哪种货币展示的才写，没说的不写"}
_REPLACES = _id("改的是这个会话里的哪一张（历史里工具结果写的「草稿 12」就写 12）；新记的不写")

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
        "replaces": _REPLACES,
    }, ["on_date", "from_currency", "from_amount", "to_currency", "to_amount"]),
    _fn("record_income", "记一笔收入：工资、奖金、房租这类从外面进到账户的钱，记税后到手的。", {
        "on_date": _date("到账那天"),
        "to_account": _id("进哪个账户（账户编号）"),
        "currency": _cur("币种"),
        "amount": _num("到手多少"),
        "income_name": {"type": "string", "description": "名目：工资、奖金、房租收入……以前记过的照用"},
        "note": _NOTE,
        "replaces": _REPLACES,
    }, ["on_date", "to_account", "currency", "amount", "income_name"]),
    _fn("fill_balances", "填余额：一个或几个账户某天的余额（有持仓的账户填的是现金，不含股票）。用户报的是 App 上看到的数，照抄。", {
        "on_date": _date("哪天的余额；「月底」是那个月的最后一天"),
        "items": {"type": "array", "items": {"type": "object", "properties": {
            "account": _id("账户编号"), "currency": _cur("币种"), "amount": _num("余额")},
            "required": ["account", "currency", "amount"]}},
        "replaces": _REPLACES,
    }, ["on_date", "items"]),
    _fn("pay_loan", "贷款按期还了一期（「确认还款」）。没说第几期的不写，按最早一期没确认的算；金额和计划一样的不写；没说哪天还的不写日期（到了应还日的算应还日，还没到的算今天）。", {
        "loan": _id("贷款编号"),
        "period": _id("第几期"),
        "paid_on": _date("实际还款那天"),
        "amount": _num("实际还了多少"),
        "principal": _num("其中本金（银行写了才写）"),
        "until": _date("好几期一起确认（「到上个月都按计划还了」「之前的都还了」）才写：到哪天为止，那天以前到期、还没确认的"
                       "几期都按计划记上；只还了一期的不写"),
        "note": _NOTE,
        "replaces": _REPLACES,
    }, ["loan"]),
    _fn("prepay_loan", "提前还款：计划以外多还的本金；一次性全部还清也用这个（all 写 true）。", {
        "loan": _id("贷款编号"),
        "paid_on": _date("哪天还的"),
        "amount": _num("一共扣了多少；全部还清、用户没说扣了多少的不写"),
        "principal": _num("其中本金（连利息一起付、银行写了本金多少的才写；全部还清的不写，账本自己算）"),
        "all": {"type": "boolean", "description": "一次性全部还清写 true"},
        "recalc": {"type": "string", "enum": ["shorten", "reduce"],
                   "description": "之后怎么算：shorten 缩短期限（月供不变，没说就是这个），reduce 减少月供（期数不变）"},
        "note": _NOTE,
        "replaces": _REPLACES,
    }, ["loan"]),
    _fn("confirm_dca", "按月、按周扣的定投扣了一期（「确认扣款」）。每个交易日扣的自动记，不用这个。", {
        "plan": _id("定投计划编号"),
        "due": _date("哪一期（应扣的那天）；没说的不写，按最近一期没确认的算"),
        "amount": _num("实际扣了多少（和计划不一样才写）"),
        "replaces": _REPLACES,
    }, ["plan"]),
    _fn("skip_dca", "每个交易日扣的定投某一天没扣成（卡里钱不够、暂停申购、限购）。", {
        "plan": _id("定投计划编号"),
        "day": _date("哪天没扣"),
    }, ["plan", "day"]),
    _fn("record_trade", "买卖股票：这次买了、卖了多少股，花了、收到多少钱。股数和现金一起变。", {
        "account": _id("在哪个账户买卖的（账户编号）"),
        "on_date": _date("成交那天"),
        "side": {"type": "string", "enum": ["buy", "sell"], "description": "buy 买了，sell 卖了"},
        "symbol": _SYMBOL,
        "quantity": _num("多少股"),
        "amount": _num("买的写一共付了多少（含佣金、印花税这些），卖的写扣完费用到手多少；没说的不写"),
        "currency": _cur("付的、收的币种；没说的不写"),
        "note": _NOTE,
        "replaces": _REPLACES,
    }, ["account", "side", "symbol", "quantity"]),
    _fn("set_positions", "改持仓：某天一共有多少股（以前就有的、和 App 对一下）。这次买了、卖了的用 record_trade。", {
        "account": _id("账户编号"),
        "on_date": _date("哪天"),
        "items": {"type": "array", "items": {"type": "object", "properties": {
            "symbol": _SYMBOL,
            "quantity": _num("现在一共多少股"),
            "avg_cost": _num("App 上每股的平均成本（说了才写）")},
            "required": ["symbol", "quantity"]}},
        "replaces": _REPLACES,
    }, ["account", "on_date", "items"]),
    _fn("mark_arrived", "以前记的、在路上的跨境汇款到了：补上到账日期；实际到账的和记的不一样、到了以后收款行另外扣了的一起写。"
        "汇出账户、收款账户、哪天汇的、汇了多少是用来找是哪一笔的，用户说了才写。", {
        "from_account": _id("从哪个账户汇出的"),
        "to_account": _id("汇到哪个账户"),
        "sent_on": _date("哪天汇出的"),
        "amount": _num("汇出了多少（用户说「汇了多少」才写）；「到账多少」写 to_amount"),
        "arrived_on": _date("哪天到的：「昨天到了」「周一到的」「15 号到账」照日历查了写那天；只说「到了」、没说哪天的写今天"),
        "to_amount": _num("实际到账多少（用户说「到账多少」就写）"),
        "fee": _num("到了以后收款行另外扣了多少"),
        "fee_currency": _cur("收款行扣的币种；没说就是到账的币种"),
        "replaces": _REPLACES,
    }, ["arrived_on"]),
    _fn("change_dca", "定投计划暂停、恢复、停掉不再扣、改每期的金额。", {
        "plan": _id("定投计划编号"),
        "action": {"type": "string", "enum": list(DCA_ACTIONS),
                   "description": "pause 暂停（「先停了」「先不扣了」「暂停」，以后还会接着扣）；resume 恢复；"
                                  "stop 不再定投（「不定投了」「取消」「结束」）；amount 改每期的金额"},
        "from_date": _date("从哪天起：暂停、停掉的写第一个不扣的日子，恢复的写第一个接着扣的日子；没说的不写，按明天"),
        "amount": _num("新的每期金额（改金额才写）"),
        "replaces": _REPLACES,
    }, ["plan", "action"]),
    _fn("close_account", "账户销户、不用了：从那天起不再算进资产，以前的记录还在。", {
        "account": _id("账户编号"),
        "on_date": _date("哪天关的；没说就是今天"),
        "replaces": _REPLACES,
    }, ["account"]),
    _fn("add_account", "新加一个账户（银行卡、券商、基金、理财……）。说了是哪家机构的写 institution，账本按机构填地区和类型。", {
        "name": {"type": "string", "description": "账户叫什么（「招行」「汇丰港币」「富途」）；没说的不写，按机构的简称"},
        "institution": {"type": "string", "description": "哪家机构，照用户说的写（「招商银行」「汇丰香港」「富途」）；不是机构的不写"},
        "region": {"type": "string", "enum": list(calc.REGION_NAMES), "description": "地区：cn 内地、hk 香港、us 美国、sg 新加坡、other 其他；说了机构的不写"},
        "kind": {"type": "string", "enum": list(KIND_NAMES), "description": "类型：bank 银行、broker 券商、futures 期货、fund 基金、wealth 理财或保险、other 其他；说了机构的不写"},
        "last4": {"type": "string", "description": "卡号或者账号的后四位（只要后四位，多的不写）"},
        "note": {"type": "string", "description": "备注"},
        "replaces": _REPLACES,
    }, []),
    _fn("edit_account", "改一个账户：改名、打标签、去掉标签、改尾号、改备注、重新打开关掉的。只写要改的。", {
        "account": _id("账户编号"),
        "name": {"type": "string", "description": "新名字"},
        "add_tags": {"type": "array", "items": {"type": "string", "enum": account_tags.KEYS},
                     "description": "打上哪些标签：" + "；".join(f"{t['key']} {t['name']}（{t['hint']}）" for t in account_tags.TAGS)
                                    + "。常用、归档、待销户是状态，最多一个，打了一个另外两个自动去掉；都去掉就是一般"},
        "remove_tags": {"type": "array", "items": {"type": "string", "enum": account_tags.KEYS}, "description": "去掉哪些标签"},
        "last4": {"type": "string", "description": "新的后四位"},
        "note": {"type": "string", "description": "新的备注"},
        "reopen": {"type": "boolean", "description": "true：关掉的账户重新打开"},
        "replaces": _REPLACES,
    }, ["account"]),
    _fn("add_loan", "新借了一笔贷款（房贷、车贷、消费贷……），存了以后按计划算每期还多少。", {
        "loan_name": {"type": "string", "description": "叫什么（房贷、车贷、某某消费贷）"},
        "currency": _cur("币种；没说的不写（按人民币）"),
        "principal": _num("借了多少"),
        "rate": _num("年利率，写百分之几（3.6 就是 3.6%）"),
        "months": {"type": "integer", "description": "一共几期（几个月）"},
        "first_due": _date("第一期哪天还"),
        "method": {"type": "string", "enum": list(LOAN_METHODS), "description": "annuity 等额本息、linear 等额本金、interest_only 先息后本；没说的不写"},
        "account": _id("从哪个账户扣；没说的不写"),
        "disbursed_on": _date("哪天放的款；没说的不写"),
        "daily": {"type": "boolean", "description": "按天计息的写 true（大多是按月）"},
        "contract_payment": _num("合同上写的每期月供；没说的不写"),
        "note": {"type": "string", "description": "备注"},
        "replaces": _REPLACES,
    }, ["principal", "rate", "months", "first_due"]),
    _fn("add_dca_plan", "新开一个定投计划：到了扣款的日子账本自动记（每个交易日扣的），或者等用户说「扣了」。", {
        "plan_name": {"type": "string", "description": "买什么（「沪深300」「标普500」）"},
        "account": _id("定投账户（钱扣到哪、买的东西放在哪）"),
        "symbol": {"type": "string", "description": "基金、股票的代码；没说的不写"},
        "amount": _num("每期多少"),
        "currency": _cur("币种；没说的不写"),
        "from_account": _id("从哪个账户扣钱；从定投账户自己的余额里扣的不写"),
        "freq": {"type": "string", "enum": list(PLAN_FREQS), "description": "monthly 每月、weekly 每周、biweekly 每两周、daily 每个交易日"},
        "day": {"type": "integer", "description": "每月几号（1-31）；每周、每两周的写星期几（1 是周一，7 是周日）；每个交易日的不写"},
        "start_on": _date("从哪天开始；没说的不写，按今天"),
        "skip_us_holidays": {"type": "boolean", "description": "每个交易日扣、投美股的：美股休市那天也不扣的写 true"},
        "note": {"type": "string", "description": "备注"},
        "replaces": _REPLACES,
    }, ["account", "amount", "freq"]),
    _fn("write_diary", "记交易日记：这一天的想法、感受、复盘，接在那天的日记后面。照用户说的原话写。", {
        "text": {"type": "string", "description": "日记的内容，照用户说的原话"},
        "on_date": _date("哪天的日记；没说的不写，按今天"),
    }, ["text"]),
    _fn("note_trade", "给交易日志里的一笔交易记笔记：为什么做、打法、犯了什么错、情绪、止损、目标价。只写说了的。", {
        "symbol": {"type": "string", "description": "代码（NVDA、TSLA）"},
        "on_date": _date("那笔交易哪天开的或者哪天平的；没说的不写（按最近的一笔）"),
        "account": _id("哪个账户的；只有一个能看交易日志的账户时不写"),
        "note": {"type": "string", "description": "笔记，照用户说的原话；接在以前的笔记后面"},
        "setup": {"type": "string", "description": "打法、策略的名字"},
        "mistakes": {"type": "array", "items": {"type": "string"}, "description": "犯了什么错（追高、没止损、仓位太重……），一项一个"},
        "emotion": {"type": "string", "description": "当时的情绪"},
        "stop": _num("止损价"),
        "target": _num("目标价"),
    }, ["symbol"]),
    _fn("ai_review", "让 AI 复盘交易日志里一段时间平掉的交易（用户点了「开始」才发出去）。", {
        "account": _id("哪个账户的；只有一个能看交易日志的账户时不写"),
        "from_date": _date("从哪天起；没说的不写，按最近 7 天"),
        "to_date": _date("到哪天；没说的不写，按交易日志最新的那天"),
    }, []),
    _fn("change_record", "改、删以前记的一条流水、余额、买卖（不是这个会话里的）。写清楚是哪一条，账本去找。", {
        "what": {"type": "string", "enum": list(RECORDS), "description": "move 流水（换汇、汇款、转账、收入、存取现金）、balance 余额、trade 买卖股票"},
        "action": {"type": "string", "enum": ["edit", "delete"], "description": "edit 改、delete 删掉"},
        "on_date": _date("那一条是哪天的"),
        "account": _id("哪个账户的（流水是从哪或者到哪的都行）"),
        "amount": _num("那一条的金额（流水是付出或到账的都行）"),
        "currency": _cur("那一条的币种"),
        "symbol": {"type": "string", "description": "买卖的代码"},
        "new_on_date": _date("改成哪天"),
        "new_amount": _num("改成多少：余额、买卖的金额；流水两边同币种的两边都改"),
        "new_from_amount": _num("流水的付出改成多少"),
        "new_to_amount": _num("流水的到账改成多少"),
        "new_quantity": _num("买卖的股数改成多少"),
        "new_arrived_on": _date("跨境汇款的到账日期改成哪天"),
        "new_note": {"type": "string", "description": "备注改成什么"},
    }, ["what", "action"]),
    _fn("accept_month", "认某个月现在算的账：每月页上那个月存的数和现在算的不一样（补填了余额、改了以前的流水），按现在的重新存。", {
        "month": {"type": "string", "description": "哪个月，写成 2026-09；没说的不写，按上个月"},
    }, []),
    _fn("undo_saved", "撤销这个会话里存过的一张：记进账本的那几条删掉，改过的改回去。", {
        "draft": _id("草稿编号（历史里工具结果写的「草稿 12」就写 12）"),
    }, ["draft"]),
    # ---------- 看数（agent）：账本算好的数回给模型，用户看不到；模型看完用 show 排卡片 ----------
    _fn("get_overview", "看总览：净资产、资产、负债（平均年利率、一年利息）、在路上的钱；总览最上面的提醒；这个月要还要扣、过了日期还没确认的；"
        "各币种、各地区有多少；资产按类别分、流动性（即时可用、数日到账、需变现、锁定）；"
        "每月刚性支出（月供加月均支出；月均支出还没有的 total 是空的）、现金覆盖月数（同样空着时 months_max 是只按月供算的上限）；近两年每月末的净资产；总盈亏（total_gain：各账户从开户起的盈亏合计，"
        "销户的也算，比投资收益的「全部」早，那个从开始记账起）。", {"base": _BASE}, []),
    _fn("get_accounts", "看账户：每个账户各币种现在有多少、折成多少，各币种的合计。"
        "现在的数 = 上次填的余额（有持仓的加持仓）+ 之后记的流水和买卖：updated_on 是上次更新（填余额、改持仓、"
        "记的流水和买卖里最晚的一天），filled_on 是上次填余额那天；净值从交易日志算的（method 是 journal）updated_on 是日志算到哪天。"
        "写了 account 的只看这个账户，再给它的持仓、填过的余额、最近的流水。归档、中转的账户点了名才给；tags 是账户的标签。", {
            "account": _id("只看某个账户的写编号"), "base": _BASE}, []),
    _fn("get_holdings", "看持仓：现在持有的股票、基金、期权，同一只各账户合起来：多少股、市值、成本、浮动盈亏、占多少"
        "（期权挂在标的下面）；券商的现金、基金、理财另列在 balances。", {
            "account": _id("只看某个账户的写编号"), "base": _BASE}, []),
    _fn("get_loans", "看贷款：每笔借了多少（principal）、还欠多少（remaining）、本金已还多少（paid_principal）、下一期哪天还多少、"
        "已还几期、哪天还清；写了 loan 的再给这一笔每期的还款计划。", {
        "loan": _id("只看某一笔的写编号"), "base": _BASE}, []),
    _fn("get_plans", "看定投计划：每个计划买什么、每期多少、多久扣一次、从哪个账户扣、下次哪天扣、停了没有。", {}, []),
    _fn("get_upcoming", "看一段日子里要还的贷款、要扣的定投（这个月要还多少、这周要扣什么），还了、扣了的也列上。", {
        "from_date": _date("从哪天起；没说的不写，按这个月 1 号"), "to_date": _date("到哪天；没说的不写，按这个月底"),
        "base": _BASE}, []),
    _fn("get_transit", "看在路上还没到的跨境汇款。", {"base": _BASE}, []),
    _fn("get_moves", f"看一段日子的流水：换汇、汇款、转账、收入、存取现金（新的在前，最多 {MOVES_SHOWN} 条）。", {
        "from_date": _date("从哪天起；没说的不写，按这个月 1 号"), "to_date": _date("到哪天；没说的不写，按今天"),
        "account": _id("只看某个账户的写编号"),
        "kind": {"type": "string", "enum": list(MOVE_TOPICS), "description":
                 "只看哪一种：exchange 换汇、transfer 转账、remit 跨境汇款、deposit 存入、withdraw 取出、income 收入、"
                 "dca 定投；没说的不写（不列定投）"},
        "base": _BASE}, []),
    _fn("get_month", "看每月的账（折成一种货币算的）：净资产这个月涨跌了多少（change）、从哪来（components：income 收入、"
        "other_in 其他流入、spend 支出（轧差）、invest 投资盈亏、fx 汇兑盈亏、interest 利息、costs 费用，往下的是负数，加起来是 change）、"
        "月末净资产（net_end）。看一个月写 month，再给收入是哪几笔；看几个月一起比（近半年每月花了多少、净资产怎么变的）"
        "写 from_month、to_month，一个月一行。", {
        "month": {"type": "string", "description": "看一个月：哪个月，写成 2026-09；没说的不写，按这个月"},
        "from_month": {"type": "string", "description": "看几个月：从哪个月起，写成 2026-06；只写了 to_month 的按它往前 6 个月"},
        "to_month": {"type": "string", "description": "看几个月：到哪个月，写成 2026-11；没写的按这个月"},
        "base": _BASE}, []),
    _fn("get_invest", "看投资盈亏：今年、近 12 个月、全部的投资盈亏、时间加权收益率、最大回撤，和基准比；按账户、按类别拆；"
        "按月的收益率走势。", {
            "period": {"type": "string", "enum": ["ytd", "12m", "all"], "description":
                       "只看今年（ytd）、近 12 个月（12m）、全部（all）；没说的不写，三个都给"},
            "base": _BASE}, []),
    _fn("get_trades", "看交易日志里一段日子平掉的交易：几笔、净盈亏、胜率、盈亏比、最大的一笔赚和亏、每天的盈亏（美元）。", {
        "account": _id("哪个账户的交易日志；没说的不写"), "from_date": _date("从哪天起；没说的不写，按这个月 1 号"),
        "to_date": _date("到哪天；没说的不写，按今天"),
        "symbol": {"type": "string", "description": "只看某一只（美股代码，比如 NVDA）；没说的不写"}}, []),
    _fn("get_rates", "看汇率：1 美元、1 港币（或者问的那种）合多少人民币（中国外汇交易中心的），近 3 个月的走势。", {
        "currency": _cur("问哪种货币合多少人民币；没说的不写，给美元和港币"),
        "on_date": _date("问哪天的；没说的不写，按今天")}, []),
    _fn("show", "给用户看一张卡片（页面上和飞书上都画）：几块，从上往下。数写成 {\"value\": 数, \"unit\": 单位}，"
        "单位是币种（CNY、USD、HKD……）、%、股，或者空着；代码照单位写成 ¥12,000、12.3%。数要照看到的结果抄。", {
            "title": {"type": "string", "description": "卡片的标题，短一点，用页面上的叫法（「持仓」「本月待还款」）"},
            "blocks": {"type": "array", "description":
                       "几块：{type: text, text}一段话；{type: table, columns: [列名], rows: [[格]]}一张表，格是字或者 {value, unit}；"
                       "{type: bar, title, unit, items: [{label, value}]}横条（比多少）；"
                       "{type: column, title, unit, items: [{label, value}]}柱子（按天、按月的多少，正负分颜色）；"
                       "几样按天、按月一起比的柱子写 {type: column, title, unit, stack, series: [{name, points: [{x, y}]}]}"
                       "（stack 是 true 的叠起来，false 的并排）；"
                       "{type: line, title, unit, series: [{name, points: [{x, y}]}]}折线（走势，x 写日期或月份）；"
                       "{type: progress, title, unit, items: [{label, value, total}]}进度条（value 是做了多少、total 是一共多少）",
                       "items": {"type": "object"}}}, ["blocks"]),
]


# ---------- 模型填的 → 草稿 ----------

class _Fill:
    """把模型填的一次工具整理成草稿：编号对上账本、金额写成数字、日期按北京时间；对不上的记进 problems。
    drafts 是这个会话里的草稿（改、撤销刚才那张时找它）；base 是页面上的本位币（问数时折算用）。"""

    def __init__(self, data: dict, today: date, check: Check, said: str = "", drafts: dict | None = None,
                 base: str = "CNY", journal: Callable[[int], dict | None] | None = None, convert: bool = True, conn=None):
        self.data, self.today, self.check, self.said = data, today, check, said
        self.conn = conn  # 记日记、笔记、认某个月的账时要读库里那天的日记、那笔的笔记、那个月的存档
        self.convert = convert  # 问数时折不折成本位币：页面上折（设置页上挑的），飞书上说了「以人民币展示」才折
        self.journal = journal or (lambda _account_id: None)  # 问交易时读一个账户的交易日志
        self.accounts = {a["id"]: a for a in data["accounts"]}
        self.drafts, self.base = drafts or {}, base
        self.target: dict | None = None  # 改的是哪一张
        self.problems: list[str] = []
        self._summary = None
        self._full_from: dict[str, str | None] = {}
        self._monthly: dict[str, dict] = {}
        self._states: dict[int, dict] | None = None
        self._as_stored = conn is not None  # self.data 是库里现在的账：读入库时算好的（ledger.py）；改刚才那张的按存以前的账本现算

    def bad(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    def summary(self) -> dict:
        """总览页上的那些数（问数、销户时看还剩多少用），一张草稿只算一次。今天的账户、走势过去的月底、平时的花销读入库时算好的，
        和总览页一样。"""
        if self._summary is None:
            states = self.states()
            past = ledger.trend_past(self.conn, self.today, self.base) if self._as_stored else None
            s = calc.build_summary(self.data, self.today, db.now_bj(), base=self.base, states=states, past=past, hist=self.past("fx"))
            # 提醒和总览页一样：加上 monthly.add_to_summary 的那几条；平时的花销读补算时算好的，没有的拿整份每月算
            spend = ledger.load_spend(self.conn, self.today, self.base) if self._as_stored else None
            self._summary = monthly.add_to_summary(s, self.data, self.today, None if spend is not None else self.monthly(), states, spend)
        return self._summary

    def monthly(self) -> dict:
        """「每月」的整份（按 self.base 折），一种本位币读一次：读入库时算好的（ledger.load_monthly），改刚才那张的、没连库的现算。"""
        if self.base not in self._monthly:
            self._monthly[self.base] = (ledger.load_monthly(self.conn, self.today, self.base) if self._as_stored
                                        else monthly.build_monthly(self.data, self.today, self.base))
        return self._monthly[self.base]

    def past(self, part: str):
        """按过去的日子折的一份（ledger.load_past：外币成本这些、和基准比投进去的每一笔），和页面上一样读补算时算好的；
        改刚才那张的、没连库的是 None（现算）。"""
        return ledger.load_past(self.conn, self.today, self.base, part) if self._as_stored else None

    def states(self) -> dict[int, dict] | None:
        """今天每个账户的 calc.account_state：读入库时算好的（ledger.load_states）；None 的现算。"""
        if self._states is None and self._as_stored:
            self._states = ledger.load_states(self.conn, self.today)
        return self._states

    def full_from(self) -> str | None:
        """记全的那个月（monthly.full_from）：比开始记的第一个月晚的时候，那以前还有没开始记的账户，净资产不全；
        一直是全的回 None。走势从这个月起用，和总览页一样。一种本位币算一次。"""
        if self.base not in self._full_from:
            report = self.monthly()
            ff, months = report["full_from"], report["months"]
            self._full_from[self.base] = ff if months and ff != months[0]["month"] else None
        return self._full_from[self.base]

    def replacing(self, v) -> None:
        """改刚才那张：记下是哪一张；那张存过的，按它存以前的账本查（同一期还款、同一天的余额不算重复）。"""
        t = self.drafts.get(_int(v))
        if t is None:
            self.bad(f"这个会话里没有草稿 {v}")
        elif t["kind"] not in REPLACEABLE:
            self.bad(f"草稿 {v} 不是记进账本的那种，改不了")
        else:
            self.target = t
            if counts(t):
                self.data = _without(self.data, t)
                self.accounts = {a["id"]: a for a in self.data["accounts"]}
                self._as_stored = False  # 算好的是连那张一起算的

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

    def paid_day(self, v, what: str, default: date) -> str | None:
        """还款的日子：还款是已经发生的事，还没到的退回去。"""
        d = self.day(v, what, default)
        if d and d > self.today.isoformat():
            self.bad(f"{what} {d} 还没到：还款记真正还的那天，还了再记")
        return d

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
    # 跨境汇款说了「到账 21630 港币」「已经到账」，模型却没填到账日期的（十来句里会漏一句）：照规矩算汇出那天到了
    fa, ta = x.accounts.get(body["from_account"]), x.accounts.get(body["to_account"])
    if (body["arrived_on"] is None and body["on_date"] and fa and ta and fa["region"] != ta["region"]
            and _ARRIVED.search(x.said) and not _NOT_YET.search(x.said)):
        body["arrived_on"] = body["on_date"]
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
        if acc and acc["method"] == "journal":
            x.bad(f"{acc['name']}的净值从交易日志算，不用更新余额")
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
    if a.get("until") not in (None, ""):
        return _pay_through(x, a, loan)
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
    body = {"loan_id": loan["id"], "period": p["period"], "paid_on": x.paid_day(a.get("paid_on"), "还款日", min(x.today, p["due"])),
            "amount": x.amount(a.get("amount"), "实际还了多少", required=False) or _plain_number(p["payment"]),
            "principal": x.amount(a.get("principal"), "其中本金", required=False), "note": x.note(a.get("note"))}
    if not x.problems:
        x.row("loan_payments", {**body, "kind": "scheduled", "recalc": None})
    return "pay_loan", body, {**info, "due": p["due"].isoformat(), "planned": _plain_number(p["payment"])}


def _pay_through(x: _Fill, a: dict, loan: dict):
    """好几期一起按计划确认（和贷款页的「到上个月都按计划还了」一样）：到 until 为止到期、还没确认的几期，
    还款日是应还日、金额是计划的。卡片上列的是哪几期，存的时候就记哪几期。"""
    info = {"name": loan["name"], "currency": loan["currency"]}
    until = x.paid_day(a.get("until"), "到哪天为止", x.today)
    if a.get("amount") not in (None, "") or a.get("period") not in (None, ""):
        x.bad("几期一起确认的都按计划记，不写第几期、金额；和计划不一样的那几期一期一期记")
    if not until:
        return "pay_through", {"loan_id": loan["id"]}, info
    s = _schedule(loan, x.data, x.today)
    todo = [p for p in s["periods"] if not p["confirmed"] and p["due"].isoformat() <= until]
    if not todo:
        x.bad(f"{loan['name']}截至 {until} 没有待确认的期")
    periods = [{"period": p["period"], "due": p["due"].isoformat(), "payment": _plain_number(p["payment"])} for p in todo]
    for p in periods:
        x.row("loan_payments", {"loan_id": loan["id"], "period": p["period"], "paid_on": p["due"], "amount": p["payment"],
                                "kind": "scheduled", "recalc": None, "note": None})
    return "pay_through", {"loan_id": loan["id"], "until": until, "periods": periods}, info


def _prepay(x: _Fill, a: dict):
    loan = x.loan(a.get("loan"))
    recalc = a.get("recalc") if a.get("recalc") in ("shorten", "reduce") else "shorten"
    payoff = a.get("all") is True
    paid_on = x.paid_day(a.get("paid_on"), "日期", x.today)
    amount = x.amount(a.get("amount"), "金额", required=not payoff)
    principal = x.amount(a.get("principal"), "其中本金", required=False)
    info = {"name": loan["name"], "currency": loan["currency"]} if loan else {}
    if payoff and loan and paid_on:
        # 全部还清：其中本金是那天剩的（那天以前到期、还没确认的几期按计划还了算），没说扣了多少的先按本金写
        s = _schedule(loan, x.data, x.today)
        left = calc.projected_remaining(loan, s, calc.day(paid_on))
        if left <= 0:
            x.bad(f"{loan['name']}已经结清了")
        else:
            principal = _plain_number(left)
            if amount is None:
                amount = principal
            elif Decimal(amount) < left:
                x.bad("说的是全部还清，可金额比剩的本金少；问用户是不是只还了一部分")
            assumed = [p["period"] for p in s["periods"] if not p["confirmed"] and p["due"] <= calc.day(paid_on)]
            info.update(payoff=True, left=principal, assumed=assumed)
    body = {"loan_id": loan["id"] if loan else None, "period": None, "paid_on": paid_on, "amount": amount, "kind": "prepay",
            "recalc": recalc, "note": x.note(a.get("note")), "principal": principal}
    return "prepay", {"row": body if x.problems else x.row("loan_payments", body)}, info


def _dca(x: _Fill, a: dict):
    plan = x.plan(a.get("plan"))
    if plan is None:
        return "dca", {}, {}
    info = {"name": plan["name"], "currency": plan["currency"], "account_id": plan["account_id"],
            "from_account": plan["from_account"]}
    if plan["freq"] == "daily":
        x.bad(f"{plan['name']}每个交易日自动入账，不用确认；哪天没扣成说一声")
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
        x.bad(f"{plan['name']}不是每个交易日扣的：那一期没扣就别点「确认扣款」，不用标")
    elif due is None:
        x.bad("没说哪天没扣")
    else:
        d = calc.day(due)
        if d not in calc.dca_dues(plan, d, d, calc.trading_days(x.data)):
            x.bad(f"{due} {plan['name']}本来就不扣（不是交易日，或者不在计划的日子里）")
        elif any(s["plan_id"] == plan["id"] and s["due"] == due for s in x.data["dca_skips"]):
            x.bad(f"{due} 已经标过未扣款了")
    return "dca_skip", {"plan_id": plan["id"], "due": due}, {"name": plan["name"]}


def _holding_account(x: _Fill, v) -> int | None:
    """记持仓、买卖的账户：任何账户都行，净值从交易日志算的那条除外。"""
    aid = x.account(v, "账户")
    acc = x.accounts.get(aid)
    if acc and acc["method"] == "journal":
        x.bad(f"{acc['name']}的净值从交易日志算，不记持仓、买卖")
    return aid


def _positions(x: _Fill, a: dict):
    aid = _holding_account(x, a.get("account"))
    on = x.day(a.get("on_date"), "日期", x.today)
    held = _holdings(aid, x.data, calc.day(on)) if aid and on else {}
    rows, before = [], {}
    if not _items(a.get("items")):
        x.bad("没说哪只、多少股")
    for it in _items(a.get("items")):
        sym = calc.normalize_symbol(str(it.get("symbol") or ""))
        if not sym:
            x.bad("有一只没写代码")
            continue
        q = x.amount(it.get("quantity"), f"{sym}的股数", required=False)
        # 以前的工具有「这次买卖了多少」（change），模型偶尔还这么填：照原来的股数加减
        ch = x.amount(it.get("change"), f"{sym}买卖的股数", required=False, signed=True)
        old = held.get(sym)
        if q is None and ch is None:
            x.bad(f"没说{sym}多少股")
            continue
        new = Decimal(q) if q is not None else (old or Decimal(0)) + Decimal(ch)
        if new < 0:
            x.bad(f"{sym}卖得比有的还多（原来 {_plain_number(old or Decimal(0))} 股）")
        before[sym] = _plain_number(old) if old is not None else None
        body = {"account_id": aid, "on_date": on, "symbol": sym, "quantity": _plain_number(new),
                "avg_cost": x.amount(it.get("avg_cost"), f"{sym}的平均成本", required=False)}
        rows.append(body if x.problems else x.row("positions", body))
    return "positions", {"rows": rows}, {"before": before}


def _trade(x: _Fill, a: dict):
    """买了、卖了：没说金额的按那天（之前最近一天）的收盘价 × 股数估一个，卡片上写明是估的，照成交记录改。"""
    aid = _holding_account(x, a.get("account"))
    on = x.day(a.get("on_date"), "日期", x.today)
    side = a.get("side") if a.get("side") in ("buy", "sell") else None
    if side is None:
        x.bad("没说是买了还是卖了")
    sym = calc.normalize_symbol(str(a.get("symbol") or ""))
    if not sym:
        x.bad("没说是哪只（代码）")
    q = x.amount(a.get("quantity"), "多少股")
    held = _holdings(aid, x.data, calc.day(on)).get(sym) if aid and on and sym else None
    if side == "sell" and q is not None and Decimal(q) > (held or 0):
        x.bad(f"{sym}卖得比有的还多（那天有 {_plain_number(held or Decimal(0))} 股）")
    price = calc.Market([], [p for p in x.data["prices"] if p["symbol"] == sym]).price_info(sym, calc.day(on)) if sym and on else None
    cur = x.currency(a.get("currency"), "币种") if a.get("currency") else (price["currency"] if price else calc.symbol_currency(sym))
    amount = x.amount(a.get("amount"), "金额", required=False)
    info = {"held": _plain_number(held) if held is not None else None}
    if amount is None and q is not None:
        if price and price["currency"] == cur:
            amount = _plain_number(calc.cents(Decimal(q) * price["close"]))
            info["estimate"] = {"date": price["date"].isoformat(), "close": _plain_number(price["close"])}
        else:
            x.bad("没说卖了收到多少钱" if side == "sell" else "没说花了多少钱")
    body = {"account_id": aid, "on_date": on, "symbol": sym, "side": side, "quantity": q, "amount": amount,
            "currency": cur, "note": x.note(a.get("note"))}
    return "trade", {"row": body if x.problems else x.row("trades", body)}, info


def _arrive(x: _Fill, a: dict):
    """在路上的汇款到了。模型看不到在路上的有哪几笔：按用户说的汇出账户、收款账户、哪天汇的、汇了多少在这几笔里找，
    只有一笔对得上才填；对不上、几笔都像的告诉模型（只说几笔，不说是哪几笔），让它问用户。"""
    t = x.target if x.target is not None and x.target["kind"] == "arrive" else None
    if t is not None:
        found = [m for m in x.data["moves"] if m["id"] == t["payload"].get("move_id")]
        pool = len(found)
    else:
        found = [m for m in x.data["moves"] if calc.in_transit(m, calc.move_kind(m, x.accounts), x.today)]
        pool = len(found)
        fa = x.account(a.get("from_account"), "汇出的账户", required=False)
        ta = x.account(a.get("to_account"), "收款的账户", required=False)
        sent = x.day(a.get("sent_on"), "哪天汇的", None)
        amt = x.amount(a.get("amount"), "汇了多少", required=False)
        found = [m for m in found if (fa is None or m["from_account"] == fa) and (ta is None or m["to_account"] == ta)
                 and (sent is None or m["on_date"] == sent) and (amt is None or _same_remit(Decimal(amt), m))]
    if len(found) != 1:
        if not found:
            x.bad("没有在途汇款，都到账了" if pool == 0 else f"在途的 {pool} 笔里没有对得上的，问用户是哪一笔")
        else:
            x.bad(f"在途的有 {len(found)} 笔都对得上，问用户是哪天汇的、汇了多少")
        return "arrive", {}, {}
    m = found[0]
    arrived = x.day(a.get("arrived_on"), "到账日期", x.today)
    days = set(_ARRIVED_DAY.findall(x.said))
    if len(days) == 1:  # 说了两个日子的（「前天到了一半，昨天到了剩下的」）不管，照模型填的
        arrived = (x.today - timedelta(days=_DAYS_AGO[days.pop()])).isoformat()
    if arrived and arrived < m["on_date"]:
        x.bad("到账日期早于汇出那天")
    fees = []
    fee = x.amount(a.get("fee"), "收款行扣的", required=False)
    if fee is not None:
        cur = x.currency(a.get("fee_currency") or m["to_currency"], "收款行扣的币种")
        if cur:
            fees.append({"kind": "收款行", "currency": cur, "amount": fee})
    info = {k: m[k] for k in ("on_date", "from_account", "from_currency", "from_amount", "to_account", "to_currency",
                              "to_amount")}
    info["fees"] = calc.parse_fees(m)
    to_amount = x.amount(a.get("to_amount"), "到账多少", required=False)
    said = x.amount(a.get("amount"), "汇了多少", required=False) if t is None else None
    if to_amount is None and said is not None and Decimal(said) != Decimal(m["from_amount"]):
        to_amount = said  # 说的「到账 1268」填进了汇了多少：和记的到账金额差不多，就是实际到账
    payload = {"move_id": m["id"], "version": m["version"], "arrived_on": arrived, "to_amount": to_amount, "fees": fees}
    return "arrive", payload, info


def _same_remit(amount: Decimal, m: dict) -> bool:
    """用户说的金额是不是这一笔：和汇出的一样，或者和当时记的到账金额差不到 3%（到账常比记的少几块手续费）。"""
    to = Decimal(m["to_amount"])
    return amount == Decimal(m["from_amount"]) or (to > 0 and abs(amount - to) <= to * Decimal("0.03"))


def _dca_change(x: _Fill, a: dict):
    """定投暂停、恢复、停掉、改金额。从哪天起没说的按明天（今天扣没扣，用户在卡片上看得到、能改）。"""
    plan = x.plan(a.get("plan"))
    act = a.get("action")
    if act not in DCA_ACTIONS:
        x.bad("没说是暂停、恢复、终止还是修改金额")
    if plan is None or act not in DCA_ACTIONS:
        return "dca_change", {}, {}
    name = plan["name"]
    info = {k: plan[k] for k in ("name", "freq", "day", "amount", "currency", "account_id", "from_account", "start_on",
                                 "paused_on", "end_on")}
    if plan["end_on"] and calc.day(plan["end_on"]) < x.today:
        x.bad(f"{name}已经结束了")
    on = x.day(a.get("from_date"), "从哪天起", x.today + timedelta(days=1))
    paused = calc.dayn(plan["paused_on"])
    amount = None
    if act == "pause" and paused and on and paused <= calc.day(on):
        x.bad(f"{name}已经暂停了（{paused.isoformat()} 起）")
    elif act == "resume" and paused is None:
        x.bad(f"{name}没暂停，不用恢复")
    elif act == "stop" and on and calc.day(on) <= calc.day(plan["start_on"]):
        x.bad(f"{name}还没开始扣就停了：让用户去账户里把这个计划删掉")
    elif act == "amount":
        on = None
        amount = x.amount(a.get("amount"), "新的每期金额")
        if amount is not None and Decimal(amount) <= 0:
            x.bad("每期金额要大于 0")
        elif amount is not None and Decimal(amount) == Decimal(plan["amount"]):
            x.bad("金额和原来一样")
    payload = {"plan_id": plan["id"], "version": plan["version"], "action": act, "from_date": on, "amount": amount}
    return "dca_change", payload, info


def _close(x: _Fill, a: dict):
    aid = x.account(a.get("account"), "账户")
    acc = x.accounts.get(aid)
    if acc is None:
        return "close_account", {}, {}
    if acc["method"] == "journal":
        x.bad(f"{acc['name']}的净值从交易日志算，不用销户")
    on = x.day(a.get("on_date"), "哪天关的", x.today)
    # 关掉以后这个账户的钱不再算进资产：还有钱的在卡片上写出来（只给用户看）
    left = []
    if not x.problems:
        view = next((v for v in x.summary()["accounts"] if v["id"] == aid), None)
        left = [{"currency": r["currency"], "value": r["value"]} for r in (view or {}).get("rows", []) if r["value"]]
    return "close_account", {"account_id": aid, "version": acc["version"], "closed_on": on}, {"name": acc["name"], "left": left}


def _new_account(x: _Fill, a: dict):
    """新加一个账户：说了机构的按机构填地区、类型（和页面上「加一个账户」挑机构一样），名字没说的用机构的简称。"""
    inst = None
    said = str(a.get("institution") or "").strip()
    if said:
        key = said.lower()
        # 先认全称、简称（「招商银行」就是招行，不是别名里也写着它的招行香港分行），对不上再认英文名和别名
        hits = [i for i in institutions.INSTITUTIONS if key in (i["short"].lower(), i["name"].lower())] or \
            [i for i in institutions.INSTITUTIONS if key in {i["en"].lower(), *(x_.lower() for x_ in i["aliases"])}]
        if len(hits) == 1:
            inst = hits[0]
        elif len(hits) > 1:
            x.bad(f"「{said}」对得上好几家：{'、'.join(i['name'] for i in hits[:5])}，问是哪一家")
    name = str(a.get("name") or "").strip() or (inst["short"] if inst else "")
    if not name:
        x.bad("没说账户叫什么")
    elif any(acc["name"] == name and not _closed(acc, x.today) for acc in x.accounts.values()):
        x.bad(f"已经有叫{name}的账户了")
    region = inst["region"] if inst else a.get("region")
    kind = inst["kind"] if inst else a.get("kind")
    if region not in calc.REGION_NAMES:
        x.bad("没说是哪个地区的（内地、香港、美国、新加坡）" if not region else f"地区「{region}」不认识")
    if kind not in KIND_NAMES:
        x.bad("没说是什么账户（银行、券商、基金……）" if not kind else f"类型「{kind}」不认识")
    last4 = re.sub(r"\s", "", str(a.get("last4") or ""))[-4:] or None
    body = {"name": name, "institution": inst["id"] if inst else None, "region": region, "kind": kind, "last4": last4,
            "note": x.note(a.get("note")), "method": "balance"}
    row = body if x.problems else x.row("accounts", body)
    return "account_new", {"row": row}, {"institution": inst["name"] if inst else None}


def _edit_account(x: _Fill, a: dict):
    """改一个账户：只改说了的几项（名字、标签、尾号、备注），别的照原样。"""
    if a.get("reopen") is True:  # 重新打开的是关掉的账户：x.account 会说它关掉了
        acc = x.accounts.get(_int(a.get("account")))
        if acc is None:
            x.bad(f"没有编号 {a.get('account')} 的账户")
            return "account_edit", {}, {}
        aid = acc["id"]
    else:
        aid = x.account(a.get("account"), "账户")
        acc = x.accounts.get(aid)
    if acc is None:
        return "account_edit", {}, {}
    changes = {}
    if a.get("reopen") is True:
        changes["closed_on"] = None
    if str(a.get("name") or "").strip():
        name = str(a["name"]).strip()
        if name != acc["name"] and any(o["name"] == name and o["id"] != aid and not _closed(o, x.today) for o in x.accounts.values()):
            x.bad(f"已经有叫{name}的账户了")
        changes["name"] = name
    add = [k for k in a.get("add_tags") or [] if k in account_tags.KEYS]
    drop = {k for k in a.get("remove_tags") or [] if k in account_tags.KEYS}
    if add or drop:
        had = account_tags.of(acc)
        if account_tags.STATUS & set(add):  # 状态最多一个：打了一个另外的去掉
            drop |= account_tags.STATUS - set(add)
        changes["tags"] = [k for k in account_tags.KEYS if (k in had or k in add) and k not in drop]
    if a.get("last4") not in (None, ""):
        changes["last4"] = re.sub(r"\s", "", str(a["last4"]))[-4:]
    if a.get("note") not in (None, ""):
        changes["note"] = x.note(a["note"])
    changes = {k: v for k, v in changes.items() if v != (account_tags.of(acc) if k == "tags" else acc[k])}
    if not changes:
        x.bad("没说改什么，或者和现在的一样")
    before = {k: account_tags.of(acc) if k == "tags" else acc[k] for k in changes}
    if not x.problems:
        x.row("accounts", {**{k: acc[k] for k in db.COLUMNS["accounts"]}, "tags": account_tags.of(acc), **changes})
    return "account_edit", {"account_id": aid, "version": acc["version"], "changes": changes}, {"name": acc["name"], "before": before}


def _new_loan(x: _Fill, a: dict):
    """新借了一笔贷款：和页面上「加一笔贷款」一样的几项；草稿上写算出来的第一期还多少、一共多少利息。"""
    name = str(a.get("loan_name") or "").strip()
    if not name:
        x.bad("没说贷款叫什么（房贷、车贷……）")
    elif any(l["name"] == name and not l["settled_on"] for l in x.data["loans"]):
        x.bad(f"已经有叫{name}的贷款了")
    method = a.get("method") if a.get("method") in LOAN_METHODS else "annuity"
    months = _int(a.get("months"))
    if not months or months <= 0:
        x.bad("没说一共几期")
    body = {"name": name, "currency": x.currency(a.get("currency") or "CNY", "币种"),
            "principal": x.amount(a.get("principal"), "借了多少"), "annual_rate_pct": x.amount(a.get("rate"), "年利率"),
            "months": months, "first_due": x.day(a.get("first_due"), "第一期哪天还", None), "method": method,
            "contract_payment": x.amount(a.get("contract_payment"), "合同月供", required=False),
            "account_id": x.account(a.get("account"), "扣款账户", required=False), "note": x.note(a.get("note")),
            "disbursed_on": x.day(a.get("disbursed_on"), "放款日", None),
            "interest_basis": "daily" if a.get("daily") is True else "monthly"}
    if body["first_due"] is None:
        x.bad("没说第一期哪天还")
    info = {"method_said": a.get("method") in LOAN_METHODS, "currency_said": bool(a.get("currency"))}
    if x.problems:
        return "loan_new", {"row": body}, info
    row = x.row("loans", body)
    if not x.problems:
        sched = calc.loan_schedule({**row, "id": 0, "settled_on": None, "matures_on": row.get("matures_on")}, [], x.today)
        first = sched["periods"][0] if sched["periods"] else None
        info.update(first_due=first and first["due"], first_payment=first and first["payment"],
                    interest_total=sched["interest_total"], last_due=sched["payoff_due"])
    return "loan_new", {"row": row}, info


def _new_plan(x: _Fill, a: dict):
    """新开一个定投计划：和页面上「加定投」一样的几项。"""
    aid = x.account(a.get("account"), "定投账户")
    acc = x.accounts.get(aid)
    symbol = str(a.get("symbol") or "").strip().upper() or None
    name = str(a.get("plan_name") or "").strip() or symbol or ""
    if not name:
        x.bad("没说定投买什么")
    freq = a.get("freq")
    if freq not in PLAN_FREQS:
        x.bad("没说多久扣一次（每月、每周、每两周、每个交易日）")
    cur = a.get("currency") or (REGION_CURRENCY.get(acc["region"]) if acc else None)
    body = {"account_id": aid, "name": name, "symbol": symbol, "amount": x.amount(a.get("amount"), "每期多少"),
            "currency": x.currency(cur, "币种"), "from_account": x.account(a.get("from_account"), "从哪扣", required=False),
            "freq": freq, "day": _int(a.get("day")) if freq != "daily" else None,
            "skip_us_holidays": a.get("skip_us_holidays") is True and freq == "daily",
            "start_on": x.day(a.get("start_on"), "从哪天开始", x.today), "end_on": None, "paused_on": None,
            "note": x.note(a.get("note"))}
    if freq in ("monthly", "weekly", "biweekly") and body["day"] is None:
        x.bad("没说哪天扣：每月几号，或者每周的星期几")
    return "plan_new", {"row": body if x.problems else x.row("dca_plans", body)}, {"currency_said": bool(a.get("currency"))}


def _diary(x: _Fill, a: dict):
    """交易日记：照原话接在那天的日记后面（一天一份，不分账户）。"""
    text = str(a.get("text") or "").strip()
    if not text:
        x.bad("没说日记写什么")
    on = x.day(a.get("on_date"), "哪天的日记", x.today)
    if on and on > x.today.isoformat():
        x.bad(f"{on} 还没到")
    exists = bool(x.conn is not None and on and x.conn.execute("SELECT 1 FROM journal_days WHERE day = %s", (on,)).fetchone())
    return "diary", {"day": on, "text": text}, {"exists": exists}


def _journal_accounts(x: _Fill, v, what: str) -> list[dict]:
    """能看交易日志、导入过的账户（记笔记、AI 复盘用：期货账户还不支持，不算）；说了哪个的只要那一个。"""
    from .journal import brokers, futures
    imported = [acc for acc in x.data["accounts"] if brokers.of(acc) and x.journal(acc["id"])]
    mine = [acc for acc in imported if x.journal(acc["id"]).get("kind") != futures.KIND]
    if v not in (None, "", 0):
        aid = x.account(v, what, required=False)
        if aid is not None and not any(acc["id"] == aid for acc in mine):
            x.bad(f"{x.accounts[aid]['name']}是期货账户，交易笔记和 AI 复盘暂不支持" if any(acc["id"] == aid for acc in imported)
                  else f"{x.accounts[aid]['name']}没有交易日志")
        return [acc for acc in mine if acc["id"] == aid]
    if not mine:
        x.bad("还没有导入过交易记录：在「设置」页签导入券商的导出")
    return mine


def _trade_note(x: _Fill, a: dict):
    """给一笔交易记笔记：按代码（和哪天）在交易日志里找；没说哪天的是最近的一笔。存的时候接在以前的笔记后面。"""
    symbol = str(a.get("symbol") or "").strip().upper()
    if not symbol:
        x.bad("没说是哪只的交易")
    on = x.day(a.get("on_date"), "哪天的交易", None)
    found = []
    for acc in _journal_accounts(x, a.get("account"), "账户") if symbol else []:
        data = x.journal(acc["id"]) or {}
        for t in [*(data.get("trades") or []), *(data.get("open_trades") or [])]:
            if symbol in (str(t.get("symbol") or "").upper(), str(t.get("underlying") or "").upper()) and \
                    (on is None or on in (t.get("entry_date"), t.get("exit_date"))):
                found.append((acc, t))
    if symbol and not found and not x.problems:
        x.bad(f"交易日志里没找到{on + ' ' if on else ''}{symbol} 的交易")
    elif on and len(found) > 1:
        x.bad(f"{on} {symbol} 有 {len(found)} 笔，去交易页上那一笔里写")
    add = {"note": x.note(a.get("note")), "setup": x.note(a.get("setup")), "emotion": x.note(a.get("emotion")),
           "mistakes": [str(m).strip() for m in (a.get("mistakes") or []) if str(m).strip()] if isinstance(a.get("mistakes"), list) else [],
           "stop": x.amount(a.get("stop"), "止损价", required=False), "target": x.amount(a.get("target"), "目标价", required=False)}
    add = {k: v for k, v in add.items() if v not in (None, [], "")}
    if not add:
        x.bad("没说笔记写什么")
    if x.problems or not found:
        return "trade_note", {"add": add}, {"symbol": symbol}
    acc, t = max(found, key=lambda f: (f[1].get("exit_date") or "9999", f[1].get("entry_date") or ""))
    return "trade_note", {"account_id": acc["id"], "trade_id": t["id"], "add": add}, \
        {"label": t.get("label") or t["symbol"], "entry_date": t.get("entry_date"), "exit_date": t.get("exit_date"),
         "account_name": acc["name"]}


def _review(x: _Fill, a: dict):
    """AI 复盘：哪个账户、哪段日子（没说的是最近 7 天），草稿上写这段平了几笔；用户点了「开始」才发给模型。"""
    from .journal import journal_stats
    mine = _journal_accounts(x, a.get("account"), "账户")
    if len(mine) > 1:
        x.bad("说是哪个账户的：" + "、".join(acc["name"] for acc in mine))
    if x.problems or not mine:
        return "review", {}, {}
    acc = mine[0]
    data = x.journal(acc["id"])
    end = x.day(a.get("to_date"), "到哪天", date.fromisoformat(data["as_of"]))
    start = x.day(a.get("from_date"), "从哪天起", calc.day(end) - timedelta(days=6) if end else None)
    if not (start and end):
        return "review", {}, {}
    if start > end:
        x.bad("从哪天起比到哪天还晚")
        return "review", {}, {}
    count = journal_stats.trade_stats(data, journal_stats.Filters(range="custom", start=start, end=end), ())["summary"]["count"]
    if not count:
        x.bad(f"{start} 到 {end} 没有已平仓的交易，没有可复盘的")
    return "review", {"account_id": acc["id"], "start": start, "end": end}, {"name": acc["name"], "count": count}


def _find_record(x: _Fill, a: dict, what: str) -> list[dict]:
    """改、删以前记的：按说的哪天、哪个账户、多少、币种、代码在账本里找（自动记的定投、期初不算）。"""
    table = RECORDS[what][0]
    on = x.day(a.get("on_date"), "哪天的", None)
    aid = x.account(a.get("account"), "账户", required=False) if a.get("account") not in (None, "", 0) else None
    amount = _number(a.get("amount"))
    cur = x.currency(a["currency"], "币种") if a.get("currency") not in (None, "") else None
    symbol = str(a.get("symbol") or "").strip().upper() or None
    if not any(v is not None for v in (on, aid, amount, symbol)):
        x.bad("说清楚是哪一条：哪天、哪个账户、多少")
        return []
    same = lambda v: amount is None or (v not in (None, "") and Decimal(str(v)) == amount)
    hits = []
    for r in x.data[table]:
        if on is not None and r["on_date"] != on:
            continue
        if table == "moves":
            if r.get("is_opening") or r.get("dca_plan_id"):
                continue
            if (aid is not None and aid not in (r["from_account"], r["to_account"])) or not (same(r["from_amount"]) or same(r["to_amount"])) \
                    or (cur and cur not in (r["from_currency"], r["to_currency"])):
                continue
        else:
            if (aid is not None and r["account_id"] != aid) or (cur and r.get("currency") != cur) or not same(r.get("amount")):
                continue
            if table == "trades" and symbol and str(r.get("symbol") or "").upper() != symbol:
                continue
        hits.append(r)
    return hits


_RECORD_FIELDS = {"moves": ("on_date", "from_account", "from_currency", "from_amount", "to_account", "to_currency", "to_amount",
                            "arrived_on", "income_name", "note"),
                  "balances": ("account_id", "on_date", "currency", "amount"),
                  "trades": ("account_id", "on_date", "side", "symbol", "quantity", "amount", "currency", "note")}


def _change_record(x: _Fill, a: dict):
    """改、删以前记的一条：只有一条对得上才填；对上好几条、一条都没有的告诉模型让它问（对上的是哪几条只给用户看，模型看不到）。"""
    what, action = a.get("what"), a.get("action")
    if what not in RECORDS or action not in ("edit", "delete"):
        x.bad("没说改还是删、改的是流水、余额还是买卖")
        return "record_edit", {}, {}
    kind = "record_edit" if action == "edit" else "record_delete"
    table, label = RECORDS[what]
    hits = _find_record(x, a, what)
    show = lambda r: {"what": what, **{k: r.get(k) for k in _RECORD_FIELDS[table]}}
    if x.problems:
        return kind, {}, {}
    if len(hits) != 1:
        # 给你看、也告诉模型：一样的一句话（对上的是哪几条只写在卡片上，模型看不到）
        x.bad(f"没找到对得上的{label}，说清楚是哪天、哪个账户、多少" if not hits
              else f"对得上 {len(hits)} 条{label}，说清楚是哪天、哪个账户、多少")
        return kind, {}, {"candidates": [show(r) for r in hits[:5]], "more": max(0, len(hits) - 5)}
    r = hits[0]
    changes = {}
    if action == "edit":
        if a.get("new_on_date"):
            changes["on_date"] = x.day(a["new_on_date"], "改成哪天", None)
        if table == "moves":
            new_amount = x.amount(a.get("new_amount"), "改成多少", required=False)
            if new_amount is not None and r["from_currency"] == r["to_currency"]:
                changes["from_amount"] = changes["to_amount"] = new_amount
            for k in ("from_amount", "to_amount"):
                v = x.amount(a.get(f"new_{k}"), "改成多少", required=False)
                if v is not None:
                    changes[k] = v
            if a.get("new_arrived_on"):
                changes["arrived_on"] = x.day(a["new_arrived_on"], "到账日期", None)
        else:
            v = x.amount(a.get("new_amount"), "改成多少", required=False)
            if v is not None:
                changes["amount"] = v
            if table == "trades":
                q = x.amount(a.get("new_quantity"), "股数", required=False)
                if q is not None:
                    changes["quantity"] = q
        if a.get("new_note") not in (None, "") and table != "balances":
            changes["note"] = x.note(a["new_note"])
        changes = {k: v for k, v in changes.items() if v is not None and str(v) != str(r.get(k))}
        if not changes:
            x.bad("没说改成什么，或者和现在的一样")
    return kind, {"table": table, "id": r["id"], "version": r["version"], "changes": changes}, {"row": show(r)}


def _accept_month(x: _Fill, a: dict):
    """认某个月现在算的账：那个月存过、现在算的和存的不一样才用得着；草稿上写差多少。"""
    from . import archive
    raw = str(a.get("month") or calc.month_key(x.today.replace(day=1) - timedelta(days=1))).strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", raw)
    if not m or not 1 <= int(m.group(2)) <= 12:
        x.bad(f"月份「{raw}」看不懂，写成 2026-09")
        return "month_accept", {}, {}
    key = f"{m.group(1)}-{int(m.group(2)):02d}"
    if x.conn is None:
        x.bad("读不到每月的存档")
        return "month_accept", {}, {}
    if not x.conn.execute("SELECT 1 FROM monthly_archive WHERE month = %s", (key,)).fetchone():
        x.bad(f"{key} 还没存档：过完的月份月末余额都更新了、或者过了下个月 10 号才存档，用不着确认")
        return "month_accept", {}, {}
    report = archive.attach(x.conn, x.monthly())
    row = next((r for r in report["months"] if r["month"] == key), None)
    if row is None:
        x.bad(f"没有 {key} 的账")
        return "month_accept", {}, {}
    diff = row.get("archive")
    if not diff:
        x.bad(f"{key} 现在算的和存的一样，不用确认")
        return "month_accept", {}, {}
    return "month_accept", {"month": key}, {"base": x.base, "net_end": diff["net_end"], "components": diff["components"],
                                            "records_total": diff["records_total"], "imported": diff["imported"]}


def _undo(x: _Fill, a: dict):
    t = x.drafts.get(_int(a.get("draft")))
    if t is None:
        x.bad(f"这个会话里没有草稿 {a.get('draft')}" if a.get("draft") not in (None, "") else "没说撤销哪一张")
        return "undo", {}, {}
    n = t["id"]
    if t["kind"] not in REPLACEABLE and t["kind"] != "dca_skip":
        x.bad(f"草稿 {n} 不是记进账本的那种，不用撤销")
    elif t["status"] == "pending":
        x.bad(f"草稿 {n} 还没保存，让用户点「放弃」就行")
    elif t["status"] == "dropped":
        x.bad(f"草稿 {n} 没存，不用撤销")
    elif t.get("undone_by"):
        x.bad(f"草稿 {n} 已经撤销了")
    elif t.get("replaced_by"):
        x.bad(f"草稿 {n} 已经改成了草稿 {t['replaced_by']}，要撤销就撤销那一张")
    return "undo", {"draft_id": n}, {"kind": t["kind"]}


# ---------- 问数：账本算好直接给用户看，不回传给模型 ----------

def _ask(x: _Fill, a: dict):
    topic = a.get("topic")
    if a.get("show_in") in calc.BASES:  # 说了以哪种货币展示：按它折
        x.base, x.convert, x._summary = a["show_in"], True, None
    elif a.get("show_in") == "default":  # 说了换算、没说成哪种：按设置页上挑的本位币
        x.convert = True
    if topic not in TOPICS:
        x.bad("没说问什么：" + "、".join(TOPICS.values()))
        return "answer", {}, {}
    out = ANSWERS[topic](x, a)
    out["converted"] = x.convert or topic in ("month", "invest")  # 每月的账、投资收益本来就是折成一种货币算的
    # 缺汇率的币种：折成本位币的数不全，卡片上写出来（和总览一样）；只算这张卡片上用到的币种
    if "missing" not in out:
        used = _currencies(out) | {x.base}
        out["missing"] = sorted(c for c in (x.summary()["missing_rates"] if x._summary else []) if c in used)
    return "answer", {"topic": topic, **out}, {"base": x.base, "at": db.now_bj().isoformat(timespec="minutes")}


def _currencies(v) -> set[str]:
    if isinstance(v, dict):
        return {x for k, x in v.items() if k.endswith("currency") and isinstance(x, str)} | \
            set().union(*(_currencies(x) for x in v.values()))
    if isinstance(v, list):
        return set().union(*(_currencies(x) for x in v))
    return set()


def _ask_loans(x: _Fill, a: dict) -> dict:
    loan = x.loan(a.get("loan")) if a.get("loan") not in (None, "", 0) else None
    rows = []
    for v in x.summary()["loans"]:
        if (loan is not None and v["id"] != loan["id"]) or (loan is None and v["settled"]):
            continue
        nxt = v["next"]
        rows.append({"loan_id": v["id"], "name": v["name"], "currency": v["currency"], "remaining": v["remaining"],
                     "principal": v["principal"], "paid_principal": calc.D(v["principal"]) - calc.D(v["remaining"]),
                     "remaining_base": v["remaining_base"], "done": v["confirmed_count"],
                     "periods": v["total_periods"],
                     "payoff_due": v["payoff_due"], "settled": v["settled"],
                     "next": {"period": nxt["period"], "due": nxt["due"], "payment": nxt["payment"]} if nxt else None})
    return {"rows": rows, "total_base": sum((r["remaining_base"] for r in rows), Decimal(0)),
            "totals": _by_currency((r["currency"], r["remaining"]) for r in rows)}


def _ask_upcoming(x: _Fill, a: dict) -> dict:
    """一段日子里要还的贷款、要扣的定投（还了、扣了的也列上，写着已经还了）；没说的是这个月。"""
    first = x.today.replace(day=1)
    start = x.day(a.get("from_date"), "从哪天起", first)
    end = x.day(a.get("to_date"), "到哪天", calc.add_months(first, 1) - timedelta(days=1))
    if not (start and end):
        return {}
    s, e = calc.day(start), calc.day(end)
    if s > e:
        x.bad("从哪天起比到哪天还晚")
        return {}
    items = []
    for v in x.summary()["loans"]:
        for p in v["schedule"]:
            if s <= p["due"] <= e:
                items.append({"kind": "loan", "name": v["name"], "due": p["due"], "currency": v["currency"],
                              "amount": p["paid"] if p["confirmed"] else p["payment"], "done": p["confirmed"]})
    cal = calc.trading_days(x.data)
    have = {(m["dca_plan_id"], m["dca_due"]): m for m in x.data["moves"] if m.get("dca_plan_id")}
    skipped = {(k["plan_id"], k["due"]) for k in x.data["dca_skips"]}
    for p in x.data["dca_plans"]:
        dues = calc.dca_dues(p, s, e, cal)
        if p["freq"] == "daily":
            # 每个交易日扣的合成一行：几天、一共多少
            dues = [d for d in dues if (p["id"], d.isoformat()) not in skipped]
            if dues:
                done = sum(1 for d in dues if d <= x.today)
                items.append({"kind": "dca_daily", "name": p["name"], "due": dues[0], "last": dues[-1], "days": len(dues),
                              "done_days": done, "currency": p["currency"], "amount": Decimal(p["amount"]) * len(dues),
                              "left": Decimal(p["amount"]) * (len(dues) - done), "done": done == len(dues)})
            continue
        for d in dues:
            mv = have.get((p["id"], d.isoformat()))
            items.append({"kind": "dca", "name": p["name"], "due": d, "currency": p["currency"],
                          "amount": Decimal(mv["from_amount"]) if mv else Decimal(p["amount"]), "done": mv is not None})
    items.sort(key=lambda r: (r["due"], r["name"]))
    conv = calc.Converter(calc.market_of(x.data), x.base)
    left = lambda r: r["left"] if r["kind"] == "dca_daily" else (Decimal(0) if r["done"] else r["amount"])
    return {"from": s, "to": e, "items": items,
            "total_base": sum((conv(r["amount"], r["currency"], x.today) for r in items), Decimal(0)),
            "left_base": sum((conv(left(r), r["currency"], x.today) for r in items), Decimal(0)),
            "totals": _by_currency((r["currency"], r["amount"]) for r in items),
            "lefts": _by_currency((r["currency"], left(r)) for r in items)}


def _ask_transit(x: _Fill, a: dict) -> dict:
    s = x.summary()
    rows = [{k: m[k] for k in ("id", "on_date", "from_account", "from_currency", "from_amount", "to_account",
                               "to_currency", "to_amount", "arrived_on", "transit_overdue")}
            for m in s["moves"] if m["in_transit"]]
    return {"rows": sorted(rows, key=lambda r: (r["on_date"], r["id"])), "total_base": s["top"]["in_transit"],
            "totals": _by_currency((r["from_currency"], Decimal(r["from_amount"])) for r in rows)}


def _ask_accounts(x: _Fill, a: dict, trend: bool = True) -> dict:
    aid = x.account(a.get("account"), "账户", required=False)
    s = x.summary()
    rows = []
    for v in s["accounts"]:
        if (aid is not None and v["id"] != aid) or (aid is None and (v["closed"] or v["folded"])):
            continue  # 归档、中转的不列（照样算进净资产），点了名才列
        cur_rows = [{"currency": r["currency"], "value": r["value"], "value_base": r["value_base"]} for r in v["rows"] if r["value"]]
        if aid is None and not cur_rows:
            continue
        rows.append({"account_id": v["id"], "name": v["name"], "method": v["method"], "updated_on": v["updated_on"],
                     "filled_on": v["filled_on"], "value_base": v["value_base"], "rows": cur_rows,
                     "tags": [account_tags.NAMES[k] for k in v["tags"] + v["auto_tags"]]})
    out = {"rows": sorted(rows, key=lambda r: -r["value_base"]) if aid is None else rows,
           "totals": _by_currency((x_["currency"], x_["value"]) for r in rows for x_ in r["rows"])}
    if aid is None:
        out["top"] = {k: s["top"][k] for k in ("net_worth", "assets", "debt", "in_transit")}
        # 飞书上画近 12 个月的净资产：总览走势里过去的（按月底）和这个月的（按今天），不要以后按计划推的；12 个点月份不重
        if trend:
            out["trend"] = [{"month": r["month"], "net": r["net"]} for r in _trend(x)[0]][-12:]
    return out


def _trend(x: _Fill) -> tuple[list[dict], str | None]:
    """总览走势里过去的（按月底）和这个月的（按今天），不要以后按计划推的。过去的从记全的那个月起，和总览页一样（12-05 改的）：
    那以前还有没开始记的账户，资产、净资产都不全。第二个是截掉了以前的月份时从哪个月起。"""
    ff = x.full_from()
    rows = [r for r in x.summary()["trend"] if r["kind"] != "future"]
    kept = [r for r in rows if r["kind"] != "past" or ff is None or r["month"] >= ff]
    return kept, (ff if len(kept) < len(rows) else None)


def _by_currency(pairs) -> dict[str, Decimal]:
    """（币种，金额）按币种加起来，人民币、美元、港币在前（不折算时一种货币一个合计）。"""
    out: dict[str, Decimal] = {}
    for cur, v in pairs:
        out[cur] = out.get(cur, Decimal(0)) + Decimal(v)
    return dict(sorted(out.items(), key=lambda kv: _currency_rank(kv[0])))


MAX_MONTHS = 24  # 几个月一起看，最多给几个月


def _month_arg(x: _Fill, v) -> str | None:
    """写成 2026-09 的月份；看不懂的记进 problems。"""
    raw = str(v).strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", raw)
    if not m or not 1 <= int(m.group(2)) <= 12:
        x.bad(f"月份「{raw}」看不懂，写成 2026-09")
        return None
    return f"{m.group(1)}-{int(m.group(2)):02d}"


def _ask_month(x: _Fill, a: dict) -> dict:
    if a.get("from_month") or a.get("to_month"):
        return _ask_months(x, a)
    key = _month_arg(x, a.get("month") or calc.month_key(x.today))
    if key is None:
        return {}
    report = x.monthly()
    months = report["months"]
    row = next((r for r in months if r["month"] == key), None)
    if row is None:
        x.bad(f"没有 {key} 的账" + (f"（从 {months[0]['month']} 开始记的）" if months else "（还没开始记）"))
        return {}
    out = {"month": key, "partial": row["partial"], "to": row["to"], "components": row["components"],
           "change": row["change"], "net_end": row["net_end"],
           "income_items": [{"name": i["name"], "base": i["base"]} for i in row["income_items"]],
           "missing": report["missing_rates"]}
    if key < report["full_from"]:
        out["note"] = _not_full(report["full_from"])
    return out


def _not_full(full_from: str) -> str:
    """记全以前的月份（monthly.full_from）：还有没记的账户，月底净资产不全。"""
    return f"{full_from} 以前还有没开始记的账户（借的钱进了没记的银行、从没记的地方转进券商这类），那以前的月底净资产（net_end）不全，别拿来比"


def _ask_months(x: _Fill, a: dict) -> dict:
    """几个月的账一个月一行（和每月页的表同一份）：净资产的涨跌、从哪来、月底净资产。没说从哪个月起的往前 6 个月。"""
    hi = _month_arg(x, a.get("to_month") or calc.month_key(x.today))
    lo = _month_arg(x, a["from_month"]) if a.get("from_month") else (
        calc.month_key(calc.add_months(date.fromisoformat(hi + "-01"), -5)) if hi else None)
    if not (lo and hi):
        return {}
    if lo > hi:
        x.bad(f"从 {lo} 比到 {hi} 还晚")
        return {}
    report = x.monthly()
    months = report["months"]
    rows = [r for r in months if lo <= r["month"] <= hi]
    if not rows:
        x.bad(f"{lo} 到 {hi} 没有账" + (f"（从 {months[0]['month']} 开始记的）" if months else "（还没开始记）"))
        return {}
    out = {"from": rows[0]["month"], "to": rows[-1]["month"],
           "rows": [{"month": r["month"], "partial": r["partial"], "change": r["change"], "components": r["components"],
                     "net_end": r["net_end"]} for r in rows[-MAX_MONTHS:]],
           "missing": report["missing_rates"]}
    if len(rows) > MAX_MONTHS:
        out["note"] = f"一次最多给 {MAX_MONTHS} 个月，给的是最后 {MAX_MONTHS} 个月"
    if rows[0]["month"] > lo:
        out["note"] = (out.get("note", "") + f"；{rows[0]['month']} 以前还没开始记").lstrip("；")
    if rows[0]["month"] < report["full_from"]:
        out["note"] = (out.get("note", "") + "；" + _not_full(report["full_from"])).lstrip("；")
    return out


def _span(x: _Fill, a: dict) -> tuple[date, date] | None:
    """交易、流水问的一段日子：没说的从这个月 1 号到今天。"""
    start = x.day(a.get("from_date"), "从哪天起", x.today.replace(day=1))
    end = x.day(a.get("to_date"), "到哪天", x.today)
    if not (start and end):
        return None
    s, e = calc.day(start), calc.day(end)
    if s > e:
        x.bad("从哪天起比到哪天还晚")
        return None
    return s, e


def _load_journal(c, account_id: int) -> dict | None:
    from .journal import store
    return store.load_journal(c, account_id)


def _ask_trades(x: _Fill, a: dict) -> dict:
    """交易日志里一段日子平掉的交易（按平仓日，和交易页的概览同一个函数）：一个能看交易日志的账户一行。
    交易日志的金额都是美元（和交易页一样）。期货账户的是净盈亏（扣了交易费用），symbol 可以是品种（MES）。"""
    from .journal import brokers, futures, journal_stats
    span = _span(x, a)
    if span is None:
        return {}
    s, e = span
    mine = [acc for acc in x.data["accounts"] if brokers.of(acc) and not (_closed(acc, x.today) and x.journal(acc["id"]) is None)]
    if a.get("account") not in (None, "", 0):
        aid = x.account(a.get("account"), "账户", required=False)
        if aid is None:
            return {}
        if not any(acc["id"] == aid for acc in mine):
            x.bad(f"{x.accounts[aid]['name']}没有交易日志")
            return {}
        mine = [acc for acc in mine if acc["id"] == aid]
    symbol = str(a.get("symbol") or "").strip().upper()[:20]
    asked = a.get("account") not in (None, "", 0)
    rows = []
    for acc in mine:
        data = x.journal(acc["id"])
        if not data or not data.get("as_of"):
            if asked:  # 没点名的不列还没导入过的账户（每次都列一行太吵）
                rows.append({"account_id": acc["id"], "name": acc["name"], "empty": True})
            continue
        if data.get("kind") == futures.KIND:
            rows.append({"account_id": acc["id"], "name": acc["name"], "empty": False, "as_of": data["as_of"],
                         **futures.period_summary(data, s.isoformat(), e.isoformat(), symbol)})
            continue
        got = journal_stats.trade_stats(data, journal_stats.Filters(range="custom", start=s.isoformat(), end=e.isoformat(),
                                                                    symbol=symbol), ())
        v = got["summary"]
        rows.append({"account_id": acc["id"], "name": acc["name"], "empty": False, "as_of": data["as_of"],
                     **{k: v.get(k) for k in ("count", "wins", "losses", "net", "win_rate", "payoff", "profit_factor", "fees",
                                              "largest_win", "largest_loss")},
                     "open": len(got["open_ids"]), "days": [{"day": d["day"], "pnl": d["pnl"]} for d in got["days"]]})
    if not rows:
        x.bad("还没有导入过交易记录：在「设置」页签导入券商的导出" if mine else "还没有能看交易日志的账户")
        return {}
    return {"from": s, "to": e, "symbol": symbol or None, "rows": rows, "missing": []}


def _ask_invest(x: _Fill, a: dict) -> dict:
    """投资收益（和总览的今年投资收益率同一个函数）：今年、近 12 个月、全部，各一行；基准是交易日志里比的那个（SPY）。"""
    from . import invest
    period = a.get("period")
    if period not in (None, "") and period not in invest.PERIODS:
        x.bad(f"看不懂问的是哪一段：{period}")
        return {}
    report = invest.build(x.data, x.today, x.base, x.monthly())
    rows = []
    for key in [period] if period else list(invest.PERIODS):
        p = report["periods"][key]
        last = p["series"][-1] if p["series"] else None
        rows.append({"key": key, "label": p["label"], "gain": p["gain"], "return_pct": p["return_pct"],
                     "max_drawdown": p["max_drawdown"], "bench_max_drawdown": p["bench_max_drawdown"],
                     "bench_return_pct": (last["bench"] - 1) * 100 if last and last.get("bench") is not None else None,
                     "by_account": p.get("by_account"), "by_class": p.get("by_class")})  # 看数时按账户、按类别拆；卡片不用
    # 飞书上画收益率和基准两条线：画最后一行那段（没说哪段的是「全部」），按月，从这段开始时的 1 起
    shown = report["periods"][rows[-1]["key"]]["series"] if rows else []
    series = [{"month": s["month"], "ret": (s["index"] - 1) * 100,
               "bench": (s["bench"] - 1) * 100 if s.get("bench") is not None else None} for s in shown]
    return {"rows": rows, "bench": report["bench"], "series": series, "missing": report["missing_rates"]}


def _ask_moves(x: _Fill, a: dict) -> dict:
    """一段日子的流水（新的在前），能只看某个账户、某一种；不说的不列定投、期初。"""
    span = _span(x, a)
    kind = a.get("kind") or None
    if kind is not None and kind not in MOVE_TOPICS:
        x.bad(f"看不懂要哪一种流水：{kind}")
        return {}
    aid = x.account(a.get("account"), "账户", required=False) if a.get("account") not in (None, "", 0) else None
    if span is None or x.problems:
        return {}
    s, e = span
    rows = []
    for m in x.summary()["moves"]:
        k = "income" if m["kind"] == "deposit" and m.get("income_name") else m["kind"]
        if not (s <= calc.day(m["on_date"]) <= e) or k in ("opening", "invalid") or (k == "dca" and kind != "dca"):
            continue
        if (kind and k != kind) or (aid is not None and aid not in (m["from_account"], m["to_account"])):
            continue
        rows.append({"id": m["id"], "on_date": m["on_date"], "kind": k, "with_fx": m["with_fx"], "income_name": m.get("income_name"),
                     **{f: m[f] for f in ("from_account", "from_currency", "from_amount", "to_account", "to_currency", "to_amount")},
                     "in_transit": m["in_transit"]})
    return {"from": s, "to": e, "kind": kind, "account": aid, "rows": rows[:MOVES_SHOWN], "more": max(0, len(rows) - MOVES_SHOWN),
            "missing": []}


RATE_DAYS = 92  # 飞书上画汇率近 3 个月的折线


def _ask_rates(x: _Fill, a: dict) -> dict:
    """汇率：那天（没说是今天）1 美元、1 港币（或者问的那种）合多少人民币，中国外汇交易中心的；那天没有的用之前最近的。"""
    on = x.day(a.get("on_date"), "哪天", x.today)
    wanted = [x.currency(a["currency"], "货币")] if a.get("currency") not in (None, "") else ["USD", "HKD"]
    if on is None or None in wanted:
        return {}
    if wanted == ["CNY"]:
        x.bad("问的是人民币自己，问别的货币合多少人民币")
        return {}
    market = calc.market_of(x.data)
    rows = []
    for cur in wanted:
        info = market.rate_info(cur, calc.day(on))
        since = calc.day(on) - timedelta(days=RATE_DAYS)
        rows.append({"currency": cur, "rate": info["rate"] if info else None, "date": info["date"] if info else None,
                     "source": info["source"] if info else None,
                     "history": [{"date": h["date"], "rate": h["rate"]} for h in market.history(cur)
                                 if since <= calc.day(h["date"]) <= calc.day(on)]})
    return {"on_date": on, "rows": rows, "missing": []}  # 没取到的那种 rate 是 None，卡片上写「还没取到」


ANSWERS = {"loans": _ask_loans, "upcoming": _ask_upcoming, "transit": _ask_transit, "accounts": _ask_accounts,
           "month": _ask_month, "trades": _ask_trades, "invest": _ask_invest, "moves": _ask_moves, "rates": _ask_rates}


# ---------- 看数（agent 的工具）：账本算好的数回给模型，模型看了再说、自己用 show 排卡片 ----------
# 一块数一个工具，默认给概要，点了名（账户、贷款、月份、日期）才给明细；和页面同一套函数算，模型不碰库表、不自己算余额。
# 以前的 ask_ledger（问数的 9 类、代码写好的卡片）不再给模型用：_ask 和 feishu_card.answer、Chat.tsx 的 AnswerCard
# 留着画以前存下的那些；上面 _ask_ 开头的几个算数的函数这里照用。

DETAIL_ROWS = 20  # 点名一个账户时，最近的流水、填过的余额各给几条
TREND_MONTHS = 24  # 总览给近几个月的净资产


def _look_overview(x: _Fill, a: dict) -> dict:
    """总览最上面那些（和总览页同一份）：净资产、资产、负债、在路上的，提醒，这个月要还要扣的，各币种、各地区，
    资产构成和多快能用上，每月要付多少、现金够付几个月；
    近两年每月底的净资产（不要以后按计划推的；从记全的那个月起，那以前的不给，note 里写）。
    总盈亏（12-05 加的）：账户页各账户赚亏的合计，拆成投资和汇率；投进去、拿回来的合计不给（账户之间转的两边都算，不是一共投了多少），
    没有一个账户有赚亏的不给，和总览页一样。"""
    s = x.summary()
    keys = ("top", "alerts", "this_month", "by_currency", "by_region", "cash", "monthly_out", "fees_year", "rates_now")
    out = {k: s.get(k) for k in keys}
    out["assets"] = {k: s["assets"][k] for k in ("by_class", "liquidity", "transit")}
    if s["gains"]["rows"]:
        t = s["gains"]["total"]
        out["total_gain"] = {"gain": t["gain"], "investment_gain": t["investment_gain"], "fx_gain": t["fx_gain"],
                             "note": "fx_gain 只算投进账户的外币按换汇成本折的差，和 top.fx_unrealized（手里全部外币）不是一回事"}
    rows, ff = _trend(x)
    out["trend"] = [{"month": r["month"], "assets": r["assets"], "debt": r["debt"], "net": r["net"]} for r in rows][-TREND_MONTHS:]
    if ff:
        out["note"] = f"trend 从 {ff} 起：那以前还有没开始记的账户（借的钱进了没记的银行、从没记的地方转进券商这类），资产、净资产都不全，没给"
    return out


def _look_accounts(x: _Fill, a: dict) -> dict:
    """各账户现在有多少（和问数的账户那份一样）；点名一个账户的再给它的持仓、填过的余额、最近的流水（新的在前）。"""
    out = _ask_accounts(x, a, trend=False)  # 净资产的走势在总览里
    if a.get("account") not in (None, "", 0) and not x.problems:
        aid = _int(a["account"])
        v = next((r for r in x.summary()["accounts"] if r["id"] == aid), None)
        if v is not None:
            out["detail"] = {"positions": v.get("positions") or [], "missing_prices": v.get("missing_prices") or [],
                             "balances": (v.get("balances") or [])[:DETAIL_ROWS],
                             "recent": (v.get("flow_events") or [])[:DETAIL_ROWS]}
    return out


def _look_holdings(x: _Fill, a: dict) -> dict:
    """持仓：同一只跨账户合起来，期权挂在标的下面；只看某个账户的只算那个账户。
    券商的现金、基金、理财这些不是一只只的，列在 balances（银行的现金不算投资，不列）。"""
    from . import invest
    aid = x.account(a.get("account"), "账户", required=False)
    if x.problems:
        return {}
    h = invest.holdings(x.data, x.today, x.base, account_id=aid, states=x.states())
    keys = ("key", "name", "class", "currency", "quantity", "value", "value_base", "cost", "gain", "share", "accounts", "options")
    return {"rows": [{k: r.get(k) for k in keys} for r in h["rows"]], "balances": h["balances"],
            "total_base": h["total"], "top1_share": h["top1"], "top5_share": h["top5"]}


def _look_loans(x: _Fill, a: dict) -> dict:
    """每笔还欠多少、下一期（和问数的贷款那份一样）；点名一笔的再给每期的还款计划。"""
    out = _ask_loans(x, a)
    if a.get("loan") not in (None, "", 0) and not x.problems:
        lid = _int(a["loan"])
        v = next((r for r in x.summary()["loans"] if r["id"] == lid), None)
        if v is not None:
            out["schedule"] = v.get("schedule") or []
    return out


def _look_plans(x: _Fill, a: dict) -> dict:
    """定投计划（和总览上的一样）：买什么、每期多少、多久扣一次、从哪扣、下次哪天、停了没有。"""
    keys = ("id", "name", "symbol", "account_id", "from_account", "amount", "currency", "freq", "day", "start_on", "end_on",
            "paused_on", "active", "monthly_amount", "done_count", "next_due", "note")
    return {"plans": [{k: p.get(k) for k in keys} for p in x.summary()["dca_plans"]]}


# 工具名 → （算的函数，叫什么）；名字写在对话历史里（「看过持仓的数」）
LOOKS = {"get_overview": (_look_overview, "总览"), "get_accounts": (_look_accounts, "账户"),
         "get_holdings": (_look_holdings, "持仓"), "get_loans": (_look_loans, "贷款"), "get_plans": (_look_plans, "定投计划"),
         "get_upcoming": (_ask_upcoming, "待还款和待扣款"), "get_transit": (_ask_transit, "在途汇款"),
         "get_moves": (_ask_moves, "流水"), "get_month": (_ask_month, "月度账目"), "get_invest": (_ask_invest, "投资盈亏"),
         "get_trades": (_ask_trades, "交易"), "get_rates": (_ask_rates, "汇率")}


def _look(name: str) -> Callable[[_Fill, dict], tuple]:
    def run(x: _Fill, a: dict):
        if a.get("base") in calc.BASES:  # 折成哪种货币算（结果里 *_base 的数）
            x.base, x._summary = a["base"], None
        data = LOOKS[name][0](x, a)
        if x.problems:
            return "look", {"what": name, "name": LOOKS[name][1], "args": a}, {"base": x.base}
        if "missing" not in data:  # 缺汇率的币种：折成 base 的数不全
            used = _currencies(data) | {x.base}
            data["missing"] = sorted(c for c in (x.summary()["missing_rates"] if x._summary else []) if c in used)
        return "look", {"what": name, "name": LOOKS[name][1], "args": a, "data": calc.plain(data)}, \
            {"base": x.base, "at": db.now_bj().isoformat(timespec="minutes")}
    return run


# ---------- 模型排的卡片（show） ----------

SHOW_UNITS = [*calc.CURRENCY_NAMES, "%", "股", ""]
SHOW_TYPES = ("text", "table", "bar", "column", "line", "progress")
MAX_BLOCKS, MAX_COLUMNS, MAX_ROWS, MAX_ITEMS, MAX_SERIES, MAX_POINTS = 8, 6, 50, 30, 4, 60


def _show(x: _Fill, a: dict):
    """模型排的卡片：一段话、表、横条、柱子（一组或者几组）、折线、进度条。数统一写成 {"value": "12000.5", "unit": "CNY"}（字是 {"text": …}），
    页面和飞书照单位写；每个数在这一句看过的账本数里找不找得到，_converse 里对（_check_card），对不上的标「模型算的」。"""
    raw = a.get("blocks")
    if not isinstance(raw, list) or not raw:
        x.bad("没有要给用户看的：blocks 里放一段话、一张表或者一张图")
        return "card", {}, {}
    if len(raw) > MAX_BLOCKS:
        x.bad(f"一张卡片最多 {MAX_BLOCKS} 块，挑问到的放")
    blocks = [b for b in (_block(x, b, k) for k, b in enumerate(raw[:MAX_BLOCKS], 1)) if b]
    title = a.get("title").strip()[:40] if isinstance(a.get("title"), str) else ""
    return "card", {"title": title, "blocks": blocks}, {"base": x.base, "at": db.now_bj().isoformat(timespec="minutes")}


def _block(x: _Fill, b, k: int) -> dict | None:
    if not isinstance(b, dict) or b.get("type") not in SHOW_TYPES:
        x.bad(f"第 {k} 块：type 只能是 {'、'.join(SHOW_TYPES)}")
        return None
    kind, title = b["type"], b.get("title").strip()[:40] if isinstance(b.get("title"), str) else ""
    unit = _unit(x, b.get("unit"), k)
    if kind == "text":
        text = b.get("text").strip() if isinstance(b.get("text"), str) else ""
        if not text:
            x.bad(f"第 {k} 块：一段话没写字")
            return None
        return {"type": "text", "text": text}
    if kind == "table":
        cols, rows = b.get("columns"), b.get("rows")
        if not (isinstance(cols, list) and 1 <= len(cols) <= MAX_COLUMNS and all(isinstance(c, str) for c in cols)):
            x.bad(f"第 {k} 块的表：columns 写 1 到 {MAX_COLUMNS} 个列名")
            return None
        if not (isinstance(rows, list) and rows and all(isinstance(r, list) and len(r) == len(cols) for r in rows)):
            x.bad(f"第 {k} 块的表：rows 每一行要和列名一样多格")
            return None
        if len(rows) > MAX_ROWS:
            x.bad(f"第 {k} 块的表最多 {MAX_ROWS} 行")
        return {"type": "table", "title": title, "columns": [c.strip()[:20] for c in cols],
                "rows": [[_cell(x, v, k) for v in r] for r in rows[:MAX_ROWS]]}
    if kind == "column" and b.get("series") is not None and b.get("items") is None:
        got = _series(x, b, unit, k, "柱子")
        return {"type": "column", "title": title, "unit": unit, "stack": b.get("stack") is True, "series": got} if got else None
    if kind == "progress":
        items = b.get("items")
        if not (isinstance(items, list) and items and all(isinstance(i, dict) for i in items)):
            x.bad(f"第 {k} 块的进度条：items 写 [{{label, value, total}}]")
            return None
        if len(items) > MAX_ITEMS:
            x.bad(f"第 {k} 块的进度条最多 {MAX_ITEMS} 条")
        out = []
        for i in items[:MAX_ITEMS]:
            u = _unit(x, i.get("unit"), k) or unit
            done, total = _value(x, i.get("value"), u, k), _value(x, i.get("total"), u, k)
            if total["value"] is not None and Decimal(total["value"]) <= 0:
                x.bad(f"第 {k} 块的进度条：total 要大于 0")
            out.append({"label": str(i.get("label") or "")[:20], "value": done, "total": total})
        return {"type": "progress", "title": title, "unit": unit, "items": out}
    if kind in ("bar", "column"):
        items = b.get("items")
        if not (isinstance(items, list) and items and all(isinstance(i, dict) for i in items)):
            x.bad(f"第 {k} 块的图：items 写 [{{label, value}}]")
            return None
        if len(items) > MAX_ITEMS:
            x.bad(f"第 {k} 块的图最多 {MAX_ITEMS} 条")
        out = [{"label": str(i.get("label") or "")[:20], "value": _value(x, i.get("value"), _unit(x, i.get("unit"), k) or unit, k)}
               for i in items[:MAX_ITEMS]]
        return {"type": kind, "title": title, "unit": unit, "items": out}
    got = _series(x, b, unit, k, "折线")
    return {"type": "line", "title": title, "unit": unit, "series": got} if got else None


def _series(x: _Fill, b: dict, unit: str, k: int, what: str) -> list[dict] | None:
    """折线、几组柱子的 series：[{name, points: [{x, y}]}]。"""
    series = b.get("series")
    if not (isinstance(series, list) and 1 <= len(series) <= MAX_SERIES and all(isinstance(s, dict) for s in series)
            and all(isinstance(s.get("points"), list) and s["points"] for s in series)):
        x.bad(f"第 {k} 块的{what}：series 写 1 到 {MAX_SERIES} 条 [{{name, points: [{{x, y}}]}}]")
        return None
    out = []
    for s in series:
        if len(s["points"]) > MAX_POINTS:
            x.bad(f"第 {k} 块的{what}一条最多 {MAX_POINTS} 个点")
        pts = [{"x": str(p.get("x") or "")[:12], "y": _value(x, p.get("y"), unit, k)}
               for p in s["points"][:MAX_POINTS] if isinstance(p, dict)]
        out.append({"name": str(s.get("name") or "")[:20], "points": pts})
    return out


def _unit(x: _Fill, v, k: int) -> str:
    v = v.strip() if isinstance(v, str) else ""
    v = v.upper() if v.upper() in calc.CURRENCY_NAMES else v
    if v not in SHOW_UNITS:
        x.bad(f"第 {k} 块：单位只能是币种（{'、'.join(calc.CURRENCY_NAMES)}）、%、股，或者空着")
        return ""
    return v


def _value(x: _Fill, v, unit: str, k: int) -> dict:
    n = _number(v) if not isinstance(v, bool) else None
    if n is None:
        x.bad(f"第 {k} 块里有个数看不懂：{v}")
    return {"value": _plain_number(n) if n is not None else None, "unit": unit}


def _cell(x: _Fill, v, k: int) -> dict:
    """表里的一格：字原样；数（或者 {value, unit}）照单位写。"""
    if isinstance(v, str):
        return {"text": v.strip()[:40]}
    if isinstance(v, dict):
        return _value(x, v.get("value"), _unit(x, v.get("unit"), k), k)
    if v is None:
        return {"text": ""}
    return _value(x, v, "", k)


def _numbers(v, out: set[Decimal]) -> set[Decimal]:
    """账本给模型看的数里所有的数（字写的数也算：金额按字符串存）。"""
    if isinstance(v, dict):
        for y in v.values():
            _numbers(y, out)
    elif isinstance(v, list):
        for y in v:
            _numbers(y, out)
    elif isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
        try:
            n = Decimal(str(v))
        except InvalidOperation:
            return out
        if n.is_finite():
            out.add(n)
    elif isinstance(v, str):
        try:
            n = Decimal(v)
        except InvalidOperation:
            return out
        if n.is_finite():
            out.add(n)
    return out


def _check_card(card: dict, seen: set[Decimal]) -> int:
    """卡片上的每个数在看过的账本数里找不找得到：一模一样，或者按模型写的位数四舍五入以后一样（写 68258 对得上 68258.26）。
    找得到的 ok 是 true，找不到的（多半是模型自己算的合计、差）是 false，页面和飞书上标「模型算的」。返回找不到的有几个。"""
    rounded: dict[int, set[Decimal]] = {}
    missed = 0
    for cell in _number_cells(card):
        if cell.get("value") is None:
            continue
        n = Decimal(cell["value"])
        exp = n.as_tuple().exponent
        places = -exp if isinstance(exp, int) and exp < 0 else 0
        if places not in rounded:
            q = Decimal(1).scaleb(-places)
            rounded[places] = set()
            for s in seen:
                try:
                    rounded[places].add(s.quantize(q, rounding=ROUND_HALF_UP))
                except InvalidOperation:
                    continue
        cell["ok"] = n in seen or n in rounded[places]
        missed += not cell["ok"]
    return missed


def _number_cells(card: dict) -> list[dict]:
    out = []
    for b in card.get("blocks") or []:
        if b["type"] == "table":
            out += [c for r in b["rows"] for c in r if "value" in c]
        elif b["type"] == "progress":
            out += [v for i in b["items"] for v in (i["value"], i["total"])]
        elif b.get("series") is not None:  # 折线、几组的柱子
            out += [p["y"] for s in b["series"] for p in s["points"]]
        elif b["type"] in ("bar", "column"):
            out += [i["value"] for i in b["items"]]
    return out

BUILDERS = {"record_move": _move, "record_income": _income, "fill_balances": _balances, "pay_loan": _pay_loan,
            "prepay_loan": _prepay, "confirm_dca": _dca, "skip_dca": _dca_skip, "set_positions": _positions,
            "record_trade": _trade, "mark_arrived": _arrive, "change_dca": _dca_change, "close_account": _close,
            "add_account": _new_account, "edit_account": _edit_account, "add_loan": _new_loan, "add_dca_plan": _new_plan,
            "write_diary": _diary, "note_trade": _trade_note, "ai_review": _review, "change_record": _change_record,
            "accept_month": _accept_month,
            "undo_saved": _undo, "ask_ledger": _ask, "show": _show, **{name: _look(name) for name in LOOKS}}
# 能带 replaces 改刚才那张的；草稿的哪几种是记进账本、能改能撤销的
CAN_REPLACE = set(BUILDERS) - {"skip_dca", "undo_saved", "ask_ledger", "show", "write_diary", "note_trade", "ai_review",
                                "change_record", "accept_month", *LOOKS}
REPLACEABLE = {"move", "income", "balances", "pay_loan", "pay_through", "prepay", "dca", "positions", "trade", "arrive", "dca_change",
               "close_account", "account_new", "account_edit", "loan_new", "plan_new", "diary", "trade_note", "record_edit",
               "record_delete"}
NO_SAVE = {"answer", "look", "card"}  # 不用存的：看过的数、模型排的卡片、以前的问数卡片


def counts(d: dict) -> bool:
    """存过、后来没撤销也没改掉的（账本里有它记的）。"""
    return d["status"] == "saved" and not d.get("replaced_by") and not d.get("undone_by")


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _without(data: dict, t: dict) -> dict:
    """账本里去掉一张存过的草稿记的那几条（加的拿掉，改过、删掉的按改之前的样子放回来），改刚才那张时照这个查。"""
    out = dict(data)
    for r in reversed(t.get("saved") or []):
        table = r.get("table")
        if table not in db.COLUMNS:
            continue
        rows = [row for row in out[table] if row["id"] != r.get("id")]
        if r.get("op") in ("update", "delete") and r.get("before"):
            rows = sorted([*rows, r["before"]], key=lambda row: row["id"])
        out[table] = rows
    return out


def build(data: dict, today: date, call: dict, check: Check, said: str = "", drafts: dict | None = None,
          base: str = "CNY", journal: Callable[[int], dict | None] | None = None, convert: bool = True, conn=None) -> dict:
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
    args = args if isinstance(args, dict) else {}
    x = _Fill(data, today, check, said, drafts, base, journal, convert, conn)
    replaces = args.pop("replaces", None) if name in CAN_REPLACE else None
    if replaces not in (None, "", 0):
        x.replacing(replaces)
    kind, payload, info = fn(x, args)
    if x.target is not None:
        payload = {**payload, "replaces": x.target["id"]}
    return {"kind": kind, "payload": payload, "info": info, "problems": x.problems}


# ---------- 说一句 ----------

def reply(c, chat_id: int | None, text: str, ask: Ask, check: Check, today: date | None = None,
          base: str = "CNY", model: str | None = None, convert: bool = True, progress: Progress | None = None) -> dict:
    """说一句：连同这个会话以前的话发给模型，模型回一句话或者填几张草稿，都存进这个会话（没有会话就新开一个）。
    问了账本里的数的，把算好的数回给模型，它看了再说（_converse）。
    模型那边出了岔子（LLMError）什么都不存，页面上那句话还在输入框里，再发一次就行。base 是页面上的本位币（问数折算用）。
    model：新开的对话发第一句以前在输入框里换过的模型，记在这个对话上（没换过的空着，用默认模型）。
    convert：问数时折不折成 base（页面上折；飞书上不折，按原来的币种列，说了「以人民币展示」才折）。
    progress：每次问模型以前告诉它问到哪了（飞书上那张「在想」的卡片，_converse 里调）。"""
    text = text.strip()
    if not text:
        raise db.Refused("先说一句")
    if _CARD.search(text):
        raise db.Refused("这句话里有一串像完整卡号、账号或身份证号的数字，不发出去也不存；账户只说名称或者后四位")
    today = today or calc.today_bj()
    if chat_id is not None and get_chat_row(c, chat_id) is None:
        raise db.NotFound(f"没有编号 {chat_id} 的对话")
    if chat_id is None and model:
        _check_model(c, model)
    data = db.load_all(c)
    msgs = [{"role": "system", "content": RULES + "\n\n" + context(data, today)}]
    if chat_id is not None:
        msgs += history(c, chat_id)
    msgs.append({"role": "user", "content": text})
    mine = chat_drafts(c, chat_id) if chat_id is not None else {}
    content, calls, drafts = _converse(
        msgs, ask, lambda call: build(data, today, call, check, said=text, drafts=mine, base=base,
                                      journal=lambda account_id: _load_journal(c, account_id), convert=convert, conn=c),
        progress)

    now = db.now_bj().isoformat(timespec="seconds")
    with c.transaction():
        if chat_id is None:
            chat_id = c.execute("INSERT INTO chats (title, model, created_at, updated_at) VALUES (%s, %s, %s, %s) RETURNING id",
                                (_title(text), model, now, now)).fetchone()[0]
        else:
            c.execute("UPDATE chats SET updated_at = %s WHERE id = %s", (now, chat_id))
        ids = [c.execute("INSERT INTO chat_messages (chat_id, role, content, tool_calls, at) VALUES (%s, 'user', %s, NULL, %s) RETURNING id",
                         (chat_id, text, now)).fetchone()[0]]
        ids.append(c.execute("INSERT INTO chat_messages (chat_id, role, content, tool_calls, at) VALUES (%s, 'assistant', %s, %s, %s) RETURNING id",
                             (chat_id, content, _dumps(calls) if calls else None, now)).fetchone()[0])
        for call, d in zip(calls, drafts):
            c.execute("INSERT INTO chat_drafts (message_id, call_id, kind, data, at) VALUES (%s, %s, %s, %s, %s)",
                      (ids[1], call["id"], d["kind"],
                       _dumps({"payload": d["payload"], "info": d["info"], "problems": d["problems"]}), now))
    msgs_out = {m["id"]: m for m in get_chat(c, chat_id)["messages"]}
    return {"chat": get_chat_row(c, chat_id), "messages": [msgs_out[i] for i in ids]}


def _converse(msgs: list[dict], ask: Ask, make: Callable[[dict], dict], progress: Progress | None = None):
    """问模型，一句话最多问 STEPS 次：
    - 看了数（get_ 开头的）的，把账本算好的数回给它，看了再说、再看，或者用 show 排卡片；
    - 填的对不上（没有这个账户、缺了金额）的，把问题告诉它，让它改或者问用户，最多 RETRIES 次；
    - 只填了草稿、都没问题的不再问：草稿给用户看，等用户点「存」。
    填对了的、算好的先留着，后面只让它改填错的、接着查。make 把模型调的一次工具整理成草稿。返回（最后说的话、工具调用、草稿）。
    progress：每次问模型以前调一下，写上一轮做了什么（看了哪几块数、哪里没填对）、这会儿在做什么。"""
    kept: list[tuple[dict, dict]] = []
    retries = 0
    done, doing = None, "在想"
    for step in range(STEPS):
        if progress:
            progress(done, doing)
        m = ask(msgs, TOOLS)
        content = (m.get("content") or "").strip()
        used = {call["id"] for call, _ in kept}
        calls = []
        for i, call in enumerate(m.get("tool_calls") or []):
            calls.append(_clean_call(call, f"call_{step}_{i}", used))
            used.add(calls[-1]["id"])
        if not content and not calls and not kept:
            raise LLMError("模型什么都没回，再发一次试试")
        seen = {_same(call) for call, _ in kept}
        # 和前面填好的、问过的一模一样的（模型又调了一遍）不再算一张
        built = [(call, None if _same(call) in seen else make(call)) for call in calls]
        fresh = [(call, d) for call, d in built if d is not None]
        bad = any(d["problems"] for _, d in fresh)
        looked = any(d["kind"] == "look" and not d["problems"] for _, d in fresh)
        seen_numbers: set[Decimal] = set()
        for _, d in kept + fresh:
            if d["kind"] == "look":
                _numbers(d["payload"].get("data"), seen_numbers)
        for _, d in fresh:
            if d["kind"] == "card" and not d["problems"]:
                _check_card(d["payload"], seen_numbers)
        if not (looked or (bad and retries < RETRIES)) or step == STEPS - 1:
            got = kept + fresh
            return content, [call for call, _ in got], [d for _, d in got]
        retries += bad
        msgs.append({"role": "assistant", "content": content, "tool_calls": calls})
        for call, d in built:
            msgs.append({"role": "tool", "tool_call_id": call["id"], "content": _tool_note(d)})
        kept += [(call, d) for call, d in fresh if not d["problems"]]
        done, doing = _did(fresh), "在改没填对的" if bad and not looked else "在想"
    raise AssertionError("走不到这里")


def _did(fresh: list[tuple[dict, dict]]) -> str | None:
    """这一轮做了什么（飞书上「在想」的卡片写一行）：看了哪几块数，有没有没填对的。"""
    names = list(dict.fromkeys(d["payload"]["name"] for _, d in fresh if d["kind"] == "look" and not d["problems"]))
    parts = [f"看了{'、'.join(names)}"] if names else []
    if any(d["problems"] for _, d in fresh):
        parts.append("有没填对的")
    return "，".join(parts) or None


def _tool_note(d: dict | None) -> str:
    """这一句里调的一次工具怎么样了，回给模型：问数的带上算好的数，填错的写为什么。"""
    if d is None:
        return "这张前面已经填好了、问过了，不用再调"
    if d["problems"]:
        head = "没看成：" if d["kind"] in ("look", "answer") else "卡片没画成：" if d["kind"] == "card" else "没填成："
        return head + "；".join(d["problems"]) + "。改了再调一次，或者问用户"
    if d["kind"] == "look":
        return "账本算好的数（用户看不到，给你回答用）：" + _dumps({**d["payload"]["data"], "base": d["info"].get("base")})
    if d["kind"] == "card":
        missed = sum(1 for c in _number_cells(d["payload"]) if c.get("ok") is False)
        return "卡片给用户看了" + (f"；有 {missed} 个数在这一句看过的账本数里找不到，卡片上标成了「模型算的」" if missed else "")
    if d["kind"] == "answer":
        return "给用户看了一张问数卡片（账本算的）"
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
    """这个会话最近的话，按模型认的格式：调过的工具后面跟一条它的结果（草稿现在存了没有、看过哪块数、给用户看的卡片），
    模型那一轮说的话放在结果后面（看了数才说的）。看过的数不再带上：要用的再看一次（数可能变了，也省得每句都带一大串）。"""
    rows = db.rows(c, "SELECT * FROM (SELECT * FROM chat_messages WHERE chat_id = %s ORDER BY id DESC LIMIT %s) ORDER BY id",
                   (chat_id, HISTORY))
    while rows and rows[0]["role"] != "user":
        rows.pop(0)
    drafts = {(d["message_id"], d["call_id"]): d for d in
              db.rows(c, "SELECT d.* FROM chat_drafts d JOIN chat_messages m ON m.id = d.message_id WHERE m.chat_id = %s ORDER BY d.id", (chat_id,))}
    out = []
    for m in rows:
        calls = json.loads(m["tool_calls"]) if m["tool_calls"] else []
        if m["role"] == "user" or not calls:
            out.append({"role": m["role"], "content": m["content"]})
            continue
        out.append({"role": "assistant", "content": "", "tool_calls": calls})
        for call in calls:
            d = drafts.get((m["id"], call["id"]))
            out.append({"role": "tool", "tool_call_id": call["id"], "content": _status_for_model(d)})
        if m["content"]:
            out.append({"role": "assistant", "content": m["content"]})
    return out


def _status_for_model(d: dict | None) -> str:
    """一张草稿后来怎么样了，前面写上编号（用户说「刚才那笔不对」「撤销刚才那笔」时，模型照编号改、撤销）。
    看数的只写看过哪块；模型排的卡片带上卡片上写的（用户看到的），「那港币的呢」这种接着问的照它说。"""
    if d is None:
        return "这张没留下来"
    data = json.loads(d["data"])
    head = f"草稿 {d['id']}："
    if d["kind"] in ("look", "answer", "card") and data.get("problems"):
        return head + "没成：" + "；".join(data["problems"])
    if d["kind"] == "look":
        what = LOOKS.get(data["payload"].get("what"), (None, "账本"))[1]
        return head + f"看过{what}的数（{(data.get('info') or {}).get('at', '')} 那一刻的；要用的再看一次）"
    if d["kind"] == "card":
        return head + "给用户看了一张卡片：" + _dumps(data["payload"])[:3000]
    if d["kind"] == "answer":
        return head + "给用户看了一张问数卡片（账本算的）"
    if d["status"] == "saved":
        if data.get("undone_by"):
            return head + f"存过，后来撤销了（草稿 {data['undone_by']}）"
        if data.get("replaced_by"):
            return head + f"存过，后来改成了草稿 {data['replaced_by']}"
        if d["kind"] == "undo":
            return head + f"用户点了「撤销」，草稿 {data['payload'].get('draft_id')} 记进账本的已经撤掉了"
        if data.get("final"):
            return head + "用户改了以后点了「保存」，记进账本的是：" + _dumps(data["final"])
        return head + "用户点了「保存」，已经记进账本"
    if d["status"] == "dropped":
        if data.get("replaced_by"):
            return head + f"没存，换成了草稿 {data['replaced_by']}"
        return head + "用户点了「放弃」，没记"
    if data.get("problems"):
        return head + "没填成：" + "；".join(data["problems"])
    return head + "做成草稿给用户看了，用户还没点「保存」"


# ---------- 会话、草稿 ----------

def list_chats(c) -> list[dict]:
    return db.rows(c, "SELECT * FROM chats ORDER BY updated_at DESC, id DESC")


def get_chat_row(c, chat_id: int) -> dict | None:
    rows = db.rows(c, "SELECT * FROM chats WHERE id = %s", (chat_id,))
    return rows[0] if rows else None


def get_chat(c, chat_id: int) -> dict:
    chat = get_chat_row(c, chat_id)
    if chat is None:
        raise db.NotFound(f"没有编号 {chat_id} 的对话")
    msgs = db.rows(c, "SELECT id, role, content, at FROM chat_messages WHERE chat_id = %s ORDER BY id", (chat_id,))
    drafts = db.rows(c, "SELECT d.* FROM chat_drafts d JOIN chat_messages m ON m.id = d.message_id "
                        "WHERE m.chat_id = %s ORDER BY d.id", (chat_id,))
    for m in msgs:
        m["drafts"] = [draft_out(d) for d in drafts if d["message_id"] == m["id"]]
    return {**chat, "messages": msgs}


def rename_chat(c, chat_id: int, title: str) -> dict:
    title = title.strip()
    if not title:
        raise db.Refused("名字不能空着")
    with c.transaction():
        if c.execute("UPDATE chats SET title = %s WHERE id = %s", (title[:60], chat_id)).rowcount == 0:
            raise db.NotFound(f"没有编号 {chat_id} 的对话")
    return get_chat_row(c, chat_id)


def delete_chat(c, chat_id: int) -> None:
    with c.transaction():
        if c.execute("DELETE FROM chats WHERE id = %s", (chat_id,)).rowcount == 0:
            raise db.NotFound(f"没有编号 {chat_id} 的对话")


def get_draft(c, draft_id: int) -> dict:
    rows = db.rows(c, "SELECT * FROM chat_drafts WHERE id = %s", (draft_id,))
    if not rows:
        raise db.NotFound(f"没有编号 {draft_id} 的草稿")
    return draft_out(rows[0])


def mark_draft(c, draft_id: int, status: str, final: dict | None = None, saved: list[dict] | None = None) -> dict:
    """存了（saved 是记进了哪张表的哪几条；final 是页面上改过的）、不要了。"""
    row = db.rows(c, "SELECT * FROM chat_drafts WHERE id = %s", (draft_id,))[0]
    data = json.loads(row["data"])
    if final is not None:
        data["final"] = final
    with c.transaction():
        c.execute("UPDATE chat_drafts SET status = %s, data = %s, saved = %s WHERE id = %s",
                  (status, _dumps(data), _dumps(saved) if saved is not None else None, draft_id))
    return get_draft(c, draft_id)


def draft_out(d: dict) -> dict:
    data = json.loads(d["data"])
    return {"id": d["id"], "kind": d["kind"], "status": d["status"], "payload": data.get("final") or data["payload"],
            "info": data.get("info") or {}, "problems": [] if d["status"] == "saved" else data.get("problems") or [],
            "edited": bool(data.get("final")), "saved": json.loads(d["saved"]) if d["saved"] else None,
            "replaced_by": data.get("replaced_by"), "undone_by": data.get("undone_by"), "result": data.get("result")}


def set_result(c, draft_id: int, result: dict) -> None:
    """存了以后跑出来的结果（AI 复盘的结论），写在草稿上给页面和飞书看。"""
    row = c.execute("SELECT data FROM chat_drafts WHERE id = %s", (draft_id,)).fetchone()
    data = json.loads(row[0])
    data["result"] = result
    with c.transaction():
        c.execute("UPDATE chat_drafts SET data = %s WHERE id = %s", (_dumps(data), draft_id))


def chat_drafts(c, chat_id: int) -> dict[int, dict]:
    """这个会话里的草稿（改、撤销刚才那张时按编号找）；存过的记进账本的那几条带上改之前的样子（修改记录里的 before）。"""
    out = {}
    for d in db.rows(c, "SELECT d.* FROM chat_drafts d JOIN chat_messages m ON m.id = d.message_id WHERE m.chat_id = %s ORDER BY d.id",
                     (chat_id,)):
        x = draft_out(d)
        refs = x["saved"] or []
        ids = [r["change"] for r in refs if r.get("change")]
        before = {r["id"]: json.loads(r["before"]) if r["before"] else None for r in
                  db.rows(c, f"SELECT id, before FROM changes WHERE id IN ({', '.join('%s' for _ in ids)})", ids)} if ids else {}
        x["saved"] = [{**r, "before": before.get(r.get("change"))} for r in refs]
        out[d["id"]] = x
    return out


def target_of(c, draft_id: int, target_id) -> dict | None:
    """改、撤销的是哪一张：要和这一张在同一个会话里。"""
    if target_id in (None, "", 0):
        return None
    sql = "SELECT d.*, m.chat_id FROM chat_drafts d JOIN chat_messages m ON m.id = d.message_id WHERE d.id = %s"
    me, it = db.rows(c, sql, (draft_id,)), db.rows(c, sql, (_int(target_id),))
    if not me or not it or it[0]["chat_id"] != me[0]["chat_id"]:
        raise db.NotFound(f"这个会话里没有草稿 {target_id}")
    return draft_out(it[0])


def mark_saved_in_tx(c, draft_id: int, final: dict | None, saved: list[dict], target: dict | None = None,
                     effect: str | None = None) -> None:
    """存了（在存账本的那个事务里一起写）。effect 是对改的、撤销的那一张做了什么：replaced（存过的改成了这张）、
    dropped（还没存的换成了这张）、undone（撤销了）。"""
    data = json.loads(c.execute("SELECT data FROM chat_drafts WHERE id = %s", (draft_id,)).fetchone()[0])
    if final is not None:
        data["final"] = final
    c.execute("UPDATE chat_drafts SET status = 'saved', data = %s, saved = %s WHERE id = %s",
              (_dumps(data), _dumps(saved), draft_id))
    if target is None or effect is None:
        return
    row = c.execute("SELECT status, data FROM chat_drafts WHERE id = %s", (target["id"],)).fetchone()
    t = json.loads(row[1])
    t["undone_by" if effect == "undone" else "replaced_by"] = draft_id
    c.execute("UPDATE chat_drafts SET status = %s, data = %s WHERE id = %s",
              ("dropped" if effect == "dropped" else row[0], _dumps(t), target["id"]))


def _dumps(x) -> str:
    return json.dumps(x, ensure_ascii=False, default=_json_default)


def _json_default(x):
    # 金额按字符串存（不经过浮点数），日期写 2026-10-26
    if isinstance(x, Decimal):
        return _plain_number(x)
    if isinstance(x, date):
        return x.isoformat()
    raise TypeError(f"存不了 {type(x).__name__}")
