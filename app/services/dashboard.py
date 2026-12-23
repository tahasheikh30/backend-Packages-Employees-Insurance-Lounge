"""The staff dashboard: a few figures about the work each person does.

Each kind of work is one `DashboardSection` that names the permission it needs. A caller gets the sections they hold the permission
for, each counted within that permission's own scope: an underwriter sees requests and claims of their providers, HR sees cover and
deductions of its companies, and neither sees the other's. A new section is a new class added to `SECTIONS`; nothing else changes."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from app.domain.access import AccessScope, CurrentUser, ProviderScope
from app.domain.claim import OPEN as OPEN_CLAIMS
from app.domain.claim import ClaimStatus
from app.domain.deduction import add_months
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.domain.records import Row, Rows
from app.domain.securities import SecuritiesStatus
from app.domain.serialization import json_object
from app.repositories.applications import OPEN_STATUSES
from app.repositories.unit_of_work import UnitOfWork

MONTHS_SHOWN = 12
PAYROLL_MONTHS_SHOWN = 6
RECENT_DAYS = 90             # averages look at what was finished lately, so an old backlog does not hide an improvement
ENDING_SOON_DAYS = 30        # the same as the last month in which an employee is reminded to renew


@dataclass(frozen=True)
class Today:
    """The moment the dashboard is drawn, and the dates counted back from it."""

    now: datetime

    @property
    def day(self) -> date:
        return self.now.date()

    @property
    def month(self) -> date:
        return self.day.replace(day=1)

    def months(self, count: int) -> list[date]:
        """The last `count` months, this one included, oldest first."""
        return [add_months(self.month, i - count + 1) for i in range(count)]

    @property
    def recent(self) -> date:
        return self.day - timedelta(days=RECENT_DAYS)


def _key(month: date) -> str:
    return f"{month:%Y-%m}"


def _monthly(months: list[date], **series: Mapping[str, int]) -> Rows:
    """One row per month, with a zero where nothing happened, so a chart never skips a month."""
    return [{"month": _key(m), **{name: counts.get(_key(m), 0) for name, counts in series.items()}} for m in months]


def _waiting(rows: Rows, statuses: tuple[str, ...], today: Today) -> Row:
    """For each status: how many are waiting, and for how many days the oldest of them has waited."""
    found = {r["status"]: r for r in rows}

    def one(status: str) -> Row:
        r = found.get(status)
        oldest = r["oldest"] if r else None
        return {"count": r["n"] if r else 0, "oldest_days": None if oldest is None else max((today.now - oldest).days, 0)}
    return {status: one(status) for status in statuses}


def _money(value: Any) -> str:
    return f"{Decimal(value):.2f}"


def _days(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


class DashboardSection(ABC):
    name: ClassVar[str]
    permission: ClassVar[Permission]

    @abstractmethod
    def figures(self, uow: UnitOfWork, actor: CurrentUser, today: Today) -> Row: ...


class RequestsSection(DashboardSection):
    name, permission = "requests", Permission.APPLICATION_READ

    def figures(self, uow: UnitOfWork, actor: CurrentUser, today: Today) -> Row:
        scope, months = actor.provider_scope(self.permission), today.months(MONTHS_SHOWN)
        return {
            "waiting": _waiting(uow.dashboard.requests_waiting(scope, OPEN_STATUSES), OPEN_STATUSES, today),
            "months": _monthly(months, received=uow.dashboard.requests_received(scope, months[0]),
                               issued=uow.dashboard.policies_issued(scope, months[0])),
            "average_days": _days(uow.dashboard.days_to_issue(scope, today.recent)),
        }


def _policy_book(uow: UnitOfWork, companies: AccessScope, providers: ProviderScope, today: Today) -> Row:
    totals = uow.dashboard.policy_totals(companies, providers, today.day, today.day + timedelta(days=ENDING_SOON_DAYS))
    return {
        **totals, "annual_premium": _money(totals["annual_premium"]),
        "products": [{**r, "annual_premium": _money(r["annual_premium"])} for r in uow.dashboard.policies_by_product(companies, providers)],
    }


class PoliciesSection(DashboardSection):
    """The insurer's book: every employer, only its own providers."""

    name, permission = "policies", Permission.APPLICATION_READ

    def figures(self, uow: UnitOfWork, actor: CurrentUser, today: Today) -> Row:
        return _policy_book(uow, AccessScope.everything(), actor.provider_scope(self.permission), today)


