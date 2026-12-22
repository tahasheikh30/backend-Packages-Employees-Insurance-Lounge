"""Underwriting: plans, rate tables and the flat employee discount, within the underwriter's provider grants."""

from __future__ import annotations

import re
from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response

from app.api import schemas as s
from app.api.deps import IdempotencyKey, container, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.privileges import Permission

router = APIRouter(prefix="/api/underwriting", tags=["underwriting"])


@router.get("/products")
def list_products(user: CurrentUser = Depends(require(Permission.PLAN_READ)), c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.plans.products(user)


@router.get("/options")
def options(user: CurrentUser = Depends(require(Permission.PLAN_READ)), c: Container = Depends(container)) -> dict[str, Any]:
    return c.plans.options(user)


@router.post("/products", status_code=201)
def create_product(
    body: s.ProductIn, user: CurrentUser = Depends(require(Permission.PLAN_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.plans.create_product(
        user, provider_id=body.provider_id, code=body.code, name=body.name, category=body.category,
        strategy=body.pricing_strategy, description=body.description, icon=body.icon,
    )


@router.patch("/products/{product_id}")
def edit_product(
    product_id: UUID, body: s.ProductPatch, user: CurrentUser = Depends(require(Permission.PLAN_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.plans.update_product(user, product_id, fields=body.model_dump(exclude_unset=True))


@router.get("/plans")
def list_plans(
    product_id: UUID | None = None, user: CurrentUser = Depends(require(Permission.PLAN_READ)), c: Container = Depends(container)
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


# ---------------------------------------------------------------- review, issue and correct (week 4)
@router.get("/applications")
def review_queue(
    status: str | None = Query(default=None, max_length=20), limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: CurrentUser = Depends(require(Permission.APPLICATION_READ)), c: Container = Depends(container),
) -> dict[str, Any]:
    return c.underwriting.queue(user, status=status, limit=limit, offset=offset)


@router.get("/applications/{application_id}")
def review_detail(application_id: UUID, user: CurrentUser = Depends(require(Permission.APPLICATION_READ)),
                  c: Container = Depends(container)) -> dict[str, Any]:
    return c.underwriting.get(user, application_id)


@router.get("/applications/{application_id}/documents/{kind}")
def application_document(
    application_id: UUID, kind: str, user: CurrentUser = Depends(require(Permission.APPLICATION_READ)), c: Container = Depends(container)
) -> Response:
    meta, content = c.underwriting.read_document(user, application_id, kind)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(meta["filename"]))[:100] or "document"
    return Response(
        content,
        media_type=str(meta["mime_type"]),
        headers={"Content-Disposition": f'attachment; filename="{safe}"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/applications/{application_id}/start-review")
def start_review(application_id: UUID, bg: BackgroundTasks, user: CurrentUser = Depends(require(Permission.APPLICATION_REVIEW)),
                 c: Container = Depends(container)) -> dict[str, Any]:
    return c.underwriting.start_review(user, application_id)


@router.post("/applications/{application_id}/request-info")
def request_info(
    application_id: UUID,
    body: s.NoteIn,
    bg: BackgroundTasks,
    user: CurrentUser = Depends(require(Permission.APPLICATION_REVIEW)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    out = c.underwriting.request_info(user, application_id, body.note)
    bg.add_task(c.notifications.deliver_due)
    return out


@router.post("/applications/{application_id}/approve")
def approve_application(
    application_id: UUID,
    bg: BackgroundTasks,
    user: CurrentUser = Depends(require(Permission.APPLICATION_REVIEW)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    out = c.underwriting.approve(user, application_id)
    bg.add_task(c.notifications.deliver_due)
    return out


@router.post("/applications/{application_id}/reject")
def reject_application(
    application_id: UUID,
    body: s.NoteIn,
    bg: BackgroundTasks,
    user: CurrentUser = Depends(require(Permission.APPLICATION_REVIEW)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    out = c.underwriting.reject(user, application_id, body.note)
    bg.add_task(c.notifications.deliver_due)
    return out


@router.post("/applications/{application_id}/issue", status_code=201)
def issue_policy(
    application_id: UUID,
    body: s.IssueIn,
    response: Response,
    bg: BackgroundTasks,
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require(Permission.POLICY_ISSUE)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    result = c.underwriting.issue(
        user, application_id, key=idempotency_key, policy_number=body.policy_number, start_date=body.start_date, end_date=body.end_date
    )
    response.status_code = result.status_code
    if result.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    else:
        bg.add_task(c.notifications.deliver_due)
    return result.body


@router.patch("/policies/{policy_id}")
def amend_policy(
    policy_id: UUID, body: s.PolicyAmend, user: CurrentUser = Depends(require(Permission.POLICY_ISSUE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.underwriting.amend_policy(
        user, policy_id, version=body.version, policy_number=body.policy_number, start_date=body.start_date, end_date=body.end_date
    )


@router.get("/cancellation-requests")
def cancellation_requests(
    limit: int = Query(default=50, ge=1, le=200), user: CurrentUser = Depends(require(Permission.POLICY_ISSUE)),
    c: Container = Depends(container),
) -> list[dict[str, Any]]:
    return c.cancellations.requests(user, limit=limit)


@router.get("/policies/{policy_id}/cancel-preview")
def cancel_preview(
    policy_id: UUID, effective_date: date | None = Query(default=None), user: CurrentUser = Depends(require(Permission.POLICY_ISSUE)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return c.cancellations.preview(user, policy_id, effective_date)


@router.post("/policies/{policy_id}/cancel")
def cancel_policy(
    policy_id: UUID, body: s.PolicyCancelIn, bg: BackgroundTasks, user: CurrentUser = Depends(require(Permission.POLICY_ISSUE)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    result = c.cancellations.cancel(user, policy_id, version=body.version, effective=body.effective_date, note=body.note)
    bg.add_task(c.notifications.deliver_due)
    return result


# ---------------------------------------------------------------- claims routed to the provider (week 5)
@router.get("/claims")
def claims_queue(
    status: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: CurrentUser = Depends(require(Permission.CLAIM_READ)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return c.claims.queue(user, status=status, limit=limit, offset=offset)


@router.get("/claims/{claim_id}/documents/{document_id}")
def claim_document(
    claim_id: UUID, document_id: UUID, user: CurrentUser = Depends(require(Permission.CLAIM_READ)), c: Container = Depends(container)
) -> Response:
    meta, content = c.claims.read_document(user, claim_id, document_id)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(meta["filename"]))[:100] or "document"
    return Response(
        content,
        media_type=str(meta["mime_type"]),
        headers={"Content-Disposition": f'attachment; filename="{safe}"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/claims/death", status_code=201)
def register_death_claim(
    body: s.DeathClaimIn,
    bg: BackgroundTasks,
    user: CurrentUser = Depends(require(Permission.CLAIM_PROCESS)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    out = c.claims.register_death(
        user, body.policy_number.strip(), date_of_death=body.date_of_death, details=body.details, description=body.description)
    bg.add_task(c.notifications.deliver_due)
    return out


@router.post("/claims/{claim_id}/status")
def move_claim(
    claim_id: UUID,
    body: s.ClaimStatusIn,
    bg: BackgroundTasks,
    user: CurrentUser = Depends(require(Permission.CLAIM_PROCESS)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    out = c.claims.move(user, claim_id, body.status, body.note, body.amount)
    bg.add_task(c.notifications.deliver_due)
    return out


# ---------------------------------------------------------------- the IGI Securities desk
desk = APIRouter(prefix="/api/securities-desk", tags=["securities-desk"])


@desk.get("/requests")
def securities_queue(
    status: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: CurrentUser = Depends(require(Permission.SECURITIES_READ)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return c.securities.queue(user, status=status, limit=limit, offset=offset)


@desk.get("/requests/{request_id}/pictures/{kind}")
def securities_picture(
    request_id: UUID, kind: str, user: CurrentUser = Depends(require(Permission.SECURITIES_READ)), c: Container = Depends(container)
) -> Response:
    meta, content = c.securities.read_picture(user, request_id, kind)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(meta["filename"]))[:100] or "picture"
    return Response(
        content,
        media_type=str(meta["mime_type"]),
        headers={"Content-Disposition": f'attachment; filename="{safe}"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@desk.post("/requests/{request_id}/status")
def move_securities_request(
    request_id: UUID,
    body: s.SecuritiesStatusIn,
    bg: BackgroundTasks,
    user: CurrentUser = Depends(require(Permission.SECURITIES_PROCESS)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    out = c.securities.move(user, request_id, body.status, body.note)
    bg.add_task(c.notifications.deliver_due)
    return out
