"""Consent to payroll deduction, issuing a policy (number, dates, deduction schedule), correcting it afterwards,
and the employee's policy wallet."""
from __future__ import annotations

import threading
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.deduction import CONSENT_TEXT_VERSION
from tests import factories as f
from tests.env import Env
from tests.travel_form import trip_details
from tests.w4 import MOTOR, TERM, Flow

TRAVEL = {"plan": ("travel", "majestic"), "inputs": {"trip": "single", "traveller": "individual", "duration_days": 7, **trip_details()}, "frequency": "annual"}


@pytest.fixture
def w(env: Env) -> Flow:
    return Flow(env)


def lines(w: Flow, app_id: str):
    cur = w.conn.cursor()
    cur.execute("SELECT to_char(dl.period,'YYYY-MM'), dl.amount, dl.status FROM deduction_lines dl JOIN policies p ON p.id=dl.policy_id "
                "WHERE p.application_id=%s ORDER BY dl.period", (app_id,))
    return cur.fetchall()


# ================================================================ consent
@pytest.mark.parametrize("stage", ["submitted", "in_review", "approved"])
def test_the_employee_can_consent_while_the_application_is_open(w, stage):
    app_id = w.submitted("amna")
    if stage != "submitted":
        w.step(app_id, "start-review")
    if stage == "approved":
        w.step(app_id, "approve")
    r = w.consent(app_id)
    assert r.status_code == 201 and r.json()["instalments"] == 12 and r.json()["text_version"] == CONSENT_TEXT_VERSION and r.json()["consented_at"]


@pytest.mark.parametrize("kit,count", [(MOTOR, 12), ({**MOTOR, "frequency": "quarterly"}, 4), ({**MOTOR, "frequency": "half_yearly"}, 2),
                                       ({**MOTOR, "frequency": "annual"}, 1), (TERM, 12), (TRAVEL, 1)])
def test_the_number_of_instalments_follows_the_plan_and_frequency(w, kit, count):
    app_id = w.submitted("amna" if kit is not TERM else "carla", kit)
    assert w.consent(app_id, "amna" if kit is not TERM else "carla").json()["instalments"] == count
    assert w.count("SELECT instalments FROM deduction_consents WHERE application_id=%s", (app_id,)) == count


def test_consent_is_shown_on_the_application(w):
    app_id = w.submitted("amna")
    before = w.client.get(f"/api/applications/{app_id}", headers=w.tok("amna")).json()
    w.consent(app_id)
    after = w.client.get(f"/api/applications/{app_id}", headers=w.tok("amna")).json()
    assert (before["consent_given"], after["consent_given"]) == (False, True) and before["consent_text_version"] == CONSENT_TEXT_VERSION


@pytest.mark.parametrize("over", [{"accept": False}, {"accept": "true"}, {"accept": 1}, {"accept": None}, {"text_version": "old-v0"},
                                  {"text_version": ""}, {"text_version": "x" * 200}, {"extra": 1}])
def test_consent_needs_a_real_yes_to_the_current_wording(w, over):
    app_id = w.submitted("amna")
    assert w.consent(app_id, **over).status_code == 422
    assert w.count("SELECT count(*) FROM deduction_consents") == 0


def test_a_missing_field_is_refused(w):
    app_id = w.submitted("amna")
    r = w.client.post(f"/api/applications/{app_id}/consent", headers=w.idem("amna"), json={"accept": True})
    assert r.status_code == 422


def test_consent_is_idempotent_and_given_only_once(w):
    app_id = w.submitted("amna")
    h = w.idem("amna", "consent-key-001")
    body = {"accept": True, "text_version": CONSENT_TEXT_VERSION}
    first = w.client.post(f"/api/applications/{app_id}/consent", headers=h, json=body)
    again = w.client.post(f"/api/applications/{app_id}/consent", headers=h, json=body)
    assert first.status_code == again.status_code == 201 and first.json() == again.json() and again.headers["idempotent-replayed"] == "true"
    assert w.consent(app_id).status_code == 409                       # a fresh key does not give consent twice
    assert w.count("SELECT count(*) FROM deduction_consents") == 1 and w.count("SELECT count(*) FROM audit_log WHERE action='consent.given'") == 1


