"""接口（方案第 12、14 节）：GET /api/summary 整页的数；各张表的增改删；确认还款、定投；汇率手填；备份。

只监听 127.0.0.1:8100，只认 Host 是 127.0.0.1:8100 或 localhost:8100 的请求；改东西的请求还要是 JSON、
Origin（有的话）是本站，别的网页借你的浏览器来读、来改都不行。
"""

from __future__ import annotations

import os
import threading
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from . import backup as backup_mod
from . import calc, db, market, polaris

PORT = int(os.environ.get("LEDGER_PORT", "8100"))
DIST = db.ROOT / "frontend" / "dist"
TABS = ["overview", "loans", "accounts", "moves", "rates"]
REFRESH_MIN_SECONDS = 60

Currency = Field(pattern=r"^[A-Z]{3}$")


# ---------- 各张表的字段 ----------

class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    region: Literal["cn", "hk", "us", "other"]
    kind: Literal["bank", "broker", "fund", "wealth", "other"]
    method: Literal["polaris", "holdings", "balance"]
    last4: str | None = Field(default=None, pattern=r"^[0-9A-Za-z]{1,4}$")
    note: str | None = None
    closed_on: date | None = None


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


class LoanPaymentIn(BaseModel):
    loan_id: int
    period: int | None = Field(default=None, gt=0)
    paid_on: date
    amount: Decimal = Field(ge=0)
    kind: Literal["scheduled", "prepay"]
    recalc: Literal["shorten", "reduce"] | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _period(self):
        if (self.kind == "scheduled") != (self.period is not None):
            raise ValueError("按期还款要写第几期，提前还款不写")
        return self


class BalanceIn(BaseModel):
    account_id: int
    currency: str = Currency
    on_date: date
    amount: Decimal
    is_opening: bool = False
    opening_invested: Decimal | None = None


class PositionIn(BaseModel):
    account_id: int
    on_date: date
    symbol: str = Field(min_length=1, max_length=20)
    quantity: Decimal = Field(ge=0)

    @field_validator("symbol")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()


class DcaPlanIn(BaseModel):
    account_id: int
    name: str = Field(min_length=1, max_length=60)
    symbol: str | None = None
    amount: Decimal = Field(gt=0)
    currency: str = Currency
    from_account: int | None = None
    freq: Literal["monthly", "weekly", "biweekly"]
    day: int = Field(ge=1, le=31)
    start_on: date
    end_on: date | None = None
    paused_on: date | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _day(self):
        if self.freq != "monthly" and self.day > 7:
            raise ValueError("每周、每两周的定投写星期几（1 是周一，7 是周日）")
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
    note: str | None = None

    @model_validator(mode="after")
    def _sides(self):
        if self.from_account is None and self.to_account is None and not self.is_opening:
            raise ValueError("从、到至少有一边是账户")
        if self.from_account is not None and self.from_account == self.to_account and self.from_currency == self.to_currency:
            raise ValueError("同一个账户同一种货币，不是一条流水")
        if self.arrived_on and self.arrived_on < self.on_date:
            raise ValueError("到账日期早于汇出日期")
        return self


class ForeignIncomeIn(BaseModel):
    account_id: int
    year: int = Field(ge=2000, le=2100)
    currency: str = Currency
    realized: Decimal | None = None
    dividends: Decimal | None = None
    tax_withheld: Decimal | None = Field(default=None, ge=0)
    source: str | None = None
    note: str | None = None


