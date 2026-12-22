"""An underwriter can name the papers one plan asks for; the employee sends them, required ones must be in before the request goes on,
and underwriting reads them by the label the underwriter chose."""
from __future__ import annotations

import json

import pytest

from app.domain.application_documents import check_documents, label_for, slots
from app.domain.errors import ValidationFailed
from app.domain.pricing import STRATEGIES, validate_terms
from tests import factories as f
from tests.env import Env
from tests.test_buy_for_family import HEALTH, UW
from tests.w5 import Claims

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
DOCS = [{"kind": "medical_report", "label": "Latest medical report", "required": True},
        {"kind": "previous_policy", "label": "Previous policy copy", "required": False}]


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL=UW))


def _plan_takes(w: Claims, docs=DOCS) -> None:
    plan = w.env.plan_id(*HEALTH["plan"])
    f.run(w.conn, "UPDATE plans SET terms = terms || %s::jsonb WHERE id=%s", (json.dumps({"documents": docs}), plan))


def _apply(w: Claims) -> str:
    r = w.apply("amna", HEALTH)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _send(w: Claims, app_id: str, kind: str, who: str = "amna"):
    return w.client.post(f"/api/applications/{app_id}/documents/{kind}", headers=w.tok(who), files={"file": ("a.png", PNG, "image/png")})


@pytest.mark.parametrize("docs", [
    "x", [{"kind": "A", "label": "x"}], [{"kind": "a", "label": ""}], [{"kind": "a", "label": "x", "extra": 1}],
    [{"kind": "a", "label": "x"}, {"kind": "a", "label": "y"}], [{"kind": "a", "label": "x", "required": "yes"}],
    [{"kind": f"k{i}", "label": "x"} for i in range(13)],
])
def test_a_bad_list_is_refused(docs):
    with pytest.raises(ValidationFailed):
        check_documents({"documents": docs})
    with pytest.raises(ValidationFailed):
        validate_terms(STRATEGIES["age_band"], {"documents": docs})


def test_a_plan_list_replaces_the_standard_set_and_no_list_keeps_it():
    assert [s.kind for s in slots("vehicle", None)][:2] == ["delivery_order", "registration_certificate"]
    assert [(s.kind, s.required) for s in slots("vehicle", DOCS)] == [("medical_report", True), ("previous_policy", False)]
    assert slots("vehicle", []) == [] and slots("health", None) == []
    assert label_for("medical_report", DOCS) == "Latest medical report" and label_for("cnic_front", None) == "CNIC (front)"


def test_the_employee_is_shown_what_the_plan_asks_for(w):
    _plan_takes(w)
    app_id = _apply(w)
    mine = w.client.get(f"/api/applications/{app_id}", headers=w.tok("amna")).json()
    assert mine["document_slots"] == [{"kind": "medical_report", "label": "Latest medical report", "required": True},
                                      {"kind": "previous_policy", "label": "Previous policy copy", "required": False}]


def test_underwriting_is_told_only_when_the_papers_are_done_and_required_ones_must_be_in(w):
    _plan_takes(w)
    app_id = _apply(w)
    assert [m for m in w.env.notifier.sent if m[1] == "staff_new_request"] == []          # waits for the papers
    r = w.client.post(f"/api/applications/{app_id}/documents-done", headers=w.tok("amna"))
    assert r.status_code == 409 and "Latest medical report" in r.json()["detail"]
    assert _send(w, app_id, "medical_report").status_code == 201
    assert w.client.post(f"/api/applications/{app_id}/documents-done", headers=w.tok("amna")).status_code == 200
    assert len([m for m in w.env.notifier.sent if m[1] == "staff_new_request"]) == 1


def test_only_the_plans_own_kinds_are_taken(w):
    _plan_takes(w)
    app_id = _apply(w)
    assert _send(w, app_id, "cnic_front").status_code == 422            # a standard vehicle paper is not on this plan's list
    assert _send(w, app_id, "../etc").status_code in (404, 422)
    assert _send(w, app_id, "Medical_Report").status_code == 422
    assert w.count("SELECT count(*) FROM application_documents") == 0


def test_a_plan_without_a_list_takes_no_documents_as_before(w):
    app_id = _apply(w)
    assert _send(w, app_id, "medical_report").status_code == 422
    assert w.client.post(f"/api/applications/{app_id}/documents-done", headers=w.tok("amna")).status_code == 422


def test_underwriting_sees_the_label_and_can_open_the_paper(w):
    _plan_takes(w)
    app_id = _apply(w)
    _send(w, app_id, "medical_report")
    for who in ("uw_l", "uw_g"):
        r = w.client.get(f"/api/underwriting/applications/{app_id}", headers=w.tok(who))
        if r.status_code == 200:
            assert [(d["kind"], d["label"]) for d in r.json()["documents"]] == [("medical_report", "Latest medical report")]
            assert w.client.get(f"/api/underwriting/applications/{app_id}/documents/medical_report", headers=w.tok(who)).status_code == 200
            break
    else:
        pytest.fail("no underwriter could read the application")


def test_the_plan_view_carries_the_list_or_null(w):
    plan = str(w.env.plan_id(*HEALTH["plan"]))

    def view():
        products = w.client.get("/api/catalogue/products", headers=w.tok("amna")).json()
        return next(p for x in products for p in x["plans"] if p["id"] == plan)["documents"]

    assert view() is None
    _plan_takes(w)
    assert view() == DOCS
