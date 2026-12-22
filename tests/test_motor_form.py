"""The motor form: customer details from SAP, the vehicle fields, and the papers and pictures sent with a request."""
from __future__ import annotations

import json
from datetime import date

import pytest

from app.core.crypto import FieldCipher
from app.core.saml import Saml
from app.domain.directory import DirectoryEmployee, map_employment
from app.domain.employee_master import validate_row
from tests import factories as f
from tests.env import Env
from tests.saml_helpers import NOW, Idp
from tests.sf_samples import entity
from tests.w5 import JPEG, PDF, PNG, Claims

MOTOR = {"vehicle_value": "3200000", "tracker": True, "car_company": "Toyota", "make_model": "Corolla", "model_year": 2022,
         "vehicle_color": "White", "vehicle_use": "Private", "filer": "Filer", "tracker_vendor": "Tracker Co",
         "accessories": "Alloy rims", "accessories_value": "50000", "description": "Single owner",
         "engine_no": "1NZ-1234567", "chassis_no": "NZE141-1234567", "registration_no": "ABC-123",
         "source_of_income": "Salary", "customer_profile": "Salaried", "politically_exposed": "No", "related_to_pep": "Yes"}


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL="underwriting@igi.example"))


# ---------------------------------------------------------------- vehicle details
def test_the_full_vehicle_form_is_accepted_and_stored(w):
    app_id = w.submitted("amna", {"inputs": MOTOR})
    stored = w.one("SELECT details FROM applications WHERE id=%s", (app_id,))
    assert stored["inputs"]["model_year"] == 2022 and stored["inputs"]["vehicle_color"] == "White"


@pytest.mark.parametrize("bad", [{"vehicle_color": "Plaid"}, {"filer": "maybe"}, {"vehicle_use": "Spaceship"}, {"model_year": 1850},
                                 {"model_year": "20x2"}, {"model_year": True}, {"engine_no": "x" * 41}, {"description": "x" * 251},
                                 {"tracker": False, "tracker_vendor": "Tracker Co"}, {"colour": "White"}])
def test_bad_vehicle_details_are_refused(w, bad):
    r = w.apply("amna", {"inputs": {**MOTOR, **bad}})
    assert r.status_code == 422


def test_vehicle_numbers_stay_out_of_the_email_body_and_are_in_the_pdf_only(w):
    from app.domain import request_summary

    app = {"id": "r", "product_name": "Motor", "plan_name": "Comp", "employee_name": "A", "employee_no": "1", "company_name": "C",
           "work_email": "a@x.pk", "submitted_at": "2026-12-18 10:00", "premium_net": 1, "premium_period": "year",
           "discount_percent": 0, "frequency": "monthly", "details": {"inputs": MOTOR, "lines": []}, "employee_dob": None, "mobile": None}
    shown = request_summary.as_text(request_summary.build(app, [], date(2026, 12, 18)))
    assert "Toyota" in shown and "2022" in shown and "Invoice price" in shown
    assert not any(v in shown for v in ("1NZ-1234567", "NZE141-1234567", "ABC-123"))
    sealed = request_summary.as_text(request_summary.sensitive_sections("4210112345671", app, [], date(2026, 12, 18)))
    assert all(v in sealed for v in ("1NZ-1234567", "NZE141-1234567", "ABC-123"))


def test_a_real_motor_request_keeps_the_vehicle_numbers_out_of_the_queued_email(w):
    from app.domain.email_templates import render

    w.submitted("amna", {"inputs": MOTOR})
    payload = next(m[2] for m in w.env.notifier.sent if m[1] == "staff_new_request")
    subject, body = render("staff_new_request", payload)
    assert "Toyota" in body and "Corolla" in body and "Model year: 2022" in body and "Lines" not in body
    assert not any(v in body + str(payload.get("summary")) for v in ("1NZ-1234567", "NZE141-1234567", "ABC-123"))


# ---------------------------------------------------------------- customer details from SAP
def test_a_sheet_row_or_sap_record_carries_the_customer_details():
    row = {"employee_no": "E1", "full_name": "Amna Raza", "cnic": "42101-1234567-1", "work_email": "a@x.pk",
           "father_name": "Raza Khan", "cnic_issue_date": "2019-03-04", "city": "Karachi", "address": "House 1, Block 2",
           "ntn": "1234567-8", "politically_exposed": "No", "related_to_pep": "yes", "source_of_income": "Salary"}
    data, errors = validate_row(row, 1, date(2026, 12, 18))
    assert not errors and data is not None
    assert data.profile == {"father_name": "Raza Khan", "cnic_issue_date": "2019-03-04", "city": "Karachi", "address": "House 1, Block 2",
                            "ntn": "1234567-8", "politically_exposed": "no", "related_to_pep": "yes", "source_of_income": "Salary"}