MODELS: dict[str, type[BaseModel]] = {
    "accounts": AccountIn, "loans": LoanIn, "loan_payments": LoanPaymentIn, "balances": BalanceIn,
    "positions": PositionIn, "dca_plans": DcaPlanIn, "moves": MoveIn, "foreign_income": ForeignIncomeIn,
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


class ConfirmThroughIn(BaseModel):
    until: date | None = None


class ConfirmDcaIn(BaseModel):
    due: date
    on_date: date | None = None
    amount: Decimal | None = Field(default=None, gt=0)


class RateIn(BaseModel):
    cny: Decimal = Field(gt=0)


class PolarisManualIn(BaseModel):
    day: date
    equity: Decimal
    deposits: Decimal


class BackupIn(BaseModel):
    folder: str | None = None


# ---------- app ----------

def create_app(db_path: str | Path | None = None, port: int = PORT, static_dir: Path | None = DIST,
               fetch_chart=None, fetch_polaris=None) -> FastAPI:
    app = FastAPI(title="ledger", docs_url=None, redoc_url=None, openapi_url=None)
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}
    refresh_lock = threading.Lock()
    last_refresh = {"t": 0.0, "result": None}

    def conn():
        return db.connect(db_path or db.db_path())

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

    @app.exception_handler(backup_mod.BackupError)
    async def _bk(_, e):
        return JSONResponse({"detail": str(e)}, status_code=422)

    # 整页的数
    @app.get("/api/summary")
    def summary():
        c = conn()
        try:
            return calc.plain(calc.build_summary(db.load_all(c), calc.today_bj(), db.now_bj()))
        finally:
            c.close()

    # 取汇率、价格、嘉信。开着页面时几分钟一次；一分钟内重复的不再去取
    @app.post("/api/refresh")
    def refresh(force: bool = False):
        with refresh_lock:
            if not force and time.time() - last_refresh["t"] < REFRESH_MIN_SECONDS and last_refresh["result"]:
                return {**last_refresh["result"], "cached": True}
            c = conn()
            try:
                m = market.refresh(c, calc.today_bj(), **({"fetch": fetch_chart} if fetch_chart else {}))
                p = polaris.refresh(c, **({"fetch": fetch_polaris} if fetch_polaris else {}))
            finally:
                c.close()
            result = calc.plain({"market": m, "polaris": {k: v for k, v in p.items() if k != "latest"}})
            last_refresh.update(t=time.time(), result=result)
            return result

    # 还款：点「已还」，或者填实际金额
    @app.post("/api/loans/{id}/confirm")
    def confirm_loan(id: int, body: ConfirmLoanIn):
        c = conn()
        try:
            loan, s = _schedule(c, id)
            p = next((p for p in s["periods"] if p["period"] == body.period), None)
            if p is None:
                raise HTTPException(422, f"没有第 {body.period} 期")
            if p["confirmed"]:
                raise db.Conflict(f"第 {body.period} 期已经确认过了")
            row = {"loan_id": id, "period": body.period, "paid_on": (body.paid_on or p["due"]).isoformat(),
                   "amount": str(body.amount if body.amount is not None else p["payment"]), "kind": "scheduled",
                   "recalc": body.recalc, "note": body.note}
            return calc.plain(db.insert(c, "loan_payments", row))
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
            plan = db.get(c, "dca_plans", id)
            if plan is None:
                raise db.NotFound(f"没有编号 {id} 的定投计划")
            if body.due not in calc.dca_dues(plan, body.due, body.due):
                raise HTTPException(422, f"{body.due} 不是这个计划的扣款日")
            amount = str(body.amount if body.amount is not None else plan["amount"])
            row = {"on_date": (body.on_date or body.due).isoformat(), "from_account": plan["from_account"],
                   "from_currency": plan["currency"], "from_amount": amount, "to_account": plan["account_id"],
                   "to_currency": plan["currency"], "to_amount": amount, "arrived_on": None, "fees": [],
                   "is_opening": False, "dca_plan_id": id, "dca_due": body.due.isoformat(), "note": None}
            try:
                return calc.plain(db.insert(c, "moves", row))
            except Exception as e:
                if "UNIQUE" in str(e):
                    raise db.Conflict("这一期已经确认过了")
                raise
        finally:
            c.close()

    # 汇率手填：标「手填」，不再被 Yahoo 覆盖；去掉手填以后下次刷新补回来
    @app.put("/api/rates/{currency}/{on_date}")
    def set_rate(currency: str, on_date: date, body: RateIn):
        if not currency.isalpha() or len(currency) != 3:
            raise HTTPException(422, "币种写三个字母")
        c = conn()
        try:
            db.set_manual_rate(c, on_date.isoformat(), currency.upper(), str(body.cny))
            return {"ok": True}
        finally:
            c.close()

    @app.delete("/api/rates/{currency}/{on_date}")
    def clear_rate(currency: str, on_date: date):
        c = conn()
        try:
            db.clear_manual_rate(c, on_date.isoformat(), currency.upper())
            return {"ok": True}
        finally:
            c.close()

    @app.post("/api/polaris/manual")
    def polaris_manual(body: PolarisManualIn):
        c = conn()
        try:
            return calc.plain(polaris.add_manual(c, body.day.isoformat(), str(body.equity), str(body.deposits)))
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

    @app.post("/api/backup")
    def do_backup(body: BackupIn):
        c = conn()
        try:
            return backup_mod.backup(c, body.folder)
        finally:
            c.close()

    # 通用的增改删（放在最后，上面那些具体的路径先匹配）
    @app.post("/api/{table}")
    async def create(table: str, request: Request):
        _known(table)
        row = to_row(table, await request.json())
        c = conn()
        try:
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
            return calc.plain(db.update(c, table, id, row, version))
        finally:
            c.close()

    @app.delete("/api/{table}/{id}")
    def remove(table: str, id: int, version: int | None = None):
        _known(table)
        c = conn()
        try:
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


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("ledger.server:app", host="127.0.0.1", port=PORT)
