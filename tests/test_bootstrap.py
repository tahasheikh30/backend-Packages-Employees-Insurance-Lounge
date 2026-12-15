"""The first administrator of a real deployment: created from the command line, once, with a password nobody else has seen."""
from __future__ import annotations

import pytest

from app.bootstrap import ask_password, create_first_admin, main
from app.domain.errors import Conflict, ValidationFailed
from app.domain.privileges import GRANTABLE, Preset
from app.repositories.unit_of_work import UnitOfWork
from tests import factories as f
from tests.env import Account, Env

GOOD = "Tr1cky-Real-Passw0rd"


def make(env: Env, **over):
    args = {"username": "it.admin", "email": "it.admin@packages.example.org", "password": GOOD}
    args.update(over)
    return create_first_admin(lambda: UnitOfWork(env.container.db), env.container.hasher, env.clock, **args)


@pytest.fixture
def env(conn) -> Env:
    return Env(conn)


def test_creates_a_super_admin_who_can_sign_in_and_is_not_forced_to_change_the_password(env):
    uid = make(env)
    row = f.rows(env.conn, "SELECT kind, must_change_password, is_active, email FROM users WHERE id=%s", (uid,))[0]
    assert row == ("staff", False, True, "it.admin@packages.example.org")
    granted = {r[0] for r in f.rows(env.conn, "SELECT permission FROM user_privileges WHERE user_id=%s AND all_targets", (uid,))}
    assert granted == {p.value for p in GRANTABLE}
    headers = env.sign_in(Account(uid, "it.admin", GOOD))
    assert env.client.get("/api/admin/users", headers=headers).status_code == 200


def test_records_an_audit_entry_without_the_password(env):
    uid = make(env)
    rows = f.rows(env.conn, "SELECT action, details::text FROM audit_log WHERE entity_id=%s", (str(uid),))
    assert [r[0] for r in rows] == ["user.first_admin_created"]
    assert GOOD not in rows[0][1]
    assert not f.rows(env.conn, "SELECT 1 FROM notifications_outbox WHERE payload::text LIKE %s", (f"%{GOOD}%",))


def test_refuses_once_any_staff_account_exists(env):
    env.staff("someone", Preset.GROUP_ADMIN)
    with pytest.raises(Conflict):
        make(env)
    assert f.one(env.conn, "SELECT count(*) FROM users WHERE username='it.admin'") == 0


def test_refuses_a_second_time(env):
    make(env)
    with pytest.raises(Conflict):
        make(env, username="second.admin", email="second@packages.example.org")


@pytest.mark.parametrize("over", [
    {"password": "short1"}, {"password": "onlyletterslong"}, {"password": "it.admin-12345"},
    {"email": "not an address"}, {"username": "x"}, {"username": "has space"},
])
def test_rejects_weak_or_malformed_input_and_creates_nothing(env, over):
    with pytest.raises(ValidationFailed):
        make(env, **over)
    assert f.one(env.conn, "SELECT count(*) FROM users") == 0


def test_password_prompt_needs_the_same_password_twice():
    answers = iter([GOOD, GOOD])
    assert ask_password(lambda _: next(answers)) == GOOD
    mismatch = iter([GOOD, GOOD + "x"])
    with pytest.raises(ValidationFailed):
        ask_password(lambda _: next(mismatch))


def test_command_prints_no_password_and_returns_failure_when_refused(env, capsys):
    env.staff("someone", Preset.GROUP_ADMIN)
    code = main(["--username", "it.admin", "--email", "it.admin@packages.example.org"], ask=lambda _: GOOD, container=env.container)
    out = capsys.readouterr()
    assert code == 1 and GOOD not in out.out + out.err and "already" in (out.out + out.err).lower()


def test_command_succeeds_on_an_empty_system(env, capsys):
    code = main(["--username", "it.admin", "--email", "it.admin@packages.example.org"], ask=lambda _: GOOD, container=env.container)
    assert code == 0 and GOOD not in capsys.readouterr().out
    assert f.one(env.conn, "SELECT count(*) FROM users WHERE username='it.admin'") == 1


def test_command_refuses_bad_settings_before_asking_for_a_password(monkeypatch, capsys):
    from tests.conftest import valid_env
    for k, v in {**valid_env(), "ENVIRONMENT": "production", "NOTIFIER": "smtp", "SMTP_HOST": "m", "SMTP_FROM": "a@b.org"}.items():
        monkeypatch.setenv(k, v)                       # production with the public demo keys
    asked = []
    code = main(["--username", "it.admin", "--email", "it.admin@packages.example.org"], ask=lambda p: asked.append(p) or GOOD)
    assert code == 1 and not asked and "demo" in capsys.readouterr().err