def test_the_same_key_for_a_different_application_is_a_conflict(w):
    a, b = w.submitted("amna"), w.submitted("amna")
    body = {"accept": True, "text_version": CONSENT_TEXT_VERSION}
    h = w.idem("amna", "consent-key-002")
    assert w.client.post(f"/api/applications/{a}/consent", headers=h, json=body).status_code == 201
    assert w.client.post(f"/api/applications/{b}/consent", headers=h, json=body).status_code == 409


def test_the_idempotency_key_is_required_for_consent(w):
    app_id = w.submitted("amna")
    r = w.client.post(f"/api/applications/{app_id}/consent", headers=w.tok("amna"), json={"accept": True, "text_version": CONSENT_TEXT_VERSION})
    assert r.status_code == 422


@pytest.mark.parametrize("end", ["rejected", "withdrawn", "issued"])
def test_consent_cannot_be_given_once_an_application_has_ended(w, end):
    if end == "issued":
        app_id, _ = w.issued("amna")
    else:
        app_id = w.submitted("amna")
        if end == "rejected":
            w.step(app_id, "start-review")
            w.step(app_id, "reject", note="No")
        else:
            w.client.post(f"/api/applications/{app_id}/withdraw", headers=w.tok("amna"))
    assert w.consent(app_id).status_code == 409


def test_nobody_can_consent_for_someone_else(w):
    app_id = w.submitted("amna")
    for who in ("carla", "bilal"):
        assert w.consent(app_id, who).status_code == 404
    assert w.count("SELECT count(*) FROM deduction_consents") == 0


def test_consent_is_audited_with_the_company_and_the_wording_version(w):
    app_id = w.submitted("amna")
    w.consent(app_id)
    assert f.one(w.conn, "SELECT company_id=%s AND details->>'text_version'=%s FROM audit_log WHERE action='consent.given'", (w.a, CONSENT_TEXT_VERSION)) is True


# ================================================================ issuing
def test_issuing_activates_the_policy_closes_the_application_and_schedules_deductions(w):
    app_id = w.approved("amna")
    w.consent(app_id)
    r = w.issue(app_id, number="POL-2026-0001")
    assert r.status_code == 201
    p = r.json()
    assert (p["status"], p["policy_number"], p["premium_net"], p["frequency"]) == ("active", "POL-2026-0001", "48000.00", "monthly")
    assert p["start_date"] == w.today.isoformat() and p["end_date"] == (w.today + timedelta(days=364)).isoformat()
    assert f.one(w.conn, "SELECT status FROM applications WHERE id=%s", (app_id,)) == "issued"
    assert f.one(w.conn, "SELECT issued_by=%s AND issued_at IS NOT NULL FROM policies WHERE application_id=%s", (w.accounts["uw_g"].id, app_id)) is True
    got = lines(w, app_id)
    first = (w.today.replace(day=1) + timedelta(days=32)).replace(day=1).strftime("%Y-%m")
    assert len(got) == 12 and got[0][0] == first and {g[1] for g in got} == {Decimal("4000.00")} and {g[2] for g in got} == {"scheduled"}
    assert sum(g[1] for g in got) == Decimal("48000.00")


def test_the_schedule_follows_a_quarterly_choice_and_keeps_odd_cents_exact(w):
    app_id = w.approved("amna", {**MOTOR, "frequency": "quarterly", "inputs": {"vehicle_value": "3200001", "tracker": True}})
    w.consent(app_id)
    w.issue(app_id)
    got = lines(w, app_id)
    assert len(got) == 4 and sum(g[1] for g in got) == Decimal(f.one(w.conn, "SELECT premium_net FROM applications WHERE id=%s", (app_id,)))
    months = [int(g[0][5:]) for g in got]
    assert all((b - a) % 12 == 3 for a, b in zip(months, months[1:], strict=False))


