"""The provider's claims team: the queue of claims routed to them and the moves a claim makes."""
from __future__ import annotations

from uuid import uuid4

import pytest

from tests import factories as f
from tests.env import Env
from tests.w5 import Claims


@pytest.fixture
def w(env: Env) -> Claims:
    return Claims(env)


def queue(w: Claims, who="uw_g", **params):
    return w.client.get("/api/underwriting/claims", headers=w.tok(who), params=params)


def two_providers(w: Claims) -> tuple[str, str]:
    motor = w.filed("amna", w.policy("amna"))
    life = w.death(w.life_policy("carla")).json()["id"]
    return motor, life


# ================================================================ the queue
def test_a_provider_sees_only_the_claims_routed_to_it(w):
    motor, life = two_providers(w)
    assert [c["id"] for c in queue(w).json()["items"]] == [motor] and queue(w).json()["total"] == 1
    assert [c["id"] for c in queue(w, "uw_l").json()["items"]] == [life]
    assert queue(w, "root").json()["total"] == 2


def test_a_row_has_what_the_handler_needs_to_call_the_employee(w):
    w.filed("amna")
    f.run(w.conn, "UPDATE persons SET mobile='0300-1234567' WHERE id=%s", (w.person_of("amna"),))
    item = queue(w).json()["items"][0]
    assert item["reference"].startswith("CLM-") and item["status"] == "intimated" and item["claim_type"] == "Accident damage"
    assert item["employee_name"] == "Amna" and item["employee_no"] == "A1" and item["company"] == "Alpha Mills" and item["employee_mobile"] == "0300-1234567"
    assert item["policy_number"].startswith("POL-W5") and item["product"].startswith("Motor") and item["documents_count"] == 0
    assert item["description"] == "Rear-ended at a signal" and item["incident_date"] == w.today.isoformat() and item["version"] == 1
    assert "cnic" not in str(item).lower() and "date_of_birth" not in str(item)


def test_documents_are_counted_in_the_queue(w):
    cid = w.filed("amna")
    w.upload("amna", cid)
    w.upload("amna", cid, "b.pdf")
    assert queue(w).json()["items"][0]["documents_count"] == 2


def test_the_default_queue_is_open_claims_and_a_filter_shows_the_rest(w):
    pid = w.policy("amna")
    a, b = w.filed("amna", pid), w.filed("amna", pid)
    w.move(b, "rejected", note="Not covered")
    assert {c["id"] for c in queue(w).json()["items"]} == {a}
    assert [c["id"] for c in queue(w, status="rejected").json()["items"]] == [b]
    assert queue(w, status="closed").json()["total"] == 0


def test_the_queue_is_oldest_first_so_nothing_waits_forever(w):
    pid = w.policy("amna")
    first = w.filed("amna", pid)
    w.env.clock.advance(seconds=5)
    second = w.filed("amna", pid)
    assert [c["id"] for c in queue(w).json()["items"]] == [first, second]


def test_the_queue_is_paged_and_its_parameters_are_checked(w):
    pid = w.policy("amna")
    for _ in range(3):
        w.filed("amna", pid)
        w.env.clock.advance(seconds=5)
    page, rest = queue(w, limit=2).json(), queue(w, limit=2, offset=2).json()
    assert page["total"] == rest["total"] == 3 and len(page["items"]) == 2 and len(rest["items"]) == 1
    for params in ({"status": "bogus"}, {"limit": 0}, {"limit": 201}, {"offset": -1}):
        assert queue(w, **params).status_code == 422


def test_only_claims_staff_can_read_the_queue(w):
    w.filed("amna")
    for who in ("amna", "hr_a", "group"):
        assert queue(w, who).status_code == 403 and w.move(str(uuid4()), "under_review", who).status_code == 403
    assert w.client.get("/api/underwriting/claims").status_code == 401


def test_an_underwriter_with_no_provider_grants_sees_nothing(w):
    from app.domain.privileges import Preset
    empty = f.provider(w.conn, "igi-empty", "general")
    w.accounts["uw_none"] = w.env.staff("uw-none", Preset.UNDERWRITER, providers=(empty,))
    w.filed("amna")
    assert queue(w, "uw_none").json() == {"total": 0, "items": []}


