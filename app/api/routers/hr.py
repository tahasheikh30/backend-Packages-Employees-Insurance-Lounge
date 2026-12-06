from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api import schemas as s
from app.api.deps import container, require, require_company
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
