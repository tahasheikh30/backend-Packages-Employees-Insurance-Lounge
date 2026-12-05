from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.access import AccessScope, CurrentUser
from app.domain.errors import Forbidden
from app.domain.roles import ROLE_PERMISSIONS, STAFF_ROLES, Permission, Role, roles_with

A, B, C = uuid4(), uuid4(), uuid4()
HR_ONLY = {
    Permission.EMPLOYMENT_READ, Permission.EMPLOYMENT_MANAGE, Permission.ENROLLMENT_READ,
    Permission.DEDUCTION_READ, Permission.DEDUCTION_APPROVE, Permission.PAYROLL_EXPORT,
    Permission.PAYROLL_FORMAT_MANAGE,
}


def user(role: Role, **kw) -> CurrentUser:
    return CurrentUser(id=uuid4(), role=role, **kw)


# ---------------------------------------------------------------- permission matrix
def test_every_permission_is_granted_to_some_role():
    for perm in Permission:
        assert roles_with(perm), f"{perm} is granted to nobody"


def test_hr_roles_cannot_read_claims_or_review_applications():
    for role in (Role.COMPANY_HR, Role.GROUP_ADMIN):
        perms = ROLE_PERMISSIONS[role]
        assert Permission.CLAIM_READ_OWN not in perms
        assert Permission.CLAIM_PROCESS not in perms
        assert Permission.APPLICATION_REVIEW not in perms
        assert Permission.POLICY_READ_OWN not in perms


def test_employee_has_no_company_level_permission():
    assert not (ROLE_PERMISSIONS[Role.EMPLOYEE] & HR_ONLY)
    assert Permission.USER_MANAGE not in ROLE_PERMISSIONS[Role.EMPLOYEE]


def test_super_admin_has_every_permission_except_personal_self_service():
    """Decision: super admin has access to everything. Only the personal employee transactions
    (buying, claiming, own dependents) are excluded: a platform account has no employment."""
    from app.domain.roles import SELF_SERVICE
    perms = ROLE_PERMISSIONS[Role.SUPER_ADMIN]
    assert perms == frozenset(Permission) - SELF_SERVICE
    assert perms >= HR_ONLY
    for p in (Permission.APPLICATION_REVIEW, Permission.POLICY_ISSUE, Permission.CLAIM_PROCESS,
              Permission.PLAN_MANAGE, Permission.DISCOUNT_MANAGE, Permission.USER_MANAGE,
              Permission.COMPANY_MANAGE, Permission.AUDIT_READ, Permission.HR_USER_MANAGE):
        assert p in perms


def test_self_service_is_only_for_employees():
    from app.domain.roles import SELF_SERVICE
    for p in SELF_SERVICE:
        assert Role.EMPLOYEE in roles_with(p)
        assert roles_with(p) == {Role.EMPLOYEE}


def test_underwriter_cannot_use_hr_functions():
    assert not (ROLE_PERMISSIONS[Role.UNDERWRITER] & HR_ONLY)


def test_only_group_admin_and_super_admin_manage_hr_users():
    assert roles_with(Permission.HR_USER_MANAGE) == {Role.GROUP_ADMIN, Role.SUPER_ADMIN}
    assert roles_with(Permission.USER_MANAGE) == {Role.SUPER_ADMIN}
    assert roles_with(Permission.COMPANY_MANAGE) == {Role.SUPER_ADMIN}


def test_only_underwriters_and_super_admin_manage_plans_and_issue_policies():
    for perm in (Permission.PLAN_MANAGE, Permission.DISCOUNT_MANAGE, Permission.POLICY_ISSUE,
                 Permission.APPLICATION_REVIEW):
        assert roles_with(perm) == {Role.UNDERWRITER, Role.SUPER_ADMIN}


def test_every_non_employee_role_requires_otp():
    assert set(Role) - {Role.EMPLOYEE} == STAFF_ROLES