class ClaimsSection(DashboardSection):
    name, permission = "claims", Permission.CLAIM_READ
    WAITING = tuple(s.value for s in (*OPEN_CLAIMS, ClaimStatus.APPROVED))        # an approved claim still has to be paid

    def figures(self, uow: UnitOfWork, actor: CurrentUser, today: Today) -> Row:
        scope, months = actor.provider_scope(self.permission), today.months(MONTHS_SHOWN)
        settled = uow.dashboard.claims_settled(scope, today.recent)
        return {
            "waiting": _waiting(uow.dashboard.claims_open(scope, self.WAITING), self.WAITING, today),
            "months": _monthly(months, reported=uow.dashboard.claims_reported(scope, months[0])),
            "settled": settled["n"], "settled_amount": _money(settled["amount"]), "average_days": _days(settled["days"]),
        }


class CoverSection(DashboardSection):
    """The employer's side: how many employees are covered. Totals only, never claims or answers."""

    name, permission = "cover", Permission.ENROLLMENT_READ

    def figures(self, uow: UnitOfWork, actor: CurrentUser, today: Today) -> Row:
        scope = actor.company_scope(self.permission)
        by_company = scope.company_ids is None or len(scope.company_ids) > 1
        groups = uow.dashboard.take_up(scope, by_company=by_company)
        return {
            **_policy_book(uow, scope, ProviderScope.everything(), today),
            "employees": sum(g["employees"] for g in groups), "covered": sum(g["covered"] for g in groups),
            "grouped_by": "company" if by_company else "department", "groups": groups,
        }


class DeductionsSection(DashboardSection):
    name, permission = "deductions", Permission.DEDUCTION_READ

    def figures(self, uow: UnitOfWork, actor: CurrentUser, today: Today) -> Row:
        months = today.months(PAYROLL_MONTHS_SHOWN)
        found: dict[str, dict[str, Row]] = {_key(m): {} for m in months}
        for r in uow.dashboard.deductions_by_month(actor.company_scope(self.permission), months[0], months[-1]):
            found[r["month"]][r["status"]] = {"count": r["n"], "amount": _money(r["amount"])}
        return {"months": [{"month": month, "by_status": by_status} for month, by_status in found.items()]}


class SecuritiesSection(DashboardSection):
    name, permission = "securities", Permission.SECURITIES_READ
    WAITING = (SecuritiesStatus.SUBMITTED.value, SecuritiesStatus.IN_PROGRESS.value)

    def figures(self, uow: UnitOfWork, actor: CurrentUser, today: Today) -> Row:
        months = today.months(MONTHS_SHOWN)
        return {"waiting": _waiting(uow.dashboard.securities_open(self.WAITING), self.WAITING, today),
                "months": _monthly(months, received=uow.dashboard.securities_received(months[0]))}


class AccountsSection(DashboardSection):
    name, permission = "accounts", Permission.USER_READ

    def figures(self, uow: UnitOfWork, actor: CurrentUser, today: Today) -> Row:
        return uow.dashboard.accounts(today.now, today.now - timedelta(days=30))


class SystemSection(DashboardSection):
    """Whether the parts nobody looks at are working: outgoing email and the employee directory."""

    name, permission = "system", Permission.INTEGRATION_READ

    def figures(self, uow: UnitOfWork, actor: CurrentUser, today: Today) -> Row:
        emails, (runs, _) = uow.dashboard.emails(), uow.directory_runs.list(1, 0)
        return {"emails_waiting": emails.get("pending", 0), "emails_failed": emails.get("failed", 0),
                "last_sync": {"status": runs[0]["status"], "started_at": runs[0]["started_at"]} if runs else None}


SECTIONS: tuple[DashboardSection, ...] = (
    RequestsSection(), PoliciesSection(), ClaimsSection(), CoverSection(), DeductionsSection(), SecuritiesSection(), AccountsSection(),
    SystemSection(),
)


class DashboardService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, sections: tuple[DashboardSection, ...] = SECTIONS) -> None:
        self._uow, self._clock, self._sections = uow, clock, sections

    def figures(self, actor: CurrentUser) -> dict[str, Any]:
        today = Today(self._clock.now())
        with self._uow().reading() as uow:
            held = (s for s in self._sections if actor.grant_for(s.permission) is not None)
            return json_object({"as_of": today.day, "sections": {s.name: s.figures(uow, actor, today) for s in held}})
