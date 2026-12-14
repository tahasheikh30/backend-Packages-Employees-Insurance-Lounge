"""The IGI Securities desk: staff see the requests, open the three pictures (every view audited), and move a request along.
The employee is told by email, and sees the status and any reason in their own list."""
from __future__ import annotations

import pytest

from app.domain.errors import Conflict, ValidationFailed
from app.domain.securities import SecuritiesStatus, ensure_securities_transition, require_securities_note
from tests import factories as f
from tests.env import Env
from tests.w5 import JPEG, PNG, Claims

FRONT, BACK, CHEQUE = JPEG + b"zzpic1", JPEG + b"zzpic2", PNG + b"zzpic3"
BASE = "/api/securities-desk/requests"


@pytest.fixture
def w(env: Env) -> Claims:
    return Claims(env)


def open_request(w: Claims, who="amna", key=None) -> str:
    files = {"cnic_front": ("front.jpg", FRONT, "image/jpeg"), "cnic_back": ("back.jpg", BACK, "image/jpeg"),
             "cheque_leaf": ("cheque.png", CHEQUE, "image/png")}
    r = w.client.post("/api/securities-requests", headers=w.idem(who, key), files=files)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def move(w: Claims, rid: str, status: str, note: str | None = None, who="desk"):
    body = {"status": status, **({"note": note} if note is not None else {})}
    return w.client.post(f"{BASE}/{rid}/status", headers=w.tok(who), json=body)


# ---------------------------------------------------------------- domain
def test_the_lifecycle_only_moves_forward():
    ensure_securities_transition("submitted", SecuritiesStatus.IN_PROGRESS)
    ensure_securities_transition("submitted", SecuritiesStatus.REJECTED)
    ensure_securities_transition("in_progress", SecuritiesStatus.OPENED)
    ensure_securities_transition("in_progress", SecuritiesStatus.REJECTED)
    for cur, target in (("submitted", SecuritiesStatus.OPENED), ("opened", SecuritiesStatus.IN_PROGRESS),
                        ("rejected", SecuritiesStatus.IN_PROGRESS), ("in_progress", SecuritiesStatus.SUBMITTED)):
        with pytest.raises(Conflict):
            ensure_securities_transition(cur, target)


def test_a_rejection_needs_a_reason_the_employee_can_read():
    with pytest.raises(ValidationFailed):
        require_securities_note(SecuritiesStatus.REJECTED, "  ")
    with pytest.raises(ValidationFailed):
        require_securities_note(SecuritiesStatus.IN_PROGRESS, "x" * 1001)
    assert require_securities_note(SecuritiesStatus.REJECTED, " Cheque leaf is blurry ") == "Cheque leaf is blurry"
    assert require_securities_note(SecuritiesStatus.OPENED, None) is None


# ---------------------------------------------------------------- who may use the desk
@pytest.mark.parametrize("who", ["amna", "hr_a", "group", "uw_g"])
def test_only_the_securities_desk_may_use_it(w, who):
    rid = open_request(w)
    assert w.client.get(BASE, headers=w.tok(who)).status_code == 403
    assert w.client.get(f"{BASE}/{rid}/pictures/cnic_front", headers=w.tok(who)).status_code == 403
    assert move(w, rid, "in_progress", who=who).status_code == 403
    assert w.count("SELECT count(*) FROM securities_requests WHERE status='submitted'") == 1


def test_the_super_admin_may_and_nobody_unsigned_may(w):
    open_request(w)
    assert w.client.get(BASE, headers=w.tok("root")).status_code == 200
    assert w.client.get(BASE).status_code == 401


# ---------------------------------------------------------------- the list
def test_the_desk_sees_open_requests_with_who_asked_and_the_picture_names(w):
    mine = open_request(w)
    open_request(w, "bilal")
    r = w.client.get(BASE, headers=w.tok("desk"))
    assert r.status_code == 200
    d = r.json()
    assert d["total"] == 2 and len(d["items"]) == 2
    item = next(i for i in d["items"] if i["id"] == mine)
    assert item["status"] == "submitted" and item["version"] == 1 and item["created_at"]
    assert item["employee"]["full_name"] and item["employee"]["employee_no"] == "A1" and item["employee"]["company_name"] == "Alpha Mills"
    assert item["employee"]["work_email"] and item["employee"]["cnic_last4"]
    assert [x["kind"] for x in item["documents"]] == ["cnic_front", "cnic_back", "cheque_leaf"]
    assert all(x["filename"] and x["size_bytes"] > 0 and x["mime_type"] for x in item["documents"])
    text = r.text
    assert "content" not in text and "sha256" not in text and "zzpic" not in text      # never the pictures themselves


def test_the_list_hides_finished_requests_unless_asked(w):
    a, b = open_request(w), open_request(w, "bilal")
    assert move(w, a, "rejected", "Cheque leaf is not readable").status_code == 200
    assert move(w, b, "in_progress").status_code == 200
    ids = {i["id"] for i in w.client.get(BASE, headers=w.tok("desk")).json()["items"]}
    assert ids == {b}
    done = w.client.get(BASE, params={"status": "rejected"}, headers=w.tok("desk")).json()
    assert [i["id"] for i in done["items"]] == [a] and done["items"][0]["review_note"] == "Cheque leaf is not readable"
    assert w.client.get(BASE, params={"status": "nonsense"}, headers=w.tok("desk")).status_code == 422


