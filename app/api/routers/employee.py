"""Employee self-service: dependents, the catalogue, quotes and purchase requests."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, Response, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api import schemas as s
from app.api.deps import IdempotencyKey, container, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.errors import ValidationFailed
from app.domain.privileges import Permission
from app.services.securities import Picture

router = APIRouter(prefix="/api", tags=["employee"])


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
def products(user: CurrentUser = Depends(require(Permission.CATALOGUE_READ)), c: Container = Depends(container)) -> Response:
    return Response(c.catalogue.products_json(), media_type="application/json")


@router.get("/catalogue/icons")
def catalogue_icons(user: CurrentUser = Depends(require(Permission.CATALOGUE_READ)), c: Container = Depends(container)) -> Response:
    """Staff-added icons, as path data keyed by icon code, so the employee screens can draw them."""
    return Response(c.catalogue.icons_json(), media_type="application/json")


@router.get("/catalogue/products/{product_id}")
def product(
    product_id: UUID, user: CurrentUser = Depends(require(Permission.CATALOGUE_READ)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.catalogue.product(product_id)


@router.post("/quotes")
def quote(
    body: s.QuoteIn, user: CurrentUser = Depends(require(Permission.QUOTE_CREATE_OWN)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.catalogue.quote(user, body.plan_id, dict(body.inputs), body.member_ids, body.insured_dependent_id)


# ---------------------------------------------------------------- applications
@router.post("/applications", status_code=201)
def create_application(
    body: s.ApplicationIn,
    request: Request,
    response: Response,
    bg: BackgroundTasks,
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
        insured_dependent_id=body.insured_dependent_id,
        insured_declaration=body.insured_declaration,
        answers=body.answers,
        frequency=body.frequency,
        employment_id=body.employment_id,
        consent_text_version=body.consent_text_version,
        client_ip=_client_ip(request),
    )
    bg.add_task(c.notifications.deliver_due)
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


@router.post("/applications/{application_id}/documents/{kind}", status_code=201)
async def add_application_document(
    application_id: UUID,
    kind: str,
    file: UploadFile = File(...),
    user: CurrentUser = Depends(require(Permission.APPLICATION_CREATE_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    content = await file.read(MAX_DOCUMENT_BYTES + 1)
    if len(content) > MAX_DOCUMENT_BYTES:
        raise ValidationFailed("The file is larger than 10 MB")
    return await run_in_threadpool(
        c.applications.add_document, user, application_id, kind, filename=file.filename, declared_type=file.content_type, content=content
    )


@router.post("/applications/{application_id}/documents-done")
def finish_application_documents(
    application_id: UUID,
    bg: BackgroundTasks,
    user: CurrentUser = Depends(require(Permission.APPLICATION_CREATE_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    result = c.applications.finish_documents(user, application_id)
    bg.add_task(c.notifications.deliver_due)
    return result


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


@router.post("/applications/{application_id}/reply")
def reply_to_info_request(
    application_id: UUID,
    body: s.ReplyIn,
    user: CurrentUser = Depends(require(Permission.APPLICATION_CREATE_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return c.applications.reply(user, application_id, body.message)


# ---------------------------------------------------------------- consent and the policy wallet
def _client_ip(request: Request) -> str | None:
    """The caller's address for the consent record, only if it is a real IP address."""
    import ipaddress

    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None


