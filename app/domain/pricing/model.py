"""The pricing vocabulary: a rate row, a person being priced, and the result."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.domain.errors import ValidationFailed
from app.domain.money import Money

PERIODS = ("year", "month", "trip")


@dataclass(frozen=True)
class Rate:
    method: str  # fixed | percent_of_value
    criteria: Mapping[str, Any]
    amount: Decimal


@dataclass(frozen=True)
class MemberInfo:
    kind: str  # self | spouse | child | parent
    age: int | None
    label: str = ""


@dataclass(frozen=True)
class PriceBreakdown:
    gross: Money
    period: str
    lines: tuple[tuple[str, Money], ...] = ()


def select_rate(rates: Sequence[Rate], values: Mapping[str, Any]) -> Rate | None:
    """The most specific rate whose criteria all hold. age_min/age_max are a range test on values['age']."""
    best: Rate | None = None
    for r in rates:
        ok = True
        for key, want in r.criteria.items():
            if key == "age_min":
                ok = values.get("age") is not None and values["age"] >= want
            elif key == "age_max":
                ok = values.get("age") is not None and values["age"] <= want
            else:
                ok = key in values and values[key] == want
            if not ok:
                break
        if ok and (best is None or len(r.criteria) > len(best.criteria)):
            best = r
    return best


def _decimal(value: Any, name: str, *, lo: Decimal, hi: Decimal) -> Decimal:
    if isinstance(value, bool | float):
        raise ValidationFailed(f"{name} must be a number given as text or integer")
    try:
        d = Decimal(str(value))
    except Exception as exc:  # noqa: BLE001
        raise ValidationFailed(f"{name} is not a valid number") from exc
    if not d.is_finite() or d < lo or d > hi:
        raise ValidationFailed(f"{name} must be between {lo} and {hi}")
    return d