def test_the_list_is_paged(w):
    open_request(w), open_request(w, "bilal")
    r = w.client.get(BASE, params={"limit": 1}, headers=w.tok("desk")).json()
    assert r["total"] == 2 and len(r["items"]) == 1


# ---------------------------------------------------------------- the pictures
def test_the_desk_downloads_each_picture_exactly_and_every_view_is_audited(w):
    rid = open_request(w)
    for kind, data, mime in (("cnic_front", FRONT, "image/jpeg"), ("cnic_back", BACK, "image/jpeg"), ("cheque_leaf", CHEQUE, "image/png")):
        r = w.client.get(f"{BASE}/{rid}/pictures/{kind}", headers=w.tok("desk"))
        assert r.status_code == 200 and r.content == data
        assert r.headers["content-type"] == mime
        assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-disposition"].startswith("attachment")
    assert w.count("SELECT count(*) FROM audit_log WHERE action='securities.document_viewed'") == 3
    assert w.count("SELECT count(*) FROM audit_log WHERE details::text LIKE %s", ("%zzpic%",)) == 0


def test_an_unknown_request_or_picture_is_a_404_and_a_bad_kind_is_refused(w):
    rid = open_request(w)
    assert w.client.get(f"{BASE}/00000000-0000-0000-0000-000000000000/pictures/cnic_front", headers=w.tok("desk")).status_code == 404
    assert w.client.get(f"{BASE}/{rid}/pictures/passport", headers=w.tok("desk")).status_code == 422
    assert w.count("SELECT count(*) FROM audit_log WHERE action='securities.document_viewed'") == 0


# ---------------------------------------------------------------- moving a request
def test_a_request_moves_to_in_progress_then_opened_and_the_employee_is_emailed_each_time(w):
    rid = open_request(w)
    r = move(w, rid, "in_progress")
    assert r.status_code == 200 and r.json()["status"] == "in_progress" and r.json()["version"] == 2
    r = move(w, rid, "opened", "Your account number will be sent by IGI Securities")
    assert r.status_code == 200 and r.json()["status"] == "opened" and r.json()["version"] == 3
    assert w.mails("securities_status_changed") == 2
    assert w.count("SELECT count(*) FROM audit_log WHERE action='securities_request.status.opened'") == 1
    assert w.count("SELECT count(*) FROM audit_log WHERE details::text LIKE %s", ("%account number%",)) == 0   # notes live on the request


def test_the_employee_sees_the_status_and_the_reason_in_their_own_list(w):
    rid = open_request(w)
    assert move(w, rid, "rejected", "Cheque leaf is not readable").status_code == 200
    mine = w.client.get("/api/securities-requests", headers=w.tok("amna")).json()
    assert mine[0]["status"] == "rejected" and mine[0]["review_note"] == "Cheque leaf is not readable"
    assert w.client.get("/api/securities-requests", headers=w.tok("bilal")).json() == []


def test_a_rejection_without_a_reason_is_refused_and_changes_nothing(w):
    rid = open_request(w)
    assert move(w, rid, "rejected").status_code == 422
    assert move(w, rid, "rejected", "  ").status_code == 422
    assert w.client.get(BASE, headers=w.tok("desk")).json()["items"][0]["status"] == "submitted"
    assert w.mails("securities_status_changed") == 0


def test_a_new_request_cannot_skip_straight_to_opened(w):
    rid = open_request(w)
    assert move(w, rid, "opened", "ok").status_code == 409
    assert w.client.get(BASE, headers=w.tok("desk")).json()["items"][0]["status"] == "submitted"


def test_a_finished_request_cannot_be_changed(w):
    done, refused = open_request(w), open_request(w, "bilal")
    assert move(w, done, "in_progress").status_code == 200 and move(w, done, "opened").status_code == 200
    assert move(w, refused, "rejected", "Not readable").status_code == 200
    for rid in (done, refused):
        for target in ("in_progress", "opened", "rejected"):
            assert move(w, rid, target, "Not readable").status_code == 409
    assert w.mails("securities_status_changed") == 3


def test_a_status_the_desk_cannot_set_is_refused(w):
    rid = open_request(w)
    assert move(w, rid, "submitted").status_code in (409, 422)
    assert move(w, rid, "banana").status_code == 422
    assert move(w, "00000000-0000-0000-0000-000000000000", "in_progress").status_code == 404


def test_after_a_rejection_the_employee_can_ask_again_and_the_desk_sees_the_new_one(w):
    rid = open_request(w)
    assert move(w, rid, "rejected", "Cheque leaf is not readable").status_code == 200
    new = open_request(w, key="second-try")
    ids = {i["id"] for i in w.client.get(BASE, headers=w.tok("desk")).json()["items"]}
    assert ids == {new}


def test_the_new_account_kind_is_a_staff_preset_with_the_two_desk_privileges_only(w):
    desk = w.accounts["desk"]
    rows = f.rows(w.conn, "SELECT permission FROM user_privileges WHERE user_id=%s", (desk.id,))
    held = {r[0] if not isinstance(r, dict) else r["permission"] for r in rows}
    assert {"securities.read", "securities.process"} <= held
    assert not any(p.startswith(("claim.", "application.", "deduction.", "user.")) for p in held)
