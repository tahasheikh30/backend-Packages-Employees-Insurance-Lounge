"""Emails to the underwriting and claims mailboxes: a new request, a renewal request and a submitted claim."""
from __future__ import annotations

import io

import pytest

from app.config import Settings
from app.core.crypto import FieldCipher
from app.domain.email_templates import render
from app.domain.errors import ConfigError
from tests.conftest import valid_env
from tests.env import Env
from tests.w5 import Claims


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    return " ".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)


UW, CL = "underwriting@igi.example", "claims@igi.example"


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL=UW, CLAIMS_EMAIL=CL))


def to(w: Claims, recipient: str, template: str) -> list:
    return [m for m in w.env.notifier.sent if m[0] == recipient and m[1] == template]


# ================================================================ new request
def test_a_new_request_emails_underwriting(w):
    app_id = w.submitted("amna")
    mails = to(w, UW, "staff_new_request")
    assert len(mails) == 1
    p = mails[0][2]
    assert p["employee"] == "Amna" and p["company"] == "Alpha Mills" and p["product"] and p["reference"] == app_id
    assert not to(w, CL, "staff_new_request")


def test_the_email_body_and_queue_never_hold_the_cnic_or_dates_of_birth_in_the_clear(w):
    w.submitted("amna")
    payload = to(w, UW, "staff_new_request")[0][2]
    subject, body = render("staff_new_request", payload)
    text = subject + body + str({k: v for k, v in payload.items() if k != "sensitive"})
    assert "CNIC:" not in text and "date of birth" not in text.lower() and "sensitive" in payload
    assert "CNIC" not in payload["sensitive"]            # sealed, not readable


def test_the_request_email_has_everything_underwriting_needs_and_a_pdf(w, monkeypatch):
    import email
    import smtplib

    from app.core.notifier import SmtpNotifier

    w.submitted("amna")
    payload = to(w, UW, "staff_new_request")[0][2]
    subject, body = render("staff_new_request", payload)
    assert "Amna" in subject
    for wanted in ("Employee number:", "Work email:", "Department:", "Premium:", "Payroll deduction:", "DETAILS ENTERED", "ALSO COVERED"):
        assert wanted in body
    assert "A PDF summary is attached" in body

    sent: list = []

    class Smtp:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, **k): ...
        def login(self, *a): ...
        def send_message(self, msg): sent.append(msg)

    monkeypatch.setattr(smtplib, "SMTP", Smtp)
    SmtpNotifier("h", 25, "", "", "lounge@igi.example", FieldCipher(w.env.settings.field_encryption_key)).send(UW, "staff_new_request", payload)
    msg = email.message_from_bytes(sent[0].as_bytes())
    pdfs = [part for part in msg.walk() if part.get_content_type() == "application/pdf"]
    assert len(pdfs) == 1 and pdfs[0].get_payload(decode=True).startswith(b"%PDF")
    text = pdf_text(pdfs[0].get_payload(decode=True))
    assert "CNIC" in text and "DATE OF BIRTH" in text and "Amna" in text and "Requested plan" in text and "Employee details" in text
    assert "CONFIDENTIAL" not in text
    assert "42101-" not in "".join(p.get_payload(decode=True).decode() for p in msg.walk() if p.get_content_type() == "text/plain")


def test_markup_and_formulas_in_answers_cannot_break_the_pdf():
    from app.core.pdf import request_summary_pdf

    summary = {"reference": "r", "title": "<b>x</b>", "sections": [("Details", [("Model", "<script>alert(1)</script> & =cmd|' /C calc'!A0")])]}
    assert request_summary_pdf(summary).startswith(b"%PDF")


def test_a_replayed_request_does_not_email_twice(w):
    key = w.key()
    body = {"plan_id": str(w.env.plan_id("motor", "comprehensive")), "inputs": {"vehicle_value": "3200000", "tracker": True},
            "member_ids": [], "frequency": "monthly"}
    for _ in range(2):
        r = w.client.post("/api/applications", headers=w.idem("amna", key), json=body)
        assert r.status_code == 201
        w.client.post(f"/api/applications/{r.json()['id']}/documents-done", headers=w.tok("amna"))
    assert len(to(w, UW, "staff_new_request")) == 1


def test_nothing_is_sent_when_no_address_is_configured(conn):
    w = Claims(Env(conn))
    w.submitted("amna")
    assert not [m for m in w.env.notifier.sent if m[1].startswith("staff_")]


# ================================================================ renewal
def test_a_renewal_request_emails_underwriting(w):
    pid = w.policy("amna")
    r = w.client.post(f"/api/policies/{pid}/renewal-request", headers=w.idem("amna"))
    assert r.status_code == 201 and r.json() == {"policy_id": pid, "requested": True}
    mails = to(w, UW, "staff_renewal_request")
    assert len(mails) == 1 and mails[0][2]["policy_number"].startswith("POL-W5") and mails[0][2]["employee"] == "Amna"
    assert w.count("SELECT count(*) FROM audit_log WHERE action='policy.renewal_requested'") == 1