@router.post("/applications/{application_id}/consent", status_code=201)
def give_consent(
    application_id: UUID,
    body: s.ConsentIn,
    request: Request,
    response: Response,
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require(Permission.CONSENT_GIVE_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    result = c.deductions.consent(user, application_id, key=idempotency_key, text_version=body.text_version, client_ip=_client_ip(request))
    response.status_code = result.status_code
    if result.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return result.body


@router.get("/policies")
def list_policies(
    user: CurrentUser = Depends(require(Permission.POLICY_READ_OWN)), c: Container = Depends(container)
) -> list[dict[str, Any]]:
    return c.policies.list(user)


@router.post("/policies/{policy_id}/cancellation-request", status_code=201)
def request_cancellation(
    policy_id: UUID,
    body: s.CancellationRequestIn,
    response: Response,
    bg: BackgroundTasks,
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require(Permission.POLICY_CANCEL_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    result = c.policies.request_cancellation(user, policy_id, body.reason, key=idempotency_key)
    bg.add_task(c.notifications.deliver_due)
    return _replay(response, result)


@router.post("/policies/{policy_id}/renewal-request", status_code=201)
def request_renewal(
    policy_id: UUID,
    response: Response,
    bg: BackgroundTasks,
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require(Permission.POLICY_RENEW_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    result = c.policies.request_renewal(user, policy_id, key=idempotency_key)
    bg.add_task(c.notifications.deliver_due)
    return _replay(response, result)


@router.get("/policies/{policy_id}")
def get_policy(
    policy_id: UUID, user: CurrentUser = Depends(require(Permission.POLICY_READ_OWN)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.policies.get(user, policy_id)


# ---------------------------------------------------------------- claims and securities requests (week 5)
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024


def _replay(response: Response, result: Any) -> dict[str, Any]:
    response.status_code = result.status_code
    if result.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return result.body  # type: ignore[no-any-return]


@router.post("/claims", status_code=201)
def create_claim(
    body: s.ClaimIn,
    response: Response,
    bg: BackgroundTasks,
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require(Permission.CLAIM_CREATE_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    result = c.claims.intimate(
        user, key=idempotency_key, policy_id=body.policy_id, claim_type=body.claim_type, incident_date=body.incident_date,
        description=body.description, amount_claimed=body.amount_claimed, details=body.details,
    )
    bg.add_task(c.notifications.deliver_due)
    return _replay(response, result)


@router.get("/claims")
def list_claims(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: CurrentUser = Depends(require(Permission.CLAIM_READ_OWN)),
    c: Container = Depends(container),
) -> list[dict[str, Any]]:
    return c.claims.list_own(user, limit=limit, offset=offset)


@router.get("/claims/{claim_id}")
def get_claim(
    claim_id: UUID, user: CurrentUser = Depends(require(Permission.CLAIM_READ_OWN)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.claims.get(user, claim_id)


@router.post("/claims/{claim_id}/documents", status_code=201)
async def add_claim_document(
    claim_id: UUID,
    file: UploadFile = File(...),
    kind: str | None = Form(default=None, max_length=40),
    user: CurrentUser = Depends(require(Permission.CLAIM_CREATE_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    content = await file.read(MAX_DOCUMENT_BYTES + 1)
    if len(content) > MAX_DOCUMENT_BYTES:
        raise ValidationFailed("The file is larger than 10 MB")
    return await run_in_threadpool(
        c.claims.add_document, user, claim_id, filename=file.filename, declared_type=file.content_type, content=content,
        kind=kind
    )


_PICTURE_FIELDS = {"cnic_front", "cnic_back", "cheque_leaf", "employment_id"}


@router.post("/securities-requests", status_code=201)
async def request_securities_account(
    request: Request,
    response: Response,
    bg: BackgroundTasks,
    cnic_front: UploadFile = File(...),
    cnic_back: UploadFile = File(...),
    cheque_leaf: UploadFile = File(...),
    employment_id: UUID | None = Form(default=None),
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require(Permission.SECURITIES_REQUEST_OWN)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    """Three pictures and nothing else: who the employee is comes from the employee record, never from this form."""
    extra = sorted(set((await request.form()).keys()) - _PICTURE_FIELDS)
    if extra:
        raise ValidationFailed("Only the three pictures are asked for here")
    pictures: dict[str, Picture] = {}
    for kind, upload in (("cnic_front", cnic_front), ("cnic_back", cnic_back), ("cheque_leaf", cheque_leaf)):
        content = await upload.read(MAX_DOCUMENT_BYTES + 1)
        if len(content) > MAX_DOCUMENT_BYTES:
            raise ValidationFailed("A picture is larger than 10 MB")
        pictures[kind] = Picture(upload.filename, upload.content_type, content)
    result = await run_in_threadpool(c.securities.request, user, key=idempotency_key, pictures=pictures, employment_id=employment_id)
    bg.add_task(c.notifications.deliver_due)
    return _replay(response, result)


@router.get("/securities-requests")
def list_securities_requests(
    user: CurrentUser = Depends(require(Permission.SECURITIES_REQUEST_OWN)), c: Container = Depends(container)
) -> list[dict[str, Any]]:
    return c.securities.list_own(user)
