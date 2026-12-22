"""Underwriting and claims alerts go to the mailboxes of the provider the case belongs to (General or Life)."""
from __future__ import annotations

import pytest

from app.domain.privileges import Grant, Permission
from tests.env import Env
from tests.w4 import TERM
from tests.w5 import Claims

DEFAULT_UW = "underwriting@igi.example"
GEN_UW, GEN_CL = "uw-general@igi.example", "claims-general@igi.example"
LIFE_UW, LIFE_CL = "uw-life@igi.example", "claims-life@igi.example"


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL=DEFAULT_UW))


def set_boxes(w: Claims, provider, uw="", cl="", who="group"):
    return w.client.patch(f"/api/admin/providers/{provider}", headers=w.tok(who), json={"underwriting_email": uw, "claims_email": cl})


@pytest.fixture
def routed(w) -> Claims:
    assert set_boxes(w, w.general, GEN_UW, GEN_CL).status_code == 200
    assert set_boxes(w, w.life, LIFE_UW, LIFE_CL).status_code == 200
    return w


def sent(w: Claims, template: str) -> list[str]:
    return [m[0] for m in w.env.notifier.sent if m[1] == template]


# ================================================================ routing
def test_a_general_request_goes_to_the_general_mailbox_only(routed):
    routed.submitted("amna")
    assert sent(routed, "staff_new_request") == [GEN_UW]


def test_a_life_request_goes_to_the_life_mailbox_only(routed):
    routed.submitted("amna", TERM)
    assert sent(routed, "staff_new_request") == [LIFE_UW]


def test_renewals_follow_the_policy_provider(routed):
    general, life = routed.policy("amna"), routed.life_policy("carla")
    assert routed.client.post(f"/api/policies/{general}/renewal-request", headers=routed.idem("amna")).status_code == 201
    assert routed.client.post(f"/api/policies/{life}/renewal-request", headers=routed.idem("carla")).status_code == 201
    assert sent(routed, "staff_renewal_request") == [GEN_UW, LIFE_UW]


def test_claims_follow_the_provider_the_claim_is_routed_to(routed):
    routed.filed("amna", routed.policy("amna"))
    routed.death(routed.life_policy("carla"))              # the claims team registered this one itself, so it is not alerted about it
    assert sent(routed, "staff_claim_submitted") == [GEN_CL]


def test_a_provider_without_an_address_falls_back_to_the_default(w):
    assert set_boxes(w, w.life, LIFE_UW, LIFE_CL).status_code == 200      # General has none
    w.submitted("amna")
    w.submitted("carla", TERM)
    assert sent(w, "staff_new_request") == [DEFAULT_UW, LIFE_UW]


def test_no_address_anywhere_means_no_alert(conn):
    w = Claims(Env(conn))
    w.submitted("amna")
    w.filed("amna", w.policy("amna"))
    assert not [m for m in w.env.notifier.sent if m[1].startswith("staff_")]


def test_a_claims_alert_has_no_default_so_it_needs_the_provider_address(w):
    w.filed("amna", w.policy("amna"))
    assert sent(w, "staff_claim_submitted") == []


# ================================================================ managing the addresses
def test_the_provider_list_shows_the_addresses(routed):
    rows = {p["code"]: p for p in routed.client.get("/api/admin/providers", headers=routed.tok("group")).json()}
    assert rows["igi-general"]["underwriting_email"] == GEN_UW and rows["igi-life"]["claims_email"] == LIFE_CL


def test_addresses_are_normalised_cleared_and_audited(w):
    r = set_boxes(w, w.general, " UW-General@IGI.Example ", "Claims@igi.example")
    assert r.status_code == 200 and r.json()["underwriting_email"] == GEN_UW
    assert set_boxes(w, w.general, "", "").json()["underwriting_email"] == ""
    assert w.count("SELECT count(*) FROM audit_log WHERE action='provider.mailboxes_changed'") == 2


@pytest.mark.parametrize("bad", ["not-an-email", "a@b", "two@x.pk, three@x.pk", "x" * 250 + "@igi.example"])
def test_bad_addresses_are_refused(w, bad):
    assert set_boxes(w, w.general, bad, "").status_code == 422
    assert set_boxes(w, w.general, "", bad).status_code == 422


def test_unknown_provider_is_a_404(w):
    from uuid import uuid4
    assert set_boxes(w, uuid4(), GEN_UW).status_code == 404


@pytest.mark.parametrize("who", ["hr_a", "amna", "uw_g"])
def test_only_holders_of_provider_privileges_can_manage_addresses(w, who):
    assert set_boxes(w, w.general, GEN_UW, who=who).status_code == 403
    assert w.client.get("/api/admin/providers", headers=w.tok(who)).status_code == 403


def test_the_scope_of_provider_management_is_respected(w):
    """Someone who may manage General only can neither change nor see Life."""
    acct = w.env.staff("gen-only", None, grants=[Grant(Permission.PROVIDER_MANAGE, targets=frozenset({w.general}))])
    h = w.env.sign_in(acct)
    assert w.client.patch(f"/api/admin/providers/{w.general}", headers=h, json={"underwriting_email": GEN_UW}).status_code == 200
    assert w.client.patch(f"/api/admin/providers/{w.life}", headers=h, json={"underwriting_email": LIFE_UW}).status_code == 403
    assert [p["code"] for p in w.client.get("/api/admin/providers", headers=h).json()] == ["igi-general"]


def test_a_partial_update_keeps_the_other_address(w):
    set_boxes(w, w.general, GEN_UW, GEN_CL)
    r = w.client.patch(f"/api/admin/providers/{w.general}", headers=w.tok("group"), json={"claims_email": "new@igi.example"})
    assert r.json()["underwriting_email"] == GEN_UW and r.json()["claims_email"] == "new@igi.example"
