from __future__ import annotations

import threading
from uuid import uuid4

import pytest

from app.domain.privileges import AccountKind, Preset
from tests import factories as f
from tests.env import Env
from tests.travel_form import trip_details
from tests.w4 import NOMINEE


class Setup:
    def __init__(self, env: Env):
        self.env = env
        env.seed()
        self.co = f.company(env.conn, "alpha")
        self.a_acct = env.employee("amna", self.co, "1", age=35)
        self.b_acct = env.employee("bilal", self.co, "2", age=35)
        self.a, self.b = env.sign_in(self.a_acct), env.sign_in(self.b_acct)
        self.a_person = f.one(env.conn, "SELECT person_id FROM users WHERE id=%s", (self.a_acct.id,))
        self.motor = env.plan_id("motor", "comprehensive")

    def body(self, plan=None, **over):
        b = {"plan_id": str(plan or self.motor), "inputs": {"vehicle_value": "3200000", "tracker": True}, "member_ids": [], "frequency": "monthly"}
        b.update(over)
        return b

    def apply(self, key="key-0000-0001", headers=None, **over):
        return self.env.client.post("/api/applications", headers={**(headers or self.a), "Idempotency-Key": key}, json=self.body(**over))

    def set_discount(self, product, pct):
        f.run(self.env.conn, "INSERT INTO product_discounts (product_id, percent, effective_from) SELECT id, %s, current_date - 1 FROM products WHERE code=%s", (pct, product))


@pytest.fixture
def s(env: Env) -> Setup:
    return Setup(env)


def count(env, sql="SELECT count(*) FROM applications"):
    return f.one(env.conn, sql)


# ================================================================ creating
def test_create_snapshots_the_price_and_members(s):
    s.set_discount("motor", 15)
    r = s.apply()
    assert r.status_code == 201
    a = r.json()
    assert (a["status"], a["premium_gross"], a["discount_percent"], a["premium_net"], a["premium_period"], a["frequency"]) == \
        ("submitted", "48000.00", "15.00", "40800.00", "year", "monthly")
    assert a["product"] == "Motor Comprehensive (Car)" and a["members"] == [{"relation": "self", "full_name": "Amna"}]
    assert a["details"]["inputs"]["vehicle_value"] == "3200000" and a["details"]["lines"][0]["label"] == "Insured value"
    row = f.one(s.env.conn, "SELECT company_id=%s AND premium_net=40800 FROM applications WHERE id=%s", (s.co, a["id"]))
    assert row is True


@pytest.mark.parametrize("field", ["full_name", "employee_no", "cnic", "email", "company_id", "person_id", "department"])
def test_an_employee_cannot_send_details_about_themselves_with_a_request(s, field):
    """Name, employee number and the rest come from the employee record, never from the request."""
    r = s.apply(**{field: "Somebody Else"})
    assert r.status_code == 422 and count(s.env) == 0


def test_the_request_is_recorded_against_the_signed_in_person_whatever_is_sent(s):
    other = f.one(s.env.conn, "SELECT id FROM employments WHERE person_id=(SELECT person_id FROM users WHERE id=%s)", (s.b_acct.id,))
    assert s.apply(employment_id=str(other)).status_code in (403, 404, 422)
    app_id = s.apply(key="key-0000-0002").json()["id"]
    owner = f.one(s.env.conn, "SELECT e.person_id FROM applications a JOIN employments e ON e.id=a.employment_id WHERE a.id=%s", (app_id,))
    assert owner == s.a_person


def test_later_rate_and_discount_changes_do_not_touch_existing_applications(s):
    app_id = s.apply().json()["id"]
    s.set_discount("motor", 50)
    f.run(s.env.conn, "UPDATE plan_rates SET amount=9 WHERE plan_id=%s", (s.motor,))
    again = s.env.client.get(f"/api/applications/{app_id}", headers=s.a).json()
    assert again["premium_gross"] == "48000.00" and again["premium_net"] == "48000.00" and again["discount_percent"] == "0.00"
    fresh = s.env.client.post("/api/quotes", headers=s.a, json={"plan_id": str(s.motor), "inputs": {"vehicle_value": "3200000", "tracker": True}}).json()
    assert fresh["gross"] != "48000.00"


