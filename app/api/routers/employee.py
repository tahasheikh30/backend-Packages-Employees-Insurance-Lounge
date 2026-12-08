"""Employee self-service: dependents, the catalogue, quotes and purchase requests."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api import schemas as s
from app.api.deps import container, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.roles import Permission

router = APIRouter(prefix="/api", tags=["employee"])
IdempotencyKey = Header(alias="Idempotency-Key", min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


# ---------------------------------------------------------------- dependents
@router.get("/dependents")
def list_dependents(
    user: CurrentUser = Depends(require(Permission.DEPENDENT_MANAGE_OWN)), c: Container = Depends(container)
) -> list[dict[str, Any]]:
    return c.dependents.list(user)


@router.post("/dependents", status_code=201)
def add_dependent(
    body: s.DependentIn, user: CurrentUser = Depends(require(Permission.DEPENDENT_MANAGE_OWN)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.dependents.create(user, body.model_dump())


@router.patch("/dependents/{dependent_id}")
def edit_dependent(
    dependent_id: UUID,
    body: s.DependentPatch,
    user: CurrentUser = Depends(require(Permission.DEPENDENT_MANAGE_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return c.dependents.update(user, dependent_id, body.model_dump(exclude_unset=True))


@router.delete("/dependents/{dependent_id}", status_code=204)
def remove_dependent(
    dependent_id: UUID, user: CurrentUser = Depends(require(Permission.DEPENDENT_MANAGE_OWN)), c: Container = Depends(container)
) -> Response:
    c.dependents.remove(user, dependent_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- catalogue and quotes
@router.get("/catalogue/products")
def products(user: CurrentUser = Depends(require(Permission.CATALOGUE_READ)), c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.catalogue.products(user)


@router.get("/catalogue/products/{product_id}")
def product(
    product_id: UUID, user: CurrentUser = Depends(require(Permission.CATALOGUE_READ)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.catalogue.product(user, product_id)


@router.post("/quotes")
def quote(
    body: s.QuoteIn, user: CurrentUser = Depends(require(Permission.QUOTE_CREATE_OWN)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.catalogue.quote(user, body.plan_id, dict(body.inputs), body.member_ids)


# ---------------------------------------------------------------- applications
@router.post("/applications", status_code=201)
def create_application(
    body: s.ApplicationIn,
    response: Response,
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require(Permission.APPLICATION_CREATE_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    result = c.applications.create(
        user,
        key=idempotency_key,
        plan_id=body.plan_id,
        inputs=dict(body.inputs),
        member_ids=body.member_ids,
        frequency=body.frequency,
        employment_id=body.employment_id,
    )
    response.status_code = result.status_code
    if result.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return result.body


@router.get("/applications")
def list_applications(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: CurrentUser = Depends(require(Permission.APPLICATION_READ_OWN)),
    c: Container = Depends(container),
) -> list[dict[str, Any]]:
    return c.applications.list(user, limit=limit, offset=offset)


@router.get("/applications/{application_id}")
def get_application(
    application_id: UUID, user: CurrentUser = Depends(require(Permission.APPLICATION_READ_OWN)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.applications.get(user, application_id)


@router.post("/applications/{application_id}/withdraw")
def withdraw_application(
    application_id: UUID, user: CurrentUser = Depends(require(Permission.APPLICATION_CREATE_OWN)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.applications.withdraw(user, application_id)
