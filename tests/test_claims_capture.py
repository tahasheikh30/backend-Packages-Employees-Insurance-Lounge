"""A claim captures its amount, the facts its type asks for and a document checklist; the claims team approves and settles amounts,
and the turnaround is counted. A nominee's death claim is registered by the claims team."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from app.domain.claim import (
    CLAIM_KINDS,
    CLAIM_TYPES,
    ClaimStatus,
    claim_kind,
    clean_amount,
    clean_details,
    document_kind,
    settlement_amount,
)
from app.domain.errors import ValidationFailed
from tests import factories as f
from tests.env import Env
from tests.w5 import Claims

UW = "underwriting@igi.example"


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL=UW))


# ================================================================ the rules
def test_every_claim_type_has_a_checklist_and_death_claims_are_staff_only():
    for code, kinds in CLAIM_KINDS.items():
        assert kinds and all(k.documents for k in kinds.values()), code
    assert CLAIM_TYPES["term-life"] == () and claim_kind("term-life", "Death claim by nominee").by_staff


def test_the_amount_must_be_a_sensible_sum():
    assert clean_amount(Decimal("45000.50"), "Amount", required=True) == Decimal("45000.50")
    assert clean_amount(None, "Amount", required=False) is None
    for bad in (None, Decimal(0), Decimal(-5), Decimal("10.123"), Decimal("1e12"), Decimal("NaN")):
        with pytest.raises(ValidationFailed):
            clean_amount(bad, "Amount", required=True)


def test_details_are_only_what_the_type_asks_for():
    theft = claim_kind("motor", "Theft or snatching")
    assert clean_details(theft, {"police_report_no": " 123/2026 "}) == {"police_report_no": "123/2026"}
    for bad in ({}, {"police_report_no": "x" * 121}, {"police_report_no": "a\x07"}, {"police_report_no": "1", "hospital": "x"}):
        with pytest.raises(ValidationFailed):
            clean_details(theft, bad)
    assert clean_details(claim_kind("motor", "Accident damage"), {}) == {}                 # optional for an accident
    with pytest.raises(ValidationFailed):
        clean_details(claim_kind("term-life", "Death claim by nominee"), {"claimant_name": "A", "claimant_relation": "B", "claimant_mobile": "abc"})


def test_a_document_must_be_on_the_checklist_or_other():
    kind = claim_kind("motor", "Accident damage")
    assert document_kind(kind, None) == "other" and document_kind(kind, "damage_photos") == "damage_photos"
    with pytest.raises(ValidationFailed):
        document_kind(kind, "passport_copy")


def test_amounts_are_approved_up_to_the_claim_and_paid_up_to_the_approval():
    claimed, approved = Decimal("50000"), Decimal("40000")
    assert settlement_amount(ClaimStatus.APPROVED, Decimal("40000"), claimed, None) == approved
    assert settlement_amount(ClaimStatus.SETTLED, None, claimed, approved) == approved          # paid in full by default
    assert settlement_amount(ClaimStatus.SETTLED, Decimal("35000"), claimed, approved) == Decimal("35000")
    assert settlement_amount(ClaimStatus.UNDER_REVIEW, None, claimed, None) is None
    for target, amount in ((ClaimStatus.APPROVED, None), (ClaimStatus.APPROVED, Decimal("50001")), (ClaimStatus.SETTLED, Decimal("40001")),
                           (ClaimStatus.REJECTED, Decimal("5"))):
        with pytest.raises(ValidationFailed):
            settlement_amount(target, amount, claimed, approved)


# ================================================================ the employee's claim
def test_the_amount_is_needed_and_is_kept_with_the_claim(w):
    pid = w.policy("amna")
    assert w.claim("amna", pid, amount_claimed=None).status_code == 422
    assert w.claim("amna", pid, amount_claimed="0").status_code == 422
    c = w.claim("amna", pid, amount_claimed="45000.50").json()
    assert c["amount_claimed"] == "45000.50" and c["approved_amount"] is None and c["turnaround_days"] is None


def test_the_facts_a_type_asks_for_are_required_and_kept(w):
    pid = w.policy("amna")
    assert w.claim("amna", pid, claim_type="Theft or snatching").status_code == 422
    r = w.claim("amna", pid, claim_type="Theft or snatching", details={"police_report_no": "FIR 12/26"})
    assert r.status_code == 201 and r.json()["details"] == {"police_report_no": "FIR 12/26"}
    assert w.claim("amna", pid, details={"hospital": "x"}).status_code == 422


def test_the_checklist_shows_what_is_still_needed(w):
    cid = w.filed("amna")
    lines = w.client.get(f"/api/claims/{cid}", headers=w.tok("amna")).json()["checklist"]
    assert {x["kind"] for x in lines if x["required"]} == {"driving_licence", "registration_copy", "damage_photos", "repair_estimate"}
    assert not any(x["received"] for x in lines)
    assert w.upload("amna", cid, kind="damage_photos").json()["kind"] == "damage_photos"
    lines = w.client.get(f"/api/claims/{cid}", headers=w.tok("amna")).json()["checklist"]
    assert [x["kind"] for x in lines if x["received"]] == ["damage_photos"]
    assert w.upload("amna", cid, kind="passport_copy").status_code == 422


def test_a_claim_cannot_be_approved_while_a_required_document_is_missing(w):
    cid = w.filed("amna")
    w.move(cid, "under_review")
    r = w.move(cid, "approved")
    assert r.status_code == 409 and "Driver's licence" in r.json()["detail"]
    w.complete("amna", cid)
    assert w.move(cid, "approved").status_code == 200


# ================================================================ settlement and turnaround
def _reported_days_ago(w: Claims, claim_id: str, days: int) -> None:
    f.run(w.conn, "UPDATE claims SET created_at = created_at - make_interval(days => %s) WHERE id=%s", (days, claim_id))



def test_approval_needs_an_amount_that_is_not_more_than_was_claimed(w):
    cid = w.filed("amna")
    w.complete("amna", cid)
    w.move(cid, "under_review")
    assert w.client.post(f"/api/underwriting/claims/{cid}/status", headers=w.tok("uw_g"), json={"status": "approved"}).status_code == 422
    assert w.move(cid, "approved", amount="45000.01").status_code == 422
    r = w.move(cid, "approved", amount="40000")
    assert r.status_code == 200 and r.json()["approved_amount"] == "40000.00"


def test_settlement_pays_the_approved_amount_unless_told_otherwise_and_the_turnaround_is_counted(w):
    cid = w.filed("amna")
    w.complete("amna", cid)
    w.move(cid, "under_review")
    _reported_days_ago(w, cid, 7)
    assert w.move(cid, "approved", amount="40000").status_code == 200
    r = w.move(cid, "settled", amount="38500")
    assert r.status_code == 200 and r.json()["settled_amount"] == "38500.00"
    c = w.client.get(f"/api/claims/{cid}", headers=w.tok("amna")).json()
    assert c["approved_amount"] == "40000.00" and c["settled_amount"] == "38500.00" and c["turnaround_days"] == 7
    item = w.client.get("/api/underwriting/claims", params={"status": "settled"}, headers=w.tok("uw_g")).json()["items"][0]
    assert item["settled_amount"] == "38500.00" and item["turnaround_days"] == 7 and item["amount_claimed"] == "45000.00"


def test_a_rejected_claim_has_a_turnaround_but_no_amounts(w):
    cid = w.filed("amna")
    _reported_days_ago(w, cid, 2)
    assert w.move(cid, "rejected", note="Not covered").status_code == 200
    c = w.client.get(f"/api/claims/{cid}", headers=w.tok("amna")).json()
    assert c["turnaround_days"] == 2 and c["approved_amount"] is None


def test_the_employee_is_told_the_amount_by_email_but_not_the_facts_they_typed(w):
    cid = w.filed("amna", claim_type="Theft or snatching", details={"police_report_no": "FIR-SECRET-77"})
    w.complete("amna", cid)
    w.move(cid, "under_review")
    w.move(cid, "approved", amount="40000")
    sent = [m for m in w.env.notifier.sent if m[1] == "claim_status_changed"]
    assert sent and "40000.00" in str(sent[-1][2])
    assert all("FIR-SECRET-77" not in str(m) for m in w.env.notifier.sent)


# ================================================================ the nominee
def test_a_term_life_request_asks_for_the_nominee(w):
    plan = w.env.plan_id("term-life", "cover-250k")
    keys = f.one(w.conn, "SELECT terms->'detail_keys' FROM plans WHERE id=%s", (plan,))
    assert set(keys) == {"beneficiary_name", "beneficiary_relationship", "beneficiary_cnic"}
    assert w.apply("carla", {"plan": ("term-life", "cover-250k"), "inputs": {}, "frequency": "monthly"}).status_code == 422


def test_an_employee_cannot_file_a_death_claim_but_the_claims_team_registers_it(w):
    life = w.life_policy("carla")
    assert w.claim("carla", life, claim_type="Death claim by nominee").status_code == 422
    assert w.death(life, uw="uw_g").status_code == 404                           # another provider's policy
    r = w.death(life)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["claim_type"] == "Death claim by nominee" and c["registered_by_staff"] and c["details"]["claimant_name"] == "Sana Raza"
    assert c["nominee"] == {"name": "Sana Raza", "relationship": "Spouse"} and c["amount_claimed"] is None
    assert [x["kind"] for x in c["checklist"] if x["required"]] == ["death_certificate", "claimant_cnic"]
    assert w.death(life).status_code == 409                                      # one open death claim per policy


def test_a_death_claim_follows_the_same_checklist_and_does_not_email_the_employee(w):
    life = w.life_policy("carla")
    cid = w.death(life).json()["id"]
    w.move(cid, "under_review", uw="uw_l")
    r = w.move(cid, "approved", uw="uw_l", amount="250000")
    assert r.status_code == 409 and "Death certificate" in r.json()["detail"]
    assert w.mails("claim_status_changed") == 0 and w.mails("claim_intimated") == 0


def test_a_death_claim_needs_an_issued_policy_and_a_date_inside_the_cover(w):
    life = w.life_policy("carla")
    assert w.death(life, date_of_death=(w.today + timedelta(days=1)).isoformat()).status_code == 422
    assert w.death(life, details={"claimant_name": "A"}).status_code == 422
    f.run(w.conn, "UPDATE policies SET status='expired' WHERE id=%s", (life,))
    assert w.death(life).status_code == 201                                       # the death happened while it was in force


def test_the_policy_tells_the_claim_form_what_to_ask(w):
    policies = w.client.get("/api/policies", headers=w.tok("amna"))
    w.policy("amna")
    forms = w.client.get("/api/policies", headers=w.tok("amna")).json()[0]["claim_forms"]
    assert policies.status_code == 200 and set(forms) == {"Accident damage", "Theft or snatching", "Total loss", "Fire or natural event"}
    assert forms["Theft or snatching"]["details"] == [{"key": "police_report_no", "label": "Police report (FIR) number", "required": True}]
    assert forms["Accident damage"]["amount_required"] and forms["Accident damage"]["documents"][0]["kind"] == "driving_licence"


def test_a_death_claim_is_found_by_policy_number_and_only_within_the_providers_scope(w):
    life = w.life_policy("carla")
    assert w.death(life, policy_number="NOPE-1").status_code == 404
    assert w.client.post("/api/underwriting/claims/death", headers=w.tok("uw_g"), json={
        "policy_number": f.one(w.conn, "SELECT policy_number FROM policies WHERE id=%s", (life,)), "date_of_death": w.today.isoformat(),
        "details": {"claimant_name": "A", "claimant_relation": "B", "claimant_mobile": "0300111222"}}).status_code == 404
