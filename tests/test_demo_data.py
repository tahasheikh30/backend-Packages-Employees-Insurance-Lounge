"""The demo loader is for laptops: it must be safe to run twice and must never touch a database holding real people."""
from __future__ import annotations

import base64

import pytest

from app.core.hasher import BcryptHasher
from demo import demo_data
from tests import factories as f
from tests.conftest import valid_env

HASHER = BcryptHasher(4)


@pytest.fixture
def conn(conn):
    f.provider(conn, "igi-general")
    f.provider(conn, "igi-life", "life")
    return conn


def counts(conn):
    return [f.one(conn, f"SELECT count(*) FROM {t}") for t in ("companies", "persons", "employments", "users", "user_privileges", "payroll_export_formats")]


def test_loads_the_sample_people_and_accounts(conn):
    demo_data.load(conn, HASHER)
    names = {r[0] for r in f.rows(conn, "SELECT username FROM users")}
    assert {"taha", "bilal", "root", "sec.desk", "uw.general", "hr.both"} <= names
    assert f.one(conn, "SELECT count(*) FROM companies") == 2


def test_running_twice_changes_nothing(conn):
    demo_data.load(conn, HASHER)
    first = counts(conn)
    demo_data.load(conn, HASHER)
    assert counts(conn) == first


def test_a_second_run_adds_what_an_older_run_was_missing(conn):
    demo_data.load(conn, HASHER)
    f.run(conn, "DELETE FROM users WHERE username='sec.desk'")
    demo_data.load(conn, HASHER)
    assert f.one(conn, "SELECT count(*) FROM users WHERE username='sec.desk'") == 1
    uid = f.one(conn, "SELECT id FROM users WHERE username='sec.desk'")
    assert f.one(conn, "SELECT count(*) FROM user_privileges WHERE user_id=%s", (uid,)) > 0


def test_does_not_reset_a_password_someone_changed(conn):
    demo_data.load(conn, HASHER)
    f.run(conn, "UPDATE users SET password_hash='changed' WHERE username='root'")
    demo_data.load(conn, HASHER)
    assert f.one(conn, "SELECT password_hash FROM users WHERE username='root'") == "changed"


@pytest.mark.parametrize("sql", [
    "INSERT INTO users (username,email,kind,password_hash) VALUES ('real.admin','real@packages.example.org','staff','x')",
    "INSERT INTO companies (code,name) VALUES ('real-co','Real Co')",
])
def test_refuses_a_database_that_holds_anything_else(conn, sql):
    f.run(conn, sql)
    before = counts(conn)
    with pytest.raises(demo_data.NotADemoDatabase):
        demo_data.load(conn, HASHER)
    assert counts(conn) == before


def test_says_so_when_the_catalogue_is_missing(conn):
    f.run(conn, "DELETE FROM providers")
    with pytest.raises(demo_data.NotADemoDatabase, match="seed"):
        demo_data.load(conn, HASHER)


def test_only_runs_with_the_public_demo_settings():
    ok = {**valid_env(), "ENVIRONMENT": "development"}
    demo_data.ensure_demo_environment(ok)
    for bad in ({**ok, "ENVIRONMENT": "production"}, {**ok, "FIELD_ENCRYPTION_KEY": base64.b64encode(b"r" * 32).decode()},
                {**ok, "BLIND_INDEX_KEY": base64.b64encode(b"s" * 32).decode()}):
        with pytest.raises(SystemExit):
            demo_data.ensure_demo_environment(bad)


