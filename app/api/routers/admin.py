from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response

from app.api import schemas as s
from app.api.deps import container, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.roles import Permission, Role

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/users")
def list_users(limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1_000_000),
               user: CurrentUser = Depends(require(Permission.HR_USER_MANAGE)), c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.admin.list_users(user, limit=limit, offset=offset)


@router.post("/users", status_code=201)
def create_user(body: s.UserCreateIn, bg: BackgroundTasks, user: CurrentUser = Depends(require(Permission.HR_USER_MANAGE)),
                c: Container = Depends(container)) -> dict[str, Any]:
    out = c.admin.create_user(user, username=body.username, email=body.email, role=Role(body.role),
                              company_ids=set(body.company_ids), provider_ids=set(body.provider_ids))
    bg.add_task(c.notifications.deliver_due)
    return out


@router.patch("/users/{user_id}")
def update_user(user_id: UUID, body: s.UserUpdateIn, user: CurrentUser = Depends(require(Permission.HR_USER_MANAGE)),
                c: Container = Depends(container)) -> dict[str, Any]:
    return c.admin.update_user(user, user_id, email=body.email, is_active=body.is_active)


@router.post("/users/{user_id}/reset-password", status_code=204)
def reset_password(user_id: UUID, bg: BackgroundTasks, user: CurrentUser = Depends(require(Permission.HR_USER_MANAGE)),
                   c: Container = Depends(container)) -> Response:
    c.admin.reset_password(user, user_id)
    bg.add_task(c.notifications.deliver_due)
    return Response(status_code=204)


@router.get("/users/{user_id}/grants")
def get_grants(user_id: UUID, user: CurrentUser = Depends(require(Permission.HR_USER_MANAGE)),
               c: Container = Depends(container)) -> dict[str, Any]:
    return c.admin.get_grants(user, user_id)


@router.put("/users/{user_id}/grants")
def set_grants(user_id: UUID, body: s.GrantsIn, user: CurrentUser = Depends(require(Permission.HR_USER_MANAGE)),
               c: Container = Depends(container)) -> dict[str, Any]:
    return c.admin.set_grants(user, user_id, company_ids=set(body.company_ids), provider_ids=set(body.provider_ids))


@router.get("/companies")
def list_companies(user: CurrentUser = Depends(require(Permission.COMPANY_MANAGE)),
                   c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.admin.list_companies_for(user)


@router.post("/companies", status_code=201)
def create_company(body: s.CompanyIn, user: CurrentUser = Depends(require(Permission.COMPANY_MANAGE)),
                   c: Container = Depends(container)) -> dict[str, Any]:
    return c.admin.create_company(user, code=body.code, name=body.name)


@router.get("/audit")
def audit(limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1_000_000),
          action: str | None = Query(default=None, max_length=60),
          user: CurrentUser = Depends(require(Permission.AUDIT_READ)), c: Container = Depends(container)) -> dict[str, Any]:
    return c.admin.read_audit(user, limit=limit, offset=offset, action=action)
