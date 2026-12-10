"""Underwriting review: the queue, one application, and the moves start review, request info, approve, reject.
Everything is limited to the underwriter's provider grants; employees and HR never reach these routes."""
from __future__ import annotations

import pytest

from app.domain.privileges import Preset
from tests import factories as f
from tests.env import Env
from tests.w4 import TERM, Flow


@pytest.fixture
def w(env: Env) -> Flow:
    return Flow(env)


def queue(w: Flow, who="uw_g", **params):
    return w.client.get("/api/underwriting/applications", headers=w.tok(who), params=params)


# ================================================================ the queue
def test_the_queue_shows_only_applications_for_the_underwriters_providers(w):
    motor = w.submitted("amna")
    life = w.submitted("carla", TERM)
    general = queue(w).json()
    assert [i["id"] for i in general["items"]] == [motor] and general["total"] == 1
    assert [i["id"] for i in queue(w, "uw_l").json()["items"]] == [life]
    assert {i["id"] for i in queue(w, "root").json()["items"]} == {motor, life}


def test_queue_items_carry_what_a_reviewer_needs_and_no_identity_numbers(w):
    w.submitted("amna")
    item = queue(w).json()["items"][0]
    assert item["employee_name"] == "Amna" and item["employee_no"] == "A1" and item["company"] == "Alpha Mills"
    assert item["product"].startswith("Motor") and item["status"] == "submitted" and item["premium_net"] == "48000.00"
    assert item["frequency"] == "monthly" and item["submitted_at"]
    assert "cnic" not in str(item).lower() and "details" not in item


def test_the_default_queue_is_open_work_and_a_status_filter_narrows_it(w):
    a = w.submitted("amna")
    second = w.submitted("carla")
    w.step(a, "start-review")
    assert {i["id"] for i in queue(w).json()["items"]} == {a, second}
    assert [i["id"] for i in queue(w, status="in_review").json()["items"]] == [a]
    assert [i["id"] for i in queue(w, status="submitted").json()["items"]] == [second]
    w.step(a, "reject", note="Not eligible")
    assert [i["id"] for i in queue(w).json()["items"]] == [second]
    assert [i["id"] for i in queue(w, status="rejected").json()["items"]] == [a]


@pytest.mark.parametrize("params", [{"status": "bogus"}, {"limit": 0}, {"limit": 201}, {"offset": -1}, {"limit": "x"}])
def test_queue_parameters_are_validated(w, params):
    assert queue(w, **params).status_code == 422


def test_the_queue_is_paged_and_ordered_oldest_first(w):
    ids = []
    for _ in range(3):
        ids.append(w.submitted("amna"))
        w.env.clock.advance(seconds=5)          # the fixed clock would otherwise stamp them all alike
    page1 = queue(w, limit=2).json()
    page2 = queue(w, limit=2, offset=2).json()
    assert page1["total"] == page2["total"] == 3
    assert [i["id"] for i in page1["items"]] + [i["id"] for i in page2["items"]] == ids


def test_a_provider_with_no_grants_sees_nothing_and_does_not_error(w):
    from app.domain.privileges import Preset
    empty = f.provider(w.conn, "igi-empty", "general")
    w.accounts["uw_none"] = w.env.staff("uw-none", Preset.UNDERWRITER, providers=(empty,))
    w.submitted("amna")
    r = queue(w, "uw_none")
    assert r.status_code == 200 and r.json() == {"total": 0, "items": []}


# ================================================================ one application
def test_the_detail_shows_the_employee_members_answers_and_a_masked_id(w):
    child = f.one(w.conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'child','Sana Raza',%s) RETURNING id",
                  (w.person_of("amna"), w.env.dob_for_age(8)))
    app_id = w.submitted("amna", {"plan": ("health-takaful", "silver"), "inputs": {}, "frequency": "monthly"}, member_ids=[str(child)])
    d = w.client.get(f"/api/underwriting/applications/{app_id}", headers=w.tok("uw_l")).json()
    assert d["employee"]["full_name"] == "Amna" and d["employee"]["employee_no"] == "A1" and d["employee"]["company"] == "Alpha Mills"
    assert d["employee"]["cnic_last4"] and len(d["employee"]["cnic_last4"]) == 4 and "cnic_enc" not in str(d)
    assert [(m["relation"], m["full_name"]) for m in d["members"]] == [("self", "Amna"), ("child", "Sana Raza")]
    assert d["members"][1]["date_of_birth"] and d["details"]["inputs"] is not None and d["status"] == "submitted"
    assert d["consent_given"] is False and d["policy"] is None


