"""Cancelling a policy part-way through its term: what has been earned, and what is owed back.

Two rules, the usual ones for employee cover:
 - free look: cancelled within FREE_LOOK_DAYS of issue, with no claim made, the whole premium collected is returned;
 - otherwise the insurer keeps the premium for the days that have passed (pro rata) and returns the rest of what was collected.
Premium reaches the insurer by payroll, so "collected" is what has already been deducted. Everything is Decimal, rounded to paisa.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.domain.errors import Conflict, ValidationFailed

FREE_LOOK_DAYS = 14
_PAISA = Decimal("0.01")

FREE_LOOK = "free_look"
PRO_RATA = "pro_rata"


@dataclass(frozen=True)
class Settlement:
    basis: str          # FREE_LOOK or PRO_RATA
    term_premium: Decimal
    earned: Decimal     # what the insurer keeps for the cover given
    collected: Decimal  # what payroll has already deducted
    refund: Decimal     # returned to the employee, never negative
    shortfall: Decimal  # earned but not yet collected: not recovered automatically, shown so underwriting can decide


def _paisa(x: Decimal) -> Decimal:
    return x.quantize(_PAISA, rounding=ROUND_HALF_UP)


def check_effective_date(start: date, end: date, effective: date, today: date) -> None:
    if effective < start:
        raise ValidationFailed("The policy cannot be cancelled from before it started")
    if effective > today:
        raise ValidationFailed("The cancellation date cannot be in the future")
    if effective > end:
        raise Conflict("The policy has already ended")


def settle(*, start: date, end: date, issued_on: date, effective: date, term_premium: Decimal, collected: Decimal,
           claims_made: bool) -> Settlement:
    in_free_look = (effective - issued_on).days <= FREE_LOOK_DAYS and not claims_made
    if in_free_look:
        earned, basis = Decimal(0), FREE_LOOK
    else:
        term_days = (end - start).days + 1
        elapsed = min((effective - start).days, term_days)
        earned, basis = _paisa(term_premium * elapsed / term_days), PRO_RATA
    return Settlement(basis, term_premium, earned, collected, max(_paisa(collected - earned), Decimal(0)),
                      max(_paisa(earned - collected), Decimal(0)))
