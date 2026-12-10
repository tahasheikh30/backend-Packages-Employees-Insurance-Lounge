"""SAP single sign-on end to end over the real app and schema: every refusal, the one-time code, and the password rules."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import pytest

from app.core.saml import Saml
from app.domain.privileges import Preset
from tests import factories as f
from tests.env import Env
from tests.saml_helpers import NOW, Idp

FRONT = "https://lounge.example.org"


@pytest.fixture
def idp():
    return Idp()


@pytest.fixture
def sso(conn, idp):
    env = Env(conn, saml=Saml(idp.settings()), now=NOW, frontend_url=FRONT)
    company = f.company(conn, "alpha")
    acct = env.employee("amna", company, "SF1001")
    f.run(conn, "UPDATE employments SET sf_user_id='SF1001' WHERE employee_no='SF1001'")
    return env, idp, acct, company


def start(env) -> str:
    r = env.client.get("/api/auth/sso/login", follow_redirects=False)
    assert r.status_code == 302
    return str(f.one(env.conn, "SELECT id FROM sso_requests ORDER BY created_at DESC LIMIT 1"))


def post(env, idp, rid, **kw):
    return env.client.post("/api/auth/sso/acs", data={"SAMLResponse": idp.response(in_response_to=rid, **kw)}, follow_redirects=False)


def code_of(r) -> str:
    assert r.status_code == 303, r.text
    loc = r.headers["location"]
    assert loc.startswith(FRONT + "/sso/callback#code="), loc
    return parse_qs(urlparse(loc).fragment)["code"][0]


def error_of(r) -> str:
    assert r.status_code == 303
    loc = r.headers["location"]
    assert "#error=" in loc and "code=" not in loc, loc
    return loc.split("#error=")[1]


def test_login_redirects_to_the_identity_provider_with_a_request_we_remember(sso):
    env, *_ = sso
    r = env.client.get("/api/auth/sso/login", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://idp.example.com/sso?SAMLRequest=")
    assert f.one(env.conn, "SELECT count(*) FROM sso_requests") == 1


def test_full_sign_in_gives_a_working_session_without_any_password_or_otp(sso):
    env, idp, acct, _ = sso
    code = code_of(post(env, idp, start(env), subject="SF1001"))
    r = env.client.post("/api/auth/sso/exchange", json={"code": code})
    assert r.status_code == 200 and r.json()["must_change_password"] is False
    me = env.client.get("/api/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.status_code == 200 and me.json()["kind"] == "employee"
    assert env.notifier.sent == []                       # no OTP email


def test_the_code_works_once_only(sso):
    env, idp, *_ = sso
    code = code_of(post(env, idp, start(env), subject="SF1001"))
    assert env.client.post("/api/auth/sso/exchange", json={"code": code}).status_code == 200
    assert env.client.post("/api/auth/sso/exchange", json={"code": code}).status_code == 401


def test_the_code_expires_after_a_minute(sso):
    env, idp, *_ = sso
    code = code_of(post(env, idp, start(env), subject="SF1001"))
    env.clock.advance(seconds=61)
    assert env.client.post("/api/auth/sso/exchange", json={"code": code}).status_code == 401


def test_a_guessed_code_is_refused(sso):
    env, *_ = sso
    assert env.client.post("/api/auth/sso/exchange", json={"code": "x" * 43}).status_code == 401


def test_a_captured_answer_cannot_be_replayed(sso):
    env, idp, *_ = sso
    rid = start(env)
    answer = {"SAMLResponse": idp.response(in_response_to=rid, subject="SF1001")}
    assert code_of(env.client.post("/api/auth/sso/acs", data=answer, follow_redirects=False))
    again = env.client.post("/api/auth/sso/acs", data=answer, follow_redirects=False)
    assert error_of(again) == "failed"


def test_an_answer_to_a_request_we_never_made_is_refused(sso):
    env, idp, *_ = sso
    assert error_of(post(env, idp, "_neverissued", subject="SF1001")) == "failed"


def test_an_answer_after_the_request_expired_is_refused(sso):
    env, idp, *_ = sso
    rid = start(env)
    env.clock.advance(seconds=601)
    assert error_of(post(env, idp, rid, subject="SF1001", now=NOW)) in {"failed"}


def test_an_answer_signed_by_someone_else_is_refused_and_logged(sso):
    env, idp, *_ = sso
    rid = start(env)
    assert error_of(post(env, Idp(), rid, subject="SF1001")) == "failed"
    assert f.one(env.conn, "SELECT count(*) FROM audit_log WHERE action='auth.sso_refused'") == 1
    assert f.one(env.conn, "SELECT count(*) FROM sso_codes") == 0


def test_garbage_in_the_form_is_refused_not_a_500(sso):
    env, *_ = sso
    r = env.client.post("/api/auth/sso/acs", data={"SAMLResponse": "not-xml"}, follow_redirects=False)
    assert error_of(r) == "failed"
    assert env.client.post("/api/auth/sso/acs", data={}, follow_redirects=False).status_code == 422


def test_someone_who_is_not_an_employee_here_gets_no_access_and_nothing_is_created(sso):
    env, idp, *_ = sso
    assert error_of(post(env, idp, start(env), subject="SF9999")) == "no_access"
    assert f.one(env.conn, "SELECT count(*) FROM users") == 1


def test_a_former_employee_gets_no_access(sso):
    env, idp, *_ = sso
    f.run(env.conn, "UPDATE employments SET status='inactive' WHERE sf_user_id='SF1001'")
    assert error_of(post(env, idp, start(env), subject="SF1001")) == "no_access"


def test_a_deactivated_account_gets_no_access(sso):
    env, idp, acct, _ = sso
    f.run(env.conn, "UPDATE users SET is_active=false WHERE id=%s", (acct.id,))
    assert error_of(post(env, idp, start(env), subject="SF1001")) == "no_access"


def test_a_leftover_temporary_password_flag_does_not_block_an_sso_session(sso):
    env, idp, acct, _ = sso
    f.run(env.conn, "UPDATE users SET must_change_password=true WHERE id=%s", (acct.id,))
    code = code_of(post(env, idp, start(env), subject="SF1001"))
    tok = env.client.post("/api/auth/sso/exchange", json={"code": code}).json()["access_token"]
    assert env.client.get("/api/me/employments", headers={"Authorization": f"Bearer {tok}"}).status_code == 200


# ------------------------------------------------------------------ password rules once SSO is on
def test_employees_can_no_longer_use_a_password(sso):
    env, _, acct, _ = sso
    assert env.start_login(acct.username).status_code == 401
    assert env.notifier.sent == []


def test_employees_cannot_start_a_password_reset(sso):
    env, _, acct, _ = sso
    r = env.client.post("/api/auth/password/forgot", json={"identifier": acct.username})
    assert r.status_code == 200 and env.notifier.sent == []


def test_an_sso_employee_cannot_change_a_password(sso):
    env, idp, *_ = sso
    code = code_of(post(env, idp, start(env), subject="SF1001"))
    tok = env.client.post("/api/auth/sso/exchange", json={"code": code}).json()["access_token"]
    r = env.client.post("/api/auth/password/change", headers={"Authorization": f"Bearer {tok}"},
                        json={"current_password": "whatever-long-1", "new_password": "Another-Long-pw9"})
    assert r.status_code == 403


def test_staff_still_sign_in_with_password_and_otp(sso):
    env, *_ = sso
    hr = env.staff("hr", Preset.GROUP_ADMIN)
    assert env.client.get("/api/me", headers=env.sign_in(hr)).status_code == 200


def test_an_sso_employee_cannot_use_staff_endpoints(sso):
    env, idp, *_ = sso
    code = code_of(post(env, idp, start(env), subject="SF1001"))
    tok = env.client.post("/api/auth/sso/exchange", json={"code": code}).json()["access_token"]
    r = env.client.post("/api/integrations/directory/sync", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 403


# ------------------------------------------------------------------ information endpoints
def test_methods_and_metadata(sso):
    env, *_ = sso
    assert env.client.get("/api/auth/methods").json() == {"sso": True, "password": True}
    m = env.client.get("/api/auth/sso/metadata")
    assert m.status_code == 200 and re.search(r"EntityDescriptor", m.text)


def test_without_sso_configured_the_endpoints_are_simply_not_there(conn):
    env = Env(conn)
    assert env.client.get("/api/auth/methods").json()["sso"] is False
    assert env.client.get("/api/auth/sso/login", follow_redirects=False).status_code == 404
    assert env.client.post("/api/auth/sso/exchange", json={"code": "x" * 20}).status_code == 404


def test_without_sso_employees_still_use_passwords(conn):
    env = Env(conn)
    acct = env.employee("bilal", f.company(conn, "beta"), "77")
    assert env.client.get("/api/me", headers=env.sign_in(acct)).status_code == 200
