"""SAP single sign-on and the directory sync integration."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Query
from fastapi.responses import RedirectResponse, Response

from app.api import schemas as s
from app.api.deps import ServiceUnavailable, container, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.roles import Permission
from app.services.directory_sync import DirectorySyncService
from app.services.sso import SsoService

router = APIRouter(prefix="/api", tags=["sso"])


def _sso(c: Container) -> SsoService:
    if c.sso is None:
        raise ServiceUnavailable("Single sign-on is not set up")
    return c.sso


def _sync(c: Container) -> DirectorySyncService:
    if c.directory_sync is None:
        raise ServiceUnavailable("The SAP directory is not connected")
    return c.directory_sync


@router.get("/auth/methods")
def methods(c: Container = Depends(container)) -> dict[str, bool]:
    return {"sso": c.sso is not None, "password": True}      # staff always use the password; employees use SSO when on


@router.get("/auth/sso/login")
def sso_login(c: Container = Depends(container)) -> RedirectResponse:
    return RedirectResponse(_sso(c).start(), status_code=302)


@router.post("/auth/sso/acs")
def sso_acs(SAMLResponse: str = Form(max_length=400_000), c: Container = Depends(container)) -> RedirectResponse:
    return RedirectResponse(_sso(c).complete(SAMLResponse), status_code=303)


@router.post("/auth/sso/exchange")
def sso_exchange(body: s.SsoExchangeIn, c: Container = Depends(container)) -> dict[str, object]:
    r = _sso(c).exchange(body.code)
    return {"access_token": r.token, "token_type": "bearer", "must_change_password": False}


@router.get("/auth/sso/metadata")
def sso_metadata(c: Container = Depends(container)) -> Response:
    return Response(_sso(c).metadata(), media_type="application/samlmetadata+xml")


@router.post("/integrations/directory/sync", status_code=202)
def start_sync(bg: BackgroundTasks, user: CurrentUser = Depends(require(Permission.INTEGRATION_MANAGE)),
               c: Container = Depends(container)) -> dict[str, Any]:
    svc = _sync(c)
    run_id = svc.begin("manual", user)
    bg.add_task(svc.execute, run_id)
    return {"run_id": run_id, "status": "running"}


@router.get("/integrations/directory/runs")
def list_runs(limit: int = Query(default=20, ge=1, le=100), offset: int = Query(default=0, ge=0, le=1_000_000),
              user: CurrentUser = Depends(require(Permission.INTEGRATION_MANAGE)), c: Container = Depends(container)) -> dict[str, Any]:
    return _sync(c).list(limit, offset)


@router.get("/integrations/directory/runs/{run_id}")
def get_run(run_id: UUID, user: CurrentUser = Depends(require(Permission.INTEGRATION_MANAGE)),
            c: Container = Depends(container)) -> dict[str, Any]:
    return _sync(c).get(run_id)
