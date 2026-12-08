"""Payroll deductions: the state machine of one deduction line, and how a premium becomes a schedule.

A deduction line is one month's amount for one policy. The first falls in the month after issue; the
others follow at the frequency the employee chose, so an exact total is always collected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from app.domain.errors import Conflict, ValidationFailed
from app.domain.money import Money

# The wording the employee agrees to is shown by the front end; the version is stored with the consent.
CONSENT_TEXT_VERSION = "2026-12-v1"

FREQUENCY_COUNT = {"monthly": 12, "quarterly": 4, "half_yearly": 2, "annual": 1}
ALLOWED_FREQUENCIES = {"year": ("monthly", "quarterly", "half_yearly", "annual"), "month": ("monthly",), "trip": ("annual",)}
_PERIOD = re.compile(r"([0-9]{4})-(0[1-9]|1[0-2])")


class DeductionStatus(StrEnum):
    SCHEDULED = "scheduled"
    APPROVED = "approved"
    DEDUCTED = "deducted"
    FAILED = "failed"
    CANCELLED = "cancelled"


S = DeductionStatus

TRANSITIONS: dict[DeductionStatus, frozenset[DeductionStatus]] = {
    S.SCHEDULED: frozenset({S.APPROVED, S.CANCELLED}),
    S.APPROVED: frozenset({S.DEDUCTED, S.FAILED, S.CANCELLED}),
    S.FAILED: frozenset({S.SCHEDULED, S.CANCELLED}),  # a failed deduction can be tried again in a later run
    S.DEDUCTED: frozenset(),
    S.CANCELLED: frozenset(),
}


def ensure_deduction_transition(current: str, target: DeductionStatus) -> None:
    try:
        cur = DeductionStatus(current)
    except ValueError as exc:
        raise Conflict(f"Unknown deduction status {current!r}") from exc
    if target not in TRANSITIONS[cur]:
        raise Conflict(f"A deduction that is {cur.value} cannot become {target.value}")


@dataclass(frozen=True)
class Instalment:
    period: date
    amount: Money


def parse_period(text: str) -> date:
    """'2026-12' means December 2026, stored as its first day."""
    m = _PERIOD.fullmatch(text) if isinstance(text, str) else None
    if not m or int(m.group(1)) < 2000:
        raise ValidationFailed("The period must look like 2026-12")
    return date(int(m.group(1)), int(m.group(2)), 1)


def add_months(start: date, months: int) -> date:
    index = start.year * 12 + (start.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def first_deduction_period(issued_on: date) -> date:
    return add_months(issued_on.replace(day=1), 1)


def _check(kind: str, frequency: str) -> None:
    if kind not in ALLOWED_FREQUENCIES or frequency not in ALLOWED_FREQUENCIES[kind]:
        raise ValidationFailed("That payroll frequency does not suit this plan")


def instalment_count(kind: str, frequency: str) -> int:
    """How many deductions a plan period and frequency make."""
    _check(kind, frequency)
    if kind == "year":
        return FREQUENCY_COUNT[frequency]
    return 12 if kind == "month" else 1


def schedule(kind: str, frequency: str, net: Money, first: date) -> list[Instalment]:
    """The deduction lines for a policy.

    year: the yearly net premium split into `frequency` instalments (odd cents in the first ones).
    month: the monthly net premium, once a month for twelve months.
    trip: the whole premium, once.
    Instalments that would be zero are dropped, because a deduction line must be a positive amount.
    """
    count = instalment_count(kind, frequency)
    if first.day != 1:
        raise ValidationFailed("A deduction period must be the first day of a month")
    if kind == "year":
        amounts, step = net.split(count), 12 // count
    elif kind == "month":
        amounts, step = [net] * count, 1
    else:
        amounts, step = [net], 1
    return [Instalment(add_months(first, step * i), a) for i, a in enumerate(amounts) if a.amount > 0]
