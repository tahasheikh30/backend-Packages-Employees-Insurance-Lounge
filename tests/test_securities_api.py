"""Opening an IGI Securities account: the employee's details already come from the employee record, so the request is three pictures
(CNIC front, CNIC back, cheque leaf). They are stored encrypted, one open request at a time."""
from __future__ import annotations

import pytest

from app.core.crypto import FieldCipher
from tests import factories as f
from tests.env import Env
from tests.w5 import JPEG, PDF, PNG, Claims

FRONT = JPEG + b"zzpic1"
BACK = JPEG + b"zzpic2"
CHEQUE = PNG + b"zzpic3"
KINDS = ("cnic_front", "cnic_back", "cheque_leaf")


@pytest.fixture
def w(env: Env) -> Claims:
    return Claims(env)


def pictures(**over):
    files = {"cnic_front": ("front.jpg", FRONT, "image/jpeg"), "cnic_back": ("back.jpg", BACK, "image/jpeg"),
             "cheque_leaf": ("cheque.png", CHEQUE, "image/png")}
    files.update(over)
    return {k: v for k, v in files.items() if v is not None}


def request(w: Claims, who="amna", key=None, data=None, **over):
    return w.client.post("/api/securities-requests", headers=w.idem(who, key), files=pictures(**over), data=data or {})


def test_an_employee_opens_a_request_with_three_pictures(w):
    r = request(w)
    assert r.status_code == 201
    d = r.json()
    assert d["status"] == "submitted" and d["id"] and d["created_at"]
    assert [x["kind"] for x in d["documents"]] == list(KINDS)
    assert all(x["size_bytes"] > 0 and x["filename"] for x in d["documents"])
    assert "content" not in r.text and "company_id" not in d


def test_nothing_about_the_employee_is_asked_for_or_stored_with_the_request(w):
    """Name, number, CNIC and the rest are on the employee record already."""
    cols = {c for (c,) in f.rows(w.conn, "SELECT column_name FROM information_schema.columns WHERE table_name='securities_requests'")}
    assert not cols & {"iban_enc", "iban_last4", "nominee_name", "nominee_relation", "experience", "risk_comfort", "full_name", "cnic"}
    assert request(w, data={"full_name": "Somebody Else"}).status_code == 422
    assert request(w, data={"iban": "PK36SCBL0000001123456702"}).status_code == 422


def test_the_pictures_are_stored_encrypted_and_can_be_read_back_with_the_key(w):
    request(w)
    rows = f.rows(w.conn, "SELECT kind, content_enc, sha256, mime_type FROM securities_documents ORDER BY kind")
    assert {r[0] for r in rows} == set(KINDS)
    cipher = FieldCipher(w.env.container.settings.field_encryption_key)
    by_kind = {r[0]: r for r in rows}
    for kind, original in (("cnic_front", FRONT), ("cnic_back", BACK), ("cheque_leaf", CHEQUE)):
        stored = bytes(by_kind[kind][1])
        assert original not in stored and stored[:3] != b"\xff\xd8\xff"
        assert cipher.decrypt_bytes(stored, "securities_documents.content") == original
    assert by_kind["cheque_leaf"][3] == "image/png" and by_kind["cnic_front"][3] == "image/jpeg"


def test_the_company_and_employment_come_from_the_signed_in_person(w):
    request(w)
    request(w, "bilal")
    assert w.count("SELECT count(*) FROM securities_requests WHERE company_id=%s", (w.a,)) == 1
    assert w.count("SELECT count(*) FROM securities_requests WHERE company_id=%s", (w.b,)) == 1


def test_no_picture_reaches_the_audit_log_the_email_or_the_idempotency_store(w):
    request(w)
    assert w.count("SELECT count(*) FROM audit_log WHERE action='securities_request.created'") == 1
    for table, column in (("audit_log", "details"), ("notifications_outbox", "payload"), ("idempotency_keys", "response")):
        assert w.count(f"SELECT count(*) FROM {table} WHERE {column}::text LIKE %s", ("%zzpic%",)) == 0
    assert w.mails("securities_request_received") == 1


def test_an_employee_sees_their_own_requests_and_nobody_elses(w):
    mine = request(w).json()["id"]
    request(w, "bilal")
    listing = w.client.get("/api/securities-requests", headers=w.tok("amna"))
    assert listing.status_code == 200
    items = listing.json()
    assert [i["id"] for i in items] == [mine]
    assert items[0]["status"] == "submitted" and [d["kind"] for d in items[0]["documents"]] == list(KINDS)
    assert "content" not in listing.text and "sha256" not in listing.text
    assert w.client.get("/api/securities-requests", headers=w.tok("carla")).json() == []


def test_a_retry_with_the_same_key_gives_the_same_answer_and_one_request(w):
    first = request(w, key="secure-key-0001")
    again = request(w, key="secure-key-0001")
    assert again.status_code == 201 and again.json() == first.json() and again.headers["idempotent-replayed"] == "true"
    assert w.count("SELECT count(*) FROM securities_requests") == 1 and w.count("SELECT count(*) FROM securities_documents") == 3
    assert request(w, key="secure-key-0001", cnic_front=("front.jpg", JPEG + b"other", "image/jpeg")).status_code == 409


