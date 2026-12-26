from __future__ import annotations

import json
from uuid import uuid4

import pytest

from app.domain.privileges import Preset
from tests import factories as f
from tests.env import PASSWORD, Env


@pytest.fixture
def hr(env: Env):
    co = f.company(env.conn, "alpha")
    return env.staff("hr-alpha", Preset.COMPANY_HR, companies=(co,)), co


def rows(env, sql, params=None):
    with env.conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


# ================================================================ the two steps
def test_password_then_code_gives_a_session(env, hr):
    acct, _ = hr
    r = env.start_login(acct.username)
    assert r.status_code == 200 and set(r.json()) == {"challenge_id", "message"}
    assert "access_token" not in r.text                                   # the password alone gives nothing
    code = env.last_code()
    assert len(code) == 6 and env.notifier.last()[0] == f"{acct.username}@example.com"
    v = env.client.post("/api/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": code})
    assert v.status_code == 200 and v.json()["token_type"] == "bearer" and v.json()["must_change_password"] is False
    me = env.client.get("/api/me", headers={"Authorization": f"Bearer {v.json()['access_token']}"})
    assert me.status_code == 200 and me.json()["kind"] == "staff" and any(x["permission"] == "employment.read" for x in me.json()["privileges"]) and "password_hash" not in me.text


def test_codes_are_removed_from_the_outbox_once_delivered(env, hr):
    env.sign_in(hr[0])
    q = rows(env, "SELECT status, payload::text FROM notifications_outbox")
    assert q and all(s == "sent" and p == "{}" for s, p in q)


def test_a_fresh_login_replaces_the_previous_code(env, hr):
    acct, _ = hr
    c1 = env.start_login(acct.username).json()["challenge_id"]; code1 = env.last_code()
    c2 = env.start_login(acct.username).json()["challenge_id"]; code2 = env.last_code()
    assert env.client.post("/api/auth/otp/verify", json={"challenge_id": c1, "code": code1}).status_code == 401
    assert env.client.post("/api/auth/otp/verify", json={"challenge_id": c2, "code": code2}).status_code == 200


def test_a_code_works_once_only(env, hr):
    cid = env.start_login(hr[0].username).json()["challenge_id"]; code = env.last_code()
    body = {"challenge_id": cid, "code": code}
    assert env.client.post("/api/auth/otp/verify", json=body).status_code == 200
    assert env.client.post("/api/auth/otp/verify", json=body).status_code == 401


def test_a_code_expires(env, hr):
    cid = env.start_login(hr[0].username).json()["challenge_id"]; code = env.last_code()
    env.clock.advance(minutes=11)
    assert env.client.post("/api/auth/otp/verify", json={"challenge_id": cid, "code": code}).status_code == 401


def test_a_code_does_not_work_on_another_challenge(env, hr):
    acct, co = hr
    other = env.staff("hr-other", Preset.COMPANY_HR, companies=(co,))
    cid1 = env.start_login(acct.username).json()["challenge_id"]; code1 = env.last_code()
    cid2 = env.start_login(other.username).json()["challenge_id"]
    assert env.client.post("/api/auth/otp/verify", json={"challenge_id": cid2, "code": code1}).status_code == 401
    assert cid1 != cid2


def test_unknown_challenge_is_refused(env):
    r = env.client.post("/api/auth/otp/verify", json={"challenge_id": str(uuid4()), "code": "123456"})
    assert r.status_code == 401


def test_wrong_codes_burn_the_challenge_and_count_toward_the_lockout(env, hr):
    acct, _ = hr
    cid = env.start_login(acct.username).json()["challenge_id"]; code = env.last_code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert env.client.post("/api/auth/otp/verify", json={"challenge_id": cid, "code": wrong}).status_code == 401
    # challenge burned AND account locked: even the right code and the right password fail now
    assert env.client.post("/api/auth/otp/verify", json={"challenge_id": cid, "code": code}).status_code == 401
    assert env.start_login(acct.username).status_code == 401


# ================================================================ password step, enumeration, lockout
def test_wrong_password_unknown_user_and_locked_user_answer_identically(env, hr):
    acct, _ = hr
    wrong = env.start_login(acct.username, "Wrong-pass-1")
    unknown = env.start_login("nobody@example.com", "Wrong-pass-1")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    for _ in range(5):
        env.start_login(acct.username, "Wrong-pass-1")
    locked = env.start_login(acct.username, PASSWORD)
    assert locked.status_code == 401 and locked.json() == wrong.json()


def test_lockout_after_five_failures_then_it_expires(env, hr):
    acct, _ = hr
    for _ in range(4):
        env.start_login(acct.username, "Wrong-pass-1")
    assert env.start_login(acct.username).status_code == 200            # 4 failures: still fine
    for _ in range(5):
        env.start_login(acct.username, "Wrong-pass-1")
    assert env.start_login(acct.username).status_code == 401           # locked
    env.clock.advance(minutes=14)
    assert env.start_login(acct.username).status_code == 401
    env.clock.advance(minutes=2)
    assert env.start_login(acct.username).status_code == 200


