"""接口（方案第 12、14 节）：GET /api/summary 整页的数；GET /api/monthly 每月对账；各张表的增改删；确认还款、定投。

默认只监听本机并只认本机地址；容器部署可通过 TRADELEDGER_PUBLIC_URL 增加访问地址。改东西的请求还要是 JSON、
Origin（有的话）是本站，别的网页借你的浏览器来读、来改都不行。
"""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask, BackgroundTasks
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from . import archive, assets, calc, chat, db, dca, feishu, holidays, institutions, invest, ledger, market, monthly
from . import tags as account_tags
from .journal import api as journal_api, pipeline as journal_pipeline, review as journal_review, trade_context

PORT = int(os.environ.get("TRADELEDGER_PORT", "8100"))
DIST = db.ROOT / "frontend" / "dist"
TABS = ["overview", "monthly", "loans", "accounts", "moves", "rates", "invest", "journal", "chat", "settings"]
# 汇率、价格一小时取一次（开着的服务在后台取，页面没开也取）；上次有没取到的，5 分钟以后再试
REFRESH_SECONDS = 3600
RETRY_SECONDS = 300
TICK_SECONDS = 300
BASES = ("CNY", "USD", "HKD")

Currency = Field(pattern=r"^[A-Z]{3}$")


# ---------- 各张表的字段 ----------

class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    institution: str | None = None
    region: Literal["cn", "hk", "us", "sg", "other"]
    kind: Literal["bank", "broker", "futures", "fund", "wealth", "other"]
    # 记法 10-28 起不分了：任何账户都能填余额、记持仓，都存成 balance（以前的 holdings 也认，存成 balance）；
    # journal 是净值从交易日志算的那条（嘉信），加不了、改不成（db.insert、db.update 里拦）
    method: Literal["journal", "holdings", "balance"] = "balance"
    last4: str | None = Field(default=None, pattern=r"^[0-9A-Za-z]{1,4}$")
    note: str | None = None
    opened_on: date | None = None  # 开户日期（12-05）：可以不填，填了期初投入算那天投进去的（各账户赚亏的年化）
    closed_on: date | None = None
    purpose: Literal["dca", "active"] | None = None  # 投资页里分开比定投和主动（第 22 节），空着的按有没有定投计划定
    tags: list[str] = []  # 标签（第 28 节）：常用、归档、中转……，代号在 tags.py；归档、中转的账户页折在最下面，照样算进资产

    # 挑了机构的，没写的名称、地区、类型按机构填（导入清单里只写 institution 就行）
    @model_validator(mode="before")
    @classmethod
    def _from_institution(cls, data):
        if isinstance(data, dict) and data.get("institution"):
            inst = institutions.get(data["institution"])
            if inst is None:
                raise ValueError(f"机构清单里没有 {data['institution']}")
            data = {**data}
            for k, src in (("name", "short"), ("region", "region"), ("kind", "kind")):
                if data.get(k) in (None, ""):
                    data[k] = inst[src]
        return data

    @field_validator("method", mode="before")
    @classmethod
    def _one_method(cls, v):
        return "balance" if v in (None, "", "holdings") else v

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, v):
        return account_tags.clean(v)

    @model_validator(mode="after")
    def _open_before_close(self):
        if self.opened_on and self.closed_on and self.opened_on > self.closed_on:
            raise ValueError("开户日期要在关掉的日期以前")
        return self


class LoanIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    currency: str = Currency
    principal: Decimal = Field(gt=0)
    annual_rate_pct: Decimal = Field(ge=0, lt=100)
    months: int = Field(gt=0, le=600)
    first_due: date
    method: Literal["annuity", "linear", "interest_only"]
    contract_payment: Decimal | None = Field(default=None, gt=0)
    account_id: int | None = None
    note: str | None = None
    settled_on: date | None = None
    disbursed_on: date | None = None
    matures_on: date | None = None
    interest_basis: Literal["monthly", "daily"] = "monthly"

    @model_validator(mode="after")
    def _dates(self):
        if self.disbursed_on and self.disbursed_on >= self.first_due:
            raise ValueError("放款日要早于第一期还款日")
        if self.matures_on:
            prev = calc.due_date(self.first_due, self.months - 1) if self.months > 1 else self.disbursed_on
            if prev and self.matures_on <= prev:
                raise ValueError(f"到期日要晚于倒数第二期的还款日 {prev}" if self.months > 1 else "到期日要晚于放款日")
        return self


class LoanPaymentIn(BaseModel):
    loan_id: int
    period: int | None = Field(default=None, gt=0)
    paid_on: date
    amount: Decimal = Field(ge=0)
    kind: Literal["scheduled", "prepay"]
    recalc: Literal["shorten", "reduce"] | None = None
    note: str | None = None
    principal: Decimal | None = Field(default=None, ge=0)  # 其中本金：银行写了的照填，剩下的是利息；空着照计划分

    @model_validator(mode="after")
    def _period(self):
        if (self.kind == "scheduled") != (self.period is not None):
            raise ValueError("按期还款要写第几期，提前还款不写")
        if self.principal is not None and self.principal > self.amount:
            raise ValueError("其中本金不能比金额多")
        return self


class BalanceIn(BaseModel):
    account_id: int
    currency: str = Currency
    on_date: date
    amount: Decimal
    is_opening: bool = False
    opening_invested: Decimal | None = None


class PositionIn(BaseModel):
    """改持仓：那天晚上一共多少股（期初、和 App 对一下）；平均成本是每股的，App 上照抄，空着的按那天的收盘价算。"""
    account_id: int
    on_date: date
    symbol: str = Field(min_length=1, max_length=20)
    quantity: Decimal = Field(ge=0)
    avg_cost: Decimal | None = Field(default=None, ge=0)

    # 港股写 00700.HK、0700.HK 都行，存成 Yahoo 的写法（calc.normalize_symbol）
    @field_validator("symbol")
    @classmethod
    def _symbol(cls, v: str) -> str:
        return calc.normalize_symbol(v)


class TradeIn(BaseModel):
    """买卖：买了的金额是一共付了多少（含佣金、印花税这些），卖了的是扣完费用到手多少；币种是这只买卖用的货币。"""
    account_id: int
    on_date: date
    symbol: str = Field(min_length=1, max_length=20)
    side: Literal["buy", "sell"]
    quantity: Decimal = Field(gt=0)
    amount: Decimal = Field(ge=0)
    currency: str = Currency
    note: str | None = None

    @field_validator("symbol")
    @classmethod
    def _symbol(cls, v: str) -> str:
        return calc.normalize_symbol(v)


class DcaPlanIn(BaseModel):
    account_id: int
    name: str = Field(min_length=1, max_length=60)
    symbol: str | None = None
    amount: Decimal = Field(gt=0)
    currency: str = Currency
    from_account: int | None = None
    # daily 是每个交易日（内地交易所开盘的日子）扣，不用写哪天，到了日子自动记流水
    freq: Literal["monthly", "weekly", "biweekly", "daily"]
    day: int | None = Field(default=None, ge=1, le=31)
    skip_us_holidays: bool = False  # 每个交易日扣的：美股休市那天也不扣（投美股的基金那天一般暂停申购）
    start_on: date
    end_on: date | None = None
    paused_on: date | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _day(self):
        if self.freq == "daily":
            self.day = None
        elif self.day is None:
            raise ValueError("写哪天扣：每月几号，或者每周、每两周的星期几")
        elif self.freq != "monthly" and self.day > 7:
            raise ValueError("每周、每两周的定投写星期几（1 是周一，7 是周日）")
        if self.freq != "daily":
            self.skip_us_holidays = False
        if self.from_account is not None and self.from_account == self.account_id:
            raise ValueError("从哪扣和定投账户是同一个；从这个账户自己的余额里扣的不用记流水")
        return self


class Fee(BaseModel):
    kind: str = Field(default="其他", max_length=20)
    currency: str = Currency
    amount: Decimal = Field(ge=0)


