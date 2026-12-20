"""Taxes and fees on top of the premium: validated when saved, shown on the quote, stored, and deducted from payroll."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.domain.errors import ValidationFailed
from app.domain.money import Money
from app.domain.pricing import Charge, apply_charges, charges_from, check_charges
from tests import factories as f
from tests.env import Env
from tests.w5 import Claims

HEALTH = {"plan": ("health-takaful", "silver"), "inputs": {}, "frequency": "monthly"}
TAXES = '{"charges": [{"label": "Sales tax", "percent": "16"}, {"label": "Policy fee", "amount": "50"}]}'


def test_a_percent_is_taken_on_the_premium_and_an_amount_is_added_as_it_is():
    rows = apply_charges(Money.of(1000), [Charge("Sales tax", percent=Decimal(16)), Charge("Policy fee", amount=Decimal(50))])
    assert [(label, m.amount) for label, m in rows] == [("Sales tax", Decimal("160.00")), ("Policy fee", Decimal("50.00"))]


def test_no_charges_means_none():
    assert charges_from({}) == [] and apply_charges(Money.of(1000), []) == []


@pytest.mark.parametrize("bad", [
    [{"label": "Tax"}], [{"label": "Tax", "percent": "5", "amount": "5"}], [{"label": "", "percent": "5"}],
    [{"label": "Tax", "percent": "101"}], [{"label": "Tax", "percent": "-1"}], [{"label": "Tax", "percent": 5.5}],
    [{"label": "Tax", "percent": "5", "extra": 1}], ["Tax"], "Tax", [{"label": "T", "percent": "1"}] * 7,
])
def test_bad_charges_are_refused_when_the_plan_is_saved(bad):
    with pytest.raises(ValidationFailed):
        check_charges({"charges": bad})


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn))


def _quote(w: Claims):
    plan = str(w.env.plan_id("health-takaful", "silver"))
    return w.client.post("/api/quotes", headers=w.tok("amna"), json={"plan_id": plan, "inputs": {}}).json()


def test_a_plan_without_charges_is_unchanged(w):
    q = _quote(w)
    assert q["charges"] == [] and q["payable"] == q["net"]


def test_the_quote_shows_each_charge_and_what_is_payable_and_payroll_options_use_it(w):
    f.run(w.conn, "UPDATE plans SET terms = terms || %s::jsonb WHERE id=%s", (TAXES, w.env.plan_id("health-takaful", "silver")))
    q = _quote(w)
    net = Decimal(q["net"])
    assert [c["label"] for c in q["charges"]] == ["Sales tax", "Policy fee"]
    assert Decimal(q["charges"][0]["amount"]) == (net * Decimal("0.16")).quantize(Decimal("0.01"))
    assert Decimal(q["payable"]) == net + sum(Decimal(c["amount"]) for c in q["charges"])
    assert q["payroll_options"][-1]["total"] == q["payable"]


def test_the_request_keeps_the_charges_and_the_deduction_includes_them(w):
    f.run(w.conn, "UPDATE plans SET terms = terms || %s::jsonb WHERE id=%s", (TAXES, w.env.plan_id("health-takaful", "silver")))
    q = _quote(w)
    r = w.apply("amna", HEALTH).json()
    assert r["premium_net"] == q["net"] and r["premium_payable"] == q["payable"]
    assert Decimal(r["premium_charges"]) == Decimal(q["payable"]) - Decimal(q["net"])
    assert [c["label"] for c in r["details"]["charges"]] == ["Sales tax", "Policy fee"]
    assert w.one("SELECT premium_net + premium_charges FROM applications WHERE id=%s", (r["id"],)) == Decimal(q["payable"])
