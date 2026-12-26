"""The super admin can switch the emailed sign-in code off for employees or for staff."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.domain.privileges import Preset
from tests import factories as f
from tests.env import PASSWORD, Env

URL = "/api/admin/sign-in-codes"
ON = {"employees": True, "staff": True}


@pytest.fixture
def people(env: Env):
    company = f.company(env.conn, "alpha")
    root = env.staff("root", Preset.SUPER_ADMIN)
    group = env.staff("group", Preset.GROUP_ADMIN)
    amna = env.employee("amna", company, "A-1")
    return env.sign_in(root), group, amna


def save(env: Env, who: dict[str, str], *, employees: bool, staff: bool):
    return env.client.put(URL, headers=who, json={"employees": employees, "staff": staff})


def signs_in_with_the_password_alone(env: Env, username: str) -> bool:
    env.clock.advance(minutes=2)     # clear of the wait between codes
    sent = len(env.notifier.sent)
    r = env.start_login(username)
    assert r.status_code == 200, r.text
    if "challenge_id" in r.json():
        assert "access_token" not in r.json() and len(env.notifier.sent) == sent + 1
        return False
    me = env.client.get("/api/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.status_code == 200 and me.json()["username"] == username and len(env.notifier.sent) == sent
    return True


def test_codes_are_asked_of_everyone_until_someone_says_otherwise(env, people):
    root, group, amna = people
    assert env.client.get(URL, headers=root).json() == ON
    assert not signs_in_with_the_password_alone(env, amna.username)
    assert not signs_in_with_the_password_alone(env, group.username)


@pytest.mark.parametrize(("employees", "staff"), [(False, True), (True, False), (False, False)])
def test_each_kind_of_account_is_switched_on_its_own_and_back(env, people, employees, staff):
    root, group, amna = people
    assert save(env, root, employees=employees, staff=staff).json() == {"employees": employees, "staff": staff}
    assert signs_in_with_the_password_alone(env, amna.username) is not employees
    assert signs_in_with_the_password_alone(env, group.username) is not staff
    assert save(env, root, **ON).json() == ON
    assert not signs_in_with_the_password_alone(env, amna.username)
    assert not signs_in_with_the_password_alone(env, group.username)


def test_without_codes_a_wrong_password_still_fails_and_still_locks_the_account(env, people):
    root, _, amna = people
    save(env, root, employees=False, staff=False)
    for _ in range(5):
        assert env.start_login(amna.username, "wrong-Passw0rd!").status_code == 401
    assert env.start_login(amna.username, PASSWORD).status_code == 401


def test_a_forgotten_password_still_needs_the_emailed_code(env, people):
    root, _, amna = people
    save(env, root, employees=False, staff=False)
    r = env.client.post("/api/auth/password/forgot", json={"identifier": amna.username})
    assert set(r.json()) == {"challenge_id", "message"} and env.last_code("otp_password_reset")


def test_only_the_super_admin_may_see_or_change_it(env, people):
    root, group, amna = people
    for who in (env.sign_in(group), env.sign_in(amna), {}):
        assert env.client.get(URL, headers=who).status_code in (401, 403)
        assert save(env, who, employees=False, staff=False).status_code in (401, 403)
    assert env.client.get(URL, headers=root).json() == ON


@pytest.mark.parametrize("body", [{}, {"employees": False}, {"employees": "false", "staff": True}, {**ON, "everyone": False}])
def test_a_half_or_mistyped_request_changes_nothing(env, people, body):
    root = people[0]
    assert env.client.put(URL, headers=root, json=body).status_code == 422
    assert env.client.get(URL, headers=root).json() == ON


def test_a_change_is_audited_and_saving_the_same_again_is_not(env, people):
    root = people[0]
    save(env, root, employees=False, staff=True)
    save(env, root, employees=False, staff=True)
    with env.conn.cursor() as cur:
        cur.execute("SELECT details FROM audit_log WHERE action='settings.sign_in_codes_changed'")
        assert [row[0] for row in cur.fetchall()] == [{"employee": "off"}]


def test_the_migration_gives_the_permission_to_existing_super_admins_only(env):
    super_admin = env.staff("root", Preset.SUPER_ADMIN)
    env.staff("group", Preset.GROUP_ADMIN)
    f.run(env.conn, "DELETE FROM user_privileges WHERE permission='security.manage'")
    script = (Path(__file__).parents[1] / "migrations" / "sql" / "0029_sign_in_codes.sql").read_text()
    f.run(env.conn, script[script.index("INSERT INTO user_privileges"):])
    with env.conn.cursor() as cur:
        cur.execute("SELECT user_id FROM user_privileges WHERE permission='security.manage'")
        assert [str(row[0]) for row in cur.fetchall()] == [str(super_admin.id)]
