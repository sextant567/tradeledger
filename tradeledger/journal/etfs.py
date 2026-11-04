"""ETF 资料（etfs.csv，按 Yahoo 核对过的 404 只）：现金类、杠杆和反向 ETF 跟踪什么、几倍，指数和行业 ETF 的板块归类。
代码里用的 CASH_LIKE、LEVERAGED、FUND_BUCKETS 是这份的三个视图。第一版不做编辑页，要加的改 csv。
"""
from __future__ import annotations

import csv
import threading
from collections.abc import Iterable, Iterator, Mapping, Set
from dataclasses import dataclass
from datetime import date
from pathlib import Path

SEED = Path(__file__).parent / "etfs.csv"
SEED_CHECKED = date(2026, 10, 23)
CATEGORIES = ("美股指数", "海外指数", "行业", "主题", "债券", "现金类", "商品", "外汇", "波动率", "加密", "个股杠杆")
STATUSES = ("在交易", "查不到")


@dataclass(frozen=True)
class Etf:
    symbol: str
    target: str               # 跟踪的标的：普通 ETF 是自己，杠杆 ETF 是对应的普通 ETF 或股票
    leverage: float = 1.0     # 每天的目标倍数，反向是负数
    bucket: str = ""          # 板块归类（半导体、科技……、大盘指数、债券……）；空的按 target 的归类
    cash_like: bool = False   # 当现金用的短债 ETF：不算仓位、不打交易标签
    name: str = ""
    category: str = ""
    source: str = ""
    status: str = "在交易"
    checked: date | None = None


def seed() -> list[Etf]:
    """随代码的种子数据。"""
    with SEED.open(encoding="utf-8", newline="") as f:
        return [Etf(symbol=r["symbol"], target=r["target"], leverage=float(r["leverage"]), bucket=r["bucket"],
                    cash_like=r["cash_like"] == "true", name=r["name"], category=r["category"], source="手工整理",
                    checked=SEED_CHECKED) for r in csv.DictReader(f)]


class _Registry:
    """现在用的一份，按代码查；换的时候整份换（use），三个视图的底下数据一起换。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: dict[str, Etf] | None = None
        self.cash_like: frozenset[str] = frozenset()
        self.leveraged: dict[str, tuple[str, float]] = {}
        self.buckets: dict[str, str] = {}

    def use(self, rows: Iterable[Etf]) -> None:
        found = {e.symbol: e for e in rows}
        with self._lock:
            self._rows = found
            self.cash_like = frozenset(s for s, e in found.items() if e.cash_like)
            self.leveraged = {s: (e.target, e.leverage) for s, e in found.items() if e.leverage != 1}
            self.buckets = {s: e.bucket for s, e in found.items() if e.bucket}

    def ready(self) -> _Registry:
        if self._rows is None:
            self.use(seed())
        return self

    def rows(self) -> dict[str, Etf]:
        return self.ready()._rows or {}


_registry = _Registry()


def use(rows: Iterable[Etf]) -> None:
    """换成这一份（读配置时从库里读到的、网站上刚改过的）。"""
    _registry.use(rows)


def get(symbol: str) -> Etf | None:
    return _registry.rows().get(symbol)


def all_etfs() -> list[Etf]:
    return sorted(_registry.rows().values(), key=lambda e: e.symbol)


class _CashLike(Set):
    """当现金用的短债 ETF 的代码（cash_like）。"""

    def __contains__(self, symbol: object) -> bool:
        return symbol in _registry.ready().cash_like

    def __iter__(self) -> Iterator[str]:
        return iter(_registry.ready().cash_like)

    def __len__(self) -> int:
        return len(_registry.ready().cash_like)

    @classmethod
    def _from_iterable(cls, it):  # 和别的集合取并集、交集时给出普通的 frozenset
        return frozenset(it)


class _Leveraged(Mapping):
    """杠杆和反向 ETF：代码 → (跟踪的标的, 倍数)，倍数不等于 1 的那些。"""

    def __getitem__(self, symbol: str) -> tuple[str, float]:
        return _registry.ready().leveraged[symbol]

    def __iter__(self) -> Iterator[str]:
        return iter(_registry.ready().leveraged)

    def __len__(self) -> int:
        return len(_registry.ready().leveraged)


class _Buckets(Mapping):
    """指数、行业这些 ETF 归哪一类：代码 → 归类，写了归类的那些（杠杆 ETF 没写，跟着它跟踪的标的走）。"""

    def __getitem__(self, symbol: str) -> str:
        return _registry.ready().buckets[symbol]

    def __iter__(self) -> Iterator[str]:
        return iter(_registry.ready().buckets)

    def __len__(self) -> int:
        return len(_registry.ready().buckets)


CASH_LIKE = _CashLike()
LEVERAGED = _Leveraged()
FUND_BUCKETS = _Buckets()