def test_the_life_provider_issues_life_plans(w):
    app_id = w.approved("carla", TERM)
    w.consent(app_id, "carla")
    r = w.issue(app_id, "uw_l", "LIFE-0001")
    assert r.status_code == 201 and len(lines(w, app_id)) == 12


def test_issue_needs_an_approved_application_and_consent(w):
    plain = w.submitted("amna")
    assert w.issue(plain).status_code == 409                       # not yet approved
    app_id = w.approved("amna")
    r = w.issue(app_id)
    assert r.status_code == 409 and "consent" in r.json()["detail"].lower()
    assert w.count("SELECT count(*) FROM deduction_lines") == 0 and f.one(w.conn, "SELECT status FROM policies WHERE application_id=%s", (app_id,)) == "pending_number"


def test_issuing_is_idempotent(w):
    app_id = w.approved("amna")
    w.consent(app_id)
    first = w.issue(app_id, key="issue-key-0001")
    again = w.issue(app_id, key="issue-key-0001")
    assert first.status_code == again.status_code == 201 and first.json() == again.json() and again.headers["idempotent-replayed"] == "true"
    assert w.count("SELECT count(*) FROM deduction_lines") == 12 and w.count("SELECT count(*) FROM audit_log WHERE action='policy.issued'") == 1
    assert w.issue(app_id, key="issue-key-0002").status_code == 409        # a new key cannot issue it again
    assert w.count("SELECT count(*) FROM deduction_lines") == 12
    assert w.issue(app_id, key="issue-key-0001", number="DIFFERENT-1").status_code == 409


def test_the_idempotency_key_is_required_to_issue(w):
    app_id = w.approved("amna")
    w.consent(app_id)
    body = {"policy_number": "POL-1", "start_date": w.today.isoformat(), "end_date": (w.today + timedelta(days=364)).isoformat()}
    assert w.client.post(f"/api/underwriting/applications/{app_id}/issue", headers=w.tok("uw_g"), json=body).status_code == 422


def test_a_policy_number_is_unique_within_a_provider_but_not_across_providers(w):
    first, _ = w.issued("amna", number="SHARED-001")
    other = w.approved("carla")
    w.consent(other, "carla")
    dup = w.issue(other, number="SHARED-001")
    assert dup.status_code == 409
    assert f.one(w.conn, "SELECT status FROM applications WHERE id=%s", (other,)) == "approved" and w.count("SELECT count(*) FROM deduction_lines") == 12
    life = w.approved("carla", TERM)
    w.consent(life, "carla")
    assert w.issue(life, "uw_l", "SHARED-001").status_code == 201


@pytest.mark.parametrize("over", [
    {"policy_number": ""}, {"policy_number": "ab"}, {"policy_number": "=1+1"}, {"policy_number": "has space"}, {"policy_number": "x" * 41},
    {"policy_number": "null\x00x"}, {"policy_number": 12345},
    {"start_date": "not-a-date"}, {"end_date": "2026-13-40"}, {"start_date": None}, {"extra": "field"},
])
def test_bad_policy_details_are_refused_and_nothing_changes(w, over):
    app_id = w.approved("amna")
    w.consent(app_id)
    assert w.issue(app_id, **over).status_code == 422
    assert f.one(w.conn, "SELECT status FROM applications WHERE id=%s", (app_id,)) == "approved" and w.count("SELECT count(*) FROM deduction_lines") == 0


def test_the_term_must_run_forward_and_stay_within_three_years(w):
    app_id = w.approved("amna")
    w.consent(app_id)
    assert w.issue(app_id, start_date=w.today.isoformat(), end_date=(w.today - timedelta(days=1)).isoformat()).status_code == 422
    assert w.issue(app_id, start_date=w.today.isoformat(), end_date=(w.today + timedelta(days=1200)).isoformat()).status_code == 422
    assert w.count("SELECT count(*) FROM policies WHERE status='active'") == 0


