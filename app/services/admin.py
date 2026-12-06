"""Accounts, grants and companies. A group admin manages company-HR accounts; a super admin manages everyone."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.domain.passwords import generate_temporary_password
from app.domain.ports import Clock, PasswordHasher
from app.domain.records import UserRecord
from app.domain.roles import Permission, Role
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._@-]{2,79}$")
_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
_CODE = re.compile(r"^[a-z0-9-]{2,40}$")


def _view(u: dict[str, Any]) -> dict[str, Any]:
    return {k: u[k] for k in ("id", "username", "email", "role", "is_active", "must_change_password") if k in u}


class AdminService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, hasher: PasswordHasher) -> None:
        self._uow, self._clock, self._hasher = uow, clock, hasher

    # ------------------------------------------------------------------ who may manage whom
    @staticmethod
    def _require_manage(actor: CurrentUser, target_role: Role) -> None:
        """Group admins manage company-HR accounts; everything else needs USER_MANAGE (super admin)."""
        if target_role is Role.COMPANY_HR:
            actor.require(Permission.HR_USER_MANAGE)
        else:
            actor.require(Permission.USER_MANAGE)

    # ------------------------------------------------------------------ users
    def list_users(self, actor: CurrentUser, *, limit: int, offset: int) -> list[dict[str, Any]]:
        actor.require(Permission.HR_USER_MANAGE)
        roles = None if actor.can(Permission.USER_MANAGE) else [Role.COMPANY_HR]
        with self._uow() as uow:
            return [{**r, "role": r["role"]} for r in uow.users.list(roles=roles, limit=limit, offset=offset)]

    def create_user(self, actor: CurrentUser, *, username: str, email: str, role: Role,
                    company_ids: set[UUID], provider_ids: set[UUID]) -> dict[str, Any]:
        if role is Role.EMPLOYEE:
            raise ValidationFailed("Employee accounts are created from the employee master")
        self._require_manage(actor, role)
        username, email = username.strip().lower(), email.strip().lower()
        if not _USERNAME.match(username):
            raise ValidationFailed("Username must be 3 to 80 characters: letters, digits and . _ @ -")
        if len(email) > 254 or not _EMAIL.match(email):
            raise ValidationFailed("Email is not valid")
        self._check_grant_shape(role, company_ids, provider_ids)
        temp = generate_temporary_password()
        with self._uow() as uow:
            now = self._clock.now()
            if uow.users.find_by_username_or_email(username, email):
                raise Conflict("That username or email is already in use")
            self._check_grants_exist(uow, role, company_ids, provider_ids)
            uid = uow.users.create(username=username, email=email, role=role, password_hash=self._hasher.hash(temp),
                                   person_id=None, now=now)
            self._write_grants(uow, uid, role, company_ids, provider_ids, actor)
            uow.outbox.enqueue(email, "welcome", {"username": username, "password": temp}, now)
            audit.record(uow, actor, "user.created", entity_type="user", entity_id=uid, role=role.value)
        return {"id": uid, "username": username, "email": email, "role": role.value, "is_active": True,
                "must_change_password": True}

    def update_user(self, actor: CurrentUser, user_id: UUID, *, email: str | None, is_active: bool | None) -> dict[str, Any]:
        with self._uow() as uow:
            now = self._clock.now()
            uow.users.lock_super_admins()
            target = self._target(uow, actor, user_id)
            if email is not None:
                email = email.strip().lower()
                if len(email) > 254 or not _EMAIL.match(email):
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
                    if target.role is Role.SUPER_ADMIN and uow.users.count_active_super_admins() <= 1:
                        raise Conflict("The last active super admin cannot be deactivated")
                uow.users.set_active(user_id, is_active, now)
                audit.record(uow, actor, "user.activated" if is_active else "user.deactivated",
                             entity_type="user", entity_id=user_id)
            fresh = uow.users.get(user_id)
            assert fresh is not None
            return {"id": fresh.id, "username": fresh.username, "email": fresh.email, "role": fresh.role.value,
                    "is_active": fresh.is_active, "must_change_password": fresh.must_change_password}

    def reset_password(self, actor: CurrentUser, user_id: UUID) -> None:
        temp = generate_temporary_password()
        with self._uow() as uow:
            now = self._clock.now()
            target = self._target(uow, actor, user_id)
            uow.users.set_password(user_id, self._hasher.hash(temp), now, must_change=True)
            uow.outbox.enqueue(target.email, "password_reset_temp", {"username": target.username, "password": temp}, now)
            audit.record(uow, actor, "user.password_reset", entity_type="user", entity_id=user_id)

    def set_grants(self, actor: CurrentUser, user_id: UUID, *, company_ids: set[UUID], provider_ids: set[UUID]) -> dict[str, Any]:
        with self._uow() as uow:
            target = self._target(uow, actor, user_id)
            if target.role not in (Role.COMPANY_HR, Role.UNDERWRITER):
                raise ValidationFailed("This role has no grants")
            self._check_grant_shape(target.role, company_ids, provider_ids)
            self._check_grants_exist(uow, target.role, company_ids, provider_ids)
            self._write_grants(uow, user_id, target.role, company_ids, provider_ids, actor)
            audit.record(uow, actor, "user.grants_changed", entity_type="user", entity_id=user_id,
                         companies=len(company_ids), providers=len(provider_ids))
            return {"id": user_id, "company_ids": sorted(company_ids), "provider_ids": sorted(provider_ids)}

    def get_grants(self, actor: CurrentUser, user_id: UUID) -> dict[str, Any]:
        with self._uow() as uow:
            target = self._target(uow, actor, user_id)
            return {"id": target.id, "company_ids": sorted(uow.users.company_grants(user_id)),
                    "provider_ids": sorted(uow.users.provider_grants(user_id))}

    # ------------------------------------------------------------------ companies
    def list_companies_for(self, actor: CurrentUser) -> list[dict[str, Any]]:
        with self._uow() as uow:
            return uow.companies.list(actor.company_scope())

    def create_company(self, actor: CurrentUser, *, code: str, name: str) -> dict[str, Any]:
        actor.require(Permission.COMPANY_MANAGE)
        code, name = code.strip().lower(), name.strip()
        if not _CODE.match(code):
            raise ValidationFailed("Company code must be 2 to 40 characters: lowercase letters, digits and -")
        if not name or len(name) > 120:
            raise ValidationFailed("Company name is required (up to 120 characters)")
        with self._uow() as uow:
            if uow.companies.code_taken(code):
                raise Conflict("That company code already exists")
            cid = uow.companies.create(code, name)
            audit.record(uow, actor, "company.created", company_id=cid, entity_type="company", entity_id=cid)
        return {"id": cid, "code": code, "name": name, "is_active": True}

    # ------------------------------------------------------------------ audit
    def read_audit(self, actor: CurrentUser, *, limit: int, offset: int, action: str | None) -> dict[str, Any]:
        actor.require(Permission.AUDIT_READ)
        with self._uow() as uow:
            ok, bad = uow.audit.verify_chain()
            return {"chain_ok": ok, "first_bad_id": bad,
                    "entries": uow.audit.list(actor.company_scope(), limit=limit, offset=offset, action=action)}

    # ------------------------------------------------------------------ helpers
    def _target(self, uow: UnitOfWork, actor: CurrentUser, user_id: UUID) -> UserRecord:
        target = uow.users.get(user_id, for_update=True)
        if target is None:
            raise NotFound("User not found")
        self._require_manage(actor, target.role)
        return target

    @staticmethod
    def _check_grant_shape(role: Role, company_ids: set[UUID], provider_ids: set[UUID]) -> None:
        if role is Role.COMPANY_HR:
            if not company_ids:
                raise ValidationFailed("Company HR accounts need at least one company")
            if provider_ids:
                raise ValidationFailed("Company HR accounts have no providers")
        elif role is Role.UNDERWRITER:
            if not provider_ids:
                raise ValidationFailed("Underwriter accounts need at least one provider")
            if company_ids:
                raise ValidationFailed("Underwriter accounts have no companies")
        elif company_ids or provider_ids:
            raise ValidationFailed("This role has no grants")

    @staticmethod
    def _check_grants_exist(uow: UnitOfWork, role: Role, company_ids: set[UUID], provider_ids: set[UUID]) -> None:
        if company_ids and uow.companies.exists(company_ids) != company_ids:
            raise ValidationFailed("One or more companies do not exist")
        if provider_ids and uow.users.existing_provider_ids(provider_ids) != provider_ids:
            raise ValidationFailed("One or more providers do not exist")

    @staticmethod
    def _write_grants(uow: UnitOfWork, user_id: UUID, role: Role, company_ids: set[UUID], provider_ids: set[UUID],
                      actor: CurrentUser) -> None:
        if role is Role.COMPANY_HR:
            uow.users.replace_company_grants(user_id, company_ids, actor.id)
        elif role is Role.UNDERWRITER:
            uow.users.replace_provider_grants(user_id, provider_ids)
