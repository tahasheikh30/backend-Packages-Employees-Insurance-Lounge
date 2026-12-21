"""An underwriter can give one plan its own questions; the employee's answers are checked, stored and sent in the PDF only."""
from __future__ import annotations

import email
import json
import smtplib

import pytest

from app.core.crypto import FieldCipher
from app.core.notifier import SmtpNotifier
from app.domain.email_templates import render
from app.domain.errors import ValidationFailed
from app.domain.pricing import STRATEGIES, describe, normalise_answers, validate_terms
from tests import factories as f
from tests.env import Env
from tests.test_buy_for_family import HEALTH, UW
from tests.test_staff_alerts import pdf_text
from tests.w5 import Claims

FORM = [
    {"key": "hospital", "label": "Preferred hospital", "type": "text", "required": True},
    {"key": "last_visit", "label": "Date of your last check-up", "type": "date"},
    {"key": "smoker", "label": "Do you smoke?", "type": "yes_no", "required": True},
    {"key": "room", "label": "Room type", "type": "choice", "options": ["Private", "Shared"]},
    {"key": "weight", "label": "Weight in kg", "type": "number"},
]


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL=UW))


def _give_form(w: Claims, form=FORM):
    plan = w.env.plan_id(*HEALTH["plan"])
    f.run(w.conn, "UPDATE plans SET terms = terms || %s::jsonb WHERE id=%s", (json.dumps({"form": form}), plan))


@pytest.mark.parametrize("form", [
    "nope", [{"key": "A", "label": "x", "type": "text"}], [{"key": "a", "label": "", "type": "text"}],
    [{"key": "a", "label": "x", "type": "colour"}], [{"key": "a", "label": "x", "type": "choice"}],
    [{"key": "a", "label": "x", "type": "choice", "options": ["one"]}],
    [{"key": "a", "label": "x", "type": "text", "options": ["a", "b"]}],
    [{"key": "a", "label": "x", "type": "text"}, {"key": "a", "label": "y", "type": "text"}],
    [{"key": "a", "label": "x", "type": "text", "extra": 1}],
    [{"key": f"k{i}", "label": "x", "type": "text"} for i in range(21)],
])
def test_a_bad_form_is_refused(form):
    with pytest.raises(ValidationFailed):
        validate_terms(STRATEGIES["age_band"], {"form": form})


def test_a_good_form_is_accepted_and_described():
    assert validate_terms(STRATEGIES["age_band"], {"form": FORM})["form"] == FORM
    assert [q["key"] for q in describe({"form": FORM})][:2] == ["hospital", "last_visit"]


def test_answers_are_checked_against_the_questions():
    terms = {"form": FORM}
    ok = normalise_answers(terms, {"hospital": " Aga Khan ", "smoker": False, "room": "Shared", "weight": "72.50"})
    assert ok == [{"label": "Preferred hospital", "value": "Aga Khan"}, {"label": "Do you smoke?", "value": "No"},
                  {"label": "Room type", "value": "Shared"}, {"label": "Weight in kg", "value": "72.5"}]
    for bad in ({"smoker": True}, {"hospital": "x", "smoker": "yes"}, {"hospital": "x", "smoker": True, "room": "Suite"},
                {"hospital": "x", "smoker": True, "last_visit": "tomorrow"}, {"hospital": "x", "smoker": True, "weight": "heavy"},
                {"hospital": "x", "smoker": True, "other": 1}):
        with pytest.raises(ValidationFailed):
            normalise_answers(terms, bad)


def test_the_plan_view_carries_the_questions(w):
    _give_form(w)
    plan = str(w.env.plan_id(*HEALTH["plan"]))
    products = w.client.get("/api/catalogue/products", headers=w.tok("amna")).json()
    plans = [p for x in products for p in x["plans"] if p["id"] == plan]
    assert [q["key"] for q in plans[0]["form"]] == [x["key"] for x in FORM]


def test_a_request_is_refused_without_a_required_answer_and_keeps_the_answers_otherwise(w):
    _give_form(w)
    assert w.apply("amna", HEALTH).status_code == 422
    r = w.apply("amna", HEALTH, answers={"hospital": "Aga Khan", "smoker": True})
    assert r.status_code == 201, r.text
    stored = f.one(w.conn, "SELECT details FROM applications WHERE id=%s", (r.json()["id"],))
    assert {"label": "Preferred hospital", "value": "Aga Khan"} in stored["answers"]


def test_answers_reach_the_pdf_but_not_the_email_body(w, monkeypatch):
    _give_form(w)
    w.submitted("amna", HEALTH, answers={"hospital": "Shaukat Khanum", "smoker": False})
    payload = [m for m in w.env.notifier.sent if m[0] == UW and m[1] == "staff_new_request"][0][2]
    _, body = render("staff_new_request", payload)
    assert "Shaukat Khanum" not in body and "Shaukat Khanum" not in str({k: v for k, v in payload.items() if k != "sensitive"})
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
    assert "PREFERRED HOSPITAL" in text.upper() and "Shaukat Khanum" in text and "DO YOU SMOKE?" in text.upper()