def test_an_underwriter_cannot_issue_another_providers_application(w):
    app_id = w.approved("amna")
    w.consent(app_id)
    assert w.issue(app_id, "uw_l").status_code == 404
    assert w.issue(app_id, "root").status_code == 201                    # a super admin may issue for any provider


def test_issuing_emails_the_employee_and_audits_without_the_policy_number(w):
    app_id, _ = w.issued("amna", number="POL-SECRET-1")
    to, tpl, payload = w.env.notifier.last("policy_issued")
    assert tpl == "policy_issued" and payload["policy_number"] == "POL-SECRET-1" and payload["product"].startswith("Motor")
    row = f.one(w.conn, "SELECT company_id=%s AND details::text NOT LIKE '%%POL-SECRET-1%%' FROM audit_log WHERE action='policy.issued'", (w.a,))
    assert row is True


def test_two_underwriters_issuing_at_once_make_one_policy(db_url):
    """Real database and pool: eight threads, each with its own key, issue the same approved application."""
    import os
    from datetime import date
    from urllib.parse import urlparse, urlunparse

    import psycopg2
    from alembic import command
    from alembic.config import Config

    from app.config import Settings
    from app.container import build_container
    from app.core.database import PooledDatabase
    from app.core.hasher import BcryptHasher
    from app.core.notifier import FakeNotifier
    from app.domain.access import CurrentUser
    from app.domain.errors import Conflict
    from app.domain.privileges import AccountKind, Preset, expand, preset_grants
    from app.repositories.unit_of_work import UnitOfWork
    from app.seed import seed_catalogue
    from tests.conftest import get_test_database_url, valid_env

    base, name = urlparse(get_test_database_url()), "lounge_test_issue_race"
    admin = psycopg2.connect(urlunparse(base._replace(path="/postgres")))
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {name}")
        cur.execute(f"CREATE DATABASE {name}")
    url = urlunparse(base._replace(path="/" + name))
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    db = PooledDatabase(url, 2, 12)
    try:
        container = build_container(Settings.from_env({**valid_env(), "DATABASE_URL": url}), db=db, notifier=FakeNotifier(), hasher=BcryptHasher(4))
        with UnitOfWork(db) as uow:
            seed_catalogue(lambda: UnitOfWork(db), date.today())
            company = uow.companies.create("alpha", "Alpha")
        conn = psycopg2.connect(url)
        person = f.person(conn, "Race Person")
        f.employment(conn, company, person, "1")
        emp_user = f.user(conn, "racer", "employee", person)
        general = f.one(conn, "SELECT id FROM providers WHERE code='igi-general'")
        uw_user = f.user(conn, "race-uw", "underwriter", providers=(general,))
        conn.commit()
        conn.close()
        employee = CurrentUser(id=emp_user, kind=AccountKind.EMPLOYEE, person_id=person, employment_company_ids=frozenset({company}))
        uw = CurrentUser(id=uw_user, kind=AccountKind.STAFF, grants=expand(preset_grants(Preset.UNDERWRITER, set(), {general})))
        with UnitOfWork(db) as uow:
            plan_id = [p for p in uow.catalogue.plans(only_current=True, today=date.today()) if p["code"] == "comprehensive"][0]["id"]
        created = container.applications.create(employee, key="race-apply-01", plan_id=plan_id, inputs={"vehicle_value": "1000000", "tracker": True},
                                                member_ids=[], frequency="monthly", employment_id=None)
        app_id = created.body["id"]
        container.underwriting.start_review(uw, app_id)
        container.underwriting.approve(uw, app_id)
        container.deductions.consent(employee, app_id, key="race-consent-1", text_version=CONSENT_TEXT_VERSION, client_ip=None)
        wins, losses, errors = [], [], []

        def go(i: int) -> None:
            try:
                wins.append(container.underwriting.issue(uw, app_id, key=f"race-issue-{i:02d}", policy_number=f"RACE-{i:03d}",
                                                         start_date=date.today(), end_date=date.today() + timedelta(days=364)))
            except Conflict as exc:
                losses.append(exc)
            except Exception as exc:                                                                # noqa: BLE001
                errors.append(exc)
        threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert not errors, errors
        assert len(wins) == 1 and len(losses) == 7
        check = psycopg2.connect(url)
        assert f.one(check, "SELECT count(*) FROM policies WHERE status='active'") == 1
        assert f.one(check, "SELECT count(*) FROM deduction_lines") == 12
        check.close()
    finally:
        db.close()
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s", (name,))
            cur.execute(f"DROP DATABASE IF EXISTS {name}")
        admin.close()
        assert os.environ.get("ENVIRONMENT") != "production"