def test_lockout_is_per_account_never_per_address(env, hr):
    """ATT-11 designed out: one person's failures must not lock out colleagues behind the same address."""
    acct, co = hr
    colleague = env.staff("hr-colleague", Preset.COMPANY_HR, companies=(co,))
    for _ in range(8):
        env.start_login(acct.username, "Wrong-pass-1")
    assert env.start_login(acct.username).status_code == 401
    assert env.start_login(colleague.username).status_code == 200


def test_wrong_password_changes_lock_only_that_account(env, hr):
    acct, co = hr
    colleague = env.staff("hr-colleague", Preset.COMPANY_HR, companies=(co,))
    h = env.sign_in(acct)
    for _ in range(5):
        r = env.client.post("/api/auth/password/change", headers=h, json={"current_password": "Wrong-pass-1", "new_password": "Brand-new-pass1"})
        assert r.status_code == 422
    assert env.start_login(acct.username).status_code == 401           # that account is locked
    assert env.start_login(colleague.username).status_code == 200      # a colleague on the same address is not


def test_once_locked_a_password_change_says_so_and_even_the_right_password_waits(env, hr):
    h = env.sign_in(hr[0])
    for _ in range(5):
        env.client.post("/api/auth/password/change", headers=h, json={"current_password": "Wrong-pass-1", "new_password": "Brand-new-pass1"})
    r = env.client.post("/api/auth/password/change", headers=h, json={"current_password": PASSWORD, "new_password": "Brand-new-pass1"})
    assert r.status_code == 429 and r.json()["detail"] == "Too many wrong passwords. Try again in 15 minutes"
    assert env.client.get("/api/me", headers=h).status_code == 200     # not signed out
    assert env.start_login(hr[0].username).status_code == 401          # and the password did not change behind the lock


def test_inactive_account_cannot_sign_in(env, hr):
    f.run(env.conn, "UPDATE users SET is_active=false WHERE id=%s", (hr[0].id,))
    assert env.start_login(hr[0].username).status_code == 401


# ================================================================ resend
def test_resend_needs_a_pause_and_then_replaces_the_code(env, hr):
    acct, _ = hr
    cid = env.start_login(acct.username).json()["challenge_id"]; first = env.last_code()
    assert env.client.post("/api/auth/otp/resend", json={"challenge_id": cid}).status_code == 429
    env.clock.advance(seconds=61)
    r = env.client.post("/api/auth/otp/resend", json={"challenge_id": cid})
    assert r.status_code == 200 and r.json()["challenge_id"] != cid
    new_code = env.last_code()
    assert env.client.post("/api/auth/otp/verify", json={"challenge_id": cid, "code": first}).status_code == 401
    assert env.client.post("/api/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": new_code}).status_code == 200


def test_codes_are_capped_per_hour(env, hr):
    acct, _ = hr
    cid = env.start_login(acct.username).json()["challenge_id"]
    results = []
    for _ in range(5):
        env.clock.advance(seconds=61)
        r = env.client.post("/api/auth/otp/resend", json={"challenge_id": cid})
        results.append(r.status_code)
        if r.status_code == 200:
            cid = r.json()["challenge_id"]
    assert results[:4] == [200] * 4 and results[4] == 429             # 1 login + 4 resends = 5 per hour
    env.clock.advance(hours=1)
    assert env.start_login(acct.username).status_code == 200


def test_resend_of_an_unknown_challenge_looks_normal_and_sends_nothing(env):
    before = len(env.notifier.sent)
    r = env.client.post("/api/auth/otp/resend", json={"challenge_id": str(uuid4())})
    assert r.status_code == 200 and len(env.notifier.sent) == before


# ================================================================ forgot / reset
def test_forgot_password_answers_the_same_for_known_and_unknown(env, hr):
    known = env.client.post("/api/auth/password/forgot", json={"identifier": hr[0].username})
    n = len(env.notifier.sent)
    unknown = env.client.post("/api/auth/password/forgot", json={"identifier": "ghost@example.com"})
    assert known.status_code == unknown.status_code == 200
    assert known.json()["message"] == unknown.json()["message"] and set(known.json()) == set(unknown.json())
    assert n == 1 and len(env.notifier.sent) == 1                       # only the real account got an email


