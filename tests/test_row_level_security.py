"""The database's own guard: whatever a query forgets to filter, a caller only ever gets their own rows."""
from __future__ import annotations

from uuid import uuid4

import pytest

from app.container import build_container
from app.core.database import PooledDatabase, bypasses_row_security
from app.domain.access import CurrentUser
from app.domain.privileges import AccountKind, Grant, Permission, Preset, preset_grants
from app.domain.row_access import RowAccess, bind, current, unrestricted
from app.repositories.row_access import apply_row_access
from app.repositories.unit_of_work import UnitOfWork
from tests import factories as f
from tests.conftest import APP_ROLE, as_owner

PROTECTED = {
    "application_documents", "application_members", "applications", "claim_documents", "claims", "deduction_consents",
    "deduction_lines", "dependents", "employee_upload_batches", "employments", "payroll_exports", "payroll_sends", "persons",
    "policies", "policy_reminders", "securities_documents", "securities_requests",
}


def visible(conn, access: RowAccess | None, table: str) -> int:
    """How many rows of `table` an unfiltered query returns under this access (None: nothing set at all)."""
    f.run(conn, "SELECT set_config('app.access','',true), set_config('app.person_id','',true), set_config('app.company_ids','',true)")
    if access is not None:
        apply_row_access(conn, access)
    return f.one(conn, f"SELECT count(*) FROM {table}")  # noqa: S608  (test table names)


def test_every_table_with_employee_data_has_forced_row_security(conn):
    forced = f.rows(conn, "SELECT relname FROM pg_class WHERE relrowsecurity AND relforcerowsecurity")
    assert {r[0] for r in forced} == PROTECTED


@pytest.mark.parametrize("table", ["persons", "employments", "applications", "policies"])
def test_a_connection_that_has_not_said_who_it_is_sees_nothing(conn, world, table):
    assert visible(conn, RowAccess(everything=True), table) > 0
    assert visible(conn, None, table) == 0


def test_an_employee_sees_only_their_own_rows(conn, world):
    mine = f.one(conn, "SELECT person_id FROM employments ORDER BY id LIMIT 1")
    total = visible(conn, RowAccess(everything=True), "persons")
    assert total > 1
    for table in ("persons", "employments"):
        assert visible(conn, RowAccess(person_id=mine), table) >= 1
    assert visible(conn, RowAccess(person_id=mine), "persons") == 1
    assert visible(conn, RowAccess(person_id=uuid4()), "applications") == 0


def test_company_staff_see_their_company_and_cannot_write_into_another(conn, world):
    first, second = [r[0] for r in f.rows(conn, "SELECT DISTINCT company_id FROM employments ORDER BY 1 LIMIT 2")]
    access = RowAccess(company_ids=frozenset({first}))
    apply_row_access(conn, access)
    assert {r[0] for r in f.rows(conn, "SELECT DISTINCT company_id FROM employments")} == {first}
    with conn.cursor() as cur:
        cur.execute("UPDATE employments SET status = status WHERE company_id = %s", (second,))
        assert cur.rowcount == 0
    assert visible(conn, access, "claims") == 0                       # HR never reads claims


def _staff(*grants: Grant) -> CurrentUser:
    return CurrentUser(id=uuid4(), kind=AccountKind.STAFF, grants={g.permission: g for g in grants})


def test_who_is_limited_to_what():
    company, provider, person = uuid4(), uuid4(), uuid4()
    hr = _staff(*preset_grants(Preset.COMPANY_HR, company_ids={company}))
    assert RowAccess.for_user(hr) == RowAccess(company_ids=frozenset({company}))
    for preset, scope in ((Preset.UNDERWRITER, {"provider_ids": {provider}}), (Preset.GROUP_ADMIN, {}),
                          (Preset.SECURITIES_DESK, {}), (Preset.SUPER_ADMIN, {})):
        assert RowAccess.for_user(_staff(*preset_grants(preset, **scope))).everything, preset
    assert RowAccess.for_user(_staff(Grant(Permission.EMPLOYMENT_READ, targets=frozenset({company})),
                                     Grant(Permission.USER_READ, everything=True))).everything
    employee = CurrentUser(id=uuid4(), kind=AccountKind.EMPLOYEE, person_id=person)
    assert RowAccess.for_user(employee) == RowAccess(person_id=person)
    assert RowAccess.for_user(CurrentUser(id=uuid4(), kind=AccountKind.EMPLOYEE, is_active=False)) == RowAccess()


def test_a_signed_in_request_reaches_the_database_as_its_caller(env, monkeypatch):
    company = f.company(env.conn, "acme")
    account = env.employee("taha", company, "E1")
    token = env.sign_in(account)
    seen: list[RowAccess] = []
    monkeypatch.setattr("app.repositories.unit_of_work.apply_row_access",
                        lambda conn, access: (seen.append(access), apply_row_access(conn, access)))
    person = f.one(env.conn, "SELECT person_id FROM users WHERE id=%s", (account.id,))
    assert env.client.get("/api/dependents", headers=token).status_code == 200
    assert seen[-1] == RowAccess(person_id=person)
    seen.clear()
    assert env.client.get("/api/me", headers=token).status_code == 200
    assert seen[-1] == RowAccess(person_id=person)
    assert current().everything                                       # nothing is left narrowed afterwards


def test_a_job_can_step_outside_a_callers_limits_and_back():
    mine = RowAccess(person_id=uuid4())
    bind(mine)
    with unrestricted():
        assert current().everything
    assert current() == mine
    bind(RowAccess(everything=True))


def test_a_pooled_connection_forgets_the_last_caller(db_url):
    db = PooledDatabase(db_url, 1, 1)
    try:
        with UnitOfWork(db) as uow:
            assert uow.users._scalar("SELECT current_setting('app.access')") == "all"
        conn = db.acquire()
        assert not f.one(conn, "SELECT COALESCE(current_setting('app.access', true), '')")
        db.release(conn)
    finally:
        db.close()


def test_production_refuses_a_database_login_that_skips_the_policies(env, conn):
    db = env.container.db
    assert bypasses_row_security(db) is False                          # the tests run as an ordinary role
    as_owner(conn)                                                     # the local and CI owner is a superuser
    assert bypasses_row_security(db) is True
    with pytest.raises(Exception, match="row level security"):
        build_container(env.settings.__class__(**{**env.settings.__dict__, "environment": "production"}), db=db)
    f.run(conn, f"SET ROLE {APP_ROLE}")
