"""The life of a policy, and the rules for the number and term an underwriter enters.

Underwriters issue policies by hand (no integration with the issuing systems), so the number is
validated here: a short, plain, printable identifier that can never act as markup or a formula.
"""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum

from app.domain.errors import Conflict, ValidationFailed


class PolicyStatus(StrEnum):
    PENDING_NUMBER = "pending_number"
    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


S = PolicyStatus

TRANSITIONS: dict[PolicyStatus, frozenset[PolicyStatus]] = {
    S.PENDING_NUMBER: frozenset({S.ACTIVE}),  # withdrawn before issue: the pending policy is deleted, never cancelled
    S.ACTIVE: frozenset({S.EXPIRED, S.CANCELLED}),
    S.EXPIRED: frozenset(),
    S.CANCELLED: frozenset(),
}

_NUMBER = re.compile(r"[A-Za-z0-9][A-Za-z0-9/._-]{2,39}")
MAX_TERM_DAYS = 1096


def ensure_policy_transition(current: str, target: PolicyStatus) -> None:
    try:
        cur = PolicyStatus(current)
    except ValueError as exc:
        raise Conflict(f"Unknown policy status {current!r}") from exc
    if target not in TRANSITIONS[cur]:
        raise Conflict(f"A policy that is {cur.value} cannot become {target.value}")


def validate_policy_number(raw: str) -> str:
    number = raw.strip()
    if not _NUMBER.fullmatch(number):
        raise ValidationFailed("The policy number must be 3 to 40 characters: letters, digits and / . _ - only")
    return number


def validate_term(start: date, end: date) -> None:
    if end < start:
        raise ValidationFailed("The policy cannot end before it starts")
    if (end - start).days > MAX_TERM_DAYS:
        raise ValidationFailed("A policy term cannot be longer than three years")