def test_a_replayed_renewal_request_emails_once(w):
    pid, key = w.policy("amna"), "renew-key-000001"
    for _ in range(2):
        assert w.client.post(f"/api/policies/{pid}/renewal-request", headers=w.idem("amna", key)).status_code == 201
    assert len(to(w, UW, "staff_renewal_request")) == 1


def test_renewal_is_refused_for_someone_elses_or_an_inactive_policy(w):
    pid = w.policy("amna")
    assert w.client.post(f"/api/policies/{pid}/renewal-request", headers=w.idem("carla")).status_code == 404
    w.conn.cursor().execute("UPDATE policies SET status='cancelled', cancelled_at=now(), cancel_effective_date=start_date, cancel_refund=0 WHERE id=%s", (pid,))
    assert w.client.post(f"/api/policies/{pid}/renewal-request", headers=w.idem("amna")).status_code == 409
    assert not to(w, UW, "staff_renewal_request")


def test_staff_cannot_request_a_renewal(w):
    pid = w.policy("amna")
    for who in ("hr_a", "group", "uw_g", "root"):
        assert w.client.post(f"/api/policies/{pid}/renewal-request", headers=w.idem(who)).status_code == 403


# ================================================================ claims
def test_a_submitted_claim_emails_the_claims_address(w):
    pid = w.policy("amna")
    cid = w.filed("amna", pid)
    mails = to(w, CL, "staff_claim_submitted")
    assert len(mails) == 1
    p = mails[0][2]
    ref = w.one("SELECT reference FROM claims WHERE id=%s", (cid,))
    assert p["reference"] == ref and p["employee"] == "Amna" and p["company"] == "Alpha Mills" and p["claim_type"] == "Accident damage"
    assert not to(w, UW, "staff_claim_submitted")


def test_the_claim_email_never_contains_what_the_employee_wrote(w):
    w.filed("amna")
    subject, body = render("staff_claim_submitted", to(w, CL, "staff_claim_submitted")[0][2])
    assert "Rear-ended" not in subject + body and "Rear-ended" not in str(to(w, CL, "staff_claim_submitted")[0][2])


def test_a_replayed_claim_emails_once(w):
    pid, key = w.policy("amna"), "claim-key-000001"
    assert w.claim("amna", pid, key).status_code == 201 and w.claim("amna", pid, key).status_code == 201
    assert len(to(w, CL, "staff_claim_submitted")) == 1


def test_a_failing_mailbox_does_not_fail_the_request(w):
    w.tok("amna")  # sign in first: the one-time code email must get through
    w.env.notifier.fail_next = 5
    assert w.apply("amna").status_code == 201


# ================================================================ templates and settings
@pytest.mark.parametrize("template,payload", [
    ("staff_new_request", {"reference": "r1", "employee": "Amna", "company": "Alpha", "product": "Motor", "plan": "Comprehensive"}),
    ("staff_renewal_request", {"policy_number": "P1", "employee": "Amna", "company": "Alpha", "product": "Motor", "plan": "C",
                               "end_date": "2027-01-01"}),
    ("staff_claim_submitted", {"reference": "CLM-1", "employee": "Amna", "company": "Alpha", "product": "Motor", "claim_type": "Theft"}),
])
def test_staff_templates_render(template, payload):
    subject, body = render(template, payload)
    assert subject and "Amna" in body and "Alpha" in body


@pytest.mark.parametrize("name", ["UNDERWRITING_EMAIL", "CLAIMS_EMAIL"])
def test_the_addresses_are_validated_and_optional(name):
    assert getattr(Settings.from_env(valid_env()), name.lower()) == ""
    assert getattr(Settings.from_env({**valid_env(), name: "Box@Igi.Example"}), name.lower()) == "box@igi.example"
    with pytest.raises(ConfigError):
        Settings.from_env({**valid_env(), name: "not-an-email"})


def test_mobile_registration_and_family_names_are_pdf_only():
    from datetime import date

    from app.domain import request_summary as rs

    app = {"id": "r1", "product_name": "Motor", "plan_name": "Comp", "employee_name": "Amna", "employee_no": "E1",
           "company_name": "Alpha", "department": "IT", "grade": "G1", "work_email": "a@x.pk", "mobile": "0300-1234567",
           "submitted_at": "2026-12-18 10:00", "premium_net": 1000, "premium_period": "month", "discount_percent": 5,
           "frequency": "monthly", "consent_given": True, "employee_dob": date(1990, 1, 2),
           "details": {"vehicle_value": "3200000", "registration_no": "ABC-123", "tracker": True}}
    members = [{"relation": "Spouse", "full_name": "Sana Khan", "date_of_birth": date(1992, 3, 4)}]
    shown = rs.as_text(rs.build(app, members, date(2026, 12, 18)))
    assert "0300" not in shown and "ABC-123" not in shown and "Sana" not in shown and "Spouse: 34 years" in shown
    sealed = rs.sensitive_sections("4210112345671", app, members, date(2026, 12, 18))
    text = str(sealed)
    assert "0300-1234567" in text and "ABC-123" in text and "Sana Khan" in text and "42101-1234567-1" in text