# ================================================================ correcting a policy
def patch(w: Flow, policy_id, uw="uw_g", **body):
    return w.client.patch(f"/api/underwriting/policies/{policy_id}", headers=w.tok(uw), json=body)


def test_an_underwriter_can_correct_the_number_and_dates_of_an_active_policy(w):
    _, pid = w.issued("amna", number="POL-WRONG-1")
    version = f.one(w.conn, "SELECT version FROM policies WHERE id=%s", (pid,))
    r = patch(w, pid, version=version, policy_number="POL-RIGHT-1", end_date=(w.today + timedelta(days=300)).isoformat())
    assert r.status_code == 200 and r.json()["policy_number"] == "POL-RIGHT-1" and r.json()["version"] == version + 1
    assert r.json()["end_date"] == (w.today + timedelta(days=300)).isoformat()
    assert w.count("SELECT count(*) FROM audit_log WHERE action='policy.updated'") == 1


def test_a_stale_version_is_a_conflict(w):
    _, pid = w.issued("amna")
    version = f.one(w.conn, "SELECT version FROM policies WHERE id=%s", (pid,))
    assert patch(w, pid, version=version, policy_number="NEW-NUMBER-1").status_code == 200
    assert patch(w, pid, version=version, policy_number="NEW-NUMBER-2").status_code == 409
    assert f.one(w.conn, "SELECT policy_number FROM policies WHERE id=%s", (pid,)) == "NEW-NUMBER-1"


@pytest.mark.parametrize("body", [{}, {"version": "V"}, {"version": 0, "policy_number": "ABC-123"}, {"version": "1", "policy_number": "ABC-123"},
                                  {"version": "V", "policy_number": "=bad"}, {"version": "V", "start_date": "x"}, {"version": "V", "status": "cancelled"}])
def test_policy_corrections_are_validated(w, body):
    _, pid = w.issued("amna")
    if body.get("version") == "V":
        body = {**body, "version": f.one(w.conn, "SELECT version FROM policies WHERE id=%s", (pid,))}
    r = patch(w, pid, **body)
    assert r.status_code == 422


def test_a_correction_cannot_make_a_term_run_backwards_or_take_an_existing_number(w):
    _, p1 = w.issued("amna", number="TAKEN-0001")
    other = w.approved("carla")
    w.consent(other, "carla")
    p2 = w.issue(other, number="MINE-0001").json()["id"]
    v2 = f.one(w.conn, "SELECT version FROM policies WHERE id=%s", (p2,))
    assert patch(w, p2, version=v2, policy_number="TAKEN-0001").status_code == 409
    assert patch(w, p2, version=v2, end_date=(w.today - timedelta(days=5)).isoformat()).status_code == 422


def test_a_policy_waiting_for_its_number_is_issued_not_patched(w):
    app_id = w.approved("amna")
    pid = f.one(w.conn, "SELECT id FROM policies WHERE application_id=%s", (app_id,))
    assert patch(w, pid, version=1, policy_number="EARLY-0001").status_code == 409


