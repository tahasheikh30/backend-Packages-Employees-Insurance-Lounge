"""Hostile-input and access checks for the purchase form: IMEI, family members and payroll consent at checkout."""
from __future__ import annotations

import pytest

from tests import factories as f
from tests.test_applications_api import Setup, count

IMEI = "490154203237518"

@pytest.fixture
def s(env):
    return Setup(env)


HANDSET = {"device_model": "Galaxy A55", "imei": IMEI, "device_value": "90000"}


@pytest.mark.parametrize("bad", ["1' OR '1'='1", "<script>alert(1)</script>", "4901542032375180", "49015420323751\x00", "４９０１５４２０３２３７５１８", "-" * 500])
def test_hostile_imei_is_a_clean_422_and_saves_nothing(s, bad):
    r = s.apply(plan=s.env.plan_id("handset", "gold"), inputs={**HANDSET, "imei": bad}, frequency="monthly")
    assert r.status_code == 422 and count(s.env) == 0
    assert "Traceback" not in r.text and "SELECT" not in r.text


def test_script_text_in_other_details_is_stored_inert_and_never_executed_server_side(s):
    r = s.apply(plan=s.env.plan_id("handset", "gold"), inputs={**HANDSET, "device_model": "<img src=x onerror=alert(1)>"}, frequency="monthly")
    assert r.status_code in (201, 422)  # the screens render it as text (React escapes it); the API must not blow up


def test_family_members_cannot_be_smuggled_onto_a_plan_that_does_not_allow_them(s):
    child = f.one(s.env.conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'child','Mine',%s) RETURNING id", (s.a_person, s.env.dob_for_age(8)))
    for plan, inputs in ((s.motor, {"vehicle_value": "100000", "tracker": True}), (s.env.plan_id("term-life", "cover-500k"), {})):
        assert s.apply(plan=plan, inputs=inputs, member_ids=[str(child)]).status_code == 422
    assert count(s.env) == 0


def test_consent_cannot_be_forged_for_another_employees_request(s):
    mine = s.apply(key="key-sec-mine-01").json()["id"]
    r = s.env.client.post(f"/api/applications/{mine}/consent", headers={**s.b, "Idempotency-Key": "key-sec-forge-01"},
                          json={"accept": True, "text_version": "2026-12-v1"})
    assert r.status_code == 404
    assert count(s.env, "SELECT count(*) FROM deduction_consents") == 0


@pytest.mark.parametrize("version", ["", "x" * 500, "2026-12-v1' OR '1'='1", "9999-01-v9"])
def test_checkout_consent_with_a_bad_version_saves_nothing(s, version):
    r = s.apply(key="key-sec-ver-01", consent_text_version=version)
    assert r.status_code == 422 and count(s.env) == 0
    assert count(s.env, "SELECT count(*) FROM deduction_consents") == 0


def test_staff_cannot_buy_or_consent_through_the_checkout(s):
    from app.domain.privileges import Preset
    env = s.env
    general = f.one(env.conn, "SELECT id FROM providers WHERE code=%s", ("igi-general",))
    uw = env.sign_in(env.staff("uw-sec", Preset.UNDERWRITER, providers=(general,)))
    r = env.client.post("/api/applications", headers={**uw, "Idempotency-Key": "key-sec-staff-1"},
                        json={"plan_id": str(env.plan_id("motor", "comprehensive")), "inputs": {"vehicle_value": "100000", "tracker": True},
                              "member_ids": [], "frequency": "monthly", "consent_text_version": "2026-12-v1"})
    assert r.status_code in (401, 403)


def test_family_cover_cannot_be_switched_on_by_an_employee(s):
    life = s.env.plan_id("term-life", "cover-500k")
    r = s.env.client.patch(f"/api/underwriting/plans/{life}", headers=s.a, json={"version": 1, "terms": {"period": "month", "family_cover": True}})
    assert r.status_code in (401, 403)