@pytest.mark.parametrize("bad", [{"cnic_issue_date": "2999-01-01"}, {"cnic_issue_date": "soon"}, {"politically_exposed": "perhaps"},
                                 {"father_name": "=cmd|' /C calc'!A0"}, {"city": "x" * 61}])
def test_bad_customer_details_are_reported(bad):
    row = {"employee_no": "E1", "full_name": "Amna Raza", "cnic": "4210112345671", "work_email": "a@x.pk", **bad}
    assert validate_row(row, 1, date(2026, 12, 18))[0] is None


def test_sap_standard_fields_map_to_the_customer_details():
    raw = entity("SF1")
    person = raw["personNav"]
    person["nationalIdNav"]["results"] = [{"country": "PAK", "cardType": "CNIC", "nationalId": "4210112345671", "issueDate": "2019-03-04"},
                                          {"country": "PAK", "cardType": "NTN", "nationalId": "1234567-8"}]
    person["homeAddressNav"] = {"results": [{"isPrimary": True, "address1": "House 1", "address2": "Block 2", "city": "Karachi"}]}
    person["phoneNav"]["results"].append({"phoneNumber": "021-111", "phoneType": "LANDLINE"})
    person["personalInfoNav"]["results"][0]["fatherName"] = "Raza Khan"
    mapped = map_employment(raw, date(2026, 12, 18))
    assert isinstance(mapped, DirectoryEmployee)
    assert mapped.profile == {"father_name": "Raza Khan", "cnic_issue_date": "2019-03-04", "city": "Karachi", "address": "House 1 Block 2",
                              "telephone": "021-111", "ntn": "1234567-8"}


class _Dir:
    def __init__(self, *records: DirectoryEmployee) -> None:
        self.records = list(records)

    def fetch_all(self):
        yield from self.records


def _record(**profile: str | None) -> DirectoryEmployee:
    return DirectoryEmployee(sf_user_id="SF1", is_active=True, company_code="alpha", full_name="Amna Raza", national_id="4210112345671",
                             work_email="a1@alpha.example", mobile="0300-1234567", department="Finance", grade="G5",
                             joining_date=date(2020, 1, 15), date_of_birth=date(1990, 5, 20), gender="female", profile=profile)


def test_the_sync_stores_the_details_encrypted_and_the_employee_sees_them_read_only(conn):
    d = _Dir(_record(father_name="Raza Khan", city="Karachi", address="House 1"))
    env = Env(conn, saml=Saml(Idp().settings()), directory=d, now=NOW)
    f.company(conn, "alpha")
    assert env.container.directory_sync.run("manual")["created"] == 1
    raw = bytes(f.one(conn, "SELECT profile_enc FROM persons WHERE cnic_last4='5671'"))
    assert b"Raza" not in raw and b"Karachi" not in raw
    person_id = f.one(conn, "SELECT id FROM persons WHERE cnic_last4='5671'")
    from app.domain.access import AccessScope  # noqa: F401  (the service resolves the actor itself)
    rows = env.container.employees._uow().__enter__().employments.own(person_id)
    assert rows and bytes(rows[0]["profile_enc"]) == raw
    d.records = [_record(city="Lahore")]                      # a later sync changes only what it sends
    assert env.container.directory_sync.run("manual")["updated"] == 1
    merged = json.loads(FieldCipher(env.settings.field_encryption_key).decrypt(bytes(f.one(conn, "SELECT profile_enc FROM persons WHERE cnic_last4='5671'")),
                                          "persons.profile"))
    assert merged == {"father_name": "Raza Khan", "city": "Lahore", "address": "House 1"}
    assert env.container.directory_sync.run("manual")["updated"] == 0     # nothing changed, nothing counted


# ---------------------------------------------------------------- documents
def _upload(w: Claims, who: str, app_id: str, kind: str, name="a.png", content=PNG, mime="image/png"):
    return w.client.post(f"/api/applications/{app_id}/documents/{kind}", headers=w.tok(who), files={"file": (name, content, mime)})


def _motor(w: Claims, who: str = "amna") -> str:
    return w.submitted(who, {"inputs": MOTOR})


