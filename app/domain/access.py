"""Access scope and the authenticated user.

AccessScope is passed to EVERY repository method that touches tenant data, so a query cannot be
written without saying whose data it may return. CurrentUser owns the rules for building it.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID

from app.domain.errors import Forbidden
from app.domain.privileges import (
    DIMENSION,
    EMPLOYEE_PERMISSIONS,
    STAFF_BASELINE,
    AccountKind,
    Dimension,
    Grant,
    Permission,
)


@dataclass(frozen=True)
class AccessScope:
    """Which companies a caller may see. `company_ids is None` means every company."""

    company_ids: frozenset[UUID] | None

    @classmethod
    def everything(cls) -> AccessScope:
        return cls(None)

    @classmethod
    def only(cls, ids: frozenset[UUID] | set[UUID] | list[UUID]) -> AccessScope:
        return cls(frozenset(ids))

    @classmethod
    def nothing(cls) -> AccessScope:
        return cls(frozenset())

    @property
    def is_unrestricted(self) -> bool:
        return self.company_ids is None

    @property
    def is_empty(self) -> bool:
        return self.company_ids is not None and not self.company_ids

    def includes(self, company_id: UUID) -> bool:
        return self.company_ids is None or company_id in self.company_ids

    def require(self, company_id: UUID) -> None:
        if not self.includes(company_id):
            raise Forbidden("You do not have access to this company")

    def narrow(self, company_id: UUID) -> AccessScope:
        """Scope for a request that names one company: the caller must already hold it."""
        self.require(company_id)
        return AccessScope.only({company_id})


@dataclass(frozen=True)
class ProviderScope:
    """Which providers (IGI General, IGI Life, ...) an underwriter-level user may act on."""

    provider_ids: frozenset[UUID] | None

    @classmethod
    def everything(cls) -> ProviderScope:
        return cls(None)

    @classmethod
    def only(cls, ids: frozenset[UUID] | set[UUID]) -> ProviderScope:
        return cls(frozenset(ids))

    @property
    def is_unrestricted(self) -> bool:
        return self.provider_ids is None

    def includes(self, provider_id: UUID) -> bool:
        return self.provider_ids is None or provider_id in self.provider_ids


@dataclass(frozen=True)
class CurrentUser:
    """Who is calling and what they hold. Nothing here looks at a role: every check is a permission and its own scope."""

    id: UUID
    kind: AccountKind
    person_id: UUID | None = None
    # Staff: every permission they hold (implied reads already added), each with its own scope.
    grants: Mapping[Permission, Grant] = field(default_factory=dict)
    # Employee: every company where this person has an active employment.
    employment_company_ids: frozenset[UUID] = frozenset()
    is_active: bool = True
    must_change_password: bool = False

    @property
    def is_staff(self) -> bool:
        return self.kind is AccountKind.STAFF

    def grant_for(self, permission: Permission) -> Grant | None:
        return self.grants.get(permission) if self.is_active and self.is_staff else None

    def can(self, permission: Permission) -> bool:
        if not self.is_active:
            return False
        if self.kind is AccountKind.EMPLOYEE:
            return permission in EMPLOYEE_PERMISSIONS
        return permission in STAFF_BASELINE or permission in self.grants

    def require(self, permission: Permission) -> None:
        if not self.can(permission):
            raise Forbidden("You do not have permission to do this")

    def company_scope(self, permission: Permission) -> AccessScope:
        """Companies this one permission reaches. Own-data permissions of an employee reach their employers."""
        if not self.is_active:
            return AccessScope.nothing()
        if self.kind is AccountKind.EMPLOYEE:
            return AccessScope.only(self.employment_company_ids) if permission in EMPLOYEE_PERMISSIONS else AccessScope.nothing()
        grant = self.grant_for(permission)
        if grant is None:
            return AccessScope.nothing()
        return AccessScope.everything() if grant.everything else AccessScope.only(grant.targets)

    def provider_scope(self, permission: Permission) -> ProviderScope:
        grant = self.grant_for(permission)
        if grant is None:
            return ProviderScope.only(frozenset())
        return ProviderScope.everything() if grant.everything else ProviderScope.only(grant.targets)

    def own_scope(self) -> AccessScope:
        """The companies where an employee is employed, for their own applications, policies and claims."""
        if not self.is_active or self.kind is not AccountKind.EMPLOYEE:
            return AccessScope.nothing()
        return AccessScope.only(self.employment_company_ids)

    def visible_company_scope(self) -> AccessScope:
        """Every company this user can see through at least one company-scoped permission (for pickers and lists)."""
        if not self.is_active:
            return AccessScope.nothing()
        if self.kind is AccountKind.EMPLOYEE:
            return AccessScope.only(self.employment_company_ids)
        ids: set[UUID] = set()
        for permission, grant in self.grants.items():
            if DIMENSION[permission] is not Dimension.COMPANY:
                continue
            if grant.everything:
                return AccessScope.everything()
            ids |= grant.targets
        return AccessScope.only(ids)

    def assert_provider_access(self, permission: Permission, provider_id: UUID) -> None:
        if not self.provider_scope(permission).includes(provider_id):
            raise Forbidden("You are not assigned to this provider")

    def owns_person(self, person_id: UUID) -> bool:
        return self.person_id is not None and self.person_id == person_id
