"""Accounts and what each may do. Whoever holds the permission manages accounts and hands out privileges, never more than they hold."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.domain.passwords import generate_temporary_password
from app.domain.people import is_email
from app.domain.ports import Clock, PasswordHasher
from app.domain.privileges import (
    DIMENSION,
    GRANTABLE,
    IMPLIES,
    LABELS,
    AccountKind,
    Dimension,
    Grant,
    Permission,
    Preset,
    check_shape,
    covers_all,
    expand,
    preset_grants,
)
from app.domain.records import UserRecord
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

USERNAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._@-]{2,79}$")


def _view(u: dict[str, Any]) -> dict[str, Any]:
    return {k: u[k] for k in ("id", "username", "email", "kind", "is_active", "must_change_password") if k in u}


def _grant_view(g: Grant) -> dict[str, Any]:
    return {"permission": g.permission.value, "everything": g.everything, "ids": sorted(g.targets)}


def _names(grants: list[Grant]) -> list[str]:
    return sorted(f"{g.permission.value}:{'all' if g.everything else len(g.targets)}" for g in grants)


class AccountService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, hasher: PasswordHasher) -> None:
        self._uow, self._clock, self._hasher = uow, clock, hasher

    # ------------------------------------------------------------------ catalogue of what can be granted
    @staticmethod
    def permission_catalogue() -> list[dict[str, Any]]:
        return [{"permission": p.value, "label": LABELS[p], "scope": DIMENSION[p].value,
                 "implies": sorted(i.value for i in IMPLIES.get(p, ()))}
                for p in sorted(GRANTABLE, key=lambda x: x.value)]

    @staticmethod
    def presets() -> list[dict[str, Any]]:
        needs = {Preset.COMPANY_HR: "companies", Preset.UNDERWRITER: "providers"}
        return [{"preset": p.value, "needs": needs.get(p)} for p in Preset]

    # ------------------------------------------------------------------ accounts
    def list_users(self, actor: CurrentUser, *, limit: int, offset: int, kind: AccountKind | None = None) -> list[dict[str, Any]]:
        actor.require(Permission.USER_READ)
        with self._uow() as uow:
            rows: list[dict[str, Any]] = []
            if kind in (None, AccountKind.STAFF):                 # staff accounts are few: filter them by what the caller may manage
                staff_grants = uow.users.all_staff_grants()
                rows += [r for r in uow.users.list(kind=AccountKind.STAFF)
                         if self._may_see(actor, r["kind"], staff_grants.get(r["id"], []))]
            if kind in (None, AccountKind.EMPLOYEE) and actor.can(Permission.EMPLOYEE_ACCOUNT_MANAGE):
                rows += uow.users.list(kind=AccountKind.EMPLOYEE, limit=offset + limit)    # employee accounts are many: page in the DB
            rows.sort(key=lambda r: r["id"])
            rows.sort(key=lambda r: r["created_at"], reverse=True)       # newest first; ties stay in id order (the sort is stable)
            return [_view(r) for r in rows[offset: offset + limit]]

    def create_user(self, actor: CurrentUser, *, username: str, email: str, preset: Preset | None,
                    privileges: list[Grant] | None, company_ids: set[UUID], provider_ids: set[UUID]) -> dict[str, Any]:
        actor.require(Permission.USER_MANAGE)
        if (preset is None) == (privileges is None):
            raise ValidationFailed("Give either a preset or a list of privileges")
        grants = preset_grants(preset, company_ids, provider_ids) if preset is not None else (privileges or [])
        check_shape(grants)
        self._check_can_grant(actor, grants)
        username, email = username.strip().lower(), email.strip().lower()
        if not USERNAME_PATTERN.match(username):
            raise ValidationFailed("Username must be 3 to 80 characters: letters, digits and . _ @ -")
        if not is_email(email):
            raise ValidationFailed("Email is not valid")
        temp = generate_temporary_password()
        with self._uow() as uow:
            now = self._clock.now()
            if uow.users.find_by_username_or_email(username, email):
                raise Conflict("That username or email is already in use")
            self._check_targets_exist(uow, grants)
            uid = uow.users.create(username=username, email=email, kind=AccountKind.STAFF,
                                   password_hash=self._hasher.hash(temp), person_id=None, now=now)
            uow.users.replace_grants(uid, grants, actor.id)
            uow.outbox.enqueue(email, "welcome", {"username": username, "password": temp}, now)
            audit.record(uow, actor, "user.created", entity_type="user", entity_id=uid,
                         preset=preset.value if preset else None, privileges=_names(grants))
        return {"id": uid, "username": username, "email": email, "kind": AccountKind.STAFF.value, "is_active": True,
                "must_change_password": True}

    def update_user(self, actor: CurrentUser, user_id: UUID, *, email: str | None, is_active: bool | None) -> dict[str, Any]:
        with self._uow() as uow:
            now = self._clock.now()
            uow.users.lock_privilege_managers()
            target = self._target(uow, actor, user_id)
            if email is not None:
                email = email.strip().lower()
                if not is_email(email):
                    raise ValidationFailed("Email is not valid")
                other = uow.users.find_by_email(email)
                if other and other.id != user_id:
                    raise Conflict("That email is already in use")
                uow.users.set_email(user_id, email)
                audit.record(uow, actor, "user.email_changed", entity_type="user", entity_id=user_id)
            if is_active is not None and is_active != target.is_active:
                if not is_active:
                    if user_id == actor.id:
                        raise Forbidden("You cannot deactivate your own account")
                    if self._holds_privilege_manage(uow, user_id) and uow.users.count_active_privilege_managers() <= 1:
                        raise Conflict("The last active holder of privilege management cannot be deactivated")
                uow.users.set_active(user_id, is_active, now)
                audit.record(uow, actor, "user.activated" if is_active else "user.deactivated",
                             entity_type="user", entity_id=user_id)
            fresh = uow.users.get(user_id)
            assert fresh is not None
            return {"id": fresh.id, "username": fresh.username, "email": fresh.email, "kind": fresh.kind.value,
                    "is_active": fresh.is_active, "must_change_password": fresh.must_change_password}

    def reset_password(self, actor: CurrentUser, user_id: UUID) -> None:
        temp = generate_temporary_password()
        with self._uow() as uow:
            now = self._clock.now()
            target = self._target(uow, actor, user_id)
            uow.users.set_password(user_id, self._hasher.hash(temp), now, must_change=True)
            uow.outbox.enqueue(target.email, "password_reset_temp", {"username": target.username, "password": temp}, now)
            audit.record(uow, actor, "user.password_reset", entity_type="user", entity_id=user_id)

    # ------------------------------------------------------------------ privileges
    def get_privileges(self, actor: CurrentUser, user_id: UUID) -> dict[str, Any]:
        actor.require(Permission.PRIVILEGE_READ)
        with self._uow() as uow:
            target = self._target(uow, actor, user_id, reading=True)
            return {"id": target.id, "kind": target.kind.value, "privileges": [_grant_view(g) for g in uow.users.grants(user_id)]}

    def set_privileges(self, actor: CurrentUser, user_id: UUID, grants: list[Grant]) -> dict[str, Any]:
        """Replaces the whole set. You can only hand out what you hold yourself, and never to yourself."""
        actor.require(Permission.PRIVILEGE_MANAGE)
        if user_id == actor.id:
            raise Forbidden("You cannot change your own privileges")
        check_shape(grants)
        self._check_can_grant(actor, grants)
        with self._uow() as uow:
            uow.users.lock_privilege_managers()
            target = self._target(uow, actor, user_id)
            if target.kind is not AccountKind.STAFF:
                raise ValidationFailed("Employee accounts take no privileges")
            self._check_targets_exist(uow, grants)
            if (self._holds_privilege_manage(uow, user_id) and target.is_active
                    and not self._keeps_privilege_manage(grants) and uow.users.count_active_privilege_managers() <= 1):
                raise Conflict("The last holder of privilege management cannot lose it")
            before = {g.permission for g in uow.users.grants(user_id)}
            uow.users.replace_grants(user_id, grants, actor.id)
            after = {g.permission for g in grants}
            audit.record(uow, actor, "user.privileges_changed", entity_type="user", entity_id=user_id,
                         privileges=_names(grants), added=sorted(p.value for p in after - before),
                         removed=sorted(p.value for p in before - after))
            return {"id": user_id, "privileges": [_grant_view(g) for g in uow.users.grants(user_id)]}

    # ------------------------------------------------------------------ helpers
    def _target(self, uow: UnitOfWork, actor: CurrentUser, user_id: UUID, *, reading: bool = False) -> UserRecord:
        target = uow.users.get(user_id, for_update=not reading)
        if target is None:
            raise NotFound("User not found")
        if target.kind is AccountKind.EMPLOYEE:
            actor.require(Permission.EMPLOYEE_ACCOUNT_MANAGE)
        else:
            actor.require(Permission.USER_READ if reading else Permission.USER_MANAGE)
            if not covers_all(actor.grants, expand(uow.users.grants(user_id)).values()):
                raise Forbidden("That account holds privileges you do not hold, so it is not yours to manage")
        return target

    @staticmethod
    def _may_see(actor: CurrentUser, kind: str, target_grants: list[Grant]) -> bool:
        if kind == AccountKind.EMPLOYEE.value:
            return actor.can(Permission.EMPLOYEE_ACCOUNT_MANAGE)
        return covers_all(actor.grants, expand(target_grants).values())

    @staticmethod
    def _check_can_grant(actor: CurrentUser, grants: list[Grant]) -> None:
        if not covers_all(actor.grants, expand(grants).values()):
            raise Forbidden("You can only grant privileges that you hold yourself, with the same or a smaller scope")

    @staticmethod
    def _keeps_privilege_manage(grants: list[Grant]) -> bool:
        return any(g.permission is Permission.PRIVILEGE_MANAGE and g.everything for g in grants)

    @staticmethod
    def _holds_privilege_manage(uow: UnitOfWork, user_id: UUID) -> bool:
        return AccountService._keeps_privilege_manage(uow.users.grants(user_id))

    @staticmethod
    def _check_targets_exist(uow: UnitOfWork, grants: list[Grant]) -> None:
        company_ids = {t for g in grants if DIMENSION[g.permission] is Dimension.COMPANY for t in g.targets}
        provider_ids = {t for g in grants if DIMENSION[g.permission] is Dimension.PROVIDER for t in g.targets}
        if company_ids and uow.companies.exists(company_ids) != company_ids:
            raise ValidationFailed("One or more companies do not exist")
        if provider_ids and uow.users.existing_provider_ids(provider_ids) != provider_ids:
            raise ValidationFailed("One or more providers do not exist")
