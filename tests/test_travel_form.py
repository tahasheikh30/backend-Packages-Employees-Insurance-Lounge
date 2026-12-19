"""The travel form: the start date, destination, passport, beneficiary and declarations, the papers, and what the PDF carries."""
from __future__ import annotations

import base64
import json
from datetime import date, timedelta

import pytest

from app.core.crypto import FieldCipher
from app.core.pdf import request_summary_pdf
from app.domain import request_summary as rs
from tests import factories as f
from tests.env import Env
from tests.test_motor_form import MOTOR, _mails, _upload
from tests.test_staff_alerts import pdf_text
from tests.travel_form import trip_details
from tests.w5 import PDF, PNG, Claims


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL="underwriting@igi.example"))


PRICE = {"trip": "single", "traveller": "individual", "duration_days": 7}


def _trip(**over: object) -> dict:
    return {"plan": ("travel", "majestic"), "inputs": {**PRICE, **trip_details(**over)}, "frequency": "annual"}


def test_the_full_travel_form_is_accepted_and_stored(w):
    app_id = w.submitted("amna", _trip())
    stored = w.one("SELECT details FROM applications WHERE id=%s", (app_id,))["inputs"]
    assert stored["destination"] == "Worldwide" and stored["declaration_good_health"] == "Yes" and stored["passport_no"] == "AB1234567"


@pytest.mark.parametrize("bad", [
    {"travel_from": (date.today() - timedelta(days=1)).isoformat()}, {"travel_from": (date.today() + timedelta(days=400)).isoformat()},
    {"travel_from": "next week"}, {"destination": ""}, {"passport_no": "AB 12"}, {"passport_no": "x" * 21},
    {"declaration_not_for_treatment": "No"}, {"declaration_good_health": ""}, {"beneficiary_cnic": "123"}, {"beneficiary_name": ""},
    {"medical_history": "x" * 251}, {"mother_name": ""}])
def test_bad_travel_details_are_refused(w, bad):
    assert w.apply("amna", _trip(**bad)).status_code == 422


def test_the_beneficiary_cnic_and_medical_history_are_optional(w):
    kit = _trip()
    for k in ("beneficiary_cnic", "medical_history"):
        del kit["inputs"][k]
    assert w.apply("amna", kit).status_code == 201


def test_a_travel_request_takes_its_own_three_papers_only(w):
    app_id = w.apply("amna", _trip()).json()["id"]
    assert _upload(w, "amna", app_id, "passport", "p.pdf", PDF, "application/pdf").status_code in (200, 201)
    assert _upload(w, "amna", app_id, "cnic_front").status_code in (200, 201)
    assert _upload(w, "amna", app_id, "picture_1").status_code == 422          # a car picture
    assert _upload(w, "amna", app_id, "delivery_order").status_code == 422
    vehicle = w.apply("amna", {"inputs": MOTOR}).json()["id"]
    assert _upload(w, "amna", vehicle, "passport", "p.pdf", PDF, "application/pdf").status_code == 422


def test_travel_requests_wait_for_the_papers_then_email_underwriting_with_the_private_details_sealed(w):
    cipher = FieldCipher(w.env.settings.field_encryption_key)
    f.run(w.conn, "UPDATE persons SET profile_enc=%s, gender='female' WHERE id=%s",
          (cipher.encrypt(json.dumps({"city": "Karachi", "address": "House 1, Block 2", "telephone": "021-111", "cnic_issue_date": "2019-03-04"}),
                          "persons.profile"), w.person_of("amna")))
    app_id = w.apply("amna", _trip()).json()["id"]
    assert _mails(w) == []                                                       # nothing until the papers are in
    _upload(w, "amna", app_id, "passport", "p.png", PNG, "image/png")
    w.client.post(f"/api/applications/{app_id}/documents-done", headers=w.tok("amna"))
    (recipient, template, payload), = _mails(w)
    visible = rs.as_text(rs.decode(payload["summary"]))
    assert "Worldwide" in visible and "Travelling from" in visible and "Not travelling for medical treatment" in visible
    for private in ("AB1234567", "Nasreen", "Sana Khan", "42101-7654321-0", "Mild asthma", "Karachi", "House 1"):
        assert private not in str(payload) and private not in visible, private
    sealed = json.loads(cipher.decrypt(base64.b64decode(payload["sensitive"]), "outbox.sensitive"))
    summary = rs.for_pdf(rs.decode(payload["summary"]), sealed)
    text = " ".join(pdf_text(request_summary_pdf(summary)).split())
    for wanted in ("TRIP DETAILS", "Trip details", "Worldwide", "AB1234567", "Nasreen Khan", "Sana Khan", "42101-7654321-0", "Spouse",
                   "House 1, Block 2, Karachi", "Mild asthma", "Karachi", "021-111", "2019-03-04", "Female"):
        assert wanted.upper() in text.upper(), wanted
    assert "NTN" not in text and "FATHER" not in text.upper() and "PEP" not in text.upper()       # asked for vehicles only
