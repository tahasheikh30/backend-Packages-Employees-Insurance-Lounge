from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

from anyio import to_thread
from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response

from app.api import schemas as s
from app.api.deps import container, require, signed_in
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.privileges import Permission
from app.services.auth import SessionResult

router = APIRouter(prefix="/api", tags=["auth"])
SENT = "If the details are correct, a code has been sent to your registered email"


async def _password_check(request: Request, fn: Callable[..., Any], *args: Any) -> Any:
    """Checking or setting a password costs about a quarter of a second of CPU. These get a few threads of their own: in a morning
    rush the sign-ins queue among themselves instead of filling every request thread and freezing the pages of people already in."""
    return await to_thread.run_sync(partial(fn, *args), limiter=request.app.state.password_checks)


def _session(r: SessionResult) -> dict[str, object]:
    return {"access_token": r.token, "token_type": "bearer", "must_change_password": r.must_change_password}


@router.post("/auth/login")
async def login(body: s.LoginIn, request: Request, bg: BackgroundTasks, c: Container = Depends(container)) -> dict[str, object]:
    outcome = await _password_check(request, c.auth.login, body.identifier, body.password)
    if isinstance(outcome, SessionResult):
        return _session(outcome)
    bg.add_task(c.notifications.deliver_due)
    return {"challenge_id": outcome, "message": "A code has been sent to your registered email"}


@router.post("/auth/otp/verify")
def verify(body: s.OtpVerifyIn, c: Container = Depends(container)) -> dict[str, object]:
    return _session(c.auth.verify_login_code(body.challenge_id, body.code))


@router.post("/auth/otp/resend")
def resend(body: s.ChallengeIn, bg: BackgroundTasks, c: Container = Depends(container)) -> dict[str, object]:
    cid = c.auth.resend_code(body.challenge_id)
    bg.add_task(c.notifications.deliver_due)
    return {"challenge_id": cid, "message": SENT}


@router.post("/auth/password/forgot")
def forgot(body: s.ForgotIn, bg: BackgroundTasks, c: Container = Depends(container)) -> dict[str, object]:
    cid = c.auth.forgot_password(body.identifier)
    bg.add_task(c.notifications.deliver_due)
    return {"challenge_id": cid, "message": SENT}


@router.post("/auth/password/reset")
async def reset(body: s.ResetIn, request: Request, c: Container = Depends(container)) -> dict[str, str]:
    await _password_check(request, c.auth.reset_password, body.challenge_id, body.code, body.new_password)
    return {"message": "Your password has been changed. Sign in with the new password"}


@router.post("/auth/password/change")
async def change(body: s.ChangePasswordIn, request: Request, user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)),
           c: Container = Depends(container)) -> dict[str, object]:
    r = await _password_check(request, c.auth.change_password, user.id, body.current_password, body.new_password)
    return _session(r)


@router.post("/auth/logout", status_code=204)
def logout(user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)), c: Container = Depends(container)) -> Response:
    c.auth.logout(user.id)
    return Response(status_code=204)


@router.post("/auth/sessions/revoke-others")
def sign_out_others(user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)),
                    c: Container = Depends(container)) -> dict[str, object]:
    return _session(c.auth.sign_out_others(user.id))


@router.get("/me/sign-ins")
def my_sign_ins(user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)),
                c: Container = Depends(container)) -> list[dict[str, object]]:
    return c.auth.recent_sign_ins(user.id)


@router.get("/me")
def me(user: CurrentUser = Depends(signed_in), c: Container = Depends(container)) -> dict[str, object]:
    user.require(Permission.PROFILE_READ_OWN)
    return c.auth.profile(user.id)


@router.get("/me/preferences")
def my_preferences(user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)),
                   c: Container = Depends(container)) -> dict[str, object]:
    return c.auth.preferences(user.id)


@router.patch("/me/preferences")
def change_my_preferences(body: s.PreferencesIn, user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)),
                          c: Container = Depends(container)) -> dict[str, object]:
    return c.auth.set_preferences(user.id, body.given())


@router.get("/me/employments")
def my_employments(user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)),
                   c: Container = Depends(container)) -> list[dict[str, object]]:
    return c.employees.own(user)
