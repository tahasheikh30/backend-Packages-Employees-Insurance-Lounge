"""Access scope and the authenticated user.

AccessScope is passed to EVERY repository method that touches tenant data, so a query cannot be
written without saying whose data it may return. CurrentUser owns the rules for building it.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.domain.errors import Forbidden
from app.domain.roles import Permission, Role, roles_with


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
    id: UUID
    role: Role
    person_id: UUID | None = None
    # company_hr: companies granted by a group admin. Ignored for other roles.
    company_grants: frozenset[UUID] = frozenset()
    # underwriter: providers (IGI General, IGI Life, ...) whose applications they may review.
    provider_grants: frozenset[UUID] = frozenset()
    # employee: every company where this person has an active employment.
    employment_company_ids: frozenset[UUID] = frozenset()
    is_active: bool = True
    must_change_password: bool = False

    def can(self, permission: Permission) -> bool:
        return self.is_active and self.role in roles_with(permission)

    def require(self, permission: Permission) -> None:
        if not self.can(permission):
            raise Forbidden("You do not have permission to do this")

    def company_scope(self) -> AccessScope:
        """Companies whose enrollment/deduction data this user may see."""
        if not self.is_active:
            return AccessScope.nothing()
        if self.role in (Role.GROUP_ADMIN, Role.SUPER_ADMIN):
            return AccessScope.everything()
        if self.role is Role.COMPANY_HR:
            return AccessScope.only(self.company_grants)
        if self.role is Role.EMPLOYEE:
            return AccessScope.only(self.employment_company_ids)
        if self.role is Role.UNDERWRITER:
            # Underwriters review applications from every company, but only through the
            # underwriting permissions and provider grants, never the HR views.
            return AccessScope.everything()
        return AccessScope.nothing()

    def provider_scope(self) -> ProviderScope:
        if not self.is_active:
            return ProviderScope.only(frozenset())
        if self.role is Role.SUPER_ADMIN:
            return ProviderScope.everything()
        if self.role is Role.UNDERWRITER:
            return ProviderScope.only(self.provider_grants)
        return ProviderScope.only(frozenset())

    def assert_provider_access(self, provider_id: UUID) -> None:
        if not self.provider_scope().includes(provider_id):
            raise Forbidden("You are not assigned to this provider")

    def owns_person(self, person_id: UUID) -> bool:
        return self.person_id is not None and self.person_id == person_id