def test_viewing_an_application_is_audited_without_personal_details(w):
    app_id = w.submitted("amna")
    w.client.get(f"/api/underwriting/applications/{app_id}", headers=w.tok("uw_g"))
    row = f.one(w.conn, "SELECT company_id=%s AND actor_id=%s AND entity_id=%s AND details::text NOT LIKE '%%Amna%%' "
                        "FROM audit_log WHERE action='application.viewed'", (w.a, w.accounts["uw_g"].id, app_id))
    assert row is True


def test_an_application_outside_the_providers_is_not_found_not_forbidden(w):
    app_id = w.submitted("amna")
    assert w.client.get(f"/api/underwriting/applications/{app_id}", headers=w.tok("uw_l")).status_code == 404
    for action in ("start-review", "request-info", "approve", "reject"):
        assert w.step(app_id, action, "uw_l", note="x").status_code == 404
    assert w.count("SELECT count(*) FROM applications WHERE status='submitted'") == 1


def test_an_unknown_application_is_a_404(w):
    from uuid import uuid4
    assert w.client.get(f"/api/underwriting/applications/{uuid4()}", headers=w.tok("uw_g")).status_code == 404


# ================================================================ the moves
def test_the_happy_path_records_who_reviewed_and_when(w):
    app_id = w.submitted("amna")
    assert w.step(app_id, "start-review").json()["status"] == "in_review"
    r = w.step(app_id, "approve")
    assert r.status_code == 200 and r.json()["status"] == "approved"
    row = f.one(w.conn, "SELECT reviewed_by=%s AND reviewed_at IS NOT NULL AND version=3 FROM applications WHERE id=%s", (w.accounts["uw_g"].id, app_id))
    assert row is True


def test_request_info_and_reject_need_a_reason_and_show_it_to_the_employee(w):
    a, b = w.submitted("amna"), w.submitted("carla")
    for app_id in (a, b):
        w.step(app_id, "start-review")
    assert w.step(a, "request-info", note="Please send the registration book number").json()["status"] == "info_requested"
    assert w.step(b, "reject", note="Vehicle is older than the plan allows").json()["status"] == "rejected"
    mine = w.client.get(f"/api/applications/{a}", headers=w.tok("amna")).json()
    assert mine["status"] == "info_requested" and mine["review_note"] == "Please send the registration book number"
    hers = w.client.get(f"/api/applications/{b}", headers=w.tok("carla")).json()
    assert hers["status"] == "rejected" and hers["review_note"].startswith("Vehicle is older")


@pytest.mark.parametrize("action", ["request-info", "reject"])
@pytest.mark.parametrize("body", [{}, {"note": ""}, {"note": "   "}, {"note": "x" * 1001}, {"note": "bad\x00char"}, {"note": 5}, {"note": "ok", "extra": 1}])
def test_a_reason_is_required_and_checked(w, action, body):
    app_id = w.submitted("amna")
    w.step(app_id, "start-review")
    assert w.step(app_id, action, **body).status_code == 422
    assert w.count("SELECT count(*) FROM applications WHERE status='in_review'") == 1


@pytest.mark.parametrize("path", [
    ["approve"], ["request-info"], ["reject"],                              # cannot review what is not in review
    ["start-review", "start-review"], ["start-review", "approve", "approve"],
    ["start-review", "approve", "reject"], ["start-review", "reject", "approve"], ["start-review", "reject", "start-review"],
])
def test_illegal_moves_are_a_409_and_change_nothing(w, path):
    app_id = w.submitted("amna")
    for action in path[:-1]:
        assert w.step(app_id, action, note="reason").status_code == 200
    before = f.one(w.conn, "SELECT status||version FROM applications WHERE id=%s", (app_id,))
    r = w.step(app_id, path[-1], note="reason")
    assert r.status_code == 409
    assert f.one(w.conn, "SELECT status||version FROM applications WHERE id=%s", (app_id,)) == before


def test_info_requested_can_only_go_back_to_the_employee_or_be_withdrawn(w):
    app_id = w.submitted("amna")
    w.step(app_id, "start-review")
    w.step(app_id, "request-info", note="Need papers")
    assert w.step(app_id, "approve").status_code == 409 and w.step(app_id, "reject", note="x").status_code == 409
    assert w.client.post(f"/api/applications/{app_id}/withdraw", headers=w.tok("amna")).json()["status"] == "withdrawn"