class MoveIn(BaseModel):
    on_date: date
    from_account: int | None = None
    from_currency: str = Currency
    from_amount: Decimal = Field(ge=0)
    to_account: int | None = None
    to_currency: str = Currency
    to_amount: Decimal = Field(ge=0)
    arrived_on: date | None = None
    fees: list[Fee] = []
    is_opening: bool = False
    dca_plan_id: int | None = None
    dca_due: date | None = None
    # 外面进来的才有：工资、奖金……，每月对账按它分开写；空着的不算收入，是「其他进来的」
    income_name: str | None = Field(default=None, max_length=30)
    note: str | None = None

    @model_validator(mode="after")
    def _sides(self):
        if self.from_account is None and self.to_account is None and not self.is_opening:
            raise ValueError("从、到至少有一边是账户")
        if self.from_account is not None and self.from_account == self.to_account and self.from_currency == self.to_currency:
            raise ValueError("同一个账户同一种货币，不是一条流水")
        if self.arrived_on and self.arrived_on < self.on_date:
            raise ValueError("到账日期早于汇出日期")
        name = (self.income_name or "").strip()
        self.income_name = name if name and self.from_account is None and not self.is_opening else None
        return self


class AssetTagIn(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    region: Literal["cn", "hk", "us", "sg", "other"]


class TransferLinkIn(BaseModel):
    """手动配的：一条流水对一条入金（move_id），或者两个导入账户之间的两条（other_account_id、other_flow_id）。"""
    move_id: int | None = None
    account_id: int
    flow_id: str = Field(min_length=1, max_length=40)
    other_account_id: int | None = None
    other_flow_id: str | None = None


MODELS: dict[str, type[BaseModel]] = {
    "accounts": AccountIn, "loans": LoanIn, "loan_payments": LoanPaymentIn, "balances": BalanceIn,
    "positions": PositionIn, "trades": TradeIn, "dca_plans": DcaPlanIn, "moves": MoveIn,
    "asset_tags": AssetTagIn, "transfer_links": TransferLinkIn,
}


def to_row(table: str, body: dict) -> dict:
    try:
        model = MODELS[table].model_validate(body)
    except ValidationError as e:
        raise HTTPException(422, "；".join(_err(x) for x in e.errors()))
    return model.model_dump(mode="json")


def _err(x: dict) -> str:
    where = ".".join(str(p) for p in x.get("loc", ()))
    msg = x.get("msg", "")
    return f"{where}：{msg}" if where else msg.removeprefix("Value error, ")


class ConfirmLoanIn(BaseModel):
    period: int
    paid_on: date | None = None
    amount: Decimal | None = Field(default=None, ge=0)
    recalc: Literal["shorten", "reduce"] | None = None
    note: str | None = None
    principal: Decimal | None = Field(default=None, ge=0)


class ConfirmThroughIn(BaseModel):
    until: date | None = None


class ConfirmDcaIn(BaseModel):
    due: date
    on_date: date | None = None
    amount: Decimal | None = Field(default=None, gt=0)


class SkipDcaIn(BaseModel):
    due: date
    skipped: bool = True  # False 是改回扣了


class ChatModelIn(BaseModel):
    model: str = Field(min_length=1, max_length=100)


class ChatSendIn(BaseModel):
    chat_id: int | None = None  # 空着是开一个新对话
    text: str = Field(min_length=1, max_length=2000)
    base: Literal["CNY", "USD", "HKD"] | None = None  # 问数时折成哪种：空着按设置页上挑的本位币
    model: str | None = Field(default=None, max_length=100)  # 新开的对话在发第一句以前换过的模型；空着用默认模型


class ChatRenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=60)


class VisionModelIn(BaseModel):
    model: str | None = Field(default=None, min_length=1, max_length=200)  # 空着是和默认模型一样


class ReasoningIn(BaseModel):
    value: Literal["low", "high"] | None = None  # 空着是按模型自己的


class LlmSettingIn(BaseModel):
    """设置页改接口地址、key：带了哪项改哪项（长短、写法在 chat.clean_base、clean_key 里查，说中文）。"""
    base: str | None = None  # 空着是清掉
    key: str | None = None  # 空着是清掉；不换 key 的不带这一项


class DraftSaveIn(BaseModel):
    payload: dict | None = None  # 页面上「改一下」改过的；空着按草稿存


class FeishuSettingIn(BaseModel):
    """设置页改飞书：带了哪项改哪项（写法在 feishu.save 里查）。"""
    app_id: str | None = Field(default=None, max_length=100)  # 空着是清掉
    secret: str | None = Field(default=None, max_length=200)  # 空着是清掉；不换的不带这一项
    push: bool | None = None  # 每天早上推不推提醒


class BaseSettingIn(BaseModel):
    base: Literal["CNY", "USD", "HKD"]  # 本位币：网页的汇总、折算和飞书都按它


class TargetsIn(BaseModel):
    """总览资产构成里定的目标配置：每类占资产合计的百分之几（整数，空着算 0，加起来要是 100；都空着是不定了），
    band 是差几个百分点算离得远（空着是 5）。加起来、范围在 assets.clean_targets 里查，说中文。"""
    cash: int | None = None
    stock: int | None = None
    fund: int | None = None
    wealth: int | None = None
    option: int | None = None
    futures: int | None = None
    band: int | None = None


# ---------- app ----------

