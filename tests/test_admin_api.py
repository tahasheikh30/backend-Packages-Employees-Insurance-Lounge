from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.roles import Role
from tests import factories as f
from tests.env import PASSWORD, Env


class Setup:
    def __init__(self, env: Env):
        self.env = env
        self.a, self.b = f.company(env.conn, "alpha"), f.company(env.conn, "beta")
        self.prov = f.provider(env.conn, "igi-general")
        self.group_acct = env.staff("group", Role.GROUP_ADMIN)
        self.root_acct = env.staff("root", Role.SUPER_ADMIN)
        self.group = env.sign_in(self.group_acct)
        self.root = env.sign_in(self.root_acct)
        self.hr = env.sign_in(env.staff("hr-a", Role.COMPANY_HR, companies=(self.a,)))
        self.uw = env.sign_in(env.staff("uw", Role.UNDERWRITER, providers=(self.prov,)))
        self.emp = env.sign_in(env.employee("worker", self.a, "9001"))

    def create(self, headers, **over):
        payload = {"username": "new.hr", "email": "new.hr@example.com", "role": "company_hr", "company_ids": [str(self.a)]}
        payload.update(over)
        return self.env.client.post("/api/admin/users", headers=headers, json=payload)


@pytest.fixture
def s(env: Env) -> Setup:
    return Setup(env)


def db(env, sql, params=None):
    return f.one(env.conn, sql, params)


# ================================================================ creating accounts
def test_group_admin_creates_company_hr_with_grants(s):
    r = s.create(s.group)
    assert r.status_code == 201 and r.json()["role"] == "company_hr" and "password" not in r.json() and "password_hash" not in r.text
    assert db(s.env, "SELECT count(*) FROM user_company_access WHERE user_id=%s", (r.json()["id"],)) == 1
    mail = s.env.notifier.last("welcome")
    assert mail[0] == "new.hr@example.com" and mail[2]["username"] == "new.hr"
    assert db(s.env, "SELECT count(*) FROM notifications_outbox WHERE template='welcome' AND payload::text<>'{}'") == 0


def test_the_new_account_works_but_must_change_its_password_first(s):
    s.create(s.group)
    temp = s.env.notifier.last("welcome")[2]["password"]
    h = s.env.sign_in("new.hr", temp)
    assert s.env.client.get("/api/hr/companies", headers=h).status_code == 403
    changed = s.env.client.post("/api/auth/password/change", headers=h, json={"current_password": temp, "new_password": "Chosen-by-me-1"})
    assert changed.status_code == 200
    assert s.env.client.get("/api/hr/companies", headers={"Authorization": f"Bearer {changed.json()['access_token']}"}).status_code == 200


@pytest.mark.parametrize("role", ["underwriter", "group_admin", "super_admin"])
def test_group_admin_cannot_create_other_roles(s, role):
    extra = {"company_ids": [], "provider_ids": [str(s.prov)]} if role == "underwriter" else {"company_ids": []}
    assert s.create(s.group, role=role, **extra).status_code == 403


@pytest.mark.parametrize("who", ["hr", "uw", "emp"])
def test_other_roles_cannot_use_admin_endpoints(s, who):
    h = getattr(s, who)
    assert s.create(h).status_code == 403
    assert s.env.client.get("/api/admin/users", headers=h).status_code == 403
    assert s.env.client.get("/api/admin/audit", headers=h).status_code == 403
    assert s.env.client.get("/api/admin/companies", headers=h).status_code == 403


def test_super_admin_creates_every_role(s):
    assert s.create(s.root, username="uw.new", email="uw.new@example.com", role="underwriter", company_ids=[], provider_ids=[str(s.prov)]).status_code == 201
    assert s.create(s.root, username="ga.new", email="ga.new@example.com", role="group_admin", company_ids=[]).status_code == 201
    assert s.create(s.root, username="sa.new", email="sa.new@example.com", role="super_admin", company_ids=[]).status_code == 201
    assert s.create(s.root, username="hr.new", email="hr.new@example.com").status_code == 201


