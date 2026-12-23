"""What someone looks for in the policy history, and which policies they may find.

Two kinds of staff read the same history: an insurer's underwriters see the policies of their providers, for every employer, and an
employer's HR sees the policies of its own companies, from every insurer. `PolicyReach` says which, so one search serves both."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID

from app.domain.access import AccessScope, ProviderScope
from app.domain.errors import ValidationFailed
from app.domain.policy import PolicyStatus


@dataclass(frozen=True)
class PolicyReach:
    """A policy is within reach when both its company and its provider are."""

    companies: AccessScope
    providers: ProviderScope


class DateKind(StrEnum):
    """Which date of a policy a from/to range is about."""

    ISSUED = "issued"
    STARTS = "starts"
    ENDS = "ends"


@dataclass(frozen=True)
class PolicySearch:
    text: str | None = None
    status: PolicyStatus | None = None
    company_id: UUID | None = None
    product_id: UUID | None = None
    date_kind: DateKind = DateKind.ISSUED
    date_from: date | None = None
    date_to: date | None = None

    def __post_init__(self) -> None:
        if self.date_from and self.date_to and self.date_to < self.date_from:
            raise ValidationFailed("The end of the date range is before its start")
