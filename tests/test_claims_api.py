"""An employee reports a claim against one of their own active policies; it is routed to that policy's provider."""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from app.domain.claim import REFERENCE_RE
from tests import factories as f
from tests.env import Env
from tests.w5 import Claims


@pytest.fixture
def w(env: Env) -> Claims:
    return Claims(env)


def test_an_employee_reports_a_claim_on_their_active_policy(w):
    pid = w.policy("amna")
    r = w.claim("amna", pid)
    assert r.status_code == 201
    c = r.json()
    assert REFERENCE_RE.match(c["reference"]) and c["status"] == "intimated" and c["claim_type"] == "Accident damage"
    assert c["incident_date"] == w.today.isoformat() and c["description"] == "Rear-ended at a signal" and c["documents"] == [] and c["review_note"] is None
    assert c["policy"]["id"] == pid and c["policy"]["policy_number"] == "POL-W5-0001" and c["policy"]["product"].startswith("Motor")
    assert c["provider"] == "IGI General" and c["version"] == 1 and c["created_at"]
    assert "company_id" not in c and "routed_provider_id" not in c


def test_the_claim_is_routed_to_the_provider_that_issued_the_policy(w):
    motor, term = w.policy("amna"), w.life_policy("carla")
    a = w.claim("amna", motor).json()["id"]
    b = w.claim("carla", term, claim_type="Death claim by nominee").json()["id"]
    routed = {str(r[0]): r[1] for r in f.rows(w.conn, "SELECT id, routed_provider_id FROM claims")}
    assert routed[a] == w.general and routed[b] == w.life
    assert w.count("SELECT count(*) FROM claims WHERE company_id=%s", (w.a,)) == 2


def test_the_company_comes_from_the_policy_never_from_the_caller(w):
    w.claim("amna", w.policy("amna"))
    assert f.one(w.conn, "SELECT company_id FROM claims") == w.a


def test_the_claim_is_audited_and_the_employee_is_emailed_without_the_description(w):
    cid = w.filed("amna", description="Private details about my accident")
    assert w.count("SELECT count(*) FROM audit_log WHERE action='claim.intimated' AND entity_id=%s", (cid,)) == 1
    assert w.count("SELECT count(*) FROM audit_log WHERE details::text LIKE '%%Private details%%'") == 0
    assert w.mails("claim_intimated") == 1
    ref = f.one(w.conn, "SELECT reference FROM claims")
    assert w.env.notifier.last("claim_intimated")[2] == {"reference": ref, "product": "Motor Comprehensive (Car)"}


def test_a_failing_mailbox_never_blocks_a_claim(w):
    pid = w.policy("amna")
    w.env.notifier.fail_next = 1
    assert w.claim("amna", pid).status_code == 201


def test_reporting_is_idempotent(w):
    pid = w.policy("amna")
    first = w.claim("amna", pid, key="claim-key-0001")
    again = w.claim("amna", pid, key="claim-key-0001")
    assert again.status_code == 201 and again.json() == first.json() and again.headers["idempotent-replayed"] == "true"
    assert w.count("SELECT count(*) FROM claims") == 1 and w.mails("claim_intimated") == 1
    assert w.claim("amna", pid, key="claim-key-0001", claim_type="Fire or natural event").status_code == 409
    assert w.claim("amna", pid).status_code == 201 and w.count("SELECT count(*) FROM claims") == 2        # a new key is a new claim, on purpose


def test_a_key_is_required(w):
    pid = w.policy("amna")
    r = w.client.post("/api/claims", headers=w.tok("amna"), json=w.body(pid))
    assert r.status_code == 422 and w.count("SELECT count(*) FROM claims") == 0


# ================================================================ whose policy, and in what state
def test_nobody_can_claim_on_someone_elses_policy(w):
    pid = w.policy("amna")
    for who in ("carla", "bilal"):
        assert w.claim(who, pid).status_code == 404
    assert w.count("SELECT count(*) FROM claims") == 0


def test_an_unknown_policy_is_a_404(w):
    w.policy("amna")
    assert w.claim("amna", str(uuid4())).status_code == 404


@pytest.mark.parametrize("status", ["expired", "cancelled"])
def test_only_an_active_policy_can_be_claimed_on(w, status):
    pid = w.policy("amna")
    f.run(w.conn, "UPDATE policies SET status=%s, cancelled_at=CASE WHEN %s='cancelled' THEN now() END, "
          "cancel_effective_date=CASE WHEN %s='cancelled' THEN start_date END, cancel_refund=CASE WHEN %s='cancelled' THEN 0 END WHERE id=%s",
          (status, status, status, status, pid))
    r = w.claim("amna", pid)
    assert r.status_code == 409 and w.count("SELECT count(*) FROM claims") == 0


def test_a_policy_still_waiting_for_its_number_cannot_be_claimed_on(w):
    app_id = w.approved("amna")
    pid = f.one(w.conn, "SELECT id FROM policies WHERE application_id=%s", (app_id,))
    assert w.claim("amna", str(pid)).status_code == 409