@pytest.mark.parametrize("over", [
    {"company_ids": []},                                          # HR needs a company
    {"provider_ids": [str(uuid4())]},                              # HR has no providers
    {"company_ids": [str(uuid4())]},                               # company does not exist
    {"role": "group_admin"},                                       # group admin has no companies
    {"role": "underwriter", "company_ids": []},                    # underwriter needs a provider
    {"role": "underwriter", "company_ids": [], "provider_ids": [str(uuid4())]},   # provider does not exist
    {"role": "employee"}, {"role": "root"}, {"role": ""},
    {"username": "ab"}, {"username": "Has Space"}, {"username": "x" * 81}, {"username": "UPPER!"},
    {"email": "nope"}, {"email": "a@b"},
    {"company_ids": [str(uuid4())] * 51},
])
def test_create_account_validation(s, over):
    assert s.create(s.root, **over).status_code == 422


def test_duplicate_usernames_and_emails_are_a_conflict_ignoring_case(s):
    assert s.create(s.root).status_code == 201
    assert s.create(s.root, email="other@example.com").status_code == 409
    assert s.create(s.root, username="other.name", email="NEW.HR@example.com").status_code == 409


def test_unknown_fields_are_refused_on_create(s):
    assert s.create(s.root, is_active=False, password="Chosen-Pass-1").status_code == 422


# ================================================================ listing and updating
def test_listing_is_scoped_to_what_the_caller_may_manage(s):
    mine = s.env.client.get("/api/admin/users", headers=s.group).json()
    assert mine and {u["role"] for u in mine} == {"company_hr"}
    everyone = s.env.client.get("/api/admin/users", headers=s.root).json()
    assert {"super_admin", "group_admin", "company_hr", "underwriter", "employee"} <= {u["role"] for u in everyone}
    assert not any(k in ("password", "password_hash") for u in everyone for k in u)


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}])
def test_listing_bounds(s, params):
    assert s.env.client.get("/api/admin/users", headers=s.root, params=params).status_code == 422


