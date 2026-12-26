"""The group's companies, and the HR accounts of each."""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.domain.access import AccessScope, CurrentUser
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.privileges import Permission
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

_CODE = re.compile(r"^[a-z0-9-]{2,40}$")
_HR_ACCOUNT_KEYS = ("id", "username", "email", "is_active")


class CompanyService:
    def __init__(self, uow: Callable[[], UnitOfWork]) -> None:
        self._uow = uow

    def readable(self, actor: CurrentUser) -> list[dict[str, Any]]:
        actor.require(Permission.COMPANY_READ)
        with self._uow() as uow:
            return uow.companies.list(actor.company_scope(Permission.COMPANY_READ))

    def pickable(self, actor: CurrentUser) -> list[dict[str, Any]]:
        """The companies whose employees this caller may see, for their company picker."""
        actor.require(Permission.EMPLOYMENT_READ)
        with self._uow() as uow:
            return uow.companies.list(actor.company_scope(Permission.EMPLOYMENT_READ))

    def create(self, actor: CurrentUser, *, code: str, name: str) -> dict[str, Any]:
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

    def update(self, actor: CurrentUser, company_id: UUID, *, name: str | None, is_active: bool | None) -> dict[str, Any]:
        """Rename a company or switch it off. A switched-off company's employees cannot start new applications or requests;
        policies, claims and HR records stay as they are. The code is permanent."""
        actor.require(Permission.COMPANY_MANAGE)
        name = name.strip() if name is not None else None
        if name is not None and (not name or len(name) > 120):
            raise ValidationFailed("Company name is required (up to 120 characters)")
        with self._uow() as uow:
            if uow.companies.get(company_id) is None:
                raise NotFound("Company not found")
            uow.companies.update(company_id, name, is_active)
            audit.record(uow, actor, "company.updated", company_id=company_id, entity_type="company", entity_id=company_id,
                         renamed=name is not None, is_active=is_active)
            return dict(uow.companies.get(company_id) or {})

    def hr_accounts(self, actor: CurrentUser) -> list[dict[str, Any]]:
        """Every company with the accounts that receive its payroll file, so one with nobody stands out."""
        actor.require(Permission.USER_READ)
        with self._uow() as uow:
            sent = uow.payroll_schedule.last_sent()
            accounts: defaultdict[UUID, list[dict[str, Any]]] = defaultdict(list)
            for a in uow.payroll_schedule.hr_accounts():
                accounts[a["company_id"]].append({k: a[k] for k in _HR_ACCOUNT_KEYS})
            return [{"id": c["id"], "name": c["name"], "is_active": c["is_active"],
                     "last_sent": f"{sent[c['id']]:%Y-%m}" if c["id"] in sent else None,
                     "accounts": accounts[c["id"]]}
                    for c in uow.companies.list(AccessScope.everything())]
