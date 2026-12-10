"""Every implemented endpoint is exercised by every role, driven by the contract, so a new route cannot
ship with a wrong or missing permission, and no role can reach what it should not."""
from __future__ import annotations

from uuid import uuid4

import pytest

from app.api.contract import ENDPOINTS
from app.domain.roles import Role, roles_with
from tests import factories as f
from tests.env import Env


@pytest.fixture
def matrix(env: Env):
    a = f.company(env.conn, "alpha")
    prov = f.provider(env.conn, "igi-general")
    tokens = {
        Role.EMPLOYEE: env.sign_in(env.employee("worker", a, "9001")),
        Role.COMPANY_HR: env.sign_in(env.staff("hr", Role.COMPANY_HR, companies=(a,))),
        Role.GROUP_ADMIN: env.sign_in(env.staff("group", Role.GROUP_ADMIN)),
        Role.UNDERWRITER: env.sign_in(env.staff("uw", Role.UNDERWRITER, providers=(prov,))),
        Role.SUPER_ADMIN: env.sign_in(env.staff("root", Role.SUPER_ADMIN)),
    }
    return env, a, tokens


def implemented(env: Env):
    found = {(m.upper(), p) for p, ops in env.app.openapi()["paths"].items() for m in ops}
    return [e for e in ENDPOINTS if (e.method, e.path) in found]


def request(env, e, company, headers):
    path = e.path.replace("{company_id}", str(company))
    for token in ("{employment_id}", "{user_id}", "{dependent_id}", "{application_id}", "{policy_id}", "{claim_id}",
                  "{plan_id}", "{product_id}", "{format_id}", "{export_id}", "{run_id}"):
        path = path.replace(token, str(uuid4()))
    kwargs = {"headers": headers}
    if e.method in {"POST", "PUT", "PATCH"} and not path.endswith("/upload"):
        kwargs["json"] = {}
    return env.client.request(e.method, path, **kwargs)


def test_the_matrix_actually_covers_endpoints(matrix):
    env, *_ = matrix
    assert len(implemented(env)) >= 25


def test_anonymous_callers_get_401_everywhere_except_public_endpoints(matrix):
    env, a, _ = matrix
    for e in implemented(env):
        if e.public:
            continue
        r = request(env, e, a, {})
        assert r.status_code == 401, f"{e.method} {e.path} -> {r.status_code}"


def test_every_role_gets_403_where_it_lacks_the_permission_and_never_a_500(matrix):
    env, a, tokens = matrix
    for e in implemented(env):
        if e.public or e.path == "/api/auth/logout":       # logout ends the very session the loop reuses; tested in test_auth_api
            continue
        allowed = roles_with(e.permission)
        for role, headers in tokens.items():
            r = request(env, e, a, headers)
            assert r.status_code != 500, f"{role.value} {e.method} {e.path} -> 500"
            if role in allowed:
                assert r.status_code not in (401, 403), f"{role.value} should reach {e.method} {e.path}, got {r.status_code}"
            else:
                assert r.status_code == 403, f"{role.value} should be refused {e.method} {e.path}, got {r.status_code}"


def test_company_endpoints_refuse_a_company_the_caller_does_not_hold(matrix):
    env, a, tokens = matrix
    other = f.company(env.conn, "gamma")
    hr = tokens[Role.COMPANY_HR]
    for e in implemented(env):
        if e.scope == "company" and "{company_id}" in e.path and e.permission and Role.COMPANY_HR in roles_with(e.permission):
            r = request(env, e, other, hr)
            assert r.status_code == 403, f"HR reached another company through {e.method} {e.path}: {r.status_code}"
            r2 = request(env, e, other, tokens[Role.GROUP_ADMIN])
            assert r2.status_code != 403, f"group admin refused on {e.method} {e.path}"


def test_malformed_ids_in_paths_are_a_422_not_a_500(matrix):
    env, a, tokens = matrix
    for e in implemented(env):
        if e.public or "{" not in e.path:
            continue
        path = e.path
        for token in ("{company_id}", "{employment_id}", "{user_id}"):
            path = path.replace(token, "not-a-uuid")
        r = env.client.request(e.method, path, headers=tokens[Role.SUPER_ADMIN], json={} if e.method != "GET" else None)
        assert r.status_code in (403, 404, 405, 422), f"{e.method} {e.path} -> {r.status_code}"


def test_the_implemented_endpoints_match_the_contract_weeks(matrix):
    env, *_ = matrix
    impl = {(e.method, e.path) for e in implemented(env)}
    for e in ENDPOINTS:
        if e.week <= 6:
            assert (e.method, e.path) in impl