# ================================================================ the moves
def test_a_claim_goes_through_review_to_settlement_and_closure(w):
    cid = w.filed("amna")
    w.complete("amna", cid)
    for status in ("under_review", "approved", "settled", "closed"):
        r = w.move(cid, status)
        assert r.status_code == 200 and r.json()["status"] == status and r.json()["id"] == cid
    assert w.client.get(f"/api/claims/{cid}", headers=w.tok("amna")).json()["status"] == "closed"
    assert w.count("SELECT count(*) FROM audit_log WHERE action LIKE 'claim.status.%%' AND entity_id=%s", (cid,)) == 4


def test_each_move_bumps_the_version_and_the_time(w):
    cid = w.filed("amna")
    w.env.clock.advance(seconds=30)
    r = w.move(cid, "under_review").json()
    assert r["version"] == 2
    assert f.one(w.conn, "SELECT updated_at > created_at FROM claims WHERE id=%s", (cid,)) is True


def test_documents_requested_and_rejected_need_a_note_the_employee_can_read(w):
    cid = w.filed("amna")
    assert w.move(cid, "documents_requested").status_code == 422 and w.move(cid, "documents_requested", note="  ").status_code == 422
    r = w.move(cid, "documents_requested", note="Please send the police report")
    assert r.status_code == 200 and r.json()["review_note"] == "Please send the police report"
    seen = w.client.get(f"/api/claims/{cid}", headers=w.tok("amna")).json()
    assert seen["status"] == "documents_requested" and seen["review_note"] == "Please send the police report"
    assert w.move(cid, "rejected").status_code == 422
    assert w.move(cid, "rejected", note="x" * 1001).status_code == 422
    assert w.move(cid, "rejected", note="Outside the policy terms").status_code == 200


def test_a_later_move_without_a_note_keeps_the_last_one(w):
    cid = w.filed("amna")
    w.move(cid, "documents_requested", note="Send the bill")
    assert w.move(cid, "under_review").json()["review_note"] == "Send the bill"


def test_an_employee_can_send_the_documents_and_the_claim_goes_back_into_review(w):
    cid = w.filed("amna")
    w.move(cid, "documents_requested", note="Send the bill")
    assert w.upload("amna", cid).status_code == 201
    assert w.move(cid, "under_review").status_code == 200


@pytest.mark.parametrize("path", [["approved"], ["settled"], ["intimated"], ["closed"], ["under_review", "intimated"], ["under_review", "settled"],
                                  ["under_review", "approved", "rejected"], ["rejected", "approved"], ["rejected", "rejected"]])
def test_an_illegal_move_is_a_conflict_and_changes_nothing(w, path):
    cid = w.filed("amna")
    w.complete("amna", cid)
    for step in path[:-1]:
        assert w.move(cid, step, note="reason given").status_code == 200
    before = f.one(w.conn, "SELECT version FROM claims WHERE id=%s", (cid,))
    assert w.move(cid, path[-1], note="reason given").status_code == 409
    assert f.one(w.conn, "SELECT version FROM claims WHERE id=%s", (cid,)) == before


def test_a_closed_claim_is_final(w):
    cid = w.filed("amna")
    w.move(cid, "rejected", note="Not covered")
    w.move(cid, "closed")
    for status in ("under_review", "approved", "documents_requested", "closed"):
        assert w.move(cid, status, note="again please").status_code == 409


@pytest.mark.parametrize("body", [{}, {"status": "bogus"}, {"status": 3}, {"status": "under_review", "extra": 1}, {"status": "under_review", "note": 5}])
def test_move_input_is_validated(w, body):
    cid = w.filed("amna")
    assert w.client.post(f"/api/underwriting/claims/{cid}/status", headers=w.tok("uw_g"), json=body).status_code == 422
    assert f.one(w.conn, "SELECT status FROM claims WHERE id=%s", (cid,)) == "intimated"


def test_another_providers_claim_is_a_404_not_a_403(w):
    motor, life = two_providers(w)
    assert w.move(motor, "under_review", "uw_l").status_code == 404 and w.move(life, "under_review", "uw_g").status_code == 404
    assert w.move(str(uuid4()), "under_review").status_code == 404
    assert f.one(w.conn, "SELECT status FROM claims WHERE id=%s", (motor,)) == "intimated"
    assert w.move(motor, "under_review", "root").status_code == 200


def test_a_malformed_claim_id_is_a_422(w):
    assert w.client.post("/api/underwriting/claims/not-a-uuid/status", headers=w.tok("uw_g"), json={"status": "under_review"}).status_code == 422