def test_health_application_includes_dependents(s):
    child = f.one(s.env.conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'child','Sana Raza',%s) RETURNING id",
                  (s.a_person, s.env.dob_for_age(8)))
    r = s.apply(key="key-health-01", plan=s.env.plan_id("health-takaful", "silver"), inputs={}, member_ids=[str(child), str(child)])
    assert r.status_code == 201
    assert [m["relation"] for m in r.json()["members"]] == ["self", "child"]            # duplicates in the list collapse to one
    assert f.one(s.env.conn, "SELECT count(*) FROM application_members WHERE application_id=%s", (r.json()["id"],)) == 2


def test_audit_entry_has_the_company_and_no_personal_details(s):
    app_id = s.apply().json()["id"]
    row = f.one(s.env.conn, "SELECT company_id=%s AND entity_id=%s AND details::text NOT LIKE '%%3200000%%' FROM audit_log WHERE action='application.submitted'", (s.co, app_id))
    assert row is True


# ================================================================ idempotency
def test_a_retry_with_the_same_key_returns_the_same_application_and_creates_nothing(s):
    first = s.apply(key="retry-key-0001")
    second = s.apply(key="retry-key-0001")
    assert first.status_code == second.status_code == 201 and first.json() == second.json()
    assert second.headers.get("idempotent-replayed") == "true" and "idempotent-replayed" not in first.headers
    assert count(s.env) == 1 and count(s.env, "SELECT count(*) FROM audit_log WHERE action='application.submitted'") == 1


def test_the_same_key_with_a_different_request_is_a_conflict(s):
    s.apply(key="retry-key-0001")
    assert s.apply(key="retry-key-0001", frequency="quarterly").status_code == 409
    assert s.apply(key="retry-key-0001", inputs={"vehicle_value": "1", "tracker": True}).status_code == 409
    assert count(s.env) == 1


def test_different_keys_make_different_applications(s):
    assert s.apply(key="key-aaaa-0001").json()["id"] != s.apply(key="key-aaaa-0002").json()["id"] and count(s.env) == 2


def test_keys_are_private_to_each_user(s):
    a = s.apply(key="shared-key-01", headers=s.a)
    b = s.apply(key="shared-key-01", headers=s.b)
    assert a.status_code == b.status_code == 201 and a.json()["id"] != b.json()["id"] and count(s.env) == 2


def test_a_failed_request_does_not_burn_its_key(s):
    bad = s.apply(key="key-after-fail", inputs={"vehicle_value": "0"})
    assert bad.status_code == 422 and count(s.env, "SELECT count(*) FROM idempotency_keys") == 0
    assert s.apply(key="key-after-fail").status_code == 201


@pytest.mark.parametrize("key", [None, "", "short", "has space in it", "bad/slash/key1", "k" * 129, "emoji-key-\u2713\u2713\u2713"])
def test_the_key_header_is_required_and_checked(s, key):
    headers = dict(s.a)
    if key is not None:
        headers["Idempotency-Key"] = key
    try:
        r = s.env.client.post("/api/applications", headers=headers, json=s.body())
    except UnicodeEncodeError:
        return
    assert r.status_code == 422 and count(s.env) == 0


def test_concurrent_duplicates_create_exactly_one_application(db_url):
    """Real database, real pool, six threads sending the identical request at once."""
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
    from app.repositories.unit_of_work import UnitOfWork
    from app.seed import seed_catalogue
    from tests.conftest import get_test_database_url, valid_env

    base = urlparse(get_test_database_url())
    name = "lounge_test_concurrency"
    admin = psycopg2.connect(urlunparse(base._replace(path="/postgres")))
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {name}")
        cur.execute(f"CREATE DATABASE {name}")
    url = urlunparse(base._replace(path="/" + name))
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    db = PooledDatabase(url, 2, 10)
    try:
        container = build_container(Settings.from_env({**valid_env(), "DATABASE_URL": url}), db=db, notifier=FakeNotifier(), hasher=BcryptHasher(4))
        with UnitOfWork(db) as uow:
            seed_catalogue(lambda: UnitOfWork(db), date.today())
            company = uow.companies.create("alpha", "Alpha")
        conn = psycopg2.connect(url)
        person = f.person(conn, "Concurrent Person"); f.employment(conn, company, person, "1")
        user_id = f.user(conn, "concurrent", "employee", person)
        conn.commit(); conn.close()
        with UnitOfWork(db) as uow:
            plan_id = [p for p in uow.catalogue.plans(only_current=True, today=date.today()) if p["code"] == "cover-500k"][0]["id"]
        actor = CurrentUser(id=user_id, kind=AccountKind.EMPLOYEE, person_id=person,
                            employment_company_ids=frozenset({company}))
        results, errors = [], []

        def go():
            try:
                results.append(container.applications.create(actor, key="concurrent-key-1", plan_id=plan_id, inputs=NOMINEE, member_ids=[],
                                                              frequency="monthly", employment_id=None))
            except Exception as exc:                                                              # noqa: BLE001
                errors.append(exc)
        threads = [threading.Thread(target=go) for _ in range(6)]
        [t.start() for t in threads]; [t.join() for t in threads]
        assert not errors, errors
        assert len({r.body["id"] for r in results}) == 1 and sum(1 for r in results if not r.replayed) == 1 and len(results) == 6
        check = psycopg2.connect(url)
        assert f.one(check, "SELECT count(*) FROM applications") == 1
        check.close()
    finally:
        db.close()
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s", (name,))
            cur.execute(f"DROP DATABASE IF EXISTS {name}")
        admin.close()
        assert os.environ.get("ENVIRONMENT") != "production"