def test_the_employee_sends_papers_and_pictures_and_they_are_stored_encrypted(w):
    app_id = _motor(w)
    for kind, name, content, mime in (("cnic_front", "front.png", PNG, "image/png"), ("delivery_order", "do.pdf", PDF, "application/pdf"),
                                      ("picture_8", "p.jpg", JPEG, "image/jpeg")):
        assert _upload(w, "amna", app_id, kind, name, content, mime).status_code == 201
    mine = w.client.get(f"/api/applications/{app_id}", headers=w.tok("amna")).json()
    assert [d["kind"] for d in mine["documents"]] == ["cnic_front", "delivery_order", "picture_8"]
    stored = bytes(w.one("SELECT content_enc FROM application_documents WHERE kind='cnic_front'"))
    assert PNG not in stored


def test_sending_a_kind_again_replaces_it(w):
    app_id = _motor(w)
    assert _upload(w, "amna", app_id, "cnic_front").status_code == 201
    assert _upload(w, "amna", app_id, "cnic_front", "b.jpg", JPEG, "image/jpeg").status_code == 201
    assert w.count("SELECT count(*) FROM application_documents") == 1
    assert w.one("SELECT mime_type FROM application_documents") == "image/jpeg"


@pytest.mark.parametrize("kind, content, mime", [("passport", PNG, "image/png"), ("picture_9", PNG, "image/png"),
                                                 ("cnic_front", b"MZ\x90\x00 not a picture", "image/png"),
                                                 ("cnic_front", PDF, "image/png"), ("cnic_front", b"", "image/png"),
                                                 ("cnic_front", PNG + b"\x00" * (10 * 1024 * 1024), "image/png")])
def test_bad_documents_are_refused(w, kind, content, mime):
    app_id = _motor(w)
    assert _upload(w, "amna", app_id, kind, "x.png", content, mime).status_code in (404, 413, 422)
    assert w.count("SELECT count(*) FROM application_documents") == 0


def test_nobody_else_can_add_to_or_see_a_request(w):
    app_id = _motor(w)
    assert _upload(w, "bilal", app_id, "cnic_front").status_code == 404
    assert w.client.get(f"/api/applications/{app_id}/documents/cnic_front", headers=w.tok("amna")).status_code in (403, 404, 405)


def test_other_products_do_not_take_documents(w):
    from tests.w4 import TERM

    app_id = w.submitted("amna", TERM)
    assert _upload(w, "amna", app_id, "cnic_front").status_code == 422


def test_documents_cannot_be_added_once_the_request_is_decided(w):
    app_id = _motor(w)
    assert w.step(app_id, "start-review").status_code == 200
    assert w.step(app_id, "reject", note="No").status_code == 200
    assert _upload(w, "amna", app_id, "cnic_front").status_code == 409


def test_the_providers_underwriter_opens_a_document_and_it_is_recorded(w):
    app_id = _motor(w)
    _upload(w, "amna", app_id, "registration_certificate", "rc.pdf", PDF, "application/pdf")
    r = w.client.get(f"/api/underwriting/applications/{app_id}/documents/registration_certificate", headers=w.tok("uw_g"))
    assert r.status_code == 200 and r.content == PDF and r.headers["content-type"] == "application/pdf"
    assert "attachment" in r.headers["content-disposition"] and r.headers["cache-control"] == "no-store"
    assert w.count("SELECT count(*) FROM audit_log WHERE action='application.document_viewed'") == 1
    detail = w.client.get(f"/api/underwriting/applications/{app_id}", headers=w.tok("uw_g")).json()
    assert [d["kind"] for d in detail["documents"]] == ["registration_certificate"]
    assert w.client.get(f"/api/underwriting/applications/{app_id}/documents/cnic_back", headers=w.tok("uw_g")).status_code == 404
    assert w.client.get(f"/api/underwriting/applications/{app_id}/documents/..%2Fx", headers=w.tok("uw_g")).status_code in (404, 422)


# ---------------------------------------------------------------- the email with the papers
def _made(w: Claims) -> str:
    r = w.apply("amna", {"inputs": MOTOR})
    assert r.status_code == 201
    return r.json()["id"]


def _mails(w: Claims) -> list:
    return [m for m in w.env.notifier.sent if m[1] == "staff_new_request"]


def test_a_vehicle_request_emails_underwriting_only_when_the_papers_are_done_and_only_once(w):
    app_id = _made(w)
    assert _mails(w) == []                                                # nothing yet: the papers are still to come
    _upload(w, "amna", app_id, "cnic_front")
    assert _mails(w) == []
    first = w.client.post(f"/api/applications/{app_id}/documents-done", headers=w.tok("amna"))
    again = w.client.post(f"/api/applications/{app_id}/documents-done", headers=w.tok("amna"))
    assert first.json() == {"notified": True} and again.json() == {"notified": False}
    assert len(_mails(w)) == 1
    assert w.client.post(f"/api/applications/{app_id}/documents-done", headers=w.tok("bilal")).status_code == 404