# ================================================================ notifications and audit
def test_the_employee_is_emailed_about_each_move_with_the_note_when_there_is_one(w):
    cid = w.filed("amna")
    assert w.mails("claim_status_changed") == 0
    w.move(cid, "documents_requested", note="Send the police report")
    w.move(cid, "under_review")
    assert w.mails("claim_status_changed") == 2
    sent = [m for m in w.env.notifier.sent if m[1] == "claim_status_changed"]
    assert len(sent) == 2 and sent[0][0] == f.one(w.conn, "SELECT work_email FROM employments WHERE employee_no='A1'")
    assert sent[0][2]["status"] == "documents_requested" and sent[0][2]["note"] == "Send the police report" and sent[0][2]["reference"].startswith("CLM-")


def test_a_failed_move_sends_nothing(w):
    cid = w.filed("amna")
    w.move(cid, "settled")
    assert w.mails("claim_status_changed") == 0


def test_a_failing_mailbox_never_blocks_a_decision(w):
    cid = w.filed("amna")
    w.tok("uw_g")
    w.env.notifier.fail_next = 1
    assert w.move(cid, "under_review").status_code == 200


def test_moves_are_audited_with_the_old_and_new_status_but_not_the_note(w):
    cid = w.filed("amna")
    w.move(cid, "rejected", note="Confidential reason text")
    d = f.one(w.conn, "SELECT details::text FROM audit_log WHERE action='claim.status.rejected' AND entity_id=%s", (cid,))
    assert "intimated" in d and "Confidential" not in d
    assert f.one(w.conn, "SELECT actor_id FROM audit_log WHERE action='claim.status.rejected'") == w.accounts["uw_g"].id


def test_two_handlers_racing_for_the_same_claim_take_turns(w):
    cid = w.filed("amna")
    assert w.move(cid, "under_review").status_code == 200
    assert w.move(cid, "under_review").status_code == 409


# ================================================================ reading the documents
def _doc(w: Claims, cid: str, **kw) -> str:
    r = w.upload("amna", cid, **kw)
    assert r.status_code == 201
    return r.json()["id"]


def fetch(w: Claims, cid: str, did: str, who="uw_g"):
    return w.client.get(f"/api/underwriting/claims/{cid}/documents/{did}", headers=w.tok(who))


def test_the_queue_lists_each_claims_documents_without_their_bytes(w):
    cid = w.filed("amna")
    did = _doc(w, cid, name="bill.pdf")
    docs = queue(w).json()["items"][0]["documents"]
    assert [(d["id"], d["filename"], d["mime_type"]) for d in docs] == [(did, "bill.pdf", "application/pdf")]
    assert "content" not in str(docs)


def test_the_providers_team_can_download_a_document_as_an_attachment(w):
    cid = w.filed("amna")
    did = _doc(w, cid)
    r = fetch(w, cid, did)
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and r.headers["content-type"].startswith("application/pdf")
    assert r.headers["content-disposition"].startswith("attachment") and "bill.pdf" in r.headers["content-disposition"]
    assert r.headers["x-content-type-options"] == "nosniff" and "no-store" in r.headers["cache-control"]


def test_every_view_of_a_document_is_audited(w):
    cid = w.filed("amna")
    did = _doc(w, cid)
    fetch(w, cid, did)
    assert w.count("SELECT count(*) FROM audit_log WHERE action='claim.document_viewed' AND entity_id=%s", (did,)) == 1


def test_another_providers_team_gets_not_found(w):
    cid = w.filed("amna")
    did = _doc(w, cid)
    assert fetch(w, cid, did, "uw_l").status_code == 404


def test_a_document_of_another_claim_is_not_reachable_through_this_one(w):
    pid = w.policy("amna")
    first, second = w.filed("amna", pid), w.filed("amna", pid)
    did = _doc(w, first)
    assert fetch(w, second, did).status_code == 404
    assert fetch(w, first, str(uuid4())).status_code == 404


def test_employees_and_hr_cannot_use_the_staff_download(w):
    cid = w.filed("amna")
    did = _doc(w, cid)
    assert fetch(w, cid, did, "amna").status_code == 403
    assert w.client.get(f"/api/underwriting/claims/{cid}/documents/{did}").status_code == 401


def test_an_awkward_filename_cannot_break_the_header(w):
    cid = w.filed("amna")
    did = _doc(w, cid, name='x"\r\nSet-Cookie: a=b.pdf')
    r = fetch(w, cid, did)
    assert r.status_code == 200 and "set-cookie" not in {k.lower() for k in r.headers}
