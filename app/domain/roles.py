"""Roles and permissions: the single source of truth for who may do what.

docs/SCOPE_MATRIX.md is generated from ROLE_PERMISSIONS (scripts/gen_docs.py) and a test fails
if the two drift apart. An endpoint names one Permission; its allowed roles are derived here.
"""
from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    EMPLOYEE = "employee"
    COMPANY_HR = "company_hr"
    GROUP_ADMIN = "group_admin"
    UNDERWRITER = "underwriter"
    SUPER_ADMIN = "super_admin"


class Permission(StrEnum):
    # Employee, own data only
    PROFILE_READ_OWN = "profile.read_own"
    DEPENDENT_MANAGE_OWN = "dependent.manage_own"
    CATALOGUE_READ = "catalogue.read"
    QUOTE_CREATE_OWN = "quote.create_own"
    APPLICATION_CREATE_OWN = "application.create_own"
    APPLICATION_READ_OWN = "application.read_own"
    CONSENT_GIVE_OWN = "consent.give_own"
    POLICY_READ_OWN = "policy.read_own"
    CLAIM_CREATE_OWN = "claim.create_own"
    CLAIM_READ_OWN = "claim.read_own"
    SECURITIES_REQUEST_OWN = "securities.request_own"
    # Company HR and group admin: enrollment and deductions, never claims or medical details
    EMPLOYMENT_READ = "employment.read"
    EMPLOYMENT_MANAGE = "employment.manage"
    ENROLLMENT_READ = "enrollment.read"
    DEDUCTION_READ = "deduction.read"
    DEDUCTION_APPROVE = "deduction.approve"
    DEDUCTION_RECONCILE = "deduction.reconcile"
    PAYROLL_EXPORT = "payroll.export"
    PAYROLL_FORMAT_MANAGE = "payroll.format_manage"
    # Underwriting
    APPLICATION_REVIEW = "application.review"
    POLICY_ISSUE = "policy.issue"
    PLAN_MANAGE = "plan.manage"
    DISCOUNT_MANAGE = "discount.manage"
    CLAIM_PROCESS = "claim.process"
    # Administration
    HR_USER_MANAGE = "hr_user.manage"
    USER_MANAGE = "user.manage"
    COMPANY_MANAGE = "company.manage"
    AUDIT_READ = "audit.read"
    INTEGRATION_MANAGE = "integration.manage"


P = Permission

_EMPLOYEE = frozenset({
    P.PROFILE_READ_OWN, P.DEPENDENT_MANAGE_OWN, P.CATALOGUE_READ, P.QUOTE_CREATE_OWN,
    P.APPLICATION_CREATE_OWN, P.APPLICATION_READ_OWN, P.CONSENT_GIVE_OWN, P.POLICY_READ_OWN,
    P.CLAIM_CREATE_OWN, P.CLAIM_READ_OWN, P.SECURITIES_REQUEST_OWN,
})
_HR = frozenset({
    P.EMPLOYMENT_READ, P.EMPLOYMENT_MANAGE, P.ENROLLMENT_READ, P.DEDUCTION_READ,
    P.DEDUCTION_APPROVE, P.DEDUCTION_RECONCILE, P.PAYROLL_EXPORT, P.PAYROLL_FORMAT_MANAGE,
})

# Personal transactions an employee performs on their own behalf.
SELF_SERVICE = frozenset({
    P.DEPENDENT_MANAGE_OWN, P.QUOTE_CREATE_OWN, P.APPLICATION_CREATE_OWN, P.APPLICATION_READ_OWN,
    P.CONSENT_GIVE_OWN, P.POLICY_READ_OWN, P.CLAIM_CREATE_OWN, P.CLAIM_READ_OWN, P.SECURITIES_REQUEST_OWN,
})

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.EMPLOYEE: _EMPLOYEE,
    Role.COMPANY_HR: _HR | {P.PROFILE_READ_OWN, P.CATALOGUE_READ},
    Role.GROUP_ADMIN: _HR | {P.PROFILE_READ_OWN, P.CATALOGUE_READ, P.HR_USER_MANAGE, P.AUDIT_READ, P.INTEGRATION_MANAGE},
    Role.UNDERWRITER: frozenset({
        P.PROFILE_READ_OWN, P.CATALOGUE_READ, P.APPLICATION_REVIEW, P.POLICY_ISSUE,
        P.PLAN_MANAGE, P.DISCOUNT_MANAGE, P.CLAIM_PROCESS,
    }),
    # Super admin has access to everything: every company, every provider, all staff functions.
    # The only things it lacks are the personal self-service actions (buying, claiming, managing
    # dependents as an employee), because those act on the caller's own employment and a platform
    # account has none. Every access is audited and the OTP is required on every sign-in.
    Role.SUPER_ADMIN: frozenset(p for p in Permission if p not in SELF_SERVICE),
}

# Roles that must pass the email OTP second factor on every sign-in.
STAFF_ROLES = frozenset({Role.COMPANY_HR, Role.GROUP_ADMIN, Role.UNDERWRITER, Role.SUPER_ADMIN})


def roles_with(permission: Permission) -> frozenset[Role]:
    return frozenset(r for r, perms in ROLE_PERMISSIONS.items() if permission in perms)