def test_policy_corrections_respect_provider_grants_and_unknown_ids(w):
    _, pid = w.issued("amna")
    assert patch(w, pid, "uw_l", version=1, policy_number="HIJACK-001").status_code == 404
    assert patch(w, uuid4(), version=1, policy_number="NOPE-0001").status_code == 404
    assert f.one(w.conn, "SELECT policy_number FROM policies WHERE id=%s", (pid,)) == "POL-2026-0001"


# ================================================================ the wallet
def test_the_wallet_lists_only_the_employees_own_policies(w):
    w.issued("amna", number="AMNA-0001")
    carla_app = w.approved("carla")
    w.consent(carla_app, "carla")
    w.issue(carla_app, number="CARLA-001")
    mine = w.client.get("/api/policies", headers=w.tok("amna")).json()
    assert [p["policy_number"] for p in mine] == ["AMNA-0001"]
    assert [p["policy_number"] for p in w.client.get("/api/policies", headers=w.tok("carla")).json()] == ["CARLA-001"]
    assert w.client.get("/api/policies", headers=w.tok("bilal")).json() == []


def test_a_policy_card_shows_cover_dates_premium_and_renewal(w):
    w.issued("amna")
    p = w.client.get("/api/policies", headers=w.tok("amna")).json()[0]
    assert p["status"] == "active" and p["product"].startswith("Motor") and p["plan"] == "Comprehensive" and p["provider"] == "IGI General"
    assert p["premium_net"] == "48000.00" and p["frequency"] == "monthly" and p["start_date"] == w.today.isoformat()
    assert p["renewal_date"] == p["end_date"] and p["members"] == [{"relation": "self", "full_name": "Amna"}]
    for hidden in ("company_id", "issued_by", "application_id", "cnic", "version"):
        assert hidden not in p


def test_a_policy_card_lists_what_can_be_claimed_on_it(w):
    w.issued("amna")
    p = w.client.get("/api/policies", headers=w.tok("amna")).json()[0]
    assert "Accident damage" in p["claim_types"] and "Theft or snatching" in p["claim_types"]


def test_an_approved_application_already_shows_as_a_policy_waiting_for_its_number(w):
    w.approved("amna")
    p = w.client.get("/api/policies", headers=w.tok("amna")).json()
    assert len(p) == 1 and p[0]["status"] == "pending_number" and p[0]["policy_number"] is None and p[0]["start_date"] is None


def test_one_policy_shows_its_deduction_schedule_and_status(w):
    _, pid = w.issued("amna")
    d = w.client.get(f"/api/policies/{pid}", headers=w.tok("amna")).json()
    assert d["id"] == pid and len(d["deductions"]) == 12 and d["deductions"][0]["status"] == "scheduled"
    assert sorted(x["period"] for x in d["deductions"]) == [x["period"] for x in d["deductions"]]
    assert sum(Decimal(x["amount"]) for x in d["deductions"]) == Decimal("48000.00")
    assert set(d["deductions"][0]) == {"period", "amount", "status"}


def test_nobody_reads_someone_elses_policy(w):
    _, pid = w.issued("amna")
    for who in ("carla", "bilal"):
        assert w.client.get(f"/api/policies/{pid}", headers=w.tok(who)).status_code == 404
    assert w.client.get(f"/api/policies/{uuid4()}", headers=w.tok("amna")).status_code == 404


def test_hr_and_staff_have_no_wallet(w):
    for who in ("hr_a", "group", "uw_g", "root"):
        assert w.client.get("/api/policies", headers=w.tok(who)).status_code == 403


def test_a_withdrawn_pending_policy_leaves_the_wallet(w):
    app_id = w.approved("amna")
    w.client.post(f"/api/applications/{app_id}/withdraw", headers=w.tok("amna"))
    assert w.client.get("/api/policies", headers=w.tok("amna")).json() == []
