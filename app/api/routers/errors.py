"""Watching the system: the browser reports a failure; administrators read the faults and the health checks."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from app.api import schemas as s
from app.api.deps import container, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.privileges import Permission

router = APIRouter(prefix="/api", tags=["errors"])


@router.post("/errors", status_code=204)
def report(body: s.BrowserErrorIn, user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)),
           c: Container = Depends(container)) -> Response:
    c.errors.browser(user.id, kind=body.kind, message=body.message, stack=body.stack, page=body.page)
    return Response(status_code=204)


@router.get("/admin/errors")
def errors(fixed: bool = False, user: CurrentUser = Depends(require(Permission.ERROR_READ)),
           c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.errors.listed(user, fixed=fixed)


@router.get("/admin/health")
def system_health(user: CurrentUser = Depends(require(Permission.ERROR_READ)), c: Container = Depends(container)) -> dict[str, Any]:
    return c.health.report(user)


@router.post("/admin/errors/{report_id}/resolve", status_code=204)
def resolve(report_id: UUID, user: CurrentUser = Depends(require(Permission.ERROR_MANAGE)),
            c: Container = Depends(container)) -> Response:
    c.errors.resolve(user, report_id)
    return Response(status_code=204)