def test_the_pdf_holds_every_field_nothing_is_left_out():
    """Everything the email summary and the sealed details carry, down to each label and value, is printed in the PDF."""
    from datetime import date

    from app.core.pdf import request_summary_pdf
    from app.domain import request_summary as rs

    inputs = {"car_company": "Toyota", "make_model": "Corolla", "model_year": 2022, "vehicle_color": "White", "vehicle_use": "Private",
              "filer": "Filer", "tracker": True, "tracker_vendor": "Tracker Co", "description": "Single owner", "accessories": "Alloy rims",
              "accessories_value": "50000", "vehicle_value": "3200000", "engine_no": "1NZ-1234567", "chassis_no": "NZE141-1234567",
              "registration_no": "ABC-123"}
    app = {"id": "6368bc2e-1111-2222-3333-444455556666", "product_name": "Motor Insurance", "plan_name": "Comprehensive",
           "category": "vehicle", "employee_name": "Amna Khan", "employee_no": "E1001", "company_name": "Packages Ltd",
           "department": "Finance", "grade": "M1", "work_email": "amna.khan@packages.example", "mobile": "0300-1234567",
           "submitted_at": "2026-12-19 10:15:00", "premium_net": 48750, "premium_period": "year", "discount_percent": 5,
           "frequency": "monthly", "consent_given": True, "employee_dob": date(1990, 5, 20),
           "details": {"inputs": inputs, "lines": []}}
    members = [{"relation": "Spouse", "full_name": "Sana Khan", "date_of_birth": date(1992, 3, 4)},
               {"relation": "Child", "full_name": "Zain Khan", "date_of_birth": date(2018, 1, 9)}]
    profile = {"father_name": "Raza Khan", "cnic_issue_date": "2019-03-04", "city": "Karachi", "address": "House 1, Block 2",
               "telephone": "021-111", "ntn": "1234567-8", "source_of_income": "Salary", "customer_profile": "Low risk",
               "politically_exposed": "no", "related_to_pep": "yes"}
    summary = rs.build(app, members, date(2026, 12, 19), "IGI General Insurance")
    sealed = rs.sensitive_sections("4210112345671", app, members, date(2026, 12, 19), {"gender": "female", "profile": profile})
    merged = rs.for_pdf(summary, sealed)
    text = " ".join(pdf_text(request_summary_pdf(merged)).split())
    assert "CONFIDENTIAL" not in text and "Customer details from SAP" not in text
    for title, rows in merged["sections"]:
        if title in ("Requested plan", "Also covered"):     # laid out as a panel and a table; checked by hand below
            continue
        for label, value in rows:
            assert label.upper() in text or label in ("Name", "Employee number", "Work email"), label   # these three sit in the name strip
            for word in str(value).replace(",", " ").split():
                if word not in ("per",):
                    assert word.rstrip(".") in text or word.upper() in text, (label, value)
    for person in merged["covered"]:
        assert all(v in text for v in (person["name"], person["age"], person["dob"]))
    for wanted in ("6368bc2e-1111-2222-3333-444455556666", "IGI General Insurance", "42101-1234567-1", "1990-05-20", "Female", "Raza Khan",
                   "MOTOR INSURANCE", "Comprehensive", "PKR 48,750", "5.00%", "Monthly", "Given", "2026-12-19 10:15",
                   "1NZ-1234567", "NZE141-1234567", "ABC-123", "Karachi", "House 1, Block 2", "PKR 3,200,000", "Vehicle details"):
        assert wanted in text, wanted
    assert "Not on record" not in text            # every field of this request has a value
    assert not any(v in str(summary) for v in ("1NZ-1234567", "ABC-123", "Sana", "0300", "Raza"))   # still out of the email


def test_an_old_queued_pdf_payload_with_unknown_sections_still_prints_everything():
    from app.core.pdf import request_summary_pdf

    text = pdf_text(request_summary_pdf({"reference": "r", "title": "t", "sections": [
        ("Something new", [("Odd label", "odd value")]), ("Identity (confidential)", [("CNIC", "42101-1234567-1")])]}))
    assert "ODD LABEL" in text
    assert "odd value" in text and "42101-1234567-1" in text