def test_reset_flow_replaces_the_password_and_ends_old_sessions(env, hr):
    acct, _ = hr
    old = env.sign_in(acct)
    cid = env.client.post("/api/auth/password/forgot", json={"identifier": acct.username}).json()["challenge_id"]
    code = env.last_code("otp_password_reset")
    weak = env.client.post("/api/auth/password/reset", json={"challenge_id": cid, "code": code, "new_password": "short"})
    assert weak.status_code == 422                                      # refused WITHOUT spending the code
    ok = env.client.post("/api/auth/password/reset", json={"challenge_id": cid, "code": code, "new_password": "Fresh-start-77"})
    assert ok.status_code == 200
    assert env.client.get("/api/me", headers=old).status_code == 401     # old sessions are gone
    assert env.start_login(acct.username, PASSWORD).status_code == 401
    assert env.start_login(acct.username, "Fresh-start-77").status_code == 200
    assert env.client.post("/api/auth/password/reset", json={"challenge_id": cid, "code": code, "new_password": "Another-one-88"}).status_code == 401


def test_login_codes_and_reset_codes_are_not_interchangeable(env, hr):
    acct, _ = hr
    lc = env.start_login(acct.username).json()["challenge_id"]; login_code = env.last_code()
    r = env.client.post("/api/auth/password/reset", json={"challenge_id": lc, "code": login_code, "new_password": "Fresh-start-77"})
    assert r.status_code == 401
    rc = env.client.post("/api/auth/password/forgot", json={"identifier": acct.username}).json()["challenge_id"]
    reset_code = env.last_code("otp_password_reset")
    assert env.client.post("/api/auth/otp/verify", json={"challenge_id": rc, "code": reset_code}).status_code == 401


def test_forgot_is_rate_limited_silently(env, hr):
    for _ in range(8):
        r = env.client.post("/api/auth/password/forgot", json={"identifier": hr[0].username})
        assert r.status_code == 200
    assert len([m for m in env.notifier.sent if m[1] == "otp_password_reset"]) <= 5


