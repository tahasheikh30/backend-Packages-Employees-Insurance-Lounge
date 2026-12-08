"""Underwriting: plans, rate tables and the flat employee discount, within the underwriter's provider grants."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends

from app.api import schemas as s
from app.api.deps import container, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.roles import Permission

router = APIRouter(prefix="/api/underwriting", tags=["underwriting"])


@router.get("/products")
def list_products(user: CurrentUser = Depends(require(Permission.PLAN_MANAGE)), c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.plans.products(user)


@router.get("/plans")
def list_plans(
    product_id: UUID | None = None, user: CurrentUser = Depends(require(Permission.PLAN_MANAGE)), c: Container = Depends(container)
) -> list[dict[str, Any]]:
    return c.plans.list(user, product_id=product_id)


@router.post("/plans", status_code=201)
def create_plan(
    body: s.PlanIn, user: CurrentUser = Depends(require(Permission.PLAN_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.plans.create(
        user,
        product_id=body.product_id,
        code=body.code,
        name=body.name,
        description=body.description,
        sum_insured=body.sum_insured,
        terms=body.terms,
        effective_from=body.effective_from,
    )


@router.patch("/plans/{plan_id}")
def edit_plan(
    plan_id: UUID, body: s.PlanPatch, user: CurrentUser = Depends(require(Permission.PLAN_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    fields = body.model_dump(exclude_unset=True)
    version = fields.pop("version")
    return c.plans.update(user, plan_id, version=version, fields=fields)


@router.delete("/plans/{plan_id}")
def retire_plan(
    plan_id: UUID, user: CurrentUser = Depends(require(Permission.PLAN_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.plans.retire(user, plan_id)


@router.put("/plans/{plan_id}/rates")
def replace_rates(
    plan_id: UUID, body: s.RatesIn, user: CurrentUser = Depends(require(Permission.PLAN_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.plans.replace_rates(user, plan_id, [r.model_dump() for r in body.rates])


@router.put("/products/{product_id}/discount")
def set_discount(
    product_id: UUID,
    body: s.DiscountIn,
    user: CurrentUser = Depends(require(Permission.DISCOUNT_MANAGE)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return c.plans.set_discount(user, product_id, percent=body.percent, effective_from=body.effective_from)
