"""Privileges: who may do what, and where.

A privilege is a *grant*: one permission plus its own scope. "Approve deductions for Company A" and "export
payroll for Company B" are two grants on the same user. Nothing checks a role at request time.

* Every permission has a dimension that says what its scope is made of: companies, providers, or nothing
  (global). Own-data permissions (SELF) belong to employee accounts and are never granted.
* Read and write are separate permissions. A write permission implies the matching read, with the same scope.
* Presets (the old "roles") are only templates for creating an account with a ready-made set of grants.
  Once created, every grant is edited on its own.
* A grant can only be handed out by someone who holds it themselves, with at least that scope.

docs/SCOPE_MATRIX.md is generated from here (scripts/gen_docs.py).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID

from app.domain.errors import ValidationFailed


class AccountKind(StrEnum):
    EMPLOYEE = "employee"      # signs in through SAP; acts only on their own data
    STAFF = "staff"            # everything else; may only do what they have been granted


class Preset(StrEnum):
    """A starting set of grants for a new staff account. Not checked at request time."""
    COMPANY_HR = "company_hr"
    GROUP_ADMIN = "group_admin"
    UNDERWRITER = "underwriter"
    SECURITIES_DESK = "securities_desk"
    SUPER_ADMIN = "super_admin"


class Permission(StrEnum):
    # Own data (employee accounts). `profile.read_own` is held by every account.
    PROFILE_READ_OWN = "profile.read_own"
    DEPENDENT_MANAGE_OWN = "dependent.manage_own"
    QUOTE_CREATE_OWN = "quote.create_own"
    APPLICATION_CREATE_OWN = "application.create_own"
    APPLICATION_READ_OWN = "application.read_own"
    CONSENT_GIVE_OWN = "consent.give_own"
    POLICY_READ_OWN = "policy.read_own"
    POLICY_RENEW_OWN = "policy.renew_own"
    POLICY_CANCEL_OWN = "policy.cancel_own"
    CLAIM_CREATE_OWN = "claim.create_own"
    CLAIM_READ_OWN = "claim.read_own"
    SECURITIES_REQUEST_OWN = "securities.request_own"
    # Catalogue (browsing plans and quotes)
    CATALOGUE_READ = "catalogue.read"
    # Per company: enrollment and deductions, never claims or medical details
    EMPLOYMENT_READ = "employment.read"
    EMPLOYMENT_MANAGE = "employment.manage"
    ENROLLMENT_READ = "enrollment.read"
    DEDUCTION_READ = "deduction.read"
    DEDUCTION_APPROVE = "deduction.approve"
    DEDUCTION_RECONCILE = "deduction.reconcile"
    PAYROLL_EXPORT = "payroll.export"
    PAYROLL_FORMAT_READ = "payroll.format_read"
    PAYROLL_FORMAT_MANAGE = "payroll.format_manage"
    AUDIT_READ = "audit.read"
    # Per provider: underwriting
    APPLICATION_READ = "application.read"
    APPLICATION_REVIEW = "application.review"
    POLICY_ISSUE = "policy.issue"
    PROVIDER_READ = "provider.read"
    PROVIDER_MANAGE = "provider.manage"
    PLAN_READ = "plan.read"
    PLAN_MANAGE = "plan.manage"
    DISCOUNT_MANAGE = "discount.manage"
    CLAIM_READ = "claim.read"
    CLAIM_PROCESS = "claim.process"
    # Global: the IGI Securities desk (account-opening requests; not tied to a provider)
    SECURITIES_READ = "securities.read"
    SECURITIES_PROCESS = "securities.process"
    # Global: administration
    USER_READ = "user.read"
    USER_MANAGE = "user.manage"
    EMPLOYEE_ACCOUNT_MANAGE = "employee_account.manage"
    COMPANY_READ = "company.read"
    COMPANY_MANAGE = "company.manage"
    INTEGRATION_READ = "integration.read"
    INTEGRATION_MANAGE = "integration.manage"
    PRIVILEGE_READ = "privilege.read"
    PRIVILEGE_MANAGE = "privilege.manage"
    SECURITY_MANAGE = "security.manage"                  # how people sign in; no preset below the super admin holds it
    ERROR_READ = "error.read"                            # the list of failures; super admin only
    ERROR_MANAGE = "error.manage"


P = Permission


class Dimension(StrEnum):
    NONE = "none"            # global: all or nothing
    COMPANY = "company"      # scope is a set of companies
    PROVIDER = "provider"    # scope is a set of providers (IGI General, IGI Life, ...)
    SELF = "self"            # the caller's own data; never granted


_SELF = frozenset({
    P.PROFILE_READ_OWN, P.DEPENDENT_MANAGE_OWN, P.QUOTE_CREATE_OWN, P.APPLICATION_CREATE_OWN, P.APPLICATION_READ_OWN,
    P.CONSENT_GIVE_OWN, P.POLICY_READ_OWN, P.POLICY_RENEW_OWN,
    P.POLICY_CANCEL_OWN, P.CLAIM_CREATE_OWN, P.CLAIM_READ_OWN, P.SECURITIES_REQUEST_OWN,
})
_COMPANY = frozenset({
    P.EMPLOYMENT_READ, P.EMPLOYMENT_MANAGE, P.ENROLLMENT_READ, P.DEDUCTION_READ, P.DEDUCTION_APPROVE, P.DEDUCTION_RECONCILE,
    P.PAYROLL_EXPORT, P.PAYROLL_FORMAT_READ, P.PAYROLL_FORMAT_MANAGE, P.AUDIT_READ,
})
_PROVIDER = frozenset({
    P.APPLICATION_READ, P.APPLICATION_REVIEW, P.POLICY_ISSUE, P.PLAN_READ, P.PLAN_MANAGE, P.DISCOUNT_MANAGE, P.CLAIM_READ,
    P.CLAIM_PROCESS, P.PROVIDER_READ, P.PROVIDER_MANAGE,
})

DIMENSION: dict[Permission, Dimension] = {
    p: Dimension.SELF if p in _SELF else Dimension.COMPANY if p in _COMPANY else Dimension.PROVIDER if p in _PROVIDER
    else Dimension.NONE
    for p in Permission
}

# Holding the key permission gives the implied one too, with the same scope.
IMPLIES: dict[Permission, frozenset[Permission]] = {
    P.EMPLOYMENT_MANAGE: frozenset({P.EMPLOYMENT_READ}),
    P.DEDUCTION_APPROVE: frozenset({P.DEDUCTION_READ}),
    P.DEDUCTION_RECONCILE: frozenset({P.DEDUCTION_READ}),
    P.PAYROLL_FORMAT_MANAGE: frozenset({P.PAYROLL_FORMAT_READ}),
    P.APPLICATION_REVIEW: frozenset({P.APPLICATION_READ}),
    P.PLAN_MANAGE: frozenset({P.PLAN_READ}),
    P.DISCOUNT_MANAGE: frozenset({P.PLAN_READ}),
    P.CLAIM_PROCESS: frozenset({P.CLAIM_READ}),
    P.SECURITIES_PROCESS: frozenset({P.SECURITIES_READ}),
    P.PROVIDER_MANAGE: frozenset({P.PROVIDER_READ}),
    P.USER_MANAGE: frozenset({P.USER_READ}),
    P.COMPANY_MANAGE: frozenset({P.COMPANY_READ}),
    P.INTEGRATION_MANAGE: frozenset({P.INTEGRATION_READ}),
    P.PRIVILEGE_MANAGE: frozenset({P.PRIVILEGE_READ}),
    P.ERROR_MANAGE: frozenset({P.ERROR_READ}),
}

GRANTABLE: frozenset[Permission] = frozenset(p for p in Permission if DIMENSION[p] is not Dimension.SELF)
EMPLOYEE_PERMISSIONS: frozenset[Permission] = _SELF | {P.CATALOGUE_READ}
STAFF_BASELINE: frozenset[Permission] = frozenset({P.PROFILE_READ_OWN})
LABELS: dict[Permission, str] = {p: p.value.replace(".", ": ").replace("_", " ") for p in Permission}


@dataclass(frozen=True)
class Grant:
    permission: Permission
    everything: bool = False                          # every company / provider (or, for a global permission, simply held)
    targets: frozenset[UUID] = field(default_factory=frozenset)   # otherwise: only these companies or providers

    def includes(self, target_id: UUID) -> bool:
        return self.everything or target_id in self.targets

    def covers(self, other: Grant) -> bool:
        """True when everything `other` allows, this allows too."""
        if other.permission != self.permission:
            return False
        return self.everything or (not other.everything and other.targets <= self.targets)


def expand(grants: Iterable[Grant]) -> dict[Permission, Grant]:
    """Add what each grant implies, and merge several grants of one permission (the scopes add up)."""
    out: dict[Permission, Grant] = {}

    def add(g: Grant) -> None:
        have = out.get(g.permission)
        out[g.permission] = g if have is None else Grant(g.permission, have.everything or g.everything,
                                                          frozenset() if (have.everything or g.everything) else have.targets | g.targets)

    for g in grants:
        add(g)
        for implied in IMPLIES.get(g.permission, ()):
            add(Grant(implied, g.everything, g.targets))
    return out


def covers_all(held: Mapping[Permission, Grant], wanted: Iterable[Grant]) -> bool:
    """Can someone holding `held` hand out `wanted`? Every wanted grant (and what it implies) must be inside theirs."""
    for w in expand(wanted).values():
        mine = held.get(w.permission)
        if mine is None or not mine.covers(w):
            return False
    return True


def check_shape(grants: Iterable[Grant]) -> None:
    """Reject grants that make no sense, whoever asks."""
    seen: set[Permission] = set()
    for g in grants:
        if g.permission in seen:
            raise ValidationFailed(f"{g.permission.value} is listed twice")
        seen.add(g.permission)
        dim = DIMENSION[g.permission]
        if dim is Dimension.SELF:
            raise ValidationFailed(f"{g.permission.value} belongs to employee accounts and cannot be granted")
        if dim is Dimension.NONE:
            if not g.everything or g.targets:
                raise ValidationFailed(f"{g.permission.value} is not limited to companies or providers")
        elif g.everything == bool(g.targets):
            raise ValidationFailed(f"{g.permission.value} needs either all {dim.value}s or a list of {dim.value}s")


# ---------------------------------------------------------------------------------------------- presets
_HR = (P.EMPLOYMENT_READ, P.EMPLOYMENT_MANAGE, P.ENROLLMENT_READ, P.DEDUCTION_READ, P.DEDUCTION_APPROVE, P.DEDUCTION_RECONCILE,
       P.PAYROLL_EXPORT, P.PAYROLL_FORMAT_READ, P.PAYROLL_FORMAT_MANAGE)
_GROUP_GLOBAL = (P.USER_READ, P.USER_MANAGE, P.COMPANY_READ, P.INTEGRATION_READ, P.INTEGRATION_MANAGE, P.PRIVILEGE_READ,
                 P.PRIVILEGE_MANAGE)
_UNDERWRITING = (P.APPLICATION_READ, P.APPLICATION_REVIEW, P.POLICY_ISSUE, P.PLAN_READ, P.PLAN_MANAGE, P.DISCOUNT_MANAGE,
                 P.CLAIM_READ, P.CLAIM_PROCESS)


def preset_grants(preset: Preset, company_ids: frozenset[UUID] | set[UUID] = frozenset(),
                  provider_ids: frozenset[UUID] | set[UUID] = frozenset()) -> list[Grant]:
    """The grants a new account of this preset starts with."""
    companies, providers = frozenset(company_ids), frozenset(provider_ids)
    if preset is Preset.COMPANY_HR:
        if not companies or providers:
            raise ValidationFailed("A company HR account needs at least one company and no providers")
        return [Grant(p, targets=companies) for p in _HR] + [Grant(P.CATALOGUE_READ, everything=True)]
    if preset is Preset.UNDERWRITER:
        if not providers or companies:
            raise ValidationFailed("An underwriter account needs at least one provider and no companies")
        return [Grant(p, targets=providers) for p in _UNDERWRITING] + [Grant(P.CATALOGUE_READ, everything=True)]
    if companies or providers:
        raise ValidationFailed("This preset is not limited to companies or providers")
    if preset is Preset.SECURITIES_DESK:
        return [Grant(p, everything=True) for p in (P.SECURITIES_READ, P.SECURITIES_PROCESS)]
    if preset is Preset.GROUP_ADMIN:
        return ([Grant(p, everything=True) for p in (*_HR, P.AUDIT_READ, *_GROUP_GLOBAL, P.PROVIDER_READ, P.PROVIDER_MANAGE)]
                + [Grant(P.CATALOGUE_READ, everything=True)])
    return [Grant(p, everything=True) for p in sorted(GRANTABLE)]          # SUPER_ADMIN: everything
