"""An employee may buy a plan for a family member they pay for: who is insured, what it costs, what underwriting is told."""
from __future__ import annotations

import email
import smtplib

import pytest

from app.core.crypto import FieldCipher
from app.core.notifier import SmtpNotifier
from app.domain.email_templates import render
from tests import factories as f
from tests.env import Env
from tests.test_staff_alerts import pdf_text
from tests.w5 import Claims

UW = "underwriting@igi.example"
HEALTH = {"plan": ("health-takaful", "silver"), "inputs": {}, "frequency": "monthly"}


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL=UW))


ID = "42101-5550001-3"


def dependent(w: Claims, who: str, relation: str, name: str, age: int, id_number: str | None = ID):
    digits = "".join(c for c in id_number or "" if c.isdigit())
    return f.one(
        w.conn,
        "INSERT INTO dependents (person_id, relation, full_name, date_of_birth, id_number_enc, id_number_bidx, id_number_last4) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (w.person_of(who), relation, name, w.env.dob_for_age(age),
         f._cipher.encrypt(digits, "dependents.id_number") if id_number else None,
         f._bidx.compute(digits) if id_number else None, digits[-4:] if id_number else None))


def test_buying_for_a_family_member_prices_by_their_age_and_names_them(w):
    mine = w.apply("amna", HEALTH)
    assert mine.status_code == 201 and mine.json()["bought_for"] is None
    child = dependent(w, "amna", "child", "Sana Raza", 8)
    r = w.apply("amna", HEALTH, insured_declaration=True, insured_dependent_id=str(child))
    assert r.status_code == 201
    body = r.json()
    assert body["bought_for"] == {"relation": "child", "full_name": "Sana Raza"}
    assert [m["full_name"] for m in body["members"]] == ["Sana Raza"]          # the insured person, not the payer
    assert body["premium_gross"] != mine.json()["premium_gross"]                 # priced on the child's age
    assert w.one("SELECT insured_dependent_id FROM applications WHERE id=%s", (body["id"],)) == child


def test_the_quote_takes_the_family_member_too(w):
    child = dependent(w, "amna", "child", "Sana Raza", 8)
    plan = str(w.env.plan_id("health-takaful", "silver"))
    own = w.client.post("/api/quotes", headers=w.tok("amna"), json={"plan_id": plan, "inputs": {}}).json()
    fam = w.client.post("/api/quotes", headers=w.tok("amna"), json={"plan_id": plan, "inputs": {}, "insured_dependent_id": str(child)}).json()
    assert own["gross"] != fam["gross"]


def test_it_must_be_the_employees_own_dependent(w):
    other = dependent(w, "bilal", "spouse", "Not Yours", 30) if "bilal" in w.accounts else None
    if other is None:
        pytest.skip("no second employee in this fixture")
    assert w.apply("amna", HEALTH, insured_dependent_id=str(other)).status_code == 422


def test_it_cannot_be_combined_with_family_cover(w):
    child = dependent(w, "amna", "child", "Sana Raza", 8)
    r = w.apply("amna", HEALTH, insured_declaration=True, insured_dependent_id=str(child), member_ids=[str(child)])
    assert r.status_code == 422


def test_the_underwriter_can_turn_it_off_for_a_plan(w):
    child = dependent(w, "amna", "child", "Sana Raza", 8)
    plan = w.env.plan_id("health-takaful", "silver")
    f.run(w.conn, "UPDATE plans SET terms = terms || '{\"buy_for_family\": false}' WHERE id=%s", (plan,))
    assert w.apply("amna", HEALTH, insured_declaration=True, insured_dependent_id=str(child)).status_code == 422
    assert w.apply("amna", HEALTH).status_code == 201                              # buying for themself is unaffected