def test_approving_creates_one_pending_policy_with_the_snapshot_premium(w):
    app_id = w.approved("amna")
    rows = w.conn.cursor()
    rows.execute("SELECT status, policy_number, premium_net, company_id=%s, provider_id=%s, start_date FROM policies WHERE application_id=%s", (w.a, w.general, app_id))
    assert rows.fetchall() == [("pending_number", None, __import__("decimal").Decimal("48000.00"), True, True, None)]
    assert w.step(app_id, "approve").status_code == 409
    assert w.count("SELECT count(*) FROM policies WHERE application_id=%s", (app_id,)) == 1


def test_withdrawing_after_approval_removes_the_pending_policy(w):
    app_id = w.approved("amna")
    assert w.client.post(f"/api/applications/{app_id}/withdraw", headers=w.tok("amna")).status_code == 200
    assert w.count("SELECT count(*) FROM policies WHERE application_id=%s", (app_id,)) == 0
    assert f.one(w.conn, "SELECT status FROM applications WHERE id=%s", (app_id,)) == "withdrawn"
    assert w.issue(app_id).status_code == 409


def test_every_move_is_audited_with_the_company_and_no_free_text(w):
    app_id = w.submitted("amna")
    w.step(app_id, "start-review")
    w.step(app_id, "request-info", note="Secret detail about the claim history")
    actions = [r for r in f.one(w.conn, "SELECT array_agg(action ORDER BY id) FROM audit_log WHERE entity_id=%s AND action LIKE 'application.%%'", (app_id,))]
    assert actions == ["application.submitted", "application.review_started", "application.info_requested"]
    assert f.one(w.conn, "SELECT bool_and(company_id=%s) FROM audit_log WHERE entity_id=%s", (w.a, app_id)) is True
    assert f.one(w.conn, "SELECT count(*) FROM audit_log WHERE details::text LIKE '%%Secret detail%%'") == 0


def test_the_employee_is_emailed_about_each_decision(w):
    approved, rejected, asked = w.submitted("amna"), w.submitted("carla"), w.submitted("amna")
    for app_id in (approved, rejected, asked):
        w.step(app_id, "start-review")
    w.step(approved, "approve")
    w.step(rejected, "reject", note="Outside cover area")
    w.step(asked, "request-info", note="Send photos")
    sent = {(to, tpl) for to, tpl, _ in w.env.notifier.sent if tpl.startswith("application_")}
    assert sent == {("A1@" + str(w.a) + ".example.com", "application_approved"), ("A2@" + str(w.a) + ".example.com", "application_rejected"),
                    ("A1@" + str(w.a) + ".example.com", "application_info_requested")}
    payload = w.env.notifier.last("application_rejected")[2]
    assert payload["reason"] == "Outside cover area" and payload["product"].startswith("Motor")
    assert "cnic" not in str(w.env.notifier.sent).lower()


def test_a_failing_mailbox_never_blocks_the_decision(w):
    app_id = w.submitted("amna")
    w.step(app_id, "start-review")
    w.env.notifier.fail_next = 5
    assert w.step(app_id, "approve").status_code == 200
    assert f.one(w.conn, "SELECT status FROM applications WHERE id=%s", (app_id,)) == "approved"
    assert w.count("SELECT count(*) FROM notifications_outbox WHERE template='application_approved' AND status='pending'") == 1


def test_employees_and_hr_cannot_reach_the_review_routes(w):
    app_id = w.submitted("amna")
    for who in ("amna", "hr_a", "group"):
        assert w.client.get("/api/underwriting/applications", headers=w.tok(who)).status_code == 403
        assert w.client.get(f"/api/underwriting/applications/{app_id}", headers=w.tok(who)).status_code == 403
        assert w.step(app_id, "approve", who).status_code == 403
    assert f.one(w.conn, "SELECT status FROM applications WHERE id=%s", (app_id,)) == "submitted"


def test_two_reviewers_acting_at_once_cannot_both_win(w):
    """Both read the application as submitted; only one start-review may succeed."""
    app_id = w.submitted("amna")
    other = w.env.staff("uw-general-2", Preset.UNDERWRITER, providers=(w.general,))
    w.accounts["uw_g2"] = other
    first, second = w.step(app_id, "start-review", "uw_g"), w.step(app_id, "start-review", "uw_g2")
    assert (first.status_code, second.status_code) == (200, 409)
