from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.privileges import Preset
from tests import factories as f
from tests.conftest import as_owner
from tests.env import PASSWORD, Env


class Setup:
    def __init__(self, env: Env):
        self.env = env
        self.a, self.b = f.company(env.conn, "alpha"), f.company(env.conn, "beta")
        self.prov = f.provider(env.conn, "igi-general")
        self.group_acct = env.staff("group", Preset.GROUP_ADMIN)
        self.root_acct = env.staff("root", Preset.SUPER_ADMIN)
        self.group = env.sign_in(self.group_acct)
        self.root = env.sign_in(self.root_acct)
        self.hr = env.sign_in(env.staff("hr-a", Preset.COMPANY_HR, companies=(self.a,)))
        self.uw = env.sign_in(env.staff("uw", Preset.UNDERWRITER, providers=(self.prov,)))
        self.emp = env.sign_in(env.employee("worker", self.a, "9001"))

    def create(self, headers, **over):
        payload = {"username": "new.hr", "email": "new.hr@example.com", "preset": "company_hr", "company_ids": [str(self.a)]}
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
    assert r.status_code == 201 and r.json()["kind"] == "staff" and "password" not in r.json() and "password_hash" not in r.text
    assert db(s.env, "SELECT count(*) FROM user_privilege_targets WHERE user_id=%s AND permission='employment.read'", (r.json()["id"],)) == 1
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


@pytest.mark.parametrize("preset", ["underwriter", "securities_desk", "super_admin"])
def test_group_admin_cannot_create_accounts_that_hold_more_than_it_does(s, preset):
    extra = {"company_ids": [], "provider_ids": [str(s.prov)]} if preset == "underwriter" else {"company_ids": []}
    assert s.create(s.group, preset=preset, **extra).status_code == 403


def test_the_super_admin_can_create_a_securities_desk_account_with_no_companies_or_providers(s):
    assert s.create(s.root, username="sec.new", email="sec.new@example.com", preset="securities_desk", company_ids=[]).status_code == 201
    assert s.create(s.root, username="sec.bad", email="sec.bad@example.com", preset="securities_desk", company_ids=[],
                    provider_ids=[str(s.prov)]).status_code == 422


def test_group_admin_can_create_another_group_admin(s):
    """A subset of your own privileges is always yours to hand out, so this is allowed (it used to be forbidden by role)."""
    assert s.create(s.group, username="ga.two", email="ga.two@example.com", preset="group_admin", company_ids=[]).status_code == 201


@pytest.mark.parametrize("who", ["hr", "uw", "emp"])
def test_other_roles_cannot_use_admin_endpoints(s, who):
    h = getattr(s, who)
    assert s.create(h).status_code == 403
    assert s.env.client.get("/api/admin/users", headers=h).status_code == 403
    assert s.env.client.get("/api/admin/audit", headers=h).status_code == 403
    assert s.env.client.get("/api/admin/companies", headers=h).status_code == 403


def test_super_admin_creates_every_role(s):
    assert s.create(s.root, username="uw.new", email="uw.new@example.com", preset="underwriter", company_ids=[], provider_ids=[str(s.prov)]).status_code == 201
    assert s.create(s.root, username="ga.new", email="ga.new@example.com", preset="group_admin", company_ids=[]).status_code == 201
    assert s.create(s.root, username="sa.new", email="sa.new@example.com", preset="super_admin", company_ids=[]).status_code == 201
    assert s.create(s.root, username="hr.new", email="hr.new@example.com").status_code == 201


