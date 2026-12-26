"""Settings: other devices, sign-in history and the emails a person can switch off."""
from __future__ import annotations

import pytest

from app.domain.notifications import opt_out_key
from app.repositories.unit_of_work import UnitOfWork
from tests import factories as f


@pytest.fixture
def signed_in(env):
    company = f.company(env.conn, "acme")
    account = env.employee("taha", company, "E1")
    return account, env.sign_in(account)


def test_signing_out_other_devices_keeps_this_one(env, signed_in):
    account, here = signed_in
    env.clock.advance(minutes=2)
    there = env.sign_in(account)
    env.clock.advance(minutes=2)
    fresh = env.client.post("/api/auth/sessions/revoke-others", headers=here)
    assert fresh.status_code == 200
    assert env.client.get("/api/me", headers=there).status_code == 401
    assert env.client.get("/api/me", headers=here).status_code == 401            # the old token of this device too
    mine = {"Authorization": f"Bearer {fresh.json()['access_token']}"}
    assert env.client.get("/api/me", headers=mine).status_code == 200


def test_each_person_sees_only_their_own_sign_ins_newest_first(env, signed_in):
    account, headers = signed_in
    env.clock.advance(minutes=2)
    env.sign_in(account)
    other = env.employee("sana", f.company(env.conn, "other"), "E2")
    env.sign_in(other)
    shown = env.client.get("/api/me/sign-ins", headers=headers).json()
    assert [s["method"] for s in shown] == ["code", "code"]
    assert shown[0]["at"] >= shown[1]["at"]


def _queued(env, template: str) -> int:
    return f.one(env.conn, "SELECT count(*) FROM notifications_outbox WHERE template=%s", (template,))


def test_a_switched_off_email_is_not_queued_but_the_others_are(env, signed_in):
    _, headers = signed_in
    saved = env.client.patch("/api/me/preferences", headers=headers, json={"email_renewal_reminders": False})
    assert saved.json()["email_renewal_reminders"] is False and saved.json()["email_claim_updates"] is True
    work = f.one(env.conn, "SELECT e.work_email FROM employments e JOIN users u ON u.person_id=e.person_id WHERE u.username='taha'")
    with UnitOfWork(env.container.db) as uow:
        now = env.clock.now()
        assert uow.outbox.enqueue(work, "policy_renewal_due", {}, now) is None
        assert uow.outbox.enqueue("taha@example.com", "policy_renewal_due", {}, now) is None
        assert uow.outbox.enqueue(work, "policy_expired", {}, now) is not None
        assert uow.outbox.enqueue("someone@else.com", "policy_renewal_due", {}, now) is not None
    assert _queued(env, "policy_renewal_due") == 1


def test_an_email_that_waits_for_the_person_always_sends():
    assert opt_out_key("claim_status_changed", {"status": "approved"}) == "email_claim_updates"
    assert opt_out_key("claim_status_changed", {"status": "documents_requested"}) is None
    for template in ("otp_login", "password_reset_temp", "application_info_requested", "policy_issued", "policy_cancelled"):
        assert opt_out_key(template, {}) is None
