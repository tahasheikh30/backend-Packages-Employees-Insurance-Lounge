from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, Response, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api import schemas as s
from app.api.deps import IdempotencyKey, container, require, require_company
from app.container import Container
from app.core.spreadsheet import MAX_BYTES
from app.domain.access import CurrentUser
from app.domain.errors import ValidationFailed
from app.domain.roles import Permission

router = APIRouter(prefix="/api", tags=["hr"])


@router.get("/hr/companies")
def my_companies(user: CurrentUser = Depends(require(Permission.EMPLOYMENT_READ)),
                 c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.admin.list_companies_for(user)


@router.get("/companies/{company_id}/employments")
def list_employments(company_id: UUID, q: str | None = Query(default=None, max_length=100),
                     status: str | None = Query(default=None, pattern="^(active|inactive)$"),
                     limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1_000_000),
                     user: CurrentUser = Depends(require_company(Permission.EMPLOYMENT_READ)),
                     c: Container = Depends(container)) -> dict[str, Any]:
    return c.employees.list(user, company_id, q=q, status=status, limit=limit, offset=offset)


@router.post("/companies/{company_id}/employments", status_code=201)
def add_employment(company_id: UUID, body: s.EmployeeIn, bg: BackgroundTasks,
                   user: CurrentUser = Depends(require_company(Permission.EMPLOYMENT_MANAGE)),
                   c: Container = Depends(container)) -> dict[str, Any]:
    out = c.employees.create(user, company_id, body.model_dump())
    bg.add_task(c.notifications.deliver_due)
    return out


@router.patch("/companies/{company_id}/employments/{employment_id}")
def edit_employment(company_id: UUID, employment_id: UUID, body: s.EmployeePatch,
                    user: CurrentUser = Depends(require_company(Permission.EMPLOYMENT_MANAGE)),
                    c: Container = Depends(container)) -> dict[str, Any]:
    return c.employees.update(user, company_id, employment_id, body.model_dump(exclude_unset=True))


@router.post("/companies/{company_id}/employments/{employment_id}/deactivate")
def deactivate_employment(company_id: UUID, employment_id: UUID,
                          user: CurrentUser = Depends(require_company(Permission.EMPLOYMENT_MANAGE)),
                          c: Container = Depends(container)) -> dict[str, Any]:
    return c.employees.deactivate(user, company_id, employment_id)


@router.post("/companies/{company_id}/employments/upload")
async def upload_employments(company_id: UUID, bg: BackgroundTasks, file: UploadFile = File(...),
                             user: CurrentUser = Depends(require_company(Permission.EMPLOYMENT_MANAGE)),
                             c: Container = Depends(container)) -> dict[str, Any]:
    content = await file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ValidationFailed("The file is larger than 10 MB")
    out = await run_in_threadpool(c.employees.upload, user, company_id, file.filename or "upload.xlsx", content)
    bg.add_task(c.notifications.deliver_due, 200)
    return out


# ---------------------------------------------------------------- enrollments, deductions and payroll files (week 4)
def _replay(response: Response, result: Any) -> dict[str, Any]:
    response.status_code = result.status_code
    if result.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return result.body  # type: ignore[no-any-return]


@router.get("/companies/{company_id}/enrollments")
def list_enrollments(
    company_id: UUID,
    q: str | None = Query(default=None, max_length=100),
    status: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: CurrentUser = Depends(require_company(Permission.ENROLLMENT_READ)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return c.deductions.enrollments(user, company_id, q=q, status=status, limit=limit, offset=offset)


@router.get("/companies/{company_id}/deductions")
def list_deductions(
    company_id: UUID,
    period: s.Period = Query(),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: CurrentUser = Depends(require_company(Permission.DEDUCTION_READ)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return c.deductions.for_period(user, company_id, period, limit=limit, offset=offset)


@router.post("/companies/{company_id}/deductions/approve")
def approve_deductions(
    company_id: UUID,
    body: s.PeriodIn,
    response: Response,
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require_company(Permission.DEDUCTION_APPROVE)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return _replay(response, c.deductions.approve_period(user, company_id, key=idempotency_key, period_text=body.period))


@router.post("/companies/{company_id}/deductions/reconcile")
def reconcile_deductions(
    company_id: UUID,
    body: s.ReconcileIn,
    response: Response,
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require_company(Permission.DEDUCTION_RECONCILE)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    rows = [r.model_dump() for r in body.results]
    return _replay(response, c.deductions.reconcile(user, company_id, key=idempotency_key, period_text=body.period, rows=rows))


@router.get("/companies/{company_id}/payroll-formats")
def list_payroll_formats(
    company_id: UUID, user: CurrentUser = Depends(require_company(Permission.PAYROLL_FORMAT_MANAGE)), c: Container = Depends(container)
) -> list[dict[str, Any]]:
    return c.payroll.formats(user, company_id)


@router.put("/companies/{company_id}/payroll-formats/{format_id}")
def save_payroll_format(
    company_id: UUID,
    format_id: UUID,
    body: s.PayrollFormatIn,
    response: Response,
    user: CurrentUser = Depends(require_company(Permission.PAYROLL_FORMAT_MANAGE)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    saved, created = c.payroll.save_format(
        user, company_id, format_id, code=body.code, name=body.name, is_active=body.is_active, config=body.config
    )
    response.status_code = 201 if created else 200
    return saved


@router.get("/companies/{company_id}/payroll-exports")
def list_payroll_exports(
    company_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: CurrentUser = Depends(require_company(Permission.PAYROLL_EXPORT)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return c.payroll.exports(user, company_id, limit=limit, offset=offset)


@router.post("/companies/{company_id}/payroll-exports", status_code=201)
def create_payroll_export(
    company_id: UUID,
    body: s.PayrollExportIn,
    response: Response,
    idempotency_key: str = IdempotencyKey,
    user: CurrentUser = Depends(require_company(Permission.PAYROLL_EXPORT)),
    c: Container = Depends(container),
) -> dict[str, Any]:
    return _replay(
        response, c.payroll.create_export(user, company_id, key=idempotency_key, period_text=body.period, format_id=body.format_id)
    )


@router.get("/companies/{company_id}/payroll-exports/{export_id}/download")
def download_payroll_export(
    company_id: UUID,
    export_id: UUID,
    user: CurrentUser = Depends(require_company(Permission.PAYROLL_EXPORT)),
    c: Container = Depends(container),
) -> Response:
    name, content = c.payroll.download(user, company_id, export_id)
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )
