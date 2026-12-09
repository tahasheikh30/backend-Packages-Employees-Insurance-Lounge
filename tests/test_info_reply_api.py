"""The employee answers an underwriter's request for more information; the request returns to the queue."""
from __future__ import annotations

from uuid import uuid4

import pytest

from tests import factories as f
from tests.env import Env
from tests.w4 import Flow


@pytest.fixture
def w(env: Env) -> Flow:
    return Flow(env)


def asked(w: Flow, who="amna") -> str:
    app_id = w.submitted(who)
    assert w.step(app_id, "start-review").status_code == 200
    assert w.step(app_id, "request-info", note="Please confirm the vehicle value").status_code == 200
    return app_id


def reply(w: Flow, app_id, message="The value is 3.2 million, see the registration book", who="amna"):
    return w.client.post(f"/api/applications/{app_id}/reply", headers=w.tok(who), json={"message": message})


def test_the_reply_returns_the_request_to_the_queue_with_the_message(w):
    app_id = asked(w)
    r = reply(w, app_id)
    assert r.status_code == 200 and r.json()["status"] == "submitted" and r.json()["reply_note"] == "The value is 3.2 million, see the registration book"
    queue = w.client.get("/api/underwriting/applications", headers=w.tok("uw_g")).json()["items"]
    assert [i["id"] for i in queue] == [app_id] and queue[0]["status"] == "submitted"
    assert w.client.get(f"/api/underwriting/applications/{app_id}", headers=w.tok("uw_g")).json()["reply_note"].startswith("The value")


def test_the_underwriter_can_carry_on_and_a_new_request_clears_the_old_reply(w):
    app_id = asked(w)
    reply(w, app_id)
    assert w.step(app_id, "start-review").status_code == 200
    assert w.client.get(f"/api/underwriting/applications/{app_id}", headers=w.tok("uw_g")).json()["reply_note"]
    w.step(app_id, "request-info", note="One more thing")
    assert w.client.get(f"/api/applications/{app_id}", headers=w.tok("amna")).json()["reply_note"] is None
    assert reply(w, app_id, "Here it is").status_code == 200


@pytest.mark.parametrize("status", ["submitted", "in_review", "approved", "rejected", "withdrawn"])
def test_only_a_request_waiting_for_information_can_be_answered(w, status):
    app_id = w.submitted("amna")
    f.run(w.conn, "UPDATE applications SET status=%s WHERE id=%s", (status, app_id))
    assert reply(w, app_id).status_code == 409 and w.count("SELECT count(*) FROM applications WHERE reply_note IS NOT NULL") == 0


def test_a_second_reply_is_a_conflict(w):
    app_id = asked(w)
    assert reply(w, app_id).status_code == 200 and reply(w, app_id, "again").status_code == 409


def test_nobody_can_answer_for_someone_else(w):
    app_id = asked(w)
    for who in ("carla", "bilal"):
        assert reply(w, app_id, who=who).status_code == 404
    assert reply(w, str(uuid4())).status_code == 404
    for who in ("hr_a", "group", "root", "uw_g"):
        assert reply(w, app_id, who=who).status_code == 403
    assert f.one(w.conn, "SELECT status FROM applications WHERE id=%s", (app_id,)) == "info_requested"


@pytest.mark.parametrize("body", [{}, {"message": ""}, {"message": "  "}, {"message": "ab"}, {"message": "x" * 1001}, {"message": "bell\x07"}, {"message": 5},
                                  {"message": "fine reply", "extra": 1}])
def test_the_message_is_required_and_bounded(w, body):
    app_id = asked(w)
    assert w.client.post(f"/api/applications/{app_id}/reply", headers=w.tok("amna"), json=body).status_code == 422
    assert f.one(w.conn, "SELECT status FROM applications WHERE id=%s", (app_id,)) == "info_requested"


def test_it_is_audited_without_the_message(w):
    app_id = asked(w)
    reply(w, app_id, "Private medical detail here")
    assert w.count("SELECT count(*) FROM audit_log WHERE action='application.info_provided' AND entity_id=%s", (app_id,)) == 1
    assert w.count("SELECT count(*) FROM audit_log WHERE details::text LIKE '%%Private medical%%'") == 0


def test_a_malformed_id_is_a_422(w):
    assert w.client.post("/api/applications/nope/reply", headers=w.tok("amna"), json={"message": "hello there"}).status_code == 422
