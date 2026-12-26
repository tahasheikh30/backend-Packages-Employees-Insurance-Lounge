from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response

from app.api import schemas as s
from app.api.deps import container, require
from app.container import Container
from app.domain.access import CurrentUser
from app.domain.errors import ValidationFailed
from app.domain.privileges import AccountKind, Grant, Permission, Preset

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _grants(items: list[s.PrivilegeIn] | None) -> list[Grant] | None:
    if items is None:
        return None
    out = []
    for i in items:
        try:
            perm = Permission(i.permission)
        except ValueError as exc:
            raise ValidationFailed(f"Unknown permission: {i.permission}") from exc
        out.append(Grant(perm, i.everything, frozenset(i.ids)))
    return out


@router.get("/permissions")
def permissions(user: CurrentUser = Depends(require(Permission.PRIVILEGE_READ)), c: Container = Depends(container)) -> dict[str, Any]:
    return {"permissions": c.accounts.permission_catalogue(), "presets": c.accounts.presets()}


@router.get("/providers")
def list_providers(user: CurrentUser = Depends(require(Permission.PROVIDER_READ)),
                   c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.portal_settings.list_providers(user)


@router.patch("/providers/{provider_id}")
def set_provider_mailboxes(provider_id: UUID, body: s.ProviderMailboxesIn,
                           user: CurrentUser = Depends(require(Permission.PROVIDER_MANAGE)),
                           c: Container = Depends(container)) -> dict[str, Any]:
    return c.portal_settings.set_provider_mailboxes(user, provider_id, underwriting_email=body.underwriting_email,
                                          claims_email=body.claims_email)


@router.get("/mailboxes")
def get_mailboxes(user: CurrentUser = Depends(require(Permission.INTEGRATION_READ)), c: Container = Depends(container)) -> dict[str, str]:
    return c.portal_settings.get_mailboxes(user)


@router.patch("/mailboxes")
def set_mailboxes(body: s.MailboxesIn, user: CurrentUser = Depends(require(Permission.INTEGRATION_MANAGE)),
                  c: Container = Depends(container)) -> dict[str, str]:
    return c.portal_settings.set_mailboxes(user, body.model_dump())


@router.get("/sign-in-codes")
def get_sign_in_codes(user: CurrentUser = Depends(require(Permission.SECURITY_MANAGE)),
                      c: Container = Depends(container)) -> dict[str, bool]:
    return c.portal_settings.get_sign_in_codes(user)


@router.put("/sign-in-codes")
def set_sign_in_codes(body: s.SignInCodesIn, user: CurrentUser = Depends(require(Permission.SECURITY_MANAGE)),
                      c: Container = Depends(container)) -> dict[str, bool]:
    return c.portal_settings.set_sign_in_codes(user, {AccountKind.EMPLOYEE: body.employees, AccountKind.STAFF: body.staff})


@router.get("/hr-accounts")
def hr_accounts(user: CurrentUser = Depends(require(Permission.USER_READ)), c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.companies.hr_accounts(user)


@router.get("/payroll-schedule")
def get_payroll_schedule(user: CurrentUser = Depends(require(Permission.INTEGRATION_READ)),
                         c: Container = Depends(container)) -> dict[str, Any]:
    return c.payroll_schedule.get(user)


@router.put("/payroll-schedule")
def set_payroll_schedule(body: s.PayrollScheduleIn, user: CurrentUser = Depends(require(Permission.INTEGRATION_MANAGE)),
                         c: Container = Depends(container)) -> dict[str, Any]:
    send_time = body.time.replace(second=0, microsecond=0, tzinfo=None)
    return c.payroll_schedule.save(user, enabled=body.enabled, day=body.day, send_time=send_time)


@router.get("/users")
def list_users(limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1_000_000),
               kind: Literal["staff", "employee"] | None = Query(default=None),
               user: CurrentUser = Depends(require(Permission.USER_READ)), c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.accounts.list_users(user, limit=limit, offset=offset, kind=AccountKind(kind) if kind else None)


@router.post("/users", status_code=201)
def create_user(body: s.UserCreateIn, bg: BackgroundTasks, user: CurrentUser = Depends(require(Permission.USER_MANAGE)),
                c: Container = Depends(container)) -> dict[str, Any]:
    out = c.accounts.create_user(user, username=body.username, email=body.email,
                              preset=Preset(body.preset) if body.preset else None, privileges=_grants(body.privileges),
                              company_ids=set(body.company_ids), provider_ids=set(body.provider_ids))
    bg.add_task(c.notifications.deliver_due)
    return out


@router.patch("/users/{user_id}")
def update_user(user_id: UUID, body: s.UserUpdateIn, user: CurrentUser = Depends(require(Permission.USER_MANAGE)),
                c: Container = Depends(container)) -> dict[str, Any]:
    return c.accounts.update_user(user, user_id, email=body.email, is_active=body.is_active)


@router.post("/users/{user_id}/reset-password", status_code=204)
def reset_password(user_id: UUID, bg: BackgroundTasks, user: CurrentUser = Depends(require(Permission.USER_MANAGE)),
                   c: Container = Depends(container)) -> Response:
    c.accounts.reset_password(user, user_id)
    bg.add_task(c.notifications.deliver_due)
    return Response(status_code=204)


@router.get("/users/{user_id}/privileges")
def get_privileges(user_id: UUID, user: CurrentUser = Depends(require(Permission.PRIVILEGE_READ)),
                   c: Container = Depends(container)) -> dict[str, Any]:
    return c.accounts.get_privileges(user, user_id)


@router.put("/users/{user_id}/privileges")
def set_privileges(user_id: UUID, body: s.PrivilegesIn, user: CurrentUser = Depends(require(Permission.PRIVILEGE_MANAGE)),
                   c: Container = Depends(container)) -> dict[str, Any]:
    return c.accounts.set_privileges(user, user_id, _grants(body.privileges) or [])


@router.get("/companies")
def list_companies(user: CurrentUser = Depends(require(Permission.COMPANY_READ)),
                   c: Container = Depends(container)) -> list[dict[str, Any]]:
    return c.companies.readable(user)


@router.post("/companies", status_code=201)
def create_company(body: s.CompanyIn, user: CurrentUser = Depends(require(Permission.COMPANY_MANAGE)),
                   c: Container = Depends(container)) -> dict[str, Any]:
    return c.companies.create(user, code=body.code, name=body.name)


@router.patch("/companies/{target_id}")
def edit_company(target_id: UUID, body: s.CompanyPatch, user: CurrentUser = Depends(require(Permission.COMPANY_MANAGE)),
                 c: Container = Depends(container)) -> dict[str, Any]:
    return c.companies.update(user, target_id, name=body.name, is_active=body.is_active)


@router.get("/audit")
def audit(limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1_000_000),
          action: str | None = Query(default=None, max_length=60),
          user: CurrentUser = Depends(require(Permission.AUDIT_READ)), c: Container = Depends(container)) -> dict[str, Any]:
    return c.audit_log.read(user, limit=limit, offset=offset, action=action)


# ---------------------------------------------------------------- product categories and icons (shared by every company)
@router.get("/catalogue/categories")
def list_categories(
    user: CurrentUser = Depends(require(Permission.PROVIDER_READ)), c: Container = Depends(container)
) -> list[dict[str, Any]]:
    return c.catalogue_look.categories()


@router.post("/catalogue/categories", status_code=201)
def create_category(
    body: s.CategoryIn, user: CurrentUser = Depends(require(Permission.PROVIDER_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.catalogue_look.create_category(user, code=body.code, label=body.label, chip=body.chip, sort_order=body.sort_order)


@router.patch("/catalogue/categories/{code}")
def edit_category(
    code: str, body: s.CategoryPatch, user: CurrentUser = Depends(require(Permission.PROVIDER_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.catalogue_look.update_category(user, code, fields=body.model_dump(exclude_unset=True))


@router.get("/catalogue/icons")
def list_icons(
    user: CurrentUser = Depends(require(Permission.PROVIDER_READ)), c: Container = Depends(container)
) -> list[dict[str, Any]]:
    return c.catalogue_look.icons()


@router.post("/catalogue/icons", status_code=201)
def create_icon(
    body: s.IconIn, user: CurrentUser = Depends(require(Permission.PROVIDER_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.catalogue_look.create_icon(user, code=body.code, label=body.label, path=body.path)


@router.put("/catalogue/icons/{code}")
def replace_icon(
    code: str, body: s.IconPatch, user: CurrentUser = Depends(require(Permission.PROVIDER_MANAGE)), c: Container = Depends(container)
) -> dict[str, Any]:
    return c.catalogue_look.update_icon(user, code, label=body.label, path=body.path)


@router.delete("/catalogue/icons/{code}", status_code=204)
def delete_icon(
    code: str, user: CurrentUser = Depends(require(Permission.PROVIDER_MANAGE)), c: Container = Depends(container)
) -> Response:
    c.catalogue_look.delete_icon(user, code)
    return Response(status_code=204)
