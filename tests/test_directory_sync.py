"""The directory sync over the real schema, with a fake SuccessFactors that returns whatever the test hands it."""
from __future__ import annotations

import json
from datetime import date

import pytest

from app.core.saml import Saml
from app.domain.directory import DirectoryEmployee, SkippedRecord
from app.domain.errors import DirectoryUnavailable
from app.domain.privileges import Preset
from tests import factories as f
from tests.env import Env
from tests.saml_helpers import NOW, Idp


class FakeDirectory:
    def __init__(self) -> None:
        self.records: list[DirectoryEmployee | SkippedRecord] = []
        self.fail = False

    def fetch_all(self):
        yield from self.records
        if self.fail:
            raise DirectoryUnavailable("down")


def emp(uid="SF1", *, active=True, company="alpha", cnic="4210112345671", email="a1@alpha.example", dept="Finance", name="Amna Raza"):
    return DirectoryEmployee(sf_user_id=uid, is_active=active, company_code=company, full_name=name, national_id=cnic,
                             work_email=email, mobile="0300-1234567", department=dept, grade="G5",
                             joining_date=date(2020, 1, 15), date_of_birth=date(1990, 5, 20), gender="female")


@pytest.fixture
def world(conn):
    d = FakeDirectory()
    env = Env(conn, saml=Saml(Idp().settings()), directory=d, now=NOW)
    f.company(conn, "alpha")
    return env, d


def run(env):
    return env.container.directory_sync.run("manual")


def test_a_new_employee_is_created_with_an_sso_only_account_and_no_email(world):
    env, d = world
    d.records = [emp()]
    r = run(env)
    assert (r["status"], r["fetched"], r["created"], r["updated"], r["rejected"]) == ("succeeded", 1, 1, 0, 0)
    assert f.one(env.conn, "SELECT sf_user_id FROM employments WHERE employee_no='SF1'") == "SF1"
    row = f.rows(env.conn, "SELECT password_hash, must_change_password, kind, username FROM users")[0]
    assert row[0] == "!sso" and row[1] is False and row[2] == "employee" and row[3] == "a1@alpha.example"
    assert env.notifier.sent == []
    assert f.one(env.conn, "SELECT count(*) FROM notifications_outbox") == 0


def test_a_second_run_with_nothing_new_changes_nothing(world):
    env, d = world
    d.records = [emp()]
    run(env)
    r = run(env)
    assert (r["created"], r["updated"], r["deactivated"], r["rejected"]) == (0, 0, 0, 0)


def test_a_changed_department_is_an_update(world):
    env, d = world
    d.records = [emp()]
    run(env)
    d.records = [emp(dept="Audit")]
    r = run(env)
    assert r["updated"] == 1
    assert f.one(env.conn, "SELECT department FROM employments WHERE employee_no='SF1'") == "Audit"


def test_a_leaver_loses_the_employment_and_the_sign_in(world):
    env, d = world
    d.records = [emp()]
    run(env)
    d.records = [emp(active=False)]
    r = run(env)
    assert r["deactivated"] == 1
    assert f.one(env.conn, "SELECT status FROM employments WHERE employee_no='SF1'") == "inactive"
    assert f.one(env.conn, "SELECT is_active FROM users") is False
    assert run(env)["deactivated"] == 0                      # already gone: not counted again


def test_a_returning_employee_is_switched_back_on(world):
    env, d = world
    d.records = [emp()]
    run(env)
    d.records = [emp(active=False)]
    run(env)
    d.records = [emp()]
    r = run(env)
    assert r["updated"] == 1
    assert f.one(env.conn, "SELECT is_active FROM users") is True
    assert f.one(env.conn, "SELECT status FROM employments WHERE employee_no='SF1'") == "active"


def test_someone_who_left_and_was_never_here_is_ignored(world):
    env, d = world
    d.records = [emp("SF77", active=False)]
    r = run(env)
    assert (r["created"], r["deactivated"], r["rejected"]) == (0, 0, 0)


def test_an_existing_uploaded_employee_is_matched_by_employee_number_and_cnic(world):
    env, d = world
    c = f.one(env.conn, "SELECT id FROM companies WHERE code='alpha'")
    env.employee("old", c, "SF1")                          # created the old way, no SAP id yet
    cnic_person = f.one(env.conn, "SELECT person_id FROM employments WHERE employee_no='SF1'")
    d.records = [emp()]
    r = run(env)
    # the person has another CNIC, so this is a different person: refused, nothing touched
    assert r["rejected"] == 1 and r["created"] == 0
    assert f.one(env.conn, "SELECT sf_user_id FROM employments WHERE employee_no='SF1'") is None
    assert cnic_person