def test_the_incident_must_fall_inside_the_cover_and_not_be_in_the_future(w):
    pid = w.policy("amna")
    for day in (w.today + timedelta(days=1), w.today - timedelta(days=1), w.today + timedelta(days=400)):
        assert w.claim("amna", pid, incident_date=day.isoformat()).status_code == 422
    f.run(w.conn, "UPDATE policies SET start_date=%s WHERE id=%s", (w.today - timedelta(days=30), pid))
    assert w.claim("amna", pid, incident_date=(w.today - timedelta(days=10)).isoformat()).status_code == 201


def test_the_claim_type_must_suit_the_product(w):
    pid = w.policy("amna")
    for kind in ("Screen damage", "Death claim by nominee", "", "accident damage"):
        assert w.claim("amna", pid, claim_type=kind).status_code == 422
    assert w.count("SELECT count(*) FROM claims") == 0


@pytest.mark.parametrize("over", [
    {"description": "x" * 2001}, {"description": "bell\x07"}, {"incident_date": "tomorrow"}, {"incident_date": ""},
    {"claim_type": 5}, {"extra": 1}, {"status": "approved"}, {"reference": "CLM-2026-AAAAAAAA"}, {"routed_provider_id": str(uuid4())},
])
def test_bad_input_is_refused_and_nothing_is_stored(w, over):
    pid = w.policy("amna")
    assert w.claim("amna", pid, **over).status_code == 422 and w.count("SELECT count(*) FROM claims") == 0


def test_a_malformed_policy_id_is_a_422(w):
    w.policy("amna")
    r = w.client.post("/api/claims", headers=w.idem("amna"), json={**w.body("x"), "policy_id": "nope"})
    assert r.status_code == 422


def test_the_description_is_optional(w):
    pid = w.policy("amna")
    body = w.body(pid)
    del body["description"]
    r = w.client.post("/api/claims", headers=w.idem("amna"), json=body)
    assert r.status_code == 201 and r.json()["description"] is None


def test_only_employees_can_report_a_claim(w):
    pid = w.policy("amna")
    for who in ("hr_a", "group", "root", "uw_g"):
        assert w.claim(who, pid).status_code == 403
    assert w.count("SELECT count(*) FROM claims") == 0


# ================================================================ reading your own
def test_an_employee_lists_only_their_own_claims_newest_first(w):
    a_pid, c_pid = w.policy("amna"), w.policy("carla")
    first = w.filed("amna", a_pid)
    w.env.clock.advance(seconds=5)
    second = w.filed("amna", a_pid, claim_type="Fire or natural event")
    w.filed("carla", c_pid)
    mine = w.client.get("/api/claims", headers=w.tok("amna")).json()
    assert [c["id"] for c in mine] == [second, first]
    assert len(w.client.get("/api/claims", headers=w.tok("carla")).json()) == 1 and w.client.get("/api/claims", headers=w.tok("bilal")).json() == []


def test_the_list_is_paged_and_checked(w):
    pid = w.policy("amna")
    for _ in range(3):
        w.filed("amna", pid)
        w.env.clock.advance(seconds=5)
    assert len(w.client.get("/api/claims", headers=w.tok("amna"), params={"limit": 2}).json()) == 2
    assert len(w.client.get("/api/claims", headers=w.tok("amna"), params={"limit": 2, "offset": 2}).json()) == 1
    for params in ({"limit": 0}, {"limit": 201}, {"offset": -1}):
        assert w.client.get("/api/claims", headers=w.tok("amna"), params=params).status_code == 422


def test_one_claim_is_visible_only_to_its_owner(w):
    cid = w.filed("amna")
    assert w.client.get(f"/api/claims/{cid}", headers=w.tok("amna")).json()["id"] == cid
    for who in ("carla", "bilal"):
        assert w.client.get(f"/api/claims/{cid}", headers=w.tok(who)).status_code == 404
    assert w.client.get(f"/api/claims/{uuid4()}", headers=w.tok("amna")).status_code == 404
    assert w.client.get("/api/claims/not-a-uuid", headers=w.tok("amna")).status_code == 422


def test_hr_and_staff_cannot_use_the_employee_claim_endpoints(w):
    cid = w.filed("amna")
    for who in ("hr_a", "group", "root", "uw_g"):
        assert w.client.get("/api/claims", headers=w.tok(who)).status_code == 403
        assert w.client.get(f"/api/claims/{cid}", headers=w.tok(who)).status_code == 403


def test_hr_never_sees_a_claim_anywhere(w):
    w.filed("amna", description="Medical details")
    for url in (f"/api/companies/{w.a}/enrollments", f"/api/companies/{w.a}/deductions?period={w.next_period()}"):
        assert "Medical" not in w.client.get(url, headers=w.tok("hr_a")).text and "CLM-" not in w.client.get(url, headers=w.tok("hr_a")).text


def test_claims_need_a_sign_in(w):
    assert w.client.get("/api/claims").status_code == 401 and w.client.post("/api/claims", json={}).status_code == 401
