"""Requests to open an IGI Securities account: the IBAN is validated and kept encrypted, one open request at a time."""
from __future__ import annotations

import pytest

from app.core.crypto import FieldCipher
from tests import factories as f
from tests.env import Env
from tests.w5 import Claims

IBAN = "PK36SCBL0000001123456702"


@pytest.fixture
def w(env: Env) -> Claims:
    return Claims(env)


def body(**over):
    out = {"iban": IBAN, "nominee_name": "Sana Raza", "nominee_relation": "Spouse", "experience": "new", "risk_comfort": "balanced"}
    out.update(over)
    return out


def request(w: Claims, who="amna", key=None, **over):
    return w.client.post("/api/securities-requests", headers=w.idem(who, key), json=body(**over))


def test_an_employee_requests_an_account_and_sees_only_the_masked_iban(w):
    r = request(w)
    assert r.status_code == 201
    d = r.json()
    assert d["status"] == "submitted" and d["iban_masked"] == "PK******************6702" and d["iban_last4"] == "6702"
    assert d["nominee_name"] == "Sana Raza" and d["nominee_relation"] == "Spouse" and d["experience"] == "new" and d["risk_comfort"] == "balanced"
    assert d["id"] and d["created_at"] and IBAN not in r.text and "iban_enc" not in d and "company_id" not in d


def test_the_iban_is_stored_encrypted_and_only_the_last_four_in_the_clear(w):
    request(w)
    enc, last4 = f.rows(w.conn, "SELECT iban_enc, iban_last4 FROM securities_requests")[0]
    assert IBAN.encode() not in bytes(enc) and last4 == "6702"
    cipher = FieldCipher(w.env.container.settings.field_encryption_key)
    assert cipher.decrypt(bytes(enc), "securities_requests.iban_enc") == IBAN
    assert w.count("SELECT count(*) FROM securities_requests WHERE iban_enc = %s", (bytes(enc),)) == 1


def test_the_iban_is_accepted_with_spaces_and_lowercase(w):
    assert request(w, iban="pk36 scbl 0000 0011 2345 6702").status_code == 201
    cipher = FieldCipher(w.env.container.settings.field_encryption_key)
    assert cipher.decrypt(bytes(f.rows(w.conn, "SELECT iban_enc FROM securities_requests")[0][0]), "securities_requests.iban_enc") == IBAN


def test_the_company_and_employment_come_from_the_caller(w):
    request(w)
    assert f.one(w.conn, "SELECT company_id FROM securities_requests") == w.a
    request(w, "bilal")
    assert f.one(w.conn, "SELECT company_id FROM securities_requests WHERE iban_last4='6702' ORDER BY created_at DESC LIMIT 1") in (w.a, w.b)
    assert w.count("SELECT count(*) FROM securities_requests WHERE company_id=%s", (w.b,)) == 1


def test_the_iban_never_reaches_the_audit_log_the_email_or_the_idempotency_store(w):
    request(w)
    assert w.count("SELECT count(*) FROM audit_log WHERE action='securities_request.created'") == 1
    assert w.count("SELECT count(*) FROM audit_log WHERE details::text LIKE %s", (f"%{IBAN}%",)) == 0
    assert w.count("SELECT count(*) FROM notifications_outbox WHERE payload::text LIKE %s", (f"%{IBAN}%",)) == 0
    assert w.count("SELECT count(*) FROM idempotency_keys WHERE response::text LIKE %s", (f"%{IBAN}%",)) == 0
    assert w.mails("securities_request_received") == 1


def test_a_retry_with_the_same_key_gives_the_same_answer_and_one_row(w):
    first = request(w, key="secure-key-0001")
    again = request(w, key="secure-key-0001")
    assert again.status_code == 201 and again.json() == first.json() and again.headers["idempotent-replayed"] == "true"
    assert w.count("SELECT count(*) FROM securities_requests") == 1
    assert request(w, key="secure-key-0001", nominee_name="Someone Else").status_code == 409


def test_only_one_request_can_be_open_at_a_time(w):
    assert request(w).status_code == 201
    assert request(w).status_code == 409 and w.count("SELECT count(*) FROM securities_requests") == 1
    f.run(w.conn, "UPDATE securities_requests SET status='rejected'")
    assert request(w).status_code == 201                                  # a turned-down request may be made again
    assert request(w, "carla").status_code == 201                         # other people are not affected


@pytest.mark.parametrize("over", [
    {"iban": ""}, {"iban": "PK36SCBL000000112345670"}, {"iban": "GB82WEST12345698765432"}, {"iban": "PK37SCBL0000001123456702"}, {"iban": 5},
    {"nominee_name": ""}, {"nominee_name": "x" * 121}, {"nominee_relation": ""}, {"nominee_relation": "x" * 61},
    {"experience": "expert"}, {"experience": ""}, {"risk_comfort": "reckless"}, {"extra": 1}, {"status": "opened"},
])
def test_bad_input_is_refused_and_nothing_is_stored(w, over):
    assert request(w, **over).status_code == 422 and w.count("SELECT count(*) FROM securities_requests") == 0


@pytest.mark.parametrize("missing", ["iban", "nominee_name", "nominee_relation", "experience", "risk_comfort"])
def test_every_answer_is_required(w, missing):
    data = body()
    del data[missing]
    assert w.client.post("/api/securities-requests", headers=w.idem("amna"), json=data).status_code == 422


def test_a_key_is_required_and_only_employees_may_ask(w):
    assert w.client.post("/api/securities-requests", headers=w.tok("amna"), json=body()).status_code == 422
    for who in ("hr_a", "group", "root", "uw_g"):
        assert request(w, who).status_code == 403
    assert w.client.post("/api/securities-requests", json=body()).status_code == 401
    assert w.count("SELECT count(*) FROM securities_requests") == 0


def test_an_employee_who_has_left_cannot_ask(w):
    f.run(w.conn, "UPDATE employments SET status='inactive' WHERE employee_no='A1'")
    assert request(w).status_code in (401, 403)
