from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Response

from app.api import schemas as s
from app.api.deps import container, current_user, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.privileges import Permission

router = APIRouter(prefix="/api", tags=["auth"])
SENT = "If the details are correct, a code has been sent to your registered email"


@router.post("/auth/login")
def login(body: s.LoginIn, bg: BackgroundTasks, c: Container = Depends(container)) -> dict[str, object]:
    cid = c.auth.login(body.identifier, body.password)
    bg.add_task(c.notifications.deliver_due)
    return {"challenge_id": cid, "message": "A code has been sent to your registered email"}


@router.post("/auth/otp/verify")
def verify(body: s.OtpVerifyIn, c: Container = Depends(container)) -> dict[str, object]:
    r = c.auth.verify_login_code(body.challenge_id, body.code)
    return {"access_token": r.token, "token_type": "bearer", "must_change_password": r.must_change_password}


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
def reset(body: s.ResetIn, c: Container = Depends(container)) -> dict[str, str]:
    c.auth.reset_password(body.challenge_id, body.code, body.new_password)
    return {"message": "Your password has been changed. Sign in with the new password"}


@router.post("/auth/password/change")
def change(body: s.ChangePasswordIn, user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)),
           c: Container = Depends(container)) -> dict[str, object]:
    r = c.auth.change_password(user.id, body.current_password, body.new_password)
    return {"access_token": r.token, "token_type": "bearer", "must_change_password": False}


@router.post("/auth/logout", status_code=204)
def logout(user: CurrentUser = Depends(require(Permission.PROFILE_READ_OWN)), c: Container = Depends(container)) -> Response:
    c.auth.logout(user.id)
    return Response(status_code=204)


@router.get("/me")
def me(user: CurrentUser = Depends(current_user), c: Container = Depends(container)) -> dict[str, object]:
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
    return c.employees.own(user)  # type: ignore[return-value]