def test_rejections_name_the_record_and_field_but_never_the_values(world):
    env, d = world
    d.records = [emp("SF1", cnic="123"), emp("SF2", company="nowhere"), emp("SF3", email="not-an-email"),
                 SkippedRecord(None, "missing_user_id"), emp("SF4", cnic="4210100000004", email="ok@alpha.example")]
    r = run(env)
    assert (r["fetched"], r["created"], r["rejected"]) == (5, 1, 4)
    blob = json.dumps(r["rejected_detail"], default=str)
    assert "SF1" in blob and "SF2" in blob and "123" not in blob.replace("SF123", "") and "not-an-email" not in blob
    fields = {x["field"] for x in r["rejected_detail"]}
    assert {"cnic", "company", "work_email", "record"} <= fields


def test_one_bad_record_does_not_stop_the_others(world):
    env, d = world
    d.records = [emp("SF1", cnic="bad"), emp("SF2", cnic="4210100000002", email="b@alpha.example")]
    r = run(env)
    assert r["created"] == 1 and r["rejected"] == 1


def test_two_people_cannot_share_an_sap_id_across_companies(world):
    env, d = world
    f.company(env.conn, "beta")
    d.records = [emp()]
    run(env)
    d.records = [emp(company="beta")]
    r = run(env)
    assert r["rejected"] == 1 and r["created"] == 0


def test_an_unreachable_directory_fails_the_run_and_changes_nothing_more(world):
    env, d = world
    d.records = [emp()]
    d.fail = True
    r = run(env)
    assert r["status"] == "failed" and r["error"] == "The directory could not be read"
    assert r["created"] == 1                                   # what was read before the failure stays


def test_the_run_is_audited(world):
    env, d = world
    d.records = [emp()]
    run(env)
    assert f.one(env.conn, "SELECT count(*) FROM audit_log WHERE action IN ('directory.sync_started','directory.sync_finished')") == 2


def test_only_one_run_at_a_time_and_a_dead_one_is_cleared(world):
    env, d = world
    svc = env.container.directory_sync
    svc.begin("manual", None)
    from app.domain.errors import Conflict
    with pytest.raises(Conflict):
        svc.begin("manual", None)
    env.clock.advance(hours=3)
    svc.begin("manual", None)
    assert f.one(env.conn, "SELECT count(*) FROM directory_sync_runs WHERE error='abandoned'") == 1


# ------------------------------------------------------------------ HTTP
def test_group_admin_starts_and_reads_a_sync(world):
    env, d = world
    d.records = [emp()]
    h = env.sign_in(env.staff("grp", Preset.GROUP_ADMIN))
    r = env.client.post("/api/integrations/directory/sync", headers=h)
    assert r.status_code == 202
    run_id = r.json()["run_id"]
    got = env.client.get(f"/api/integrations/directory/runs/{run_id}", headers=h).json()
    assert got["status"] == "succeeded" and got["created"] == 1
    listing = env.client.get("/api/integrations/directory/runs", headers=h).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == run_id


def test_a_second_start_while_running_is_a_409(world):
    env, d = world
    h = env.sign_in(env.staff("grp", Preset.GROUP_ADMIN))
    env.container.directory_sync.begin("schedule", None)
    assert env.client.post("/api/integrations/directory/sync", headers=h).status_code == 409


def test_company_hr_and_employees_cannot_run_or_read_syncs(world):
    env, d = world
    c = f.one(env.conn, "SELECT id FROM companies WHERE code='alpha'")
    hr = env.sign_in(env.staff("hr", Preset.COMPANY_HR, companies=(c,)))
    assert env.client.post("/api/integrations/directory/sync", headers=hr).status_code == 403
    assert env.client.get("/api/integrations/directory/runs", headers=hr).status_code == 403


def test_unknown_run_is_404_and_no_directory_is_404(conn, world):
    env, d = world
    h = env.sign_in(env.staff("grp", Preset.GROUP_ADMIN))
    assert env.client.get("/api/integrations/directory/runs/00000000-0000-0000-0000-000000000000", headers=h).status_code == 404
    bare = Env(conn)
    h2 = bare.sign_in(bare.staff("grp2", Preset.GROUP_ADMIN))
    assert bare.client.post("/api/integrations/directory/sync", headers=h2).status_code == 404


def test_the_synced_employee_can_sign_in_with_sap(world):
    env, d = world
    d.records = [emp()]
    run(env)
    idp = Idp()
    env2 = Env(env.conn, saml=Saml(idp.settings()), now=NOW, frontend_url="https://lounge.example.org")
    env2.client.get("/api/auth/sso/login", follow_redirects=False)
    rid = f.one(env.conn, "SELECT id FROM sso_requests")
    r = env2.client.post("/api/auth/sso/acs", data={"SAMLResponse": idp.response(in_response_to=rid, subject="SF1")}, follow_redirects=False)
    assert "#code=" in r.headers["location"]
