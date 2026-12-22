"""What every kind of staff opens first: the dashboard, and the history of policies as the insurer and as the employer may see it."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.deps import container, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.policy import PolicyStatus
from app.domain.policy_search import DateKind, PolicySearch
from app.domain.privileges import Permission

router = APIRouter(prefix="/api", tags=["staff"])


async def policy_search(
    q: str | None = Query(default=None, max_length=100), status: PolicyStatus | None = None, company_id: UUID | None = None,
    product_id: UUID | None = None, date_kind: DateKind = DateKind.ISSUED, date_from: date | None = None, date_to: date | None = None,
) -> PolicySearch:
    return PolicySearch((q or "").strip() or None, status, company_id, product_id, date_kind, date_from, date_to)


@router.get("/dashboard")
def dashboard(user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)), c: Container = Depends(container)) -> dict[str, Any]:
    return c.dashboard.figures(user)


# ---------------------------------------------------------------- the insurer's side
@router.get("/underwriting/policies")
def insurer_policies(
    user: CurrentUser = Depends(require(Permission.APPLICATION_READ)), search: PolicySearch = Depends(policy_search),
    limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1_000_000), c: Container = Depends(container),
) -> dict[str, Any]:
    return c.insurer_history.search(user, search, limit=limit, offset=offset)


@router.get("/underwriting/policies/choices")
def insurer_policy_choices(user: CurrentUser = Depends(require(Permission.APPLICATION_READ)),
                           c: Container = Depends(container)) -> dict[str, Any]:
    return c.insurer_history.choices(user)


@router.get("/underwriting/policies/{policy_id}")
def insurer_policy(policy_id: UUID, user: CurrentUser = Depends(require(Permission.APPLICATION_READ)),
                   c: Container = Depends(container)) -> dict[str, Any]:
    return c.insurer_history.get(user, policy_id)


# ---------------------------------------------------------------- the employer's side
@router.get("/hr/policies")
def employer_policies(
    user: CurrentUser = Depends(require(Permission.ENROLLMENT_READ)), search: PolicySearch = Depends(policy_search),
    limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1_000_000), c: Container = Depends(container),
) -> dict[str, Any]:
    return c.employer_history.search(user, search, limit=limit, offset=offset)


@router.get("/hr/policies/choices")
def employer_policy_choices(user: CurrentUser = Depends(require(Permission.ENROLLMENT_READ)),
                            c: Container = Depends(container)) -> dict[str, Any]:
    return c.employer_history.choices(user)


@router.get("/hr/policies/{policy_id}")
def employer_policy(policy_id: UUID, user: CurrentUser = Depends(require(Permission.ENROLLMENT_READ)),
                    c: Container = Depends(container)) -> dict[str, Any]:
    return c.employer_history.get(user, policy_id)