# ================================================================ rules
@pytest.mark.parametrize("plan,inputs,freq,ok", [
    ("motor/comprehensive", {"vehicle_value": "100000", "tracker": True}, "quarterly", True),
    ("motor/comprehensive", {"vehicle_value": "100000", "tracker": True}, "annual", True),
    ("handset/gold", {"device_model": "Phone", "imei": "490154203237518", "device_value": "50000"}, "monthly", True),
    ("handset/gold", {"device_model": "Phone", "imei": "490154203237518", "device_value": "50000"}, "annual", False),
    ("term-life/cover-250k", NOMINEE, "quarterly", False),
    ("term-life/cover-250k", NOMINEE, "monthly", True),
    ("travel/majestic", {"trip": "single", "traveller": "individual", "duration_days": 7, **trip_details()}, "annual", True),
    ("travel/majestic", {"trip": "single", "traveller": "individual", "duration_days": 7, **trip_details()}, "monthly", False),
])
def test_the_payroll_frequency_must_suit_the_plan_period(s, plan, inputs, freq, ok):
    product, code = plan.split("/")
    r = s.apply(key=f"freq-{product}-{freq}-01", plan=s.env.plan_id(product, code), inputs=inputs, frequency=freq)
    assert (r.status_code == 201) is ok and (ok or r.status_code == 422)


@pytest.mark.parametrize("over", [{"frequency": "weekly"}, {"frequency": ""}, {"extra": 1}, {"plan_id": "x"}, {"inputs": {"vehicle_value": "0"}}])
def test_application_input_is_validated(s, over):
    assert s.apply(**over).status_code == 422 and count(s.env) == 0


def test_a_retired_plan_cannot_be_applied_for(s):
    f.run(s.env.conn, "UPDATE plans SET is_active=false WHERE id=%s", (s.motor,))
    assert s.apply().status_code == 404 and count(s.env) == 0


def test_members_must_be_the_employees_own(s):
    b_person = f.one(s.env.conn, "SELECT person_id FROM users WHERE id=%s", (s.b_acct.id,))
    foreign = f.one(s.env.conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'child','Not Yours',%s) RETURNING id", (b_person, s.env.dob_for_age(8)))
    r = s.apply(plan=s.env.plan_id("health-takaful", "silver"), inputs={}, member_ids=[str(foreign)])
    assert r.status_code == 422 and count(s.env) == 0


def test_a_person_in_two_companies_must_say_which_one(s):
    other = f.company(s.env.conn, "beta")
    f.employment(s.env.conn, other, s.a_person, "B-1")
    assert s.apply().status_code == 422 and count(s.env) == 0
    emp_b = f.one(s.env.conn, "SELECT id FROM employments WHERE company_id=%s AND person_id=%s", (other, s.a_person))
    r = s.apply(key="key-two-comp-1", employment_id=str(emp_b))
    assert r.status_code == 201 and f.one(s.env.conn, "SELECT company_id FROM applications WHERE id=%s", (r.json()["id"],)) == other


def test_someone_elses_employment_cannot_be_used(s):
    b_emp = f.one(s.env.conn, "SELECT id FROM employments WHERE person_id=(SELECT person_id FROM users WHERE id=%s)", (s.b_acct.id,))
    assert s.apply(employment_id=str(b_emp)).status_code == 422
    assert s.apply(key="key-0000-0002", employment_id=str(uuid4())).status_code == 422
    assert count(s.env) == 0


def test_a_former_employee_cannot_apply(s):
    f.run(s.env.conn, "UPDATE employments SET status='inactive' WHERE person_id=%s", (s.a_person,))
    assert s.apply().status_code == 403