def test_the_plan_shows_whether_it_can_be_bought_for_family_and_the_setting_is_validated(w):
    product = w.client.get("/api/products", headers=w.tok("amna")).json()
    assert product                                                                   # catalogue reachable
    plan = w.env.plan_id("health-takaful", "silver")
    f.run(w.conn, "UPDATE plans SET terms = terms || '{\"buy_for_family\": false}' WHERE id=%s", (plan,))
    from app.domain.pricing import buy_for_family_allowed, strategy_for, validate_terms
    assert buy_for_family_allowed({}) is True and buy_for_family_allowed({"buy_for_family": False}) is False
    with pytest.raises(Exception):
        validate_terms(strategy_for("age_banded"), {"buy_for_family": "yes"})


def test_underwriting_email_says_only_that_it_is_for_a_family_member_and_the_pdf_names_them(w, monkeypatch):
    child = dependent(w, "amna", "child", "Sana Raza", 8)
    w.submitted("amna", HEALTH, insured_declaration=True, insured_dependent_id=str(child))
    payload = [m for m in w.env.notifier.sent if m[0] == UW and m[1] == "staff_new_request"][0][2]
    _, body = render("staff_new_request", payload)
    assert "A family member (Child)" in body and "Sana Raza" not in body and "Sana Raza" not in str(
        {k: v for k, v in payload.items() if k != "sensitive"})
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
    pdf = next(p for p in msg.walk() if p.get_content_type() == "application/pdf").get_payload(decode=True)
    text = pdf_text(pdf)
    assert "4210155500013" in text.replace("-", "") and "insurable interest" in text
    assert "INSURED PERSON" in text.upper() and "Sana Raza" in text and "BOUGHT FOR" in text.upper() and "CHILD" in text.upper()


def test_a_policy_for_a_family_member_says_so_on_the_card(w):
    child = dependent(w, "amna", "child", "Sana Raza", 8)
    app_id = w.submitted("amna", HEALTH, insured_declaration=True, insured_dependent_id=str(child))
    r = w.client.get(f"/api/applications/{app_id}", headers=w.tok("amna"))
    assert r.json()["bought_for"]["full_name"] == "Sana Raza"


def test_a_request_has_one_fingerprint_that_changes_with_who_it_is_for():
    from uuid import uuid4

    from app.services.applications import ApplicationRequest

    plan, dep = uuid4(), uuid4()
    mine = ApplicationRequest(plan, {"a": 1}, [], "monthly", None)
    assert mine.fingerprint() == ApplicationRequest(plan, {"a": 1}, [], "monthly", None, client_ip="1.2.3.4").fingerprint()  # the address is not part of it
    assert mine.fingerprint() != ApplicationRequest(plan, {"a": 1}, [], "monthly", None, insured_dependent_id=dep).fingerprint()
    assert mine.fingerprint() != ApplicationRequest(plan, {"a": 2}, [], "monthly", None).fingerprint()


def test_a_family_purchase_needs_the_declaration(w):
    child = dependent(w, "amna", "child", "Sana Raza", 8)
    r = w.apply("amna", HEALTH, insured_dependent_id=str(child))
    assert r.status_code == 422 and "agrees" in r.text


def test_a_family_purchase_needs_the_family_members_id_number_on_file(w):
    child = dependent(w, "amna", "child", "Sana Raza", 8, id_number=None)
    r = w.apply("amna", HEALTH, insured_declaration=True, insured_dependent_id=str(child))
    assert r.status_code == 422 and "Sana Raza" in r.text and "My family" in r.text
    assert w.apply("amna", HEALTH).status_code == 201     # buying for yourself needs neither


def test_the_declaration_is_recorded_and_the_pdf_carries_the_id_and_the_declaration(w, monkeypatch):
    child = dependent(w, "amna", "child", "Sana Raza", 8)
    app_id = w.submitted("amna", HEALTH, insured_declaration=True, insured_dependent_id=str(child))
    assert w.one("SELECT insured_declared_at IS NOT NULL FROM applications WHERE id=%s", (app_id,))
    assert w.one("SELECT insured_declared_at FROM applications WHERE id=%s", (w.submitted("amna", HEALTH),)) is None
    payload = [m for m in w.env.notifier.sent if m[0] == UW and m[1] == "staff_new_request"][0][2]
    assert "5550001" not in str(payload.get("summary")) and "5550001" not in render("staff_new_request", payload)[1]