def test_only_one_request_can_be_open_at_a_time(w):
    assert request(w).status_code == 201
    assert request(w).status_code == 409 and w.count("SELECT count(*) FROM securities_requests") == 1
    f.run(w.conn, "UPDATE securities_requests SET status='rejected'")
    assert request(w).status_code == 201                                  # a turned-down request may be made again
    assert request(w, "carla").status_code == 201                         # other people are not affected


@pytest.mark.parametrize("kind", KINDS)
def test_all_three_pictures_are_required(w, kind):
    assert request(w, **{kind: None}).status_code == 422 and w.count("SELECT count(*) FROM securities_requests") == 0


@pytest.mark.parametrize("bad", [
    ("a.pdf", PDF, "application/pdf"),                       # a picture, not a PDF
    ("a.jpg", b"not an image at all", "image/jpeg"),         # the bytes decide, not the name
    ("a.jpg", JPEG + b"x", "image/png"),                     # declared type must match the bytes
    ("a.jpg", b"", "image/jpeg"),                            # empty
    ("a.jpg", JPEG + b"\x00" * (10 * 1024 * 1024), "image/jpeg"),  # over 10 MB
    ("a.svg", b"<svg onload=alert(1)/>", "image/svg+xml"),
])
def test_only_real_jpeg_or_png_pictures_are_accepted_and_a_bad_one_stores_nothing(w, bad):
    assert request(w, cheque_leaf=bad).status_code == 422
    assert w.count("SELECT count(*) FROM securities_requests") == 0 and w.count("SELECT count(*) FROM securities_documents") == 0


def test_the_same_picture_cannot_be_used_for_two_of_the_three(w):
    assert request(w, cnic_back=("back.jpg", FRONT, "image/jpeg")).status_code == 422
    assert request(w, cheque_leaf=("cheque.jpg", FRONT, "image/jpeg")).status_code == 422
    assert w.count("SELECT count(*) FROM securities_requests") == 0


def test_a_key_is_required_and_only_employees_may_ask(w):
    assert w.client.post("/api/securities-requests", headers=w.tok("amna"), files=pictures()).status_code == 422
    for who in ("hr_a", "group", "root", "uw_g"):
        assert request(w, who).status_code == 403
        assert w.client.get("/api/securities-requests", headers=w.tok(who)).status_code == 403
    assert w.client.post("/api/securities-requests", files=pictures()).status_code == 401
    assert w.client.get("/api/securities-requests").status_code == 401
    assert w.count("SELECT count(*) FROM securities_requests") == 0


def test_an_employee_who_has_left_cannot_ask(w):
    f.run(w.conn, "UPDATE employments SET status='inactive' WHERE employee_no='A1'")
    assert request(w).status_code in (401, 403)


def test_a_document_cannot_belong_to_another_company_than_its_request(w):
    request(w)
    with pytest.raises(Exception, match="foreign key|violates"):
        f.run(w.conn, "UPDATE securities_documents SET company_id=%s", (w.b,))


# ================================================================ the securities contact is told
POC = "securities.desk@igi.example"


def alert_rows(w: Claims):
    return f.rows(w.conn, "SELECT recipient, payload::text FROM notifications_outbox WHERE template='staff_securities_request'")


def test_the_securities_contact_is_emailed_once_when_an_account_is_requested(conn):
    w = Claims(Env(conn, SECURITIES_EMAIL=POC))
    first = request(w, key="poc-key-0001")
    assert first.status_code == 201, first.text
    assert request(w, key="poc-key-0001").status_code == 201                 # a retry is the same request, not a second alert
    rows = alert_rows(w)
    assert len(rows) == 1 and rows[0][0] == POC
    sent = [m for m in w.env.notifier.sent if m[1] == "staff_securities_request"]
    assert len(sent) == 1 and sent[0][0] == POC
    mail = str(sent[0]).lower()
    assert "amna" in mail and "alpha mills" in mail and "a1" in mail                   # who and which company
    assert "zzpic" not in mail and "iban" not in mail and "cnic" not in mail       # never the pictures or identity numbers


def test_no_alert_when_no_contact_is_set_and_the_employee_is_still_emailed(w):
    assert request(w).status_code == 201
    assert alert_rows(w) == []
    assert w.mails("securities_request_received") == 1


def test_a_refused_request_sends_no_alert(conn):
    w = Claims(Env(conn, SECURITIES_EMAIL=POC))
    assert request(w, key="poc-key-000a").status_code == 201
    assert request(w, key="poc-key-000b").status_code == 409                     # one open request at a time
    assert request(w, key="poc-key-000c", cnic_back=("front2.jpg", FRONT, "image/jpeg")).status_code in (409, 422)
    assert len(alert_rows(w)) == 1


def test_the_contact_setting_must_be_an_email_address():
    from app.config import ConfigError, Settings
    from tests.conftest import valid_env
    bad = {**valid_env(), "SECURITIES_EMAIL": "not an address"}
    with pytest.raises(ConfigError):
        Settings.from_env(bad)