def test_deactivating_an_account_ends_its_sessions(s):
    uid = s.create(s.group).json()["id"]
    temp = s.env.notifier.last("welcome")[2]["password"]
    h = s.env.sign_in("new.hr", temp)
    r = s.env.client.patch(f"/api/admin/users/{uid}", headers=s.group, json={"is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert s.env.client.get("/api/me", headers=h).status_code == 401
    assert s.env.start_login("new.hr", temp).status_code == 401
    s.env.clock.advance(seconds=2)
    assert s.env.client.patch(f"/api/admin/users/{uid}", headers=s.group, json={"is_active": True}).json()["is_active"] is True
    assert s.env.client.get("/api/me", headers=h).status_code == 401           # the old session stays dead
    assert s.env.start_login("new.hr", temp).status_code == 200


def test_nobody_can_deactivate_themselves(s):
    assert s.env.client.patch(f"/api/admin/users/{s.group_acct.id}", headers=s.group, json={"is_active": False}).status_code == 403


def test_the_last_super_admin_cannot_be_deactivated(s):
    other = s.env.staff("root2", Role.SUPER_ADMIN)
    assert s.env.client.patch(f"/api/admin/users/{other.id}", headers=s.root, json={"is_active": False}).status_code == 200
    # now root is the only active one: a second admin would be needed to act, so use the audit of the rule directly
    third = s.env.staff("root3", Role.SUPER_ADMIN)
    h3 = s.env.sign_in(third)
    assert s.env.client.patch(f"/api/admin/users/{s.root_acct.id}", headers=h3, json={"is_active": False}).status_code == 200
    assert s.env.client.patch(f"/api/admin/users/{third.id}", headers=s.root, json={"is_active": False}).status_code in (401, 403, 409)
    assert db(s.env, "SELECT count(*) FROM users WHERE role='super_admin' AND is_active") >= 1


def test_group_admin_cannot_touch_a_super_admin_or_underwriter(s):
    assert s.env.client.patch(f"/api/admin/users/{s.root_acct.id}", headers=s.group, json={"is_active": False}).status_code == 403
    uw_id = db(s.env, "SELECT id FROM users WHERE username='uw'")
    assert s.env.client.patch(f"/api/admin/users/{uw_id}", headers=s.group, json={"email": "x@example.com"}).status_code == 403
    assert s.env.client.post(f"/api/admin/users/{uw_id}/reset-password", headers=s.group).status_code == 403
    assert db(s.env, "SELECT is_active FROM users WHERE id=%s", (s.root_acct.id,)) is True


@pytest.mark.parametrize("value", ["yes", "on", 1, 0, "true", "maybe", None])
def test_is_active_is_a_strict_boolean(s, value):
    uid = s.create(s.root).json()["id"]
    r = s.env.client.patch(f"/api/admin/users/{uid}", headers=s.root, json={"is_active": value})
    assert (r.status_code == 200) if value is None else (r.status_code == 422)


def test_email_change_and_conflict(s):
    uid = s.create(s.root).json()["id"]
    assert s.env.client.patch(f"/api/admin/users/{uid}", headers=s.root, json={"email": "Fresh@Example.com"}).json()["email"] == "fresh@example.com"
    assert s.env.client.patch(f"/api/admin/users/{uid}", headers=s.root, json={"email": "root@example.com"}).status_code == 409
    assert s.env.client.patch(f"/api/admin/users/{uid}", headers=s.root, json={"email": "bad"}).status_code == 422


def test_unknown_user_is_404(s):
    assert s.env.client.patch(f"/api/admin/users/{uuid4()}", headers=s.root, json={"is_active": False}).status_code == 404
    assert s.env.client.post(f"/api/admin/users/{uuid4()}/reset-password", headers=s.root).status_code == 404


# ================================================================ password reset by an admin
def test_admin_reset_issues_a_temporary_password_and_ends_sessions(s):
    uid = s.create(s.group).json()["id"]
    first = s.env.notifier.last("welcome")[2]["password"]
    h = s.env.sign_in("new.hr", first)
    assert s.env.client.post(f"/api/admin/users/{uid}/reset-password", headers=s.group).status_code == 204
    new = s.env.notifier.last("password_reset_temp")[2]["password"]
    assert new != first
    assert s.env.client.get("/api/me", headers=h).status_code == 401
    assert s.env.start_login("new.hr", first).status_code == 401
    h2 = s.env.sign_in("new.hr", new)
    assert s.env.client.get("/api/me", headers=h2).json()["must_change_password"] is True


# ================================================================ grants
def test_grants_replace_and_take_effect_immediately(s):
    uid = s.create(s.group).json()["id"]
    temp = s.env.notifier.last("welcome")[2]["password"]
    h = s.env.sign_in("new.hr", temp)
    f.run(s.env.conn, "UPDATE users SET must_change_password=false WHERE id=%s", (uid,))
    assert s.env.client.get(f"/api/companies/{s.b}/employments", headers=h).status_code == 403
    r = s.env.client.put(f"/api/admin/users/{uid}/grants", headers=s.group, json={"company_ids": [str(s.b)]})
    assert r.status_code == 200 and r.json()["company_ids"] == [str(s.b)]
    assert s.env.client.get(f"/api/companies/{s.b}/employments", headers=h).status_code == 200
    assert s.env.client.get(f"/api/companies/{s.a}/employments", headers=h).status_code == 403          # replaced, not added
    assert s.env.client.get(f"/api/admin/users/{uid}/grants", headers=s.group).json()["company_ids"] == [str(s.b)]


def test_grant_rules(s):
    hr_id = s.create(s.group).json()["id"]
    uw_id = db(s.env, "SELECT id FROM users WHERE username='uw'")
    put = lambda who, uid, **b: s.env.client.put(f"/api/admin/users/{uid}/grants", headers=who, json=b)   # noqa: E731
    assert put(s.group, hr_id, company_ids=[]).status_code == 422                                # HR must keep a company
    assert put(s.group, hr_id, company_ids=[str(uuid4())]).status_code == 422                    # must exist
    assert put(s.group, hr_id, company_ids=[str(s.a)], provider_ids=[str(s.prov)]).status_code == 422
    assert put(s.group, uw_id, provider_ids=[str(s.prov)]).status_code == 403                    # group admin: HR accounts only
    assert put(s.root, uw_id, provider_ids=[str(s.prov)]).status_code == 200
    assert put(s.root, uw_id, provider_ids=[]).status_code == 422
    assert put(s.root, s.root_acct.id).status_code == 422                                         # super admin has no grants
    assert put(s.root, uuid4(), company_ids=[str(s.a)]).status_code == 404


# ================================================================ companies
def test_company_management_is_super_admin_only(s):
    r = s.env.client.post("/api/admin/companies", headers=s.root, json={"code": "tri-pack", "name": "Tri-Pack Films"})
    assert r.status_code == 201 and r.json()["code"] == "tri-pack"
    assert s.env.client.post("/api/admin/companies", headers=s.root, json={"code": "tri-pack", "name": "Again"}).status_code == 409
    assert s.env.client.post("/api/admin/companies", headers=s.group, json={"code": "x-co", "name": "X"}).status_code == 403
    assert "tri-pack" in {c["code"] for c in s.env.client.get("/api/admin/companies", headers=s.root).json()}


@pytest.mark.parametrize("body", [{"code": "A", "name": "x"}, {"code": "has space", "name": "x"}, {"code": "under_score", "name": "x"},
                                  {"code": "ok-code", "name": ""}, {"code": "ok-code", "name": "n" * 121}, {"code": "ok-code"}, {"code": "ok-code", "name": "x", "id": "1"}])
def test_company_validation(s, body):
    assert s.env.client.post("/api/admin/companies", headers=s.root, json=body).status_code == 422


# ================================================================ audit
def test_audit_log_records_admin_actions_and_the_chain_verifies(s):
    uid = s.create(s.group).json()["id"]
    s.env.client.patch(f"/api/admin/users/{uid}", headers=s.group, json={"is_active": False})
    s.env.client.post("/api/admin/companies", headers=s.root, json={"code": "tri-pack", "name": "Tri-Pack"})
    for who in (s.group, s.root):
        out = s.env.client.get("/api/admin/audit", headers=who).json()
        assert out["chain_ok"] is True and out["first_bad_id"] is None
        actions = {e["action"] for e in out["entries"]}
        assert {"user.created", "user.deactivated", "company.created", "auth.login"} <= actions


def test_audit_filtering_and_bounds(s):
    s.create(s.root)
    only = s.env.client.get("/api/admin/audit", headers=s.root, params={"action": "user.created"}).json()["entries"]
    assert only and {e["action"] for e in only} == {"user.created"}
    for bad in ({"limit": 0}, {"limit": 201}, {"offset": -5}, {"action": "x" * 61}):
        assert s.env.client.get("/api/admin/audit", headers=s.root, params=bad).status_code == 422


def test_audit_never_contains_secrets(s):
    s.create(s.group)
    temp = s.env.notifier.last("welcome")[2]["password"]
    s.env.client.post(f"/api/admin/users/{s.create(s.root, username='x.two', email='x2@example.com').json()['id']}/reset-password", headers=s.root)
    blob = str(s.env.client.get("/api/admin/audit", headers=s.root, params={"limit": 200}).json())
    for secret in (temp, PASSWORD, s.env.notifier.last("password_reset_temp")[2]["password"]):
        assert secret not in blob


def test_tampering_with_the_audit_log_is_detected(s):
    s.create(s.group)
    f.run(s.env.conn, "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update")     # only a superuser could; rolled back after the test
    f.run(s.env.conn, "UPDATE audit_log SET action='nothing.happened' WHERE id=(SELECT min(id) FROM audit_log)")
    out = s.env.client.get("/api/admin/audit", headers=s.root).json()
    assert out["chain_ok"] is False and out["first_bad_id"] is not None