def test_the_papers_and_the_sap_details_reach_the_pdf_and_zip_and_nothing_else(w, monkeypatch):
    import io
    import zipfile

    from app.core.notifier import SmtpNotifier
    from app.domain import application_documents as ad
    from tests.test_staff_alerts import pdf_text

    cipher = FieldCipher(w.env.settings.field_encryption_key)
    f.run(w.conn, "UPDATE persons SET profile_enc=%s, gender='female' WHERE cnic_last4='5671' OR id=%s",
          (cipher.encrypt(json.dumps({"father_name": "Raza Khan", "city": "Karachi", "politically_exposed": "no"}), "persons.profile"),
           w.person_of("amna")))
    app_id = _made(w)
    _upload(w, "amna", app_id, "cnic_front", "my passport scan.png", PNG, "image/png")
    _upload(w, "amna", app_id, "delivery_order", "do.pdf", PDF, "application/pdf")
    w.client.post(f"/api/applications/{app_id}/documents-done", headers=w.tok("amna"))
    (recipient, template, payload), = _mails(w)
    assert payload["has_documents"] == "1"
    assert "Raza" not in str(payload) and "Karachi" not in str(payload)          # sealed in the outbox like the CNIC

    sent = []

    class FakeSmtp:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, **k): ...
        def login(self, *a): ...
        def send_message(self, msg): sent.append(msg)

    monkeypatch.setattr("smtplib.SMTP", FakeSmtp)

    def loader(ref: str):
        rows = f.rows(w.conn, "SELECT kind, mime_type, content_enc FROM application_documents ORDER BY kind")
        items = [(r[0], r[1], cipher.decrypt_bytes(bytes(r[2]), ad.CONTEXT)) for r in rows]
        return len(items), ad.bundle(items)

    SmtpNotifier("h", 25, "", "", "lounge@igi.example", cipher, loader).send(recipient, template, payload)
    msg = sent[0]
    parts = {p.get_content_type(): p for p in msg.walk() if p.get_filename()}
    assert "2 uploaded documents attached as a zip file" in msg.get_body(("plain",)).get_content()
    with zipfile.ZipFile(io.BytesIO(parts["application/zip"].get_payload(decode=True))) as z:
        assert sorted(z.namelist()) == ["cnic_front.png", "delivery_order.pdf"] and z.read("cnic_front.png") == PNG
    text = pdf_text(parts["application/pdf"].get_payload(decode=True))
    assert "CONTACT AND CUSTOMER PROFILE" in text and "Customer details from SAP" not in text and "Raza Khan" in text and "Karachi" in text and "Not on record" in text
    assert "SOURCE OF INCOME" in text and "Salary" in text and "Salaried" in text      # answered on the form, not from SAP
    assert "Raza" not in msg.get_body(("plain",)).get_content() and "Salaried" not in msg.get_body(("plain",)).get_content()
    assert parts["application/zip"].get_filename().endswith("-documents.zip")


def test_a_bundle_too_big_to_email_is_left_in_the_portal():
    from app.domain import application_documents as ad

    assert ad.bundle([]) is None
    assert ad.bundle([("picture_1", "image/png", b"x" * (ad.MAX_ATTACHMENT_BYTES + 1))]) is None
    assert ad.bundle([("picture_1", "image/png", b"x")]) is not None


def test_the_four_customer_answers_are_asked_not_read_from_sap_and_stay_out_of_the_email_body(w):
    from app.domain.pricing import YES_NO, VehicleValueStrategy

    d = VehicleValueStrategy().describe_inputs({})
    for key in ("source_of_income", "customer_profile", "politically_exposed", "related_to_pep"):
        assert key in d["detail_keys"] and key not in d["optional_keys"]
    assert d["input_options"]["politically_exposed"] == YES_NO == d["input_options"]["related_to_pep"]
    assert w.apply("amna", {"inputs": {**MOTOR, "politically_exposed": "Maybe"}}).status_code == 422
    w.submitted("amna", {"inputs": MOTOR})
    payload = next(m[2] for m in w.env.notifier.sent if m[1] == "staff_new_request")
    assert "Salaried" not in str(payload.get("summary")) and "Source of income" not in str(payload.get("summary"))


def test_a_photo_bigger_than_the_general_body_limit_is_accepted(w):
    """Phone photos are 2 to 5 MB. The page promises 10 MB, but the 1 MB limit for ordinary requests used to refuse them."""
    app_id = _motor(w)
    assert _upload(w, "amna", app_id, "cnic_front", "x.png", PNG + b"\x00" * (4 * 1024 * 1024), "image/png").status_code == 201