def test_staff_cannot_apply(s):
    hr = s.env.sign_in(s.env.staff("hr", Preset.COMPANY_HR, companies=(s.co,)))
    assert s.apply(headers=hr).status_code == 403


# ================================================================ reading
def test_employees_see_only_their_own_applications(s):
    mine = s.apply().json()["id"]
    theirs = s.apply(key="key-bilal-001", headers=s.b).json()["id"]
    assert [a["id"] for a in s.env.client.get("/api/applications", headers=s.a).json()] == [mine]
    assert s.env.client.get(f"/api/applications/{mine}", headers=s.a).status_code == 200
    assert s.env.client.get(f"/api/applications/{theirs}", headers=s.a).status_code == 404         # not 403: no hint it exists
    assert s.env.client.post(f"/api/applications/{theirs}/withdraw", headers=s.a).status_code == 404
    assert f.one(s.env.conn, "SELECT status FROM applications WHERE id=%s", (theirs,)) == "submitted"


def test_list_pagination_order_and_bounds(s):
    ids = [s.apply(key=f"key-page-{i:04d}").json()["id"] for i in range(3)]
    page = s.env.client.get("/api/applications", headers=s.a, params={"limit": 2}).json()
    assert len(page) == 2
    assert len(s.env.client.get("/api/applications", headers=s.a, params={"limit": 2, "offset": 2}).json()) == 1
    assert {a["id"] for a in s.env.client.get("/api/applications", headers=s.a).json()} == set(ids)
    for bad in ({"limit": 0}, {"limit": 201}, {"offset": -1}):
        assert s.env.client.get("/api/applications", headers=s.a, params=bad).status_code == 422


def test_unknown_and_malformed_ids(s):
    assert s.env.client.get(f"/api/applications/{uuid4()}", headers=s.a).status_code == 404
    assert s.env.client.get("/api/applications/not-a-uuid", headers=s.a).status_code == 422


def test_hr_cannot_see_applications_at_all(s):
    s.apply()
    hr = s.env.sign_in(s.env.staff("hr", Preset.COMPANY_HR, companies=(s.co,)))
    assert s.env.client.get("/api/applications", headers=hr).status_code == 403


# ================================================================ withdraw
def test_withdraw_a_submitted_application(s):
    app_id = s.apply().json()["id"]
    r = s.env.client.post(f"/api/applications/{app_id}/withdraw", headers=s.a)
    assert r.status_code == 200 and r.json()["status"] == "withdrawn" and r.json()["version"] == 2
    assert count(s.env, "SELECT count(*) FROM audit_log WHERE action='application.withdrawn'") == 1


def test_withdrawing_twice_is_a_conflict(s):
    app_id = s.apply().json()["id"]
    s.env.client.post(f"/api/applications/{app_id}/withdraw", headers=s.a)
    assert s.env.client.post(f"/api/applications/{app_id}/withdraw", headers=s.a).status_code == 409


@pytest.mark.parametrize("status,ok", [("submitted", True), ("in_review", True), ("info_requested", True), ("approved", True),
                                       ("rejected", False), ("withdrawn", False), ("issued", False)])
def test_withdraw_follows_the_lifecycle(s, status, ok):
    app_id = s.apply().json()["id"]
    f.run(s.env.conn, "UPDATE applications SET status=%s WHERE id=%s", (status, app_id))
    r = s.env.client.post(f"/api/applications/{app_id}/withdraw", headers=s.a)
    assert (r.status_code == 200) is ok and (ok or r.status_code == 409)
    assert f.one(s.env.conn, "SELECT status FROM applications WHERE id=%s", (app_id,)) == ("withdrawn" if ok else status)


def test_consent_given_on_the_form_is_saved_with_the_request(s):
    version = s.env.client.post("/api/quotes", headers=s.a, json={
        "plan_id": str(s.motor), "inputs": {"vehicle_value": "3200000", "tracker": True}, "member_ids": []}).json()["consent_text_version"]
    r = s.apply(key="key-consent-01", consent_text_version=version)
    assert r.status_code == 201 and r.json()["consent_given"] is True
    replay = s.apply(key="key-consent-01", consent_text_version=version)
    assert replay.status_code == 201 and replay.json()["id"] == r.json()["id"]


def test_outdated_consent_wording_saves_nothing(s):
    r = s.apply(key="key-consent-02", consent_text_version="1999-01-v0")
    assert r.status_code == 422 and "wording has changed" in r.json()["detail"]
    assert s.env.client.get("/api/applications", headers=s.a).json() == []
