"""A takaful plan is worded as a contribution into a pool, not a premium, and can disclose its wakala fee."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.domain.errors import ValidationFailed
from app.domain.pricing import STRATEGIES, validate_terms
from tests import factories as f
from tests.env import Env
from tests.test_buy_for_family import UW
from tests.test_staff_alerts import pdf_text  # noqa: F401  (kept for the PDF check below)
from tests.w4 import NOMINEE
from tests.w5 import Claims

TAKAFUL = {"plan": ("health-takaful", "silver"), "inputs": {}, "frequency": "monthly"}
CONVENTIONAL = {"plan": ("health-conventional", "silver"), "inputs": {}, "frequency": "monthly"}


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL=UW))


def _quote(w: Claims, product: str):
    plan = str(w.env.plan_id(product, "silver"))
    return w.client.post("/api/quotes", headers=w.tok("amna"), json={"plan_id": plan, "inputs": {}}).json()


@pytest.mark.parametrize("terms", [{"takaful": "yes"}, {"wakala_fee_percent": "30"}, {"takaful": True, "wakala_fee_percent": "101"},
                                   {"takaful": True, "wakala_fee_percent": -1}])
def test_bad_takaful_terms_are_refused(terms):
    strategy = STRATEGIES["age_band"]
    with pytest.raises(ValidationFailed):
        validate_terms(strategy, terms)


def test_a_takaful_plan_may_name_a_wakala_fee():
    assert validate_terms(STRATEGIES["age_band"], {"takaful": True, "wakala_fee_percent": "30"})["wakala_fee_percent"] == "30"


def test_the_seeded_takaful_plan_is_takaful_and_the_conventional_one_is_not(w):
    assert _quote(w, "health-takaful")["takaful"] is True
    assert _quote(w, "health-conventional")["takaful"] is False


def test_a_single_price_line_is_labelled_a_contribution_only_for_takaful(w):
    plan = w.env.plan_id("term-life", "cover-250k")
    body = {"plan_id": str(plan), "inputs": NOMINEE}
    assert [x["label"] for x in w.client.post("/api/quotes", headers=w.tok("amna"), json=body).json()["lines"]] == ["Premium"]
    f.run(w.conn, "UPDATE plans SET terms = terms || '{\"takaful\": true}'::jsonb WHERE id=%s", (plan,))
    assert [x["label"] for x in w.client.post("/api/quotes", headers=w.tok("amna"), json=body).json()["lines"]] == ["Contribution"]


def test_the_quote_discloses_the_wakala_fee_but_does_not_add_it(w):
    plan = w.env.plan_id("health-takaful", "silver")
    before = _quote(w, "health-takaful")
    f.run(w.conn, "UPDATE plans SET terms = terms || '{\"wakala_fee_percent\": \"25\"}'::jsonb WHERE id=%s", (plan,))
    q = _quote(w, "health-takaful")
    assert q["payable"] == before["payable"]
    assert Decimal(q["wakala_fee"]) == (Decimal(q["net"]) * Decimal("0.25")).quantize(Decimal("0.01"))
    assert _quote(w, "health-conventional")["wakala_fee"] is None


def test_the_request_and_the_underwriting_summary_say_contribution(w):
    r = w.apply("amna", TAKAFUL).json()
    assert r["takaful"] is True
    assert w.apply("amna", CONVENTIONAL).json()["takaful"] is False
    w.submitted("amna", TAKAFUL)
    payload = [m for m in w.env.notifier.sent if m[0] == UW and m[1] == "staff_new_request"][-1][2]
    assert "Contribution" in payload["summary"] and "Takaful (wakala)" in payload["summary"]
