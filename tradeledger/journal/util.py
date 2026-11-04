"""数值清洗：把 numpy / pandas 的数值转成可 JSON 序列化的 float，缺失值统一为 None。"""
from __future__ import annotations

import math
from typing import Any


def clean(x: Any) -> float | None:
    if x is None:
        return None
    try:
        value = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(value) or math.isinf(value) else value


def num(x: Any, digits: int = 2) -> float | None:
    value = clean(x)
    return None if value is None else round(value, digits)


def pct(x: Any, digits: int = 2) -> float | None:
    """0.1234 → 12.34"""
    value = clean(x)
    return None if value is None else round(value * 100, digits)


def billions(x: Any, digits: int = 2) -> float | None:
    value = clean(x)
    return None if value is None else round(value / 1e9, digits)


def div(a: Any, b: Any) -> float | None:
    a, b = clean(a), clean(b)
    if a is None or b is None or b == 0:
        return None
    return a / b


def ratio(a: Any, b: Any) -> float | None:
    """a / b - 1，即 a 相对 b 的变化率。"""
    value = div(a, b)
    return None if value is None else value - 1
