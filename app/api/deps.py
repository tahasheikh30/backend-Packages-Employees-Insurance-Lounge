"""Request dependencies: the container, the signed-in user, and permission checks.

Only `current_user` touches the database, so only it runs on a request thread. The others are `async` although they await nothing:
a plain function would be sent to a thread and back for a few microseconds of work, several times per request."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from fastapi import Depends, Header, Request, Response

from app.container import Container
from app.domain.access import CurrentUser
from app.domain.errors import AppError, Forbidden, Unauthorized
from app.domain.privileges import Permission
from app.domain.row_access import RowAccess, bind
from app.services.idempotency import CreateResult

# A user who must change a temporary password may only do these until they have.
ALLOWED_BEFORE_PASSWORD_CHANGE = {"/api/auth/password/change", "/api/auth/logout", "/api/me"}


class PasswordChangeRequired(Forbidden):
    code = "password_change_required"


class ServiceUnavailable(AppError):
    status_code = 503
    code = "service_unavailable"


IdempotencyKey = Header(alias="Idempotency-Key", min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


def replay(response: Response, result: CreateResult) -> dict[str, Any]:
    """Answer an idempotent request, saying so when the answer is the stored one from the first time."""
    response.status_code = result.status_code
    if result.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return result.body


async def container(request: Request) -> Container:
    c = getattr(request.app.state, "container", None)
    if c is None:
        raise ServiceUnavailable("The service is not configured")
    return c  # type: ignore[no-any-return]


def current_user(request: Request, authorization: str | None = Header(default=None),
                 c: Container = Depends(container)) -> CurrentUser:
    if not authorization or not authorization.startswith("Bearer ") or len(authorization) > 2100:
        raise Unauthorized("Sign in to continue")
    user = c.auth.authenticate(authorization[7:].strip())
    if user.must_change_password and request.url.path not in ALLOWED_BEFORE_PASSWORD_CHANGE:
        raise PasswordChangeRequired("You must change your temporary password first")
    return user


async def signed_in(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    """The caller, with the database narrowed to what is theirs. It must be `async`: what a threaded dependency sets is lost."""
    bind(RowAccess.for_user(user))
    return user


def require(permission: Permission) -> Callable[..., Awaitable[CurrentUser]]:
    """Route dependency: signed in AND holding the permission, checked before the body is parsed."""
    async def dependency(user: CurrentUser = Depends(signed_in)) -> CurrentUser:
        user.require(permission)
        return user
    return dependency


def require_company(permission: Permission) -> Callable[..., Awaitable[CurrentUser]]:
    """Permission AND the company in the path must be within the caller's scope, checked before the
    request body is even parsed, so a caller never learns anything about a company that is not theirs."""
    async def dependency(company_id: UUID, user: CurrentUser = Depends(require(permission))) -> CurrentUser:
        user.company_scope(permission).require(company_id)
        return user
    return dependency
