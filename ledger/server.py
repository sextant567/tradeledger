"""接口（方案第 12、14 节）：GET /api/summary 整页的数；GET /api/monthly 每月对账；各张表的增改删；确认还款、定投。

只监听 127.0.0.1:8100，只认 Host 是 127.0.0.1:8100 或 localhost:8100 的请求；改东西的请求还要是 JSON、
Origin（有的话）是本站，别的网页借你的浏览器来读、来改都不行。
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from . import calc, chat, clock, db, dca, holidays, institutions, market, monthly, polaris

PORT = int(os.environ.get("LEDGER_PORT", "8100"))
DIST = db.ROOT / "frontend" / "dist"
TABS = ["overview", "monthly", "loans", "accounts", "moves", "rates", "chat"]
# 汇率、价格、嘉信一小时取一次（开着的服务在后台取，页面没开也取）；上次有没取到的，5 分钟以后再试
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
    kind: Literal["bank", "broker", "fund", "wealth", "other"]
    # 记法 10-28 起不分了：任何账户都能填余额、记持仓，都存成 balance（以前的 holdings 也认，存成 balance）；
    # polaris 是自动同步的那条，加不了、改不成（db.insert、db.update 里拦）
    method: Literal["polaris", "holdings", "balance"] = "balance"
    last4: str | None = Field(default=None, pattern=r"^[0-9A-Za-z]{1,4}$")
    note: str | None = None
    closed_on: date | None = None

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
    # 外面进来的才有：工资、奖金……，每月对账按它分开写；空着的算「其他存入」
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


MODELS: dict[str, type[BaseModel]] = {
    "accounts": AccountIn, "loans": LoanIn, "loan_payments": LoanPaymentIn, "balances": BalanceIn,
    "positions": PositionIn, "trades": TradeIn, "dca_plans": DcaPlanIn, "moves": MoveIn,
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


class ChatSendIn(BaseModel):
    chat_id: int | None = None  # 空着是开一个新对话
    text: str = Field(min_length=1, max_length=2000)


class ChatRenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=60)


class DraftSaveIn(BaseModel):
    payload: dict | None = None  # 页面上「改一下」改过的；空着按草稿存


# ---------- app ----------

def create_app(db_path: str | Path | None = None, port: int = PORT, static_dir: Path | None = DIST,
               fetch_chart=None, fetch_polaris=None, ask_clock=None, fetch_holidays=None,
               auto_refresh: bool = False, ask_llm=None, key_file: Path = chat.KEY_FILE) -> FastAPI:
    """auto_refresh：起来以后在后台每小时取一次汇率、价格、嘉信、放假安排（常驻的服务开着，测试不开）。
    ask_llm：对话页签问模型用的（测试换成编好的回答）；没给就用 key_file 里的 key 调智谱。"""
    refresh_lock = threading.Lock()
    last_refresh = {"t": 0.0, "result": None, "wanted": None}
    stop = threading.Event()

    def conn():
        return db.connect(db_path or db.db_path())

    def wanted(c) -> str:
        """要取哪些：用到的货币、代码各从哪天起，要哪几年的放假安排。"""
        data, today = db.load_all(c), calc.today_bj()
        return repr((calc.currencies_in_use(data), calc.symbols_in_use(data, today), holidays.years_needed(data, today)))

    def do_refresh(force: bool = False) -> dict:
        """离上次取不到一小时的不再去取，用上次的结果；上次有没取到的 5 分钟以后再试。force 是点了「刷新汇率」。
        要取的变了（加了外币、持仓、每个交易日扣的定投）马上取，不等一小时。"""
        with refresh_lock:
            prev = last_refresh["result"]
            c = conn()
            try:
                if prev and not force and wanted(c) == last_refresh["wanted"]:
                    failed = prev["market"]["errors"] or prev["polaris"].get("error") or prev["holidays"]["errors"]
                    if time.time() - last_refresh["t"] < (RETRY_SECONDS if failed else REFRESH_SECONDS):
                        return {**prev, "cached": True}
                m = market.refresh(c, calc.today_bj(), **({"fetch": fetch_chart} if fetch_chart else {}))
                p = polaris.refresh(c, **({"fetch": fetch_polaris} if fetch_polaris else {}))
                h = holidays.refresh(c, calc.today_bj(), **({"fetch": fetch_holidays} if fetch_holidays else {}))
                # 取完再记：取到的价格也算进「用到的货币从哪天起」，取完以前记的下次会对不上、白取一遍
                now_wanted = wanted(c)
            finally:
                c.close()
            result = calc.plain({"market": m, "polaris": {k: v for k, v in p.items() if k != "latest"}, "holidays": h})
            last_refresh.update(t=time.time(), result=result, wanted=now_wanted)
            return result

    def loop():
        while not stop.is_set():
            try:
                do_refresh()
            except Exception:  # 库一时打不开之类的，下一轮再试，线程不停
                pass
            stop.wait(TICK_SECONDS)

    @asynccontextmanager
    async def lifespan(_):
        if auto_refresh:
            threading.Thread(target=loop, name="ledger-refresh", daemon=True).start()
        yield
        stop.set()

    app = FastAPI(title="ledger", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}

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
        return await call_next(request)

    @app.exception_handler(db.NotFound)
    async def _nf(_, e):
        return JSONResponse({"detail": str(e)}, status_code=404)

    @app.exception_handler(db.Conflict)
    async def _cf(_, e):
        return JSONResponse({"detail": str(e)}, status_code=409)

    @app.exception_handler(db.Refused)
    async def _rf(_, e):
        return JSONResponse({"detail": str(e)}, status_code=422)

    # 整页的数；base 是汇总、折算用的本位币（页面右上角切换）
    @app.get("/api/summary")
    def summary(base: str = "CNY"):
        if base not in BASES:
            raise HTTPException(422, f"本位币只能是 {'、'.join(BASES)}")
        c = conn()
        try:
            today = calc.today_bj()
            dca.sync(c, today)  # 每个交易日扣的定投记到今天
            data = db.load_all(c)
            s = calc.build_summary(data, today, db.now_bj(), base=base)
            return calc.plain(monthly.add_to_summary(s, data, today))
        finally:
            c.close()

    # 「每月」页签：每月的账和净资产涨跌从哪来
    @app.get("/api/monthly")
    def monthly_report(base: str = "CNY"):
        if base not in BASES:
            raise HTTPException(422, f"本位币只能是 {'、'.join(BASES)}")
        c = conn()
        try:
            dca.sync(c, calc.today_bj())
            return calc.plain(monthly.build_monthly(db.load_all(c), calc.today_bj(), base))
        finally:
            c.close()

    # 常用机构清单：写在代码里，不在库里
    @app.get("/api/institutions")
    def institution_list():
        return institutions.INSTITUTIONS

    # 打开页面时问一下（一小时内取过的不再去取）；点「刷新汇率」是 force
    @app.post("/api/refresh")
    def refresh(force: bool = False):
        return do_refresh(force)

    # 右上角的时钟：问授时服务器电脑的时钟差多少（页面打开时问，之后十分钟一次）；没问到不算出错，页面上标一下
    @app.get("/api/clock")
    def clock_sync():
        try:
            return clock.sync(**({"ask": ask_clock} if ask_clock else {}))
        except clock.ClockError as e:
            return {"error": str(e)}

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
            until = body.until or (calc.today_bj().replace(day=1) - timedelta(days=1))
            loan, s = _schedule(c, id)
            done = []
            for p in s["periods"]:
                if p["due"] <= until and not p["confirmed"]:
                    done.append(db.insert(c, "loan_payments", {
                        "loan_id": id, "period": p["period"], "paid_on": p["due"].isoformat(),
                        "amount": str(p["payment"]), "kind": "scheduled", "recalc": None, "note": None}))
            return {"confirmed": len(done)}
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

    def ask(msgs, tools):
        if ask_llm is not None:
            return ask_llm(msgs, tools)
        # key 配在后台（data/glm.key 一行，每次都重新读，改了不用重启）；页面上没有填 key 的地方
        k = chat.key(key_file)
        if k is None:
            raise HTTPException(422, "还没配智谱的 key：在后台的 data/glm.key 里放一行 key（不用重启）")
        return chat.ask_glm(msgs, tools, k)

    # 历史会话（最近说过话的在上面）
    @app.get("/api/chat")
    def chat_home():
        c = conn()
        try:
            return {"chats": chat.list_chats(c)}
        finally:
            c.close()

    # 说一句；智谱那边没回成的什么都不存（502，页面上写原因）
    @app.post("/api/chat/send")
    def chat_send(body: ChatSendIn):
        c = conn()
        try:
            return calc.plain(chat.reply(c, body.chat_id, body.text, ask, to_row))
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
            d = chat.get_draft(c, id)
            if d["status"] != "pending":
                raise db.Conflict("这张已经存过了" if d["status"] == "saved" else "这张说了不要，要记就再说一次")
            payload = body.payload if body.payload is not None else d["payload"]
            saved = _save_draft(c, d["kind"], payload)
            return calc.plain(chat.mark_draft(c, id, "saved", final=body.payload, saved=saved))
        finally:
            c.close()

    @app.post("/api/chat/drafts/{id}/drop")
    def draft_drop(id: int):
        c = conn()
        try:
            if chat.get_draft(c, id)["status"] != "pending":
                raise db.Conflict("这张已经存过了")
            return calc.plain(chat.mark_draft(c, id, "dropped"))
        finally:
            c.close()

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
                    if db.rows(c, "SELECT id FROM moves WHERE dca_plan_id = ? AND version != 1", (id,)):
                        raise db.Refused("这个计划有单改过金额的流水，删不了；不用了填「结束」的日期")
                    # 自动记的流水（没改过的）跟着删，不进修改记录；把计划放回去时会再记上
                    with c:
                        for m in dca.auto_moves(c, id):
                            c.execute("DELETE FROM moves WHERE id = ?", (m["id"],))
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

    return app


def _known(table: str) -> None:
    if table not in MODELS:
        raise HTTPException(404, f"没有 {table}")


def _schedule(c, loan_id: int):
    loan = db.get(c, "loans", loan_id)
    if loan is None:
        raise db.NotFound(f"没有编号 {loan_id} 的贷款")
    pays = db.rows(c, "SELECT * FROM loan_payments WHERE loan_id = ?", (loan_id,))
    return loan, calc.loan_schedule(loan, pays, calc.today_bj())


def check_holding(c, table: str, row: dict, id: int | None = None) -> None:
    """改持仓、买卖存之前（方案第 5 节「股票」）：自动同步的那条不记；已经取到价格的，买卖的币种要和价格的一样
    （成本和市值才比得了）；卖的不能比那天有的多。id 是改的那一条（算那天有多少股时不算它）。"""
    a = db.get(c, "accounts", row["account_id"])
    if a is None:
        raise db.NotFound(f"没有编号 {row['account_id']} 的账户")
    if a["method"] == "polaris":
        raise db.Refused(f"{a['name']}从 Polaris 自动同步净值，不记持仓、买卖")
    if table != "trades":
        return
    p = db.rows(c, "SELECT currency FROM prices WHERE symbol = ? ORDER BY on_date DESC LIMIT 1", (row["symbol"],))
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


def confirm_loan_payment(c, id: int, body: ConfirmLoanIn) -> dict:
    """「已还」：按计划的金额和日期记一条；填了就按填的。"""
    loan, s = _schedule(c, id)
    p = next((p for p in s["periods"] if p["period"] == body.period), None)
    if p is None:
        raise HTTPException(422, f"没有第 {body.period} 期")
    if p["confirmed"]:
        raise db.Conflict(f"第 {body.period} 期已经确认过了")
    row = to_row("loan_payments", {
        "loan_id": id, "period": body.period, "paid_on": body.paid_on or p["due"],
        "amount": body.amount if body.amount is not None else p["payment"], "kind": "scheduled",
        "recalc": body.recalc, "note": body.note, "principal": body.principal})
    return db.insert(c, "loan_payments", row)


def confirm_dca_due(c, id: int, body: ConfirmDcaIn) -> dict:
    """按月、按周的定投点「已扣」：记一条从扣款账户到定投账户的流水。"""
    plan = db.get(c, "dca_plans", id)
    if plan is None:
        raise db.NotFound(f"没有编号 {id} 的定投计划")
    if plan["freq"] == "daily":
        raise HTTPException(422, "每个交易日扣的定投自动记，不用点「已扣」；没扣的那天在账户里标出来")
    if body.due not in calc.dca_dues(plan, body.due, body.due):
        raise HTTPException(422, f"{body.due} 不是这个计划的扣款日")
    amount = str(body.amount if body.amount is not None else plan["amount"])
    row = {"on_date": (body.on_date or body.due).isoformat(), "from_account": plan["from_account"],
           "from_currency": plan["currency"], "from_amount": amount, "to_account": plan["account_id"],
           "to_currency": plan["currency"], "to_amount": amount, "arrived_on": None, "fees": [],
           "is_opening": False, "dca_plan_id": id, "dca_due": body.due.isoformat(), "note": None}
    try:
        return db.insert(c, "moves", row)
    except Exception as e:
        if "UNIQUE" in str(e):
            raise db.Conflict("这一期已经确认过了")
        raise


def skip_dca_day(c, id: int, body: SkipDcaIn) -> None:
    """每个交易日扣的定投标那天没扣（或者改回扣了），再按计划把扣款记到今天。"""
    plan = db.get(c, "dca_plans", id)
    if plan is None:
        raise db.NotFound(f"没有编号 {id} 的定投计划")
    if plan["freq"] != "daily":
        raise HTTPException(422, "只有每个交易日扣的定投标没扣；别的没扣就别点「已扣」")
    due = body.due.isoformat()
    row = next(iter(db.rows(c, "SELECT * FROM dca_skips WHERE plan_id = ? AND due = ?", (id, due))), None)
    if body.skipped and row is None:
        cal = calc.trading_days(db.load_all(c))
        if body.due not in calc.dca_dues(plan, body.due, body.due, cal):
            raise HTTPException(422, f"{body.due} 不是这个计划扣款的日子")
        db.insert(c, "dca_skips", {"plan_id": id, "due": due, "note": None})
    elif not body.skipped and row is not None:
        db.delete(c, "dca_skips", row["id"])
    dca.sync(c, calc.today_bj())


def _save_draft(c, kind: str, p: dict) -> list[dict]:
    """对话里的草稿点了「存」：写进对应的表，返回记进了哪张表的哪几条。几条的（填余额、改持仓）一起存，有一条不行就都不存。"""
    def ref(table: str, row: dict) -> dict:
        return {"table": table, "id": row["id"]}

    try:
        if kind in ("move", "income"):
            return [ref("moves", db.insert(c, "moves", to_row("moves", p["row"])))]
        if kind == "prepay":
            row = to_row("loan_payments", {**p["row"], "kind": "prepay", "period": None})
            return [ref("loan_payments", db.insert(c, "loan_payments", row))]
        if kind in ("balances", "positions"):
            rows = [to_row(kind, r) for r in p.get("rows") or []]
            if not rows:
                raise HTTPException(422, "一条都没有")
            if kind == "positions":
                for r in rows:
                    check_holding(c, kind, r)
            with c:
                return [ref(kind, db.insert_in_tx(c, kind, r)) for r in rows]
        if kind == "trade":
            row = to_row("trades", p["row"])
            check_holding(c, "trades", row)
            return [ref("trades", db.insert(c, "trades", row))]
        if kind == "pay_loan":
            body = _parse(ConfirmLoanIn, {k: p.get(k) for k in ("period", "paid_on", "amount", "principal", "note")})
            return [ref("loan_payments", confirm_loan_payment(c, p["loan_id"], body))]
        if kind == "dca":
            body = _parse(ConfirmDcaIn, {"due": p.get("due"), "amount": p.get("amount")})
            return [ref("moves", confirm_dca_due(c, p["plan_id"], body))]
        if kind == "dca_skip":
            skip_dca_day(c, p["plan_id"], _parse(SkipDcaIn, {"due": p.get("due")}))
            return [{"table": "dca_skips", "plan_id": p["plan_id"], "due": p["due"]}]
    except KeyError:
        raise HTTPException(422, "这张草稿缺了东西，再说一次让它重新填")
    except sqlite3.IntegrityError:
        raise db.Refused("账户、贷款或者定投计划对不上（可能刚删掉了），改一下再存")
    raise HTTPException(422, f"不认识的草稿：{kind}")


def _parse(model: type[BaseModel], body: dict) -> BaseModel:
    try:
        return model.model_validate(body)
    except ValidationError as e:
        raise HTTPException(422, "；".join(_err(x) for x in e.errors()))


app = create_app(auto_refresh=True)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("ledger.server:app", host="127.0.0.1", port=PORT)
