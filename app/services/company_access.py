"""The check every request about one company starts with."""
from __future__ import annotations

from uuid import UUID

from app.domain.access import AccessScope, CurrentUser
from app.domain.errors import NotFound
from app.domain.privileges import Permission
from app.repositories.unit_of_work import UnitOfWork


def scope_for_company(actor: CurrentUser, uow: UnitOfWork, company_id: UUID, permission: Permission) -> AccessScope:
    """The caller's scope narrowed to this company: Forbidden if it is not theirs, NotFound if it does not exist."""
    held = actor.company_scope(permission)
    scope = held.narrow(company_id)
    if held.is_unrestricted and uow.companies.get(company_id) is None:
        raise NotFound("Company not found")
    return scope
