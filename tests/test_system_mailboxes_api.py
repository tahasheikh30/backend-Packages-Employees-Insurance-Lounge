"""The default underwriting and claims mailboxes and the securities contact are set by an administrator in the portal.
A saved value wins over the environment; an empty saved value switches that alert off."""
from __future__ import annotations

import pytest

from app.domain.privileges import Grant, Permission
from tests import factories as f
from tests.env import Env
from tests.w5 import JPEG, PNG, Claims

URL = "/api/admin/mailboxes"
ENV_SEC, ENV_UW, ENV_CL = "env-securities@igi.example", "env-underwriting@igi.example", "env-claims@igi.example"
NEW_SEC, NEW_UW, NEW_CL = "poc@igi.example", "uw-default@igi.example", "claims-default@igi.example"


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, SECURITIES_EMAIL=ENV_SEC, UNDERWRITING_EMAIL=ENV_UW, CLAIMS_EMAIL=ENV_CL))


def patch(w: Claims, who="root", **body):
    return w.client.patch(URL, headers=w.tok(who), json=body)


def sent(w: Claims, template: str) -> list[str]:
    return [m[0] for m in w.env.notifier.sent if m[1] == template]


def ask_for_a_securities_account(w: Claims, key: str):
    files = {"cnic_front": ("a.jpg", JPEG + b"1", "image/jpeg"), "cnic_back": ("b.jpg", JPEG + b"2", "image/jpeg"),
             "cheque_leaf": ("c.png", PNG + b"3", "image/png")}
    r = w.client.post("/api/securities-requests", headers=w.idem("amna", key), files=files)
    assert r.status_code == 201, r.text


def test_the_screen_starts_from_what_the_environment_says(w):
    r = w.client.get(URL, headers=w.tok("root"))
    assert r.status_code == 200
    assert r.json() == {"default_underwriting_email": ENV_UW, "default_claims_email": ENV_CL, "securities_email": ENV_SEC, "errors_email": ""}


def test_a_saved_securities_contact_replaces_the_environment_one(w):
    r = patch(w, securities_email=NEW_SEC)
    assert r.status_code == 200 and r.json()["securities_email"] == NEW_SEC
    assert w.client.get(URL, headers=w.tok("root")).json()["securities_email"] == NEW_SEC
    ask_for_a_securities_account(w, "mailbox-key-01")
    assert sent(w, "staff_securities_request") == [NEW_SEC]


def test_an_empty_value_switches_the_alert_off_even_when_the_environment_has_one(w):
    assert patch(w, securities_email="").status_code == 200
    assert w.client.get(URL, headers=w.tok("root")).json()["securities_email"] == ""
    ask_for_a_securities_account(w, "mailbox-key-02")
    assert sent(w, "staff_securities_request") == []


def test_fields_left_out_are_kept(w):
    assert patch(w, securities_email=NEW_SEC).status_code == 200
    got = w.client.get(URL, headers=w.tok("root")).json()
    assert got == {"default_underwriting_email": ENV_UW, "default_claims_email": ENV_CL, "securities_email": NEW_SEC, "errors_email": ""}


def test_the_default_underwriting_and_claims_mailboxes_are_used_by_providers_without_their_own(w):
    assert patch(w, default_underwriting_email=NEW_UW, default_claims_email=NEW_CL).status_code == 200
    w.submitted("amna")
    assert sent(w, "staff_new_request") == [NEW_UW]
    w.filed("amna")
    assert sent(w, "staff_claim_submitted") == [NEW_CL]


def test_a_provider_with_its_own_mailbox_still_wins_over_the_default(w):
    assert w.client.patch(f"/api/admin/providers/{w.general}", headers=w.tok("group"),
                          json={"underwriting_email": "general-own@igi.example"}).status_code == 200
    assert patch(w, default_underwriting_email=NEW_UW).status_code == 200
    w.submitted("amna")
    assert sent(w, "staff_new_request") == ["general-own@igi.example"]


@pytest.mark.parametrize("bad", ["not an address", "a@b", "x@y.z\nBcc: evil@e.com", "a@b.com, c@d.com", "x" * 250 + "@igi.example"])
def test_a_bad_address_is_refused_and_nothing_changes(w, bad):
    assert patch(w, securities_email=bad).status_code == 422
    assert w.client.get(URL, headers=w.tok("root")).json()["securities_email"] == ENV_SEC


def test_unknown_fields_are_refused(w):
    assert patch(w, smtp_host="evil.example").status_code == 422


def test_every_change_is_audited_without_the_addresses(w):
    assert patch(w, securities_email=NEW_SEC, default_claims_email="").status_code == 200
    rows = f.rows(w.conn, "SELECT details::text FROM audit_log WHERE action='settings.mailboxes_changed'")
    assert len(rows) == 1
    assert "poc@igi" not in rows[0][0] and "securities_email" in rows[0][0]


@pytest.mark.parametrize("who", ["amna", "hr_a", "uw_g", "desk"])
def test_only_administrators_may_read_or_change_them(w, who):
    assert w.client.get(URL, headers=w.tok(who)).status_code == 403
    assert patch(w, who, securities_email=NEW_SEC).status_code == 403
    assert w.client.get(URL).status_code == 401


def test_the_group_administrator_may_too_and_a_reader_may_only_read(w):
    assert patch(w, "group", securities_email=NEW_SEC).status_code == 200
    w.accounts["reader"] = w.env.staff("reader", None, grants=[Grant(Permission.INTEGRATION_READ, everything=True)])
    assert w.client.get(URL, headers=w.tok("reader")).status_code == 200
    assert patch(w, "reader", securities_email="other@igi.example").status_code == 403