def test_the_sample_employees_have_family_to_buy_for_and_it_is_added_once(conn):
    demo_data.load(conn, HASHER)
    demo_data.load(conn, HASHER)
    assert f.one(conn, "SELECT count(*) FROM dependents d JOIN users u ON u.person_id=d.person_id WHERE u.username='taha'") == 2
    assert f.one(conn, "SELECT count(*) FROM dependents d JOIN users u ON u.person_id=d.person_id WHERE u.username='bilal'") == 2
    f.run(conn, "DELETE FROM dependents")           # an older demo database with no family gets it on the next run
    demo_data.load(conn, HASHER)
    assert f.one(conn, "SELECT count(*) FROM dependents") == 4
    assert f.one(conn, "SELECT count(*) FROM dependents WHERE id_number_enc IS NULL") == 0     # the insurer needs it for a family purchase


def test_a_family_removed_in_the_app_comes_back_on_the_next_run(conn):
    demo_data.load(conn, HASHER)
    active = "SELECT count(*) FROM dependents d JOIN users u ON u.person_id=d.person_id WHERE u.username='taha' AND d.is_active"
    f.run(conn, "UPDATE dependents SET is_active=false")
    demo_data.load(conn, HASHER)
    assert f.one(conn, active) == 2
    assert f.one(conn, "SELECT count(*) FROM dependents") == 4  # the same people, not copies


def test_sample_people_get_fixed_cnics_so_a_new_one_never_collides_with_an_older_sample(conn):
    """The factory's CNIC counter restarts on every run, so taha, added to a database that already held amna, collided with her."""
    f.person(conn, "Amna Khan", cnic="42101-1000001-1")                  # what the old sample employee got
    f.person(conn, "Bilal Khan", cnic="42101-1000002-1")
    demo_data.load(conn, HASHER)
    taha = f.one(conn, "SELECT p.cnic_bidx FROM persons p JOIN users u ON u.person_id=p.id WHERE u.username='taha'")
    assert bytes(taha) == f._bidx.compute("42101-9001001-1")


def test_an_older_demo_database_gets_amna_renamed_to_taha_in_place(conn):
    """Adding taha beside amna collided on employee number E1001 and on CNIC; the old person is renamed instead."""
    demo_data.load(conn, HASHER)
    f.run(conn, "UPDATE users SET username='amna', email='amna@example.com' WHERE username='taha'")
    f.run(conn, "UPDATE persons SET full_name='Amna Khan' WHERE id=(SELECT person_id FROM users WHERE username='amna')")
    pe = f.one(conn, "SELECT person_id FROM users WHERE username='amna'")
    f.run(conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'child','Zain Khan','2016-08-02')", (pe,))
    demo_data.load(conn, HASHER)
    assert f.one(conn, "SELECT count(*) FROM users WHERE username='amna'") == 0
    assert f.one(conn, "SELECT person_id FROM users WHERE username='taha'") == pe                   # same person, not a second one
    assert f.one(conn, "SELECT full_name FROM persons WHERE id=%s", (pe,)) == "Taha Khan"
    assert f.one(conn, "SELECT count(*) FROM dependents WHERE person_id=%s AND full_name='Zain Khan'", (pe,)) == 0
    assert f.one(conn, "SELECT count(*) FROM dependents WHERE person_id=%s", (pe,)) == 2


def test_a_year_of_activity_is_added_once_and_makes_sense(conn):
    """The sample history feeds the staff dashboard, so it has to hold every kind of policy, and never one from the future."""
    f.product(conn, f.one(conn, "SELECT id FROM providers WHERE code='igi-general'"), "motor")
    f.plan(conn, f.one(conn, "SELECT id FROM products"), "comprehensive")
    demo_data.load(conn, HASHER)
    policies = f.one(conn, "SELECT count(*) FROM policies")
    assert policies > 40
    assert {r[0] for r in f.rows(conn, "SELECT DISTINCT status FROM policies")} >= {"active", "expired", "cancelled"}
    assert f.one(conn, "SELECT count(*) FROM policies WHERE issued_at > now()") == 0
    assert f.one(conn, "SELECT count(*) FROM deduction_lines WHERE status='deducted' AND period > now()") == 0
    demo_data.load(conn, HASHER)
    assert f.one(conn, "SELECT count(*) FROM policies") == policies
