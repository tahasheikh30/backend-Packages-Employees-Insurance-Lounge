"""The API contract is checked for internal consistency, and against the real app routes.

When routers are added (weeks 2-5) the route-coverage test fails any route that is not listed in
app/api/contract.py, so no endpoint can ship without a named permission and scope.
"""
from __future__ import annotations

from app.api.contract import ENDPOINTS
from app.config import Settings
from app.domain.privileges import DIMENSION, Dimension, Permission
from app.factory import create_app
from tests.conftest import valid_env
from tests.factories import holders

IDEMPOTENT_REQUIRED = {
    ("POST", "/api/applications"), ("POST", "/api/claims"), ("POST", "/api/securities-requests"),
    ("POST", "/api/applications/{application_id}/consent"),
    ("POST", "/api/companies/{company_id}/deductions/approve"),
    ("POST", "/api/companies/{company_id}/payroll-exports"),
    ("POST", "/api/underwriting/applications/{application_id}/issue"),
}


def test_method_and_path_pairs_are_unique():
    pairs = [(e.method, e.path) for e in ENDPOINTS]
    assert len(pairs) == len(set(pairs))


def test_paths_live_under_api_and_methods_are_known():
    for e in ENDPOINTS:
        assert e.path.startswith("/api/")
        assert e.method in {"GET", "POST", "PUT", "PATCH", "DELETE"}
        assert 1 <= e.week <= 7


def test_public_endpoints_have_no_permission_and_protected_ones_do():
    for e in ENDPOINTS:
        if e.public:
            assert e.permission is None and e.scope == "public", e
        else:
            assert e.permission is not None, f"{e.method} {e.path} has no permission"


def test_only_auth_and_health_endpoints_are_public():
    for e in ENDPOINTS:
        if e.public:
            assert e.path in {"/api/health", "/api/ready"} or e.path.startswith("/api/auth/"), e.path


def test_every_protected_endpoint_is_reachable_by_some_role():
    for e in ENDPOINTS:
        if e.permission:
            assert holders(e.permission), e


def test_scope_kind_matches_the_path():
    for e in ENDPOINTS:
        if "{company_id}" in e.path:
            assert e.scope == "company", e.path
        if e.path.startswith("/api/underwriting/"):
            assert e.scope == "provider", e.path
        if e.path.startswith("/api/admin/"):
            assert e.scope == "global", e.path
        if e.scope == "self":
            assert "{company_id}" not in e.path


def test_company_endpoints_are_for_hr_roles_and_super_admin_only():
    for e in ENDPOINTS:
        if e.scope == "company" and e.permission:
            assert holders(e.permission) == {"company_hr", "group_admin", "super_admin"}, e.path


def test_underwriting_endpoints_are_for_underwriters_and_super_admin_only():
    for e in ENDPOINTS:
        if e.path.startswith("/api/underwriting/"):
            assert holders(e.permission) == {"underwriter", "super_admin"}, e.path


def test_employees_cannot_reach_staff_endpoints():
    for e in ENDPOINTS:
        if e.permission and (e.path.startswith(("/api/admin/", "/api/underwriting/")) or e.scope == "company"):
            assert "employee" not in holders(e.permission), e.path


def test_hr_roles_cannot_reach_claims_applications_or_policies():
    for e in ENDPOINTS:
        if e.path.startswith(("/api/claims", "/api/applications", "/api/policies", "/api/underwriting")):
            assert not ({"company_hr", "group_admin"} & holders(e.permission)), e.path


def test_super_admin_reaches_every_staff_endpoint():
    """Decision: super admin has access to everything. Only the employee self-service endpoints
    (own purchases, claims, dependents) are not for it."""
    self_service = {p for p in Permission if DIMENSION[p] is Dimension.SELF} - {Permission.PROFILE_READ_OWN}
    for e in ENDPOINTS:
        if e.permission and e.permission not in self_service:
            assert "super_admin" in holders(e.permission), f"{e.method} {e.path}"
        if e.permission in self_service:
            assert "super_admin" not in holders(e.permission), f"{e.method} {e.path}"


def test_money_and_state_creating_writes_are_idempotent():
    declared = {(e.method, e.path) for e in ENDPOINTS if e.idempotent}
    assert declared >= IDEMPOTENT_REQUIRED
    for e in ENDPOINTS:
        if e.idempotent:
            assert e.method == "POST"


def test_every_permission_is_used_by_an_endpoint():
    used = {e.permission for e in ENDPOINTS if e.permission}
    unused = set(Permission) - used
    # employee_account.manage is checked inside the admin service, on the kind of account being touched.
    assert unused <= {Permission.EMPLOYEE_ACCOUNT_MANAGE}, unused


def test_every_app_route_is_in_the_contract():
    """Read from the OpenAPI schema so it works however the framework nests routers."""
    app = create_app(Settings.from_env(valid_env()))
    listed = {(e.method, e.path) for e in ENDPOINTS}
    found = {(m.upper(), path) for path, ops in app.openapi()["paths"].items() for m in ops
             if m.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}}
    assert found, "the app exposes no routes"
    missing = {f for f in found if f not in listed and not f[1].startswith("/api/_t/")}
    assert not missing, f"routes not in app/api/contract.py: {sorted(missing)}"


def test_every_week_1_to_5_endpoint_is_implemented():
    """Contract entries marked week 1 to 6 must exist in the app, so the contract never promises what is not built."""
    app = create_app(Settings.from_env(valid_env()))
    found = {(m.upper(), path) for path, ops in app.openapi()["paths"].items() for m in ops}
    absent = [(e.method, e.path) for e in ENDPOINTS if e.week <= 7 and (e.method, e.path) not in found]
    assert not absent, absent