@pytest.mark.parametrize("over", [
    {"company_ids": []},                                          # HR needs a company
    {"provider_ids": [str(uuid4())]},                              # HR has no providers
    {"company_ids": [str(uuid4())]},                               # company does not exist
    {"preset": "group_admin"},                                     # group admin has no companies
    {"preset": "underwriter", "company_ids": []},                  # underwriter needs a provider
    {"preset": "underwriter", "company_ids": [], "provider_ids": [str(uuid4())]},   # provider does not exist
    {"preset": "employee"}, {"preset": "root"}, {"preset": ""},
    {"preset": None},                                              # neither a preset nor privileges
    {"privileges": [{"permission": "deduction.approve", "everything": True}]},   # both a preset and privileges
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
    assert mine and {u["kind"] for u in mine} == {"staff"}
    assert {u["username"] for u in mine} == {"group", "hr-a"}            # not the underwriter, not root, no employees
    everyone = s.env.client.get("/api/admin/users", headers=s.root).json()
    assert {"staff", "employee"} == {u["kind"] for u in everyone}
    assert {"root", "group", "hr-a", "uw", "worker"} <= {u["username"] for u in everyone}
    only_staff = s.env.client.get("/api/admin/users", headers=s.root, params={"kind": "staff"}).json()
    assert {u["kind"] for u in only_staff} == {"staff"}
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


def test_one_of_two_privilege_managers_can_be_deactivated_but_the_count_is_kept(s):
    other = s.env.staff("root2", Preset.SUPER_ADMIN)
    assert s.env.client.patch(f"/api/admin/users/{other.id}", headers=s.root, json={"is_active": False}).status_code == 200
    assert db(s.env, "SELECT count(*) FROM user_privileges p JOIN users u ON u.id=p.user_id "
                     "WHERE p.permission='privilege.manage' AND p.all_targets AND u.is_active") >= 1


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


# ================================================================ privileges
def priv(permission, *ids, everything=False):
    return {"permission": permission, "everything": everything, "ids": [str(i) for i in ids]}


class Delegate:
    """A staff account created through the API with an explicit privilege list, already allowed to sign in."""

    def __init__(self, s: Setup, username: str, privileges: list[dict]):
        self.s = s
        r = s.create(s.root, username=username, email=f"{username}@example.com", preset=None, privileges=privileges,
                     company_ids=[], provider_ids=[])
        assert r.status_code == 201, r.text
        self.id = r.json()["id"]
        f.run(s.env.conn, "UPDATE users SET must_change_password=false WHERE id=%s", (self.id,))
        self.h = s.env.sign_in(username, s.env.notifier.last("welcome")[2]["password"])

    def call(self, method, path, **kw):
        return self.s.env.client.request(method, path, headers=self.h, **kw)


def test_approve_deductions_for_company_a_but_export_payroll_for_company_b(s):
    """The reason this feature exists: every permission carries its own scope."""
    d = Delegate(s, "split.duty", [priv("deduction.approve", s.a), priv("payroll.export", s.b)])
    approve = lambda co: d.call("POST", f"/api/companies/{co}/deductions/approve", json={})                   # noqa: E731
    export = lambda co: d.call("POST", f"/api/companies/{co}/payroll-exports", json={})                      # noqa: E731
    assert approve(s.a).status_code != 403 and approve(s.b).status_code == 403
    assert export(s.b).status_code != 403 and export(s.a).status_code == 403


def test_reading_and_writing_are_separate_and_a_write_includes_its_read(s):
    reader = Delegate(s, "reader", [priv("deduction.read", s.a)])
    writer = Delegate(s, "writer", [priv("deduction.approve", s.a)])
    assert reader.call("GET", f"/api/companies/{s.a}/deductions", params={"period": "2026-12"}).status_code == 200
    assert reader.call("POST", f"/api/companies/{s.a}/deductions/approve", json={}).status_code == 403
    assert writer.call("GET", f"/api/companies/{s.a}/deductions", params={"period": "2026-12"}).status_code == 200       # approve implies read, same scope
    assert writer.call("GET", f"/api/companies/{s.b}/deductions", params={"period": "2026-12"}).status_code == 403


def test_privileges_replace_and_take_effect_immediately(s):
    d = Delegate(s, "mover", [priv("employment.read", s.a)])
    assert d.call("GET", f"/api/companies/{s.a}/employments").status_code == 200
    assert d.call("GET", f"/api/companies/{s.b}/employments").status_code == 403
    r = s.env.client.put(f"/api/admin/users/{d.id}/privileges", headers=s.root, json={"privileges": [priv("employment.read", s.b)]})
    assert r.status_code == 200 and r.json()["privileges"] == [priv("employment.read", s.b)]
    assert d.call("GET", f"/api/companies/{s.b}/employments").status_code == 200
    assert d.call("GET", f"/api/companies/{s.a}/employments").status_code == 403           # replaced, not added
    got = s.env.client.get(f"/api/admin/users/{d.id}/privileges", headers=s.root).json()
    assert got["privileges"] == [priv("employment.read", s.b)]


def test_you_cannot_hand_out_what_you_do_not_hold_or_a_wider_scope(s):
    admin = Delegate(s, "mini.admin", [priv("user.manage", everything=True), priv("privilege.manage", everything=True),
                                       priv("deduction.approve", s.a)])
    target = Delegate(s, "target", [priv("deduction.read", s.a)])      # something the admin could manage
    put = lambda privs: admin.call("PUT", f"/api/admin/users/{target.id}/privileges", json={"privileges": privs})   # noqa: E731
    assert put([priv("deduction.approve", s.a)]).status_code == 200
    assert put([priv("deduction.approve", s.b)]).status_code == 403                        # same permission, company they lack
    assert put([priv("deduction.approve", everything=True)]).status_code == 403            # wider scope
    assert put([priv("payroll.export", s.a)]).status_code == 403                           # a permission they lack
    assert put([priv("deduction.read", s.a)]).status_code == 200                           # implied by what they hold


def test_nobody_changes_their_own_privileges(s):
    r = s.env.client.put(f"/api/admin/users/{s.group_acct.id}/privileges", headers=s.group, json={"privileges": []})
    assert r.status_code == 403
    r = s.env.client.put(f"/api/admin/users/{s.root_acct.id}/privileges", headers=s.root, json={"privileges": []})
    assert r.status_code == 403


def test_an_account_that_holds_more_than_you_is_not_yours_to_change(s):
    uw_id = db(s.env, "SELECT id FROM users WHERE username='uw'")
    assert s.env.client.put(f"/api/admin/users/{uw_id}/privileges", headers=s.group, json={"privileges": []}).status_code == 403
    assert s.env.client.get(f"/api/admin/users/{uw_id}/privileges", headers=s.group).status_code == 403
    assert s.env.client.put(f"/api/admin/users/{s.root_acct.id}/privileges", headers=s.group, json={"privileges": []}).status_code == 403


@pytest.mark.parametrize("who", ["hr", "uw", "emp"])
def test_privilege_endpoints_need_the_privilege_permissions(s, who):
    h = getattr(s, who)
    assert s.env.client.get("/api/admin/permissions", headers=h).status_code == 403
    assert s.env.client.get(f"/api/admin/users/{uuid4()}/privileges", headers=h).status_code == 403
    assert s.env.client.put(f"/api/admin/users/{uuid4()}/privileges", headers=h, json={"privileges": []}).status_code == 403


def test_privilege_validation(s):
    d = Delegate(s, "victim", [priv("employment.read", s.a)])
    put = lambda privs: s.env.client.put(f"/api/admin/users/{d.id}/privileges", headers=s.root, json={"privileges": privs})   # noqa: E731
    assert put([priv("no.such.permission", everything=True)]).status_code == 422
    assert put([priv("claim.read_own", everything=True)]).status_code == 422               # own-data permissions are never granted
    assert put([priv("deduction.approve")]).status_code == 422                             # needs everything or a list
    assert put([priv("deduction.approve", s.a, everything=True)]).status_code == 422
    assert put([priv("deduction.approve", uuid4())]).status_code == 422                    # company does not exist
    assert put([priv("plan.manage", s.a)]).status_code == 422                              # a company is not a provider
    assert put([priv("employment.read", s.a), priv("employment.read", s.b)]).status_code == 422      # duplicate permission
    assert put([priv("user.read", s.a)]).status_code == 422                                # global permissions take no list
    assert put([]).status_code == 200                                                      # no privileges at all is allowed


def test_employee_accounts_take_no_privileges(s):
    emp_id = db(s.env, "SELECT id FROM users WHERE username='worker'")
    assert s.env.client.put(f"/api/admin/users/{emp_id}/privileges", headers=s.root, json={"privileges": []}).status_code == 422
    assert s.env.client.put(f"/api/admin/users/{emp_id}/privileges", headers=s.group, json={"privileges": []}).status_code == 403


def test_privilege_changes_are_audited_with_what_was_added_and_removed(s):
    d = Delegate(s, "audited", [priv("employment.read", s.a)])
    s.env.client.put(f"/api/admin/users/{d.id}/privileges", headers=s.root, json={"privileges": [priv("deduction.read", s.a)]})
    entry = [e for e in s.env.client.get("/api/admin/audit", headers=s.root, params={"action": "user.privileges_changed"}).json()["entries"]][0]
    assert "deduction.read" in str(entry) and "employment.read" in str(entry)


def test_the_permission_catalogue_lists_scope_kinds_and_presets(s):
    out = s.env.client.get("/api/admin/permissions", headers=s.group).json()
    by = {p["permission"]: p for p in out["permissions"]}
    assert by["deduction.approve"]["scope"] == "company" and by["deduction.approve"]["implies"] == ["deduction.read"]
    assert by["plan.manage"]["scope"] == "provider" and by["user.manage"]["scope"] == "none"
    assert not any(k.endswith("_own") for k in by)
    assert {p["preset"] for p in out["presets"]} == {"company_hr", "group_admin", "underwriter", "securities_desk", "super_admin"}


def test_a_privilege_less_account_can_sign_in_and_see_only_itself(s):
    d = Delegate(s, "nothing", [])
    me = d.call("GET", "/api/me").json()
    assert me["kind"] == "staff" and me["privileges"] == []
    assert d.call("GET", f"/api/companies/{s.a}/employments").status_code == 403


# ================================================================ companies
def test_company_management_needs_the_company_permissions(s):
    r = s.env.client.post("/api/admin/companies", headers=s.root, json={"code": "tri-pack", "name": "Tri-Pack Films"})
    assert r.status_code == 201 and r.json()["code"] == "tri-pack"
    assert s.env.client.post("/api/admin/companies", headers=s.root, json={"code": "tri-pack", "name": "Again"}).status_code == 409
    assert s.env.client.post("/api/admin/companies", headers=s.group, json={"code": "x-co", "name": "X"}).status_code == 403
    assert "tri-pack" in {c["code"] for c in s.env.client.get("/api/admin/companies", headers=s.root).json()}


def test_a_company_is_renamed_and_switched_off_by_the_super_admin_only(s):
    made = s.env.client.post("/api/admin/companies", headers=s.root, json={"code": "nestle-pk", "name": "Nestle"}).json()
    url = f"/api/admin/companies/{made['id']}"
    r = s.env.client.patch(url, headers=s.root, json={"name": "Nestle Pakistan", "is_active": False})
    assert r.status_code == 200 and r.json()["name"] == "Nestle Pakistan" and r.json()["is_active"] is False and r.json()["code"] == "nestle-pk"
    assert s.env.client.patch(url, headers=s.root, json={"is_active": True}).json()["is_active"] is True
    assert s.env.client.patch(url, headers=s.group, json={"name": "x"}).status_code == 403
    assert s.env.client.patch(url, headers=s.root, json={"code": "new-code"}).status_code == 422     # the code is permanent
    assert s.env.client.patch(url, headers=s.root, json={"name": ""}).status_code == 422
    assert s.env.client.patch("/api/admin/companies/00000000-0000-0000-0000-000000000001", headers=s.root, json={"name": "x"}).status_code == 404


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
    as_owner(s.env.conn)
    s.create(s.group)
    f.run(s.env.conn, "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update")     # only a superuser could; rolled back after the test
    f.run(s.env.conn, "UPDATE audit_log SET action='nothing.happened' WHERE id=(SELECT min(id) FROM audit_log)")
    out = s.env.client.get("/api/admin/audit", headers=s.root).json()
    assert out["chain_ok"] is False and out["first_bad_id"] is not None