def create_app(db_path: str | Path | None = None, port: int = PORT, static_dir: Path | None = DIST,
               fetch_chart=None, fetch_holidays=None,
               auto_refresh: bool = False, ask_llm=None, fetch_models=None, fetch_rates=None, ask_review=None,
               journal_background: bool | None = None, feishu_options: dict | None = None, feishu_start: bool | None = None,
               see_images=None) -> FastAPI:
    """auto_refresh：起来以后在后台每小时取一次汇率、价格、放假安排，一天取一次模型列表，每个美股交易日收盘后重算一次交易日志
    （常驻的服务开着，测试不开）。
    journal_background：交易日志的导入、重算、AI 复盘放到后台跑（没给的跟着 auto_refresh，测试里当场跑完）。ask_review：AI 复盘问模型用的
    （测试换成编好的）。
    fetch_chart、fetch_rates：取价格、汇率的（测试换成编好的）。
    ask_llm：对话页签问模型用的（测试换成编好的回答）；没给就用这个对话换过的模型、没换过的用默认模型，接口地址和 key
    在设置页上填、存在库里。
    fetch_models：取模型列表的（测试换成编好的）。see_images：飞书上发的截图交给看图的模型抄成字的（测试换成编好的）。
    feishu_start：连不连飞书（方案第 26 节，没给的跟着 auto_refresh：只有常驻的服务连）；feishu_options 是测试换成本机假的飞书用的
    （transport、session、base）。"""
    refresh_lock = threading.Lock()
    last_refresh = {"t": 0.0, "result": None, "wanted": None}
    stop = threading.Event()

    def conn():
        return db.connect(str(db_path) if db_path else None)

    def wanted(c) -> str:
        """要取哪些：代码各从哪天起，要哪几年的放假安排（汇率总是那两个）。"""
        data, today = db.load_all(c), calc.today_bj()
        return repr((calc.symbols_in_use(data, today), holidays.years_needed(data, today, feishu.pushing(c))))

    def do_refresh(force: bool = False) -> dict:
        """离上次取不到一小时的不再去取，用上次的结果；上次有没取到的 5 分钟以后再试。force 是点了汇率页签的「刷新」。
        要取的变了（加了持仓、每个交易日扣的定投）马上取，不等一小时。"""
        with refresh_lock:
            prev = last_refresh["result"]
            c = conn()
            try:
                if prev and not force and wanted(c) == last_refresh["wanted"]:
                    failed = prev["market"]["errors"] or prev["holidays"]["errors"]
                    if time.time() - last_refresh["t"] < (RETRY_SECONDS if failed else REFRESH_SECONDS):
                        return {**prev, "cached": True}
                m = market.refresh(c, calc.today_bj(), **({"fetch": fetch_chart} if fetch_chart else {}),
                                   **({"fetch_rates": fetch_rates} if fetch_rates else {}))
                h = holidays.refresh(c, calc.today_bj(), **({"fetch": fetch_holidays} if fetch_holidays else {}),
                                     weekly=feishu.pushing(c))
                if not fetch_chart:  # 手记账户的代码也要类别和所在国（第 22 节）；取不到不影响别的，隔天再试
                    trade_context.symbol_profiles(c, assets.held_symbols(db.load_all(c)), calc.today_bj(), yahoo_codes=True)
                now_wanted = wanted(c)
            finally:
                c.close()
            result = calc.plain({"market": m, "holidays": h})
            last_refresh.update(t=time.time(), result=result, wanted=now_wanted)
            return result

    def refresh_models():
        c = conn()
        try:
            chat.refresh_models(c, fetch_models)  # 一天内取过的不再取
        finally:
            c.close()

    def ledger_tick():
        """补算算好的账（ledger.py）：改东西的请求一回完话、后台每 5 分钟（换了一天、取了新的汇率价格）。读的时候也会补。"""
        c = conn()
        try:
            ledger.refresh(c)
        finally:
            c.close()

    def loop():
        while not stop.is_set():
            for job in (do_refresh, ledger_tick, refresh_models, jobs.tick):
                try:
                    job()
                except Exception:  # 库一时打不开、没联网之类的，下一轮再试，线程不停
                    pass
            stop.wait(TICK_SECONDS)

    @asynccontextmanager
    async def lifespan(_):
        if auto_refresh:
            threading.Thread(target=loop, name="tradeledger-refresh", daemon=True).start()
        if auto_refresh if feishu_start is None else feishu_start:
            feishu_service.start()
        yield
        stop.set()
        feishu_service.stop()

    app = FastAPI(title="TradeLedger", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}
    if public_url := os.environ.get("TRADELEDGER_PUBLIC_URL"):
        public = urlsplit(public_url)
        if (public.scheme not in {"http", "https"} or not public.hostname or public.username is not None
                or public_url != f"{public.scheme}://{public.netloc}"):
            raise ValueError("TRADELEDGER_PUBLIC_URL 必须是完整的 HTTP(S) 来源，不带路径")
        allowed_hosts.add(public.netloc)
        allowed_origins.add(public_url)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in allowed_hosts:
            return JSONResponse({"detail": "只认本机地址"}, status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin is not None and origin not in allowed_origins:
                return JSONResponse({"detail": "不认这个来源"}, status_code=403)
            if not (request.headers.get("content-type") or "").startswith("application/json"):
                return JSONResponse({"detail": "要用 JSON"}, status_code=415)
        response = await call_next(request)
        if request.method not in ("GET", "HEAD", "OPTIONS") and response.status_code < 400:
            # 改了账：回完话接着把算好的账补上（入库时算，ledger.py），下次读不用等
            then = BackgroundTask(ledger_tick)
            if response.background is None:
                response.background = then
            else:
                both = BackgroundTasks()
                both.tasks += [response.background, then]
                response.background = both
        return response

    @app.exception_handler(db.NotFound)
    async def _nf(_, e):
        return JSONResponse({"detail": str(e)}, status_code=404)

    @app.exception_handler(db.Conflict)
    async def _cf(_, e):
        return JSONResponse({"detail": str(e)}, status_code=409)

    @app.exception_handler(db.Refused)
    async def _rf(_, e):
        return JSONResponse({"detail": str(e)}, status_code=422)

    def base_of(c, base: str | None) -> str:
        """汇总、折算用的本位币：没给的按设置页上挑的（settings 的 base，第 9 节）；给了的只认人民币、美元、港币（测试、脚本用）。"""
        if base is None:
            return db.base(c)
        if base not in BASES:
            raise HTTPException(422, f"本位币只能是 {'、'.join(BASES)}")
        return base

    def page_data(c, base: str | None, recent: bool = False) -> tuple[str, date, dict]:
        """算页面的数要的：本位币、今天、库里的数（每个交易日扣的定投先记到今天，记了、删了的再读一遍）。
        recent：汇率只读最近的，按过去的日子折的读补算时算好的（第 29 节）。"""
        base, today = base_of(c, base), calc.today_bj()
        data = db.load_all(c, today if recent else None)
        if dca.sync(c, today, data):
            data = db.load_all(c, today if recent else None)
        return base, today, data

    def page_json(x) -> JSONResponse:
        # 先换成 JSON 认得的（calc.plain）直接给：不经过 FastAPI 的 jsonable_encoder，几百 KB 的数在 r76s 上它要 0.15 秒
        return JSONResponse(calc.plain(x))

    # 各页签共用的数：总览的卡片、提醒、账户、贷款、流水……。走势、资产拆分、汇率历史另取（12-05 拆的，总览不用等它们）；
    # base 是汇总、折算用的本位币
    @app.get("/api/summary")
    def summary(base: str | None = None):
        c = conn()
        try:
            # 今天的账户、平时的花销（从每月的账倒算）、按过去的日子折的读补算时算好的（ledger.py）；读的时候先补算，
            # 上面记了定投的也算进去。汇率只读最近的
            def compute(recent: bool) -> dict:
                b, today, data = page_data(c, base, recent)
                states = ledger.load_states(c, today)
                hist = ledger.load_past(c, today, b, "fx") if recent else None
                s = calc.build_summary(data, today, db.now_bj(), base=b, trend=False, states=states, hist=hist)
                return monthly.add_to_summary(s, data, today, None, states, ledger.load_spend(c, today, b))
            return page_json(ledger.recent_first(compute))
        finally:
            c.close()

    # 总览的净资产走势和以后每个月
    @app.get("/api/trend")
    def trend(base: str | None = None):
        c = conn()
        try:
            # 过去的月底、今天的账户读入库时算好的（ledger.py），以后每个月现算；汇率只读最近的
            def compute(recent: bool) -> dict:
                b, today, data = page_data(c, base, recent)
                return calc.summary_trend(data, today, b, ledger.trend_past(c, today, b), ledger.load_states(c, today))
            return page_json(ledger.recent_first(compute))
        finally:
            c.close()

    # 汇率页签的图：美元、港币对人民币每天的
    @app.get("/api/rates")
    def rates():
        c = conn()
        try:
            return page_json(calc.rate_history({"rates": db.rate_rows(c, calc.RATE_PAIRS), "prices": []}))
        finally:
            c.close()

    # 「每月」页签：每月的账和净资产涨跌从哪来。读入库时算好的（ledger.py），按本位币折
    @app.get("/api/monthly")
    def monthly_report(base: str | None = None):
        c = conn()
        try:
            base, today = base_of(c, base), calc.today_bj()
            r = ledger.load_monthly(c, today, base)
            archive.sync(c, today, r if base == "CNY" else None)  # 过去的月份该存的存上（看哪个月该存按人民币算的）
            return page_json(archive.attach(c, monthly.strip_for_page(r)))
        finally:
            c.close()

    # 「投资」页签（第 22 节）：所有投资账户合起来
    @app.get("/api/invest")
    def invest_report(base: str | None = None):
        c = conn()
        try:
            base, today = base_of(c, base), calc.today_bj()
            months = ledger.load_monthly(c, today, base)  # 先读算好的每月、今天的账户（换了一天会先记上定投），再读整份的数
            states = ledger.load_states(c, today)

            def compute(recent: bool) -> dict:  # 外币成本、投进去的每一笔按过去的日子折的读补算时算好的，汇率只读最近的
                hist, flows = (ledger.load_past(c, today, base, "fx"), ledger.load_past(c, today, base, "groups")) if recent else (None, None)
                return invest.build(db.load_all(c, today if recent else None), today, base, months, states, hist, flows)
            return page_json(ledger.recent_first(compute))
        finally:
            c.close()

    # 过去的月份变了，认了现在的数（第 22 节）
    @app.post("/api/monthly/{month}/archive")
    def accept_archive(month: str):
        c = conn()
        try:
            archive.accept(c, calc.today_bj(), month)
            return {"ok": True}
        except db.NotFound as e:
            raise HTTPException(404, str(e))
        finally:
            c.close()

    # 「每月」页签点开一个账户：那个月的明细，每条写从哪来（第 22 节）
    @app.get("/api/monthly/detail")
    def monthly_detail(month: str, account: int, currency: str, base: str | None = None):
        c = conn()
        try:
            base = base_of(c, base)
            saved = {(x["table"], x["id"]) for r in c.execute("SELECT saved FROM chat_drafts WHERE status = 'saved' AND saved IS NOT NULL")
                     for x in json.loads(r["saved"]) if "table" in x and "id" in x}
            return calc.plain(monthly.account_detail(db.load_all(c), calc.today_bj(), month, account, currency, base, saved))
        finally:
            c.close()

    # 常用机构清单：写在代码里，不在库里
    @app.get("/api/institutions")
    def institution_list():
        return institutions.INSTITUTIONS

    # 打开页面时问一下（一小时内取过的不再去取）；点汇率页签的「刷新」是 force
    @app.post("/api/refresh")
    def refresh(force: bool = False):
        return do_refresh(force)

    # 还款：点「已还」，或者填实际金额
    @app.post("/api/loans/{id}/confirm")
    def confirm_loan(id: int, body: ConfirmLoanIn):
        c = conn()
        try:
            return calc.plain(confirm_loan_payment(c, id, body))
        finally:
            c.close()

    # 刚开始用时：到上个月都按计划还了
    @app.post("/api/loans/{id}/confirm-through")
    def confirm_through(id: int, body: ConfirmThroughIn):
        c = conn()
        try:
            today = calc.today_bj()
            until = min(body.until or (today.replace(day=1) - timedelta(days=1)), today)
            return {"confirmed": confirm_loan_through(c, id, until)}
        finally:
            c.close()

    # 定投：点「已扣」记一条流水
    @app.post("/api/dca_plans/{id}/confirm")
    def confirm_dca(id: int, body: ConfirmDcaIn):
        c = conn()
        try:
            return calc.plain(confirm_dca_due(c, id, body))
        finally:
            c.close()

    # 每个交易日扣的定投：哪天没扣成（卡里钱不够、基金暂停申购、限购）标出来，那天的流水删掉、以后不再记；改回扣了再记上
    @app.post("/api/dca_plans/{id}/skip")
    def skip_dca(id: int, body: SkipDcaIn):
        c = conn()
        try:
            skip_dca_day(c, id, body)
            return {"ok": True}
        finally:
            c.close()

    # ---------- 对话（方案第 19 节）：说一句话，模型填成草稿；点「存」才写进库 ----------

    def asker(model: str | None):
        """问模型用的：这个对话换过的模型（model），没换过的用默认模型；接口地址和 key 在设置页上填、存在库里
        （每句都重新读，改了不用重启）。"""
        def ask(msgs, tools):
            if ask_llm is not None:
                return ask_llm(msgs, tools)
            c = conn()
            try:
                llm = chat.chosen(c, model)
            finally:
                c.close()
            if llm.base is None or llm.key is None:
                raise HTTPException(422, chat.NO_KEY)
            if llm.model is None:
                raise HTTPException(422, chat.NO_MODEL)
            return chat.ask_model(msgs, tools, llm)
        return ask

    # 挑模型的下拉：取到的模型（一天取一次，打开时过了一天的先取）、默认模型
    @app.get("/api/chat/models")
    def chat_models():
        c = conn()
        try:
            chat.refresh_models(c, fetch_models)
            return chat.model_list(c)
        finally:
            c.close()

    # 给这一个对话换模型，默认模型不变
    @app.put("/api/chat/{id}/model")
    def chat_pick_model(id: int, body: ChatModelIn):
        c = conn()
        try:
            return chat.pick_model(c, id, body.model)
        finally:
            c.close()

    # 历史会话（最近说过话的在上面）
    @app.get("/api/chat")
    def chat_home():
        c = conn()
        try:
            return {"chats": chat.list_chats(c)}
        finally:
            c.close()

    # 说一句；模型那边没回成的什么都不存（502，页面上写原因）
    @app.post("/api/chat/send")
    def chat_send(body: ChatSendIn):
        c = conn()
        try:
            row = chat.get_chat_row(c, body.chat_id) if body.chat_id is not None else None
            model = row["model"] if row else body.model
            return calc.plain(chat.reply(c, body.chat_id, body.text, asker(model), to_row, base=body.base or db.base(c),
                                         model=None if row else body.model))
        except chat.LLMError as e:
            raise HTTPException(502, str(e))
        finally:
            c.close()

    @app.get("/api/chat/{id}")
    def chat_get(id: int):
        c = conn()
        try:
            return calc.plain(chat.get_chat(c, id))
        finally:
            c.close()

    @app.put("/api/chat/{id}")
    def chat_rename(id: int, body: ChatRenameIn):
        c = conn()
        try:
            return chat.rename_chat(c, id, body.title)
        finally:
            c.close()

    @app.delete("/api/chat/{id}")
    def chat_delete(id: int):
        c = conn()
        try:
            chat.delete_chat(c, id)
            return {"ok": True}
        finally:
            c.close()

    # 草稿点「存」：和页面上对应的对话框存的一样（字段检查、确认还款和定投的规矩都一样）；payload 是「改一下」改过的
    @app.post("/api/chat/drafts/{id}/save")
    def draft_save(id: int, body: DraftSaveIn):
        c = conn()
        try:
            return calc.plain(save_and_follow(c, id, body.payload))
        except chat.LLMError as e:
            raise HTTPException(502, str(e))
        finally:
            c.close()

    def save_and_follow(c, draft_id: int, edited: dict | None = None) -> dict:
        """点「存」（页面上和飞书上都走这里）：AI 复盘是点了才发给模型、当场跑完，结论写在草稿上；交易笔记存完排一次重算
        （止损、打法会改 R 和标签）；别的和 save_draft 一样。"""
        d = chat.get_draft(c, draft_id)
        if d["kind"] == "review" and d["status"] == "pending":
            return run_review(c, d)
        out = save_draft(c, draft_id, edited)
        if out["kind"] == "trade_note" and out["payload"].get("account_id"):
            jobs.rebuild(out["payload"]["account_id"])
        return out

    def run_review(c, d: dict) -> dict:
        if d["problems"] or not d["payload"].get("account_id"):
            raise db.Refused("这张还没填好，直接说哪里不对")
        p = d["payload"]
        llm = chat.chosen(c)
        if ask_review is None and not (llm.base and llm.key and llm.model):
            raise db.Refused("模型还没填好，去「设置」页签填接口地址和 key、挑默认模型")
        ask = ask_review or (lambda payload: journal_review.ask_review(payload, llm))
        doc = journal_pipeline.trade_review(c, p["account_id"], ask, llm.model, date.fromisoformat(p["start"]), date.fromisoformat(p["end"]))
        chat.mark_draft(c, d["id"], "saved", saved=[])
        r = doc["review"]
        chat.set_result(c, d["id"], {
            "headline": r.get("headline"), "summary": r.get("summary"), "count": doc["stats"].get("count"),
            "problems": [x.get("title") if isinstance(x, dict) else str(x) for x in r.get("problems") or []][:5],
            "went_well": [x.get("title") if isinstance(x, dict) else str(x) for x in r.get("went_well") or []][:3],
            "rules": [x.get("rule") if isinstance(x, dict) else str(x) for x in r.get("rules") or []][:3]})
        return chat.get_draft(c, d["id"])

    @app.post("/api/chat/drafts/{id}/drop")
    def draft_drop(id: int):
        c = conn()
        try:
            d = chat.get_draft(c, id)
            if d["kind"] in chat.NO_SAVE:
                raise db.Conflict("这张是账本算给你看的数，不用存也不用丢")
            if d["status"] != "pending":
                raise db.Conflict("这张已经存过了")
            return calc.plain(chat.mark_draft(c, id, "dropped"))
        finally:
            c.close()

    # ---------- 设置（方案第 20 节）：本位币（第 9 节），对话用的模型（接口地址、key、默认模型），存在库里 settings ----------

    def settings(c) -> dict:
        return {"base": db.base(c), "llm": chat.llm_view(c), "feishu": feishu_service.view(c)}

    @app.get("/api/settings")
    def settings_get():
        c = conn()
        try:
            return settings(c)
        finally:
            c.close()

    # 本位币（第 9 节）：网页的汇总、折算和飞书问数、提醒都按它
    @app.put("/api/settings/base")
    def settings_base(body: BaseSettingIn):
        c = conn()
        try:
            db.set_base(c, body.base)
            return settings(c)
        finally:
            c.close()

    # 目标配置（12-05）：总览资产构成里点「定目标」填，存在 settings 的 targets；都空着是清掉
    @app.put("/api/settings/targets")
    def settings_targets(body: TargetsIn):
        c = conn()
        try:
            t = assets.clean_targets(body.model_dump())
            if t is None:
                c.execute("DELETE FROM settings WHERE key = 'targets'")
            else:
                db.set_setting(c, "targets", json.dumps(t))
            return {"targets": t}
        finally:
            c.close()

    # 改接口地址、key：带了哪项改哪项，带空的是清掉；整个 key 不回给页面。改完页面接着点「试一下」
    @app.put("/api/settings/llm")
    def settings_llm(body: LlmSettingIn):
        c = conn()
        try:
            chat.save_llm(c, **body.model_dump(include=body.model_fields_set))
            return settings(c)
        finally:
            c.close()

    # 试一下：马上取一次模型列表，取到了就是接口地址和 key 都对；挑模型的下拉跟着换成新的
    @app.post("/api/settings/llm/check")
    def settings_llm_check():
        c = conn()
        try:
            chat.refresh_models(c, fetch_models, force=True)
            return settings(c)
        finally:
            c.close()

    # 默认模型：新开的对话、没换过模型的对话用它
    @app.put("/api/settings/llm/model")
    def settings_llm_model(body: ChatModelIn):
        c = conn()
        try:
            chat.set_default_model(c, body.model)
            return settings(c)
        finally:
            c.close()

    # 看图的模型（飞书上发的截图先让它抄成字）：空着是和默认模型一样
    @app.put("/api/settings/llm/vision")
    def settings_llm_vision(body: VisionModelIn):
        c = conn()
        try:
            chat.set_vision_model(c, body.model)
            return settings(c)
        finally:
            c.close()

    # 想多想少：少想、多想，空着是按模型自己的
    @app.put("/api/settings/llm/reasoning")
    def settings_llm_reasoning(body: ReasoningIn):
        c = conn()
        try:
            chat.set_reasoning(c, body.value)
            return settings(c)
        finally:
            c.close()

    # ---------- 飞书（方案第 26 节）：App ID、App Secret、推不推提醒，存在库里 settings 的 feishu ----------

    def see(images: list[tuple[bytes, str]]) -> str:
        """飞书上发的截图交给看图的模型抄成字：设置页上挑的看图的模型，没挑的用默认模型；接口地址和 key 和对话一样。"""
        if see_images is not None:
            return see_images(images)
        c = conn()
        try:
            llm = chat.seeing(c)
        finally:
            c.close()
        if llm.base is None or llm.key is None:
            raise HTTPException(422, chat.NO_KEY)
        if llm.model is None:
            raise HTTPException(422, chat.NO_MODEL)
        return chat.read_images(images, llm)

    feishu_service = feishu.Service(conn, asker, to_row, save_and_follow, see=see, rebuild=lambda account_id: jobs.rebuild(account_id),
                                    confirm=confirm_due,
                                    **(feishu_options or {}))
    app.state.feishu = feishu_service

    # 改 App ID、App Secret、推不推提醒：带了哪项改哪项，带空的是清掉；改了 App ID、App Secret 马上按新的重连
    @app.put("/api/settings/feishu")
    def settings_feishu(body: FeishuSettingIn):
        c = conn()
        try:
            changes = body.model_dump(include=body.model_fields_set)
            feishu.save(c, **changes)
            if {"app_id", "secret"} & changes.keys():
                feishu_service.changed()
            return settings(c)
        finally:
            c.close()

    # 交易日志（方案第 21 节）：放在通用的增改删前面，具体的路径先匹配
    jobs = journal_api.add_routes(app, conn, auto_refresh if journal_background is None else journal_background, ask_review)

    @app.get("/api/changes")
    def changes(limit: int = 200):
        c = conn()
        try:
            return db.list_changes(c, min(limit, 1000))
        finally:
            c.close()

    @app.post("/api/changes/{id}/revert")
    def revert(id: int):
        c = conn()
        try:
            db.revert(c, id)
            return {"ok": True}
        finally:
            c.close()

    # 通用的增改删（放在最后，上面那些具体的路径先匹配）
    @app.post("/api/{table}")
    async def create(table: str, request: Request):
        _known(table)
        row = to_row(table, await request.json())
        c = conn()
        try:
            if table in ("positions", "trades"):
                check_holding(c, table, row)
            if table == "loan_payments":
                check_paid_on(row)
            return calc.plain(db.insert(c, table, row))
        finally:
            c.close()

    @app.put("/api/{table}/{id}")
    async def update(table: str, id: int, request: Request):
        _known(table)
        body = await request.json()
        version = body.pop("version", None)
        if not isinstance(version, int):
            raise HTTPException(422, "要带上版本（version）")
        row = to_row(table, body)
        c = conn()
        try:
            if table == "moves" and "dca_plan_id" not in body:
                # 页面上「改流水」只发表单里那几项：定投的哪一期照原来的，不然改了金额就不算那一期了（每个交易日扣的会再记一条）
                before = db.get(c, "moves", id)
                if before:
                    row.update(dca_plan_id=before["dca_plan_id"], dca_due=before["dca_due"])
            if table in ("positions", "trades"):
                check_holding(c, table, row, id)
            if table == "loan_payments":
                check_paid_on(row)
            if table != "dca_plans":
                return calc.plain(db.update(c, table, id, row, version))
            # 每个交易日扣的：先按改以前的记到今天，改的金额、扣款账户从下一个交易日起算，已经记了的不变
            before = db.get(c, "dca_plans", id)
            if before and (before["freq"] == "daily") != (row["freq"] == "daily"):
                raise db.Refused("每个交易日扣的和按月、按周扣的不能互相改；结束这个计划（填结束日期）再加一个")
            today = calc.today_bj()
            dca.sync(c, today)
            out = db.update(c, table, id, row, version)
            dca.sync(c, today)
            return calc.plain(out)
        finally:
            c.close()

    @app.delete("/api/{table}/{id}")
    def remove(table: str, id: int, version: int | None = None):
        _known(table)
        c = conn()
        try:
            if table == "moves":
                m = db.get(c, "moves", id)
                plan = db.get(c, "dca_plans", m["dca_plan_id"]) if m and m["dca_plan_id"] else None
                if plan and plan["freq"] == "daily":
                    raise db.Refused("这是每个交易日的定投自动记的；那天没扣的话，在账户里点「没扣的日子」标出来")
            if table == "dca_plans":
                plan = db.get(c, "dca_plans", id)
                if plan and plan["freq"] == "daily" and (version is None or plan["version"] == version):
                    if db.rows(c, "SELECT id FROM moves WHERE dca_plan_id = %s AND version != 1", (id,)):
                        raise db.Refused("这个计划有单改过金额的流水，删不了；不用了填「结束」的日期")
                    # 自动记的流水（没改过的）跟着删，不进修改记录；把计划放回去时会再记上
                    with c.transaction():
                        for m in dca.auto_moves(c, id):
                            c.execute("DELETE FROM moves WHERE id = %s", (m["id"],))
            db.delete(c, table, id, version)
            return {"ok": True}
        finally:
            c.close()

    # 页面：npm run build 以后的 frontend/dist
    if static_dir and Path(static_dir).exists():
        app.mount("/assets", StaticFiles(directory=Path(static_dir) / "assets"), name="assets")
        index = Path(static_dir) / "index.html"

        @app.get("/")
        @app.get("/{tab}")
        def page(tab: str = "overview"):
            if tab not in TABS and tab != "overview":
                raise HTTPException(404)
            return FileResponse(index)

        # 交易日志的页签也在地址里（/journal/behavior、/journal/daily/<日期>）
        @app.get("/journal/{rest:path}")
        def journal_page(rest: str):
            return FileResponse(index)

    return app


def _known(table: str) -> None:
    if table not in MODELS:
        raise HTTPException(404, f"没有 {table}")


def _schedule(c, loan_id: int):
    loan = db.get(c, "loans", loan_id)
    if loan is None:
        raise db.NotFound(f"没有编号 {loan_id} 的贷款")
    pays = db.rows(c, "SELECT * FROM loan_payments WHERE loan_id = %s ORDER BY id", (loan_id,))
    return loan, calc.loan_schedule(loan, pays, calc.today_bj())


def check_holding(c, table: str, row: dict, id: int | None = None) -> None:
    """改持仓、买卖存之前（方案第 5 节「股票」）：净值从交易日志算的那条、期货户不记；已经取到价格的，买卖的币种要和价格的一样
    （成本和市值才比得了）；卖的不能比那天有的多。id 是改的那一条（算那天有多少股时不算它）。"""
    a = db.get(c, "accounts", row["account_id"])
    if a is None:
        raise db.NotFound(f"没有编号 {row['account_id']} 的账户")
    if a["method"] == "journal":
        raise db.Refused(f"{a['name']}的净值从交易日志算，不记持仓、买卖")
    if a["kind"] == "futures":
        raise db.Refused(f"{a['name']}是期货户，不记股票的持仓、买卖；期货的赚亏都在权益里，照结算单填余额")
    if table != "trades":
        return
    p = db.rows(c, "SELECT currency FROM prices WHERE symbol = %s ORDER BY on_date DESC LIMIT 1", (row["symbol"],))
    if p and p[0]["currency"] != row["currency"]:
        cur = calc.currency_name(p[0]["currency"])
        raise db.Refused(f"{row['symbol']}是用{cur}买卖的，金额写{cur}")
    if row["side"] == "sell":
        data = db.load_all(c)
        data["trades"] = [t for t in data["trades"] if t["id"] != id]
        held = calc.holdings_book(row["account_id"], calc.index(data), None, calc.day(row["on_date"])).get(row["symbol"])
        have = held["quantity"] if held else Decimal(0)
        if Decimal(row["quantity"]) > have:
            raise db.Refused(f"卖的比 {row['on_date']} 那天有的多：那天{row['symbol']}有 {format(have.normalize(), 'f')} 股")


def check_paid_on(row: dict) -> None:
    """还款是已经发生的事。记成以后的日子，那天到了又从余额里减一次（在那以前填的余额里已经扣过了），剩余本金却马上就少了。"""
    if row["paid_on"] > calc.today_bj().isoformat():
        raise db.Refused(f"{row['paid_on']} 还没到：还款记真正还的那天，还了再记")


def confirm_due(c, act: dict) -> int:
    """飞书每天提醒上的按钮（feishu.Bot.remind）：和网页上点「已还」「已扣」「到上个月都按计划还了」一样按计划记；
    已经确认过的抛 db.Conflict。返回记了几条。"""
    if act["k"] == "loan":
        confirm_loan_payment(c, act["id"], ConfirmLoanIn(period=act["p"]))
        return 1
    if act["k"] == "dca":
        confirm_dca_due(c, act["id"], ConfirmDcaIn(due=date.fromisoformat(act["due"])))
        return 1
    n = confirm_loan_through(c, act["id"], min(date.fromisoformat(act["until"]), calc.today_bj()))
    if n == 0:
        raise db.Conflict("都确认过了")
    return n


def confirm_loan_through(c, id: int, until: date) -> int:
    """到 until 为止到期、还没确认的几期都按计划记（应还日、计划的金额），一起记或者都不记；返回记了几期。"""
    loan, s = _schedule(c, id)
    rows = [{"loan_id": id, "period": p["period"], "paid_on": p["due"].isoformat(), "amount": str(p["payment"]),
             "kind": "scheduled", "recalc": None, "note": None}
            for p in s["periods"] if p["due"] <= until and not p["confirmed"]]
    with c.transaction():
        for row in rows:
            db.insert_in_tx(c, "loan_payments", row)
    return len(rows)


def confirm_loan_payment(c, id: int, body: ConfirmLoanIn) -> dict:
    """「已还」：按计划的金额和日期记一条，还没到应还日的按今天；填了就按填的。"""
    return db.insert(c, "loan_payments", loan_payment_row(c, id, body))


def loan_payment_row(c, id: int, body: ConfirmLoanIn) -> dict:
    loan, s = _schedule(c, id)
    p = next((p for p in s["periods"] if p["period"] == body.period), None)
    if p is None:
        raise HTTPException(422, f"没有第 {body.period} 期")
    if p["confirmed"]:
        raise db.Conflict(f"第 {body.period} 期已经确认过了")
    row = to_row("loan_payments", {
        "loan_id": id, "period": body.period, "paid_on": body.paid_on or min(calc.today_bj(), p["due"]),
        "amount": body.amount if body.amount is not None else p["payment"], "kind": "scheduled",
        "recalc": body.recalc, "note": body.note, "principal": body.principal})
    check_paid_on(row)
    return row


def confirm_dca_due(c, id: int, body: ConfirmDcaIn) -> dict:
    """按月、按周的定投点「已扣」：记一条从扣款账户到定投账户的流水。"""
    try:
        return db.insert(c, "moves", dca_move_row(c, id, body))
    except db.IntegrityError as e:
        if isinstance(e, db.UniqueViolation):
            raise db.Conflict("这一期已经确认过了")
        raise


def dca_move_row(c, id: int, body: ConfirmDcaIn) -> dict:
    plan = db.get(c, "dca_plans", id)
    if plan is None:
        raise db.NotFound(f"没有编号 {id} 的定投计划")
    if plan["freq"] == "daily":
        raise HTTPException(422, "每个交易日扣的定投自动记，不用点「已扣」；没扣的那天在账户里标出来")
    if body.due not in calc.dca_dues(plan, body.due, body.due):
        raise HTTPException(422, f"{body.due} 不是这个计划的扣款日")
    amount = str(body.amount if body.amount is not None else plan["amount"])
    return {"on_date": (body.on_date or body.due).isoformat(), "from_account": plan["from_account"],
            "from_currency": plan["currency"], "from_amount": amount, "to_account": plan["account_id"],
            "to_currency": plan["currency"], "to_amount": amount, "arrived_on": None, "fees": [],
            "is_opening": False, "dca_plan_id": id, "dca_due": body.due.isoformat(), "note": None}


def skip_dca_day(c, id: int, body: SkipDcaIn) -> None:
    """每个交易日扣的定投标那天没扣（或者改回扣了），再按计划把扣款记到今天。"""
    plan = db.get(c, "dca_plans", id)
    if plan is None:
        raise db.NotFound(f"没有编号 {id} 的定投计划")
    if plan["freq"] != "daily":
        raise HTTPException(422, "只有每个交易日扣的定投标没扣；别的没扣就别点「已扣」")
    due = body.due.isoformat()
    row = next(iter(db.rows(c, "SELECT * FROM dca_skips WHERE plan_id = %s AND due = %s", (id, due))), None)
    if body.skipped and row is None:
        cal = calc.trading_days(db.load_all(c))
        if body.due not in calc.dca_dues(plan, body.due, body.due, cal):
            raise HTTPException(422, f"{body.due} 不是这个计划扣款的日子")
        db.insert(c, "dca_skips", {"plan_id": id, "due": due, "note": None})
    elif not body.skipped and row is not None:
        db.delete(c, "dca_skips", row["id"])
    dca.sync(c, calc.today_bj())


# ---------- 对话里的草稿点「存」 ----------

def save_draft(c, draft_id: int, edited: dict | None = None) -> dict:
    """草稿点「存」（edited 是「改一下」改过的）：先查好，再在一个事务里写，有一处不行就都不写。
    改刚才那张的（replaces）：那张存过的，先把它记进账本的撤掉再写这张；还没存的，那张算不要了。撤销（undo）只撤。
    记进了哪几条按修改记录存在草稿上（saved），以后撤销、改的时候照着倒回去。"""
    d = chat.get_draft(c, draft_id)
    kind = d["kind"]
    if kind in chat.NO_SAVE:
        raise db.Conflict("这张是账本算给你看的数，不用存")
    if d["status"] != "pending":
        raise db.Conflict("这张已经存过了" if d["status"] == "saved" else "这张说了不要，要记就再说一次")
    p = edited if edited is not None else d["payload"]
    target = chat.target_of(c, draft_id, p.get("draft_id") if kind == "undo" else p.get("replaces"))
    if target is not None and target["kind"] not in chat.REPLACEABLE and not (kind == "undo" and target["kind"] == "dca_skip"):
        raise db.Refused(f"草稿 {target['id']} 不是记进账本的那种，改、撤销不了")
    if kind == "undo":
        if not chat.counts(target):
            raise db.Conflict(_why_not_undo(target))
        effect = "undone"
    elif target is None:
        effect = None
    else:
        effect = "replaced" if chat.counts(target) else "dropped" if target["status"] == "pending" else None
    if kind == "dca_skip" or (target is not None and target["kind"] == "dca_skip"):
        return _save_skip(c, d, p, target, edited, effect)
    today = calc.today_bj()
    plans = bool({"dca_change", "plan_new"} & {kind, target and target["kind"]})
    if plans:
        dca.sync(c, today)  # 每个交易日扣的：先按改以前的记到今天
    try:
        with c.transaction():
            start = _last_change(c)
            if effect in ("replaced", "undone"):
                _undo_in_tx(c, target)
            mid = _last_change(c)
            if kind != "undo":
                _write(c, kind, p, replacing=effect == "replaced")
            # 这张记进账本的：撤销的是撤掉的那几条，别的是这张自己写的（不含撤掉刚才那张的）
            lo, hi = (start, mid) if kind == "undo" else (mid, _last_change(c))
            refs = [{"table": r["tbl"], "id": int(r["pk"]), "op": r["op"], "change": r["id"]}
                    for r in db.rows(c, "SELECT id, tbl, pk, op FROM changes WHERE id > %s AND id <= %s ORDER BY id", (lo, hi))]
            chat.mark_saved_in_tx(c, draft_id, edited, refs, target, effect)
    except KeyError:
        raise HTTPException(422, "这张草稿缺了东西，再说一次让它重新填")
    except db.IntegrityError as e:
        if isinstance(e, db.UniqueViolation):
            raise db.Conflict("这一期已经确认过了")
        raise db.Refused("账户、贷款或者定投计划对不上（可能刚删掉了），改一下再存")
    if plans:
        dca.sync(c, today)  # 改的金额、恢复以后的从下一个交易日起记，停掉、暂停以后自动记的删掉
    return chat.get_draft(c, draft_id)


def _save_draft(c, kind: str, p: dict) -> list[dict]:
    """不经过对话、直接把一张草稿的内容记进账本（测试里用），返回记进了哪张表的哪几条。"""
    with c.transaction():
        start = _last_change(c)
        _write(c, kind, p, replacing=False)
        return [{"table": r["tbl"], "id": int(r["pk"])}
                for r in db.rows(c, "SELECT tbl, pk FROM changes WHERE id > %s ORDER BY id", (start,))]


def _why_not_undo(t: dict) -> str:
    if t["status"] == "pending":
        return "那张还没存，点「不要了」就行"
    if t["status"] == "dropped":
        return "那张没存，不用撤销"
    if t.get("undone_by"):
        return "那张已经撤销了"
    return f"那张已经改成了草稿 {t['replaced_by']}，要撤销就撤销那一张"


def _last_change(c) -> int:
    return c.execute("SELECT COALESCE(MAX(id), 0) FROM changes").fetchone()[0]


def _write(c, kind: str, p: dict, replacing: bool) -> None:
    """一张草稿记进账本（在 save_draft 的事务里）。replacing：同时撤掉了刚才那张，版本对不上不算别处改过。"""
    if kind in ("move", "income"):
        db.insert_in_tx(c, "moves", to_row("moves", p["row"]))
    elif kind == "prepay":
        row = to_row("loan_payments", {**p["row"], "kind": "prepay", "period": None})
        check_paid_on(row)
        db.insert_in_tx(c, "loan_payments", row)
    elif kind in ("balances", "positions"):
        rows = [to_row(kind, r) for r in p.get("rows") or []]
        if not rows:
            raise HTTPException(422, "一条都没有")
        for r in rows:
            if kind == "positions":
                check_holding(c, kind, r)
            db.insert_in_tx(c, kind, r)
    elif kind == "trade":
        row = to_row("trades", p["row"])
        check_holding(c, "trades", row)
        db.insert_in_tx(c, "trades", row)
    elif kind == "pay_loan":
        body = _parse(ConfirmLoanIn, {k: p.get(k) for k in ("period", "paid_on", "amount", "principal", "note")})
        db.insert_in_tx(c, "loan_payments", loan_payment_row(c, p["loan_id"], body))
    elif kind == "pay_through":  # 卡片上列的那几期，按应还日、计划的金额
        if not p.get("periods"):
            raise HTTPException(422, "一期都没有")
        for x in p["periods"]:
            body = _parse(ConfirmLoanIn, {"period": x["period"], "paid_on": x["due"], "amount": x["payment"]})
            db.insert_in_tx(c, "loan_payments", loan_payment_row(c, p["loan_id"], body))
    elif kind == "dca":
        body = _parse(ConfirmDcaIn, {"due": p.get("due"), "amount": p.get("amount")})
        db.insert_in_tx(c, "moves", dca_move_row(c, p["plan_id"], body))
    elif kind == "arrive":
        m = _current(c, "moves", p["move_id"], p.get("version"), replacing, "那笔汇款")
        fees = [*json.loads(m["fees"] or "[]"), *(p.get("fees") or [])]
        row = {**_cols(m, "moves"), "arrived_on": p.get("arrived_on"), "fees": fees,
               "to_amount": p["to_amount"] if p.get("to_amount") not in (None, "") else m["to_amount"]}
        db.update_in_tx(c, "moves", m["id"], to_row("moves", row), m["version"])
    elif kind == "dca_change":
        _change_plan(c, p, replacing)
    elif kind == "close_account":
        a = _current(c, "accounts", p["account_id"], p.get("version"), replacing, "这个账户")
        db.update_in_tx(c, "accounts", a["id"], to_row("accounts", {**_cols(a, "accounts"), "closed_on": p["closed_on"]}),
                        a["version"])
    elif kind == "account_new":
        db.insert_in_tx(c, "accounts", to_row("accounts", p["row"]))
    elif kind == "loan_new":
        db.insert_in_tx(c, "loans", to_row("loans", p["row"]))
    elif kind == "plan_new":
        db.insert_in_tx(c, "dca_plans", to_row("dca_plans", p["row"]))
    elif kind == "diary":
        _append_diary(c, p["day"], p["text"])
    elif kind == "trade_note":
        _add_note(c, p["account_id"], p["trade_id"], p["add"])
    elif kind in ("record_edit", "record_delete"):
        table = p["table"]
        if table not in ("moves", "balances", "trades"):
            raise HTTPException(422, f"改不了 {table}")
        r = _current(c, table, p["id"], p.get("version"), replacing, "那一条")
        if kind == "record_delete":
            db.delete_in_tx(c, table, r["id"], r["version"])
        else:
            row = {**_cols(r, table), **p["changes"]}
            if table == "moves":
                row["fees"] = json.loads(r["fees"] or "[]")
            row = to_row(table, row)
            if table == "trades":
                check_holding(c, table, row, r["id"])
            db.update_in_tx(c, table, r["id"], row, r["version"])
    elif kind == "month_accept":
        archive.accept(c, calc.today_bj(), p["month"])
    elif kind == "account_edit":
        a = _current(c, "accounts", p["account_id"], p.get("version"), replacing, "这个账户")
        db.update_in_tx(c, "accounts", a["id"], to_row("accounts", {**_cols(a, "accounts"), **p["changes"]}), a["version"])
    else:
        raise HTTPException(422, f"不认识的草稿：{kind}")


def _append_diary(c, day: str, text: str) -> None:
    """日记接在那天的后面：一行一段（Tiptap 的文档，和交易页上的日记一样）。"""
    row = c.execute("SELECT * FROM journal_days WHERE day = %s", (day,)).fetchone()
    doc = json.loads(row["body"]) if row else {"type": "doc", "content": []}
    doc.setdefault("content", []).extend(
        {"type": "paragraph", "content": [{"type": "text", "text": line}]} if line.strip() else {"type": "paragraph"}
        for line in text.splitlines())
    values = {"day": day, "body": json.dumps(doc, ensure_ascii=False), "updated_at": db.now_bj().isoformat(timespec="seconds")}
    if row is None:
        db.insert_in_tx(c, "journal_days", values)
    else:
        db.update_in_tx(c, "journal_days", row["id"], values, row["version"])


def _add_note(c, account_id: int, trade_id: str, add: dict) -> None:
    """一笔交易的笔记：说的话接在以前的笔记后面，犯的错并进去，打法、情绪、止损、目标价换成新说的；评分、已复盘不动。"""
    row = c.execute("SELECT * FROM trade_notes WHERE account_id = %s AND trade_id = %s", (account_id, trade_id)).fetchone()
    now = {k: row[k] for k in db.COLUMNS["trade_notes"]} if row else \
        {**dict.fromkeys(db.COLUMNS["trade_notes"]), "account_id": account_id, "trade_id": trade_id, "reviewed": 0}
    if add.get("note"):
        now["note"] = f"{now['note']}\n{add['note']}" if now["note"] else add["note"]
    for k in ("setup", "emotion", "stop", "target"):
        if add.get(k) not in (None, ""):
            now[k] = str(add[k])
    if add.get("mistakes"):
        had = json.loads(now["mistakes"] or "[]")
        now["mistakes"] = json.dumps([*had, *(m for m in add["mistakes"] if m not in had)], ensure_ascii=False)
    if row is None:
        db.insert_in_tx(c, "trade_notes", now)
    else:
        db.update_in_tx(c, "trade_notes", row["id"], now, row["version"])


def _current(c, table: str, id: int, version, replacing: bool, what: str) -> dict:
    row = db.get(c, table, id)
    if row is None:
        raise db.NotFound(f"{what}已经删掉了")
    if not replacing and version is not None and row["version"] != version:
        raise db.Conflict(f"{what}在页面上改过了，再说一次")
    return row


def _cols(row: dict, table: str) -> dict:
    return {k: row[k] for k in db.COLUMNS[table]}


def _change_plan(c, p: dict, replacing: bool) -> None:
    """定投暂停（从那天起不扣）、停掉（那天以前扣的是最后一次）、改金额（下一次扣起）、恢复。
    恢复：暂停的那段不能算成没确认、也不能补记，所以原来的计划到暂停前一天结束，从恢复那天起记成一个新的计划。"""
    plan = _current(c, "dca_plans", p["plan_id"], p.get("version"), replacing, "这个定投计划")
    row, act = _cols(plan, "dca_plans"), p["action"]
    on = calc.dayn(p.get("from_date"))
    paused = calc.dayn(plan["paused_on"])
    if act == "pause":
        row["paused_on"] = on
    elif act == "stop":
        last = on - timedelta(days=1)
        if paused and paused <= on:
            last = paused - timedelta(days=1)
        row.update(end_on=last, paused_on=None)
    elif act == "resume":
        if paused is None:
            raise db.Refused(f"{plan['name']}没暂停，不用恢复")
        row["paused_on"] = None
        if on > paused:
            row["end_on"] = paused - timedelta(days=1)
            again = {**_cols(plan, "dca_plans"), "start_on": on, "paused_on": None}
            db.insert_in_tx(c, "dca_plans", to_row("dca_plans", again))
    elif act == "amount":
        row["amount"] = p["amount"]
    else:
        raise HTTPException(422, f"不认识的改法：{act}")
    db.update_in_tx(c, "dca_plans", plan["id"], to_row("dca_plans", row), plan["version"])


def _undo_in_tx(c, target: dict) -> None:
    """把一张存过的草稿记进账本的那几条按修改记录倒着放回去；存了以后在页面上又改过的放不回去。"""
    for ref in reversed(target["saved"] or []):
        cid = ref.get("change") or _insert_change(c, ref)
        if ref["table"] == "dca_plans" and ref.get("op", "insert") == "insert":
            # 恢复时新加的计划：每个交易日自动记的、没改过的流水跟着删（和删计划一样，不进修改记录）；
            # 按月、按周的点过「已扣」的，或者单改过金额的，撤销不了
            plan = db.get(c, "dca_plans", ref["id"])
            auto = plan is not None and plan["freq"] == "daily"
            if db.rows(c, "SELECT id FROM moves WHERE dca_plan_id = %s" + (" AND version != 1" if auto else ""), (ref["id"],)):
                raise db.Refused("恢复以后已经记过扣款（或者单改过金额），在这里撤销不了，去账户里改")
            c.execute("DELETE FROM moves WHERE dca_plan_id = %s", (ref["id"],))
        db.revert_in_tx(c, cid, strict=True)


def _insert_change(c, ref: dict) -> int:
    """以前存的草稿只记了是哪张表的哪一条（都是新加的）：在修改记录里找加它的那一条。"""
    r = c.execute("SELECT id FROM changes WHERE tbl = %s AND pk = %s AND op = 'insert' ORDER BY id DESC LIMIT 1",
                  (ref["table"], str(ref["id"]))).fetchone()
    if r is None:
        raise db.Conflict("找不到那一条存的时候的记录，去页面上改")
    return r[0]


def _save_skip(c, d: dict, p: dict, target: dict | None, edited: dict | None, effect: str | None) -> dict:
    """每个交易日扣的定投标没扣、撤销标的没扣：标完要按计划把扣款重新记到今天，不在事务里（和页面上一样）。"""
    if d["kind"] == "dca_skip":
        if target is not None:
            raise db.Refused("没扣的日子改不了，撤销那一张再说一次")
        skip_dca_day(c, p["plan_id"], _parse(SkipDcaIn, {"due": p.get("due")}))
        refs = [{"table": "dca_skips", "plan_id": p["plan_id"], "due": p["due"]}]
    else:
        ref = target["saved"][0]
        skip_dca_day(c, ref["plan_id"], _parse(SkipDcaIn, {"due": ref["due"], "skipped": False}))
        refs = [{"table": "dca_skips", "plan_id": ref["plan_id"], "due": ref["due"], "op": "unskip"}]
    with c.transaction():
        chat.mark_saved_in_tx(c, d["id"], edited, refs, target, effect)
    return chat.get_draft(c, d["id"])


def _parse(model: type[BaseModel], body: dict) -> BaseModel:
    try:
        return model.model_validate(body)
    except ValidationError as e:
        raise HTTPException(422, "；".join(_err(x) for x in e.errors()))


if os.environ.get("TRADELEDGER_FAKE_MARKET"):  # 检查页面：交易日志的行情也用编的，不联网
    from .journal import fake_market

    fake_market.install()

# 检查页面（编的库）不连飞书：编的 App ID 不往飞书发；真的 App ID 两处连着，飞书随便挑一条推，会被检查页面截走
app = create_app(auto_refresh=True, feishu_start=not os.environ.get("TRADELEDGER_FAKE_MARKET"))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("tradeledger.server:app", host="127.0.0.1", port=PORT)