def test_can_and_require_agree():
    emp = user(Role.EMPLOYEE)
    assert emp.can(Permission.POLICY_READ_OWN)
    emp.require(Permission.POLICY_READ_OWN)
    assert not emp.can(Permission.DEDUCTION_APPROVE)
    with pytest.raises(Forbidden):
        emp.require(Permission.DEDUCTION_APPROVE)


def test_inactive_user_can_do_nothing():
    u = user(Role.GROUP_ADMIN, is_active=False)
    assert not any(u.can(p) for p in Permission)
    assert u.company_scope().is_empty


# ---------------------------------------------------------------- company scope
def test_company_hr_scope_is_exactly_their_grants():
    hr = user(Role.COMPANY_HR, company_grants=frozenset({A, B}))
    scope = hr.company_scope()
    assert scope.includes(A) and scope.includes(B) and not scope.includes(C)


def test_company_hr_without_grants_sees_nothing():
    assert user(Role.COMPANY_HR).company_scope().is_empty


def test_group_admin_sees_every_company():
    scope = user(Role.GROUP_ADMIN).company_scope()
    assert scope.is_unrestricted and scope.includes(C)


def test_employee_scope_is_their_employment_companies():
    emp = user(Role.EMPLOYEE, employment_company_ids=frozenset({A, B}))
    assert emp.company_scope().includes(A) and not emp.company_scope().includes(C)


def test_super_admin_sees_every_company():
    scope = user(Role.SUPER_ADMIN).company_scope()
    assert scope.is_unrestricted and scope.includes(C)


def test_grants_are_ignored_for_roles_that_do_not_use_them():
    emp = user(Role.EMPLOYEE, company_grants=frozenset({C}), employment_company_ids=frozenset({A}))
    assert not emp.company_scope().includes(C)
    uw = user(Role.UNDERWRITER, company_grants=frozenset({A}))
    assert uw.company_scope().is_unrestricted   # underwriters work across companies by design
    assert not user(Role.EMPLOYEE, company_grants=frozenset({A})).company_scope().includes(A)


def test_scope_require_and_narrow():
    scope = AccessScope.only({A, B})
    scope.require(A)
    with pytest.raises(Forbidden):
        scope.require(C)
    assert scope.narrow(A).company_ids == {A}
    with pytest.raises(Forbidden):
        scope.narrow(C)
    assert AccessScope.everything().narrow(C).company_ids == {C}


def test_empty_scope_includes_nothing():
    s = AccessScope.nothing()
    assert s.is_empty and not s.includes(A)


def test_scope_cannot_be_widened_by_mutation():
    scope = AccessScope.only([A])
    assert isinstance(scope.company_ids, frozenset)
    with pytest.raises(Exception):
        scope.company_ids = None  # type: ignore[misc]


# ---------------------------------------------------------------- provider scope
def test_underwriter_provider_scope():
    prov, other = uuid4(), uuid4()
    uw = user(Role.UNDERWRITER, provider_grants=frozenset({prov}))
    uw.assert_provider_access(prov)
    with pytest.raises(Forbidden):
        uw.assert_provider_access(other)


def test_super_admin_may_act_for_every_provider():
    sa = user(Role.SUPER_ADMIN)
    assert sa.provider_scope().is_unrestricted
    sa.assert_provider_access(uuid4())


def test_inactive_super_admin_has_no_provider_access():
    sa = user(Role.SUPER_ADMIN, is_active=False)
    assert not sa.provider_scope().includes(uuid4())


def test_other_roles_have_no_provider_scope():
    prov = uuid4()
    for role in (Role.COMPANY_HR, Role.GROUP_ADMIN, Role.EMPLOYEE):
        u = user(role, provider_grants=frozenset({prov}))
        assert not u.provider_scope().includes(prov)
        with pytest.raises(Forbidden):
            u.assert_provider_access(prov)


def test_owns_person():
    pid = uuid4()
    assert user(Role.EMPLOYEE, person_id=pid).owns_person(pid)
    assert not user(Role.EMPLOYEE, person_id=pid).owns_person(uuid4())
    assert not user(Role.GROUP_ADMIN).owns_person(pid)