# ================================================================ change password and sessions
def test_change_password_issues_a_new_session_and_ends_the_old_one(env, hr):
    acct, _ = hr
    old = env.sign_in(acct)
    r = env.client.post("/api/auth/password/change", headers=old, json={"current_password": PASSWORD, "new_password": "Brand-new-pass1"})
    assert r.status_code == 200
    assert env.client.get("/api/me", headers=old).status_code == 401
    assert env.client.get("/api/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).status_code == 200
    assert env.start_login(acct.username, "Brand-new-pass1").status_code == 200


@pytest.mark.parametrize("new,code", [("short1", 422), ("nodigitsatall", 422), ("hr-alpha-pass1", 422), (PASSWORD, 422)])
def test_change_password_policy(env, hr, new, code):
    h = env.sign_in(hr[0])
    r = env.client.post("/api/auth/password/change", headers=h, json={"current_password": PASSWORD, "new_password": new})
    assert r.status_code == code


def test_wrong_current_password_is_refused(env, hr):
    h = env.sign_in(hr[0])
    r = env.client.post("/api/auth/password/change", headers=h, json={"current_password": "Wrong-pass-1", "new_password": "Brand-new-pass1"})
    assert r.status_code == 422 and r.json()["detail"] == "The current password is incorrect"
    assert env.client.get("/api/me", headers=h).status_code == 200      # a wrong password does not end the session
    assert f.one(env.conn, "SELECT count(*) FROM audit_log WHERE action='auth.password_change_failed'") == 1


def test_temporary_password_users_may_only_change_it(env):
    co = f.company(env.conn, "alpha")
    acct = env.staff("new-hr", Preset.COMPANY_HR, companies=(co,), must_change=True)
    h = env.sign_in(acct)
    assert env.client.get("/api/me", headers=h).json()["must_change_password"] is True
    blocked = env.client.get("/api/hr/companies", headers=h)
    assert blocked.status_code == 403 and blocked.json()["code"] == "password_change_required"
    r = env.client.post("/api/auth/password/change", headers=h, json={"current_password": PASSWORD, "new_password": "Brand-new-pass1"})
    assert r.status_code == 200
    assert env.client.get("/api/hr/companies", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).status_code == 200


def test_logout_ends_the_session(env, hr):
    h = env.sign_in(hr[0])
    assert env.client.post("/api/auth/logout", headers=h).status_code == 204
    assert env.client.get("/api/me", headers=h).status_code == 401
    env.clock.advance(seconds=1)
    assert env.start_login(hr[0].username).status_code == 200            # signing in again is fine
    h2 = env.sign_in(hr[0])
    assert env.client.get("/api/me", headers=h2).status_code == 200


def test_deactivation_ends_sessions_at_once(env, hr):
    h = env.sign_in(hr[0])
    f.run(env.conn, "UPDATE users SET is_active=false WHERE id=%s", (hr[0].id,))
    assert env.client.get("/api/me", headers=h).status_code == 401


def test_grants_are_read_on_every_request_not_from_the_token(env, hr):
    acct, co = hr
    h = env.sign_in(acct)
    assert env.client.get(f"/api/companies/{co}/employments", headers=h).status_code == 200
    f.run(env.conn, "DELETE FROM user_privileges WHERE user_id=%s", (acct.id,))
    assert env.client.get(f"/api/companies/{co}/employments", headers=h).status_code == 403


def test_a_changed_scope_takes_effect_immediately(env, hr):
    acct, co = hr
    h = env.sign_in(acct)
    other = f.company(env.conn, "elsewhere")
    f.run(env.conn, "UPDATE user_privilege_targets SET company_id=%s WHERE user_id=%s AND company_id=%s", (other, acct.id, co))
    assert env.client.get(f"/api/companies/{co}/employments", headers=h).status_code == 403
    assert env.client.get(f"/api/companies/{other}/employments", headers=h).status_code == 200


def test_a_changed_password_hash_invalidates_tokens(env, hr):
    h = env.sign_in(hr[0])
    f.run(env.conn, "UPDATE users SET password_hash=%s WHERE id=%s", (env.container.hasher.hash("Different-pass1"), hr[0].id))
    assert env.client.get("/api/me", headers=h).status_code == 401


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer ", "Basic abc", "bearer abc", "Bearer not.a.token", "Bearer " + "x" * 3000])
def test_missing_or_bad_authorization_is_401(env, header):
    headers = {} if header is None else {"Authorization": header}
    assert env.client.get("/api/me", headers=headers).status_code == 401


def test_expired_session_is_refused(env, hr):
    h = env.sign_in(hr[0])
    env.clock.advance(hours=13)
    assert env.client.get("/api/me", headers=h).status_code == 401


# ================================================================ employee identifiers
def test_an_employee_can_sign_in_with_their_employee_number(env):
    co = f.company(env.conn, "alpha")
    env.employee("sana.khan", co, "20418")
    assert env.start_login("20418").status_code == 200
    assert env.last_code() and env.notifier.last()[0] == "sana.khan@example.com"


def test_an_ambiguous_employee_number_cannot_be_used(env):
    a, b = f.company(env.conn, "alpha"), f.company(env.conn, "beta")
    env.employee("one", a, "1001")
    env.employee("two", b, "1001")
    assert env.start_login("1001").status_code == 401                    # two people hold it: use the email instead
    assert env.start_login("one@example.com").status_code == 200   # the email still works


def test_a_former_employees_number_no_longer_signs_in(env):
    co = f.company(env.conn, "alpha")
    env.employee("gone", co, "555")
    f.run(env.conn, "UPDATE employments SET status='inactive' WHERE employee_no='555'")
    assert env.start_login("555").status_code == 401


# ================================================================ input handling and audit
@pytest.mark.parametrize("body", [
    {}, {"identifier": "a"}, {"password": "x"}, {"identifier": "a", "password": "x", "role": "super_admin"},
    {"identifier": "a\x00b", "password": "x"}, {"identifier": "a", "password": "x" * 129}, {"identifier": "", "password": "x"},
    {"identifier": 5, "password": "x"}, {"identifier": ["a"], "password": "x"}, {"identifier": "a", "password": None},
])
def test_login_input_is_validated(env, body):
    r = env.client.post("/api/auth/login", json=body)
    assert r.status_code == 422 and r.json()["code"] == "validation_failed"


def test_validation_errors_do_not_echo_the_submitted_values(env):
    r = env.client.post("/api/auth/login", json={"identifier": "alice@example.com", "password": "S3cret-value\x00", "extra": "leak-me"})
    assert r.status_code == 422 and "S3cret-value" not in r.text and "leak-me" not in r.text


@pytest.mark.parametrize("code", ["12345", "1234567", "abcdef", "12 456", "", None, 123456])
def test_otp_code_shape_is_validated(env, code):
    r = env.client.post("/api/auth/otp/verify", json={"challenge_id": str(uuid4()), "code": code})
    assert r.status_code == 422


def test_challenge_id_must_be_a_uuid(env):
    assert env.client.post("/api/auth/otp/verify", json={"challenge_id": "not-a-uuid", "code": "123456"}).status_code == 422


def test_audit_records_sign_ins_without_any_secret(env, hr):
    acct, _ = hr
    env.start_login(acct.username, "Wrong-pass-1")
    env.sign_in(acct)
    entries = rows(env, "SELECT action, details::text FROM audit_log ORDER BY id")
    actions = [a for a, _ in entries]
    assert {"auth.login_failed", "auth.password_ok", "auth.login"} <= set(actions)
    blob = json.dumps(entries)
    for secret in (PASSWORD, "Wrong-pass-1", env.last_code()):
        assert secret not in blob


def test_login_never_returns_the_code_or_hash(env, hr):
    r = env.start_login(hr[0].username)
    assert env.last_code() not in r.text and "hash" not in r.text.lower()
