from datetime import timedelta

import pytest

from app.core.schema_version import expected_revision
from app.domain.health import MAINTENANCE, PAYROLL, State, database_check, job_check
from app.domain.privileges import Preset
from tests import factories as f


def _states(env, who) -> dict[str, str]:
    r = env.client.get("/api/admin/health", headers=who)
    assert r.status_code == 200, r.text
    return {c["key"]: c["state"] for c in r.json()["checks"]}


def test_ready_needs_every_database_change_the_code_ships_with(env):
    assert env.client.get("/api/ready").json() == {"status": "ok"}
    f.run(env.conn, "UPDATE alembic_version SET version_num='0001'")
    r = env.client.get("/api/ready")
    assert r.status_code == 503 and r.json() == {"status": "unavailable"}
    assert env.client.get("/api/health").status_code == 200


def test_a_newer_database_is_fine_while_a_release_rolls_out():
    assert database_check("9999", expected_revision()).state is State.OK


def test_a_job_is_late_only_after_its_allowance(env):
    now = env.clock.now()
    assert job_check(PAYROLL, now - timedelta(minutes=40), None, now).state is State.OK
    assert job_check(PAYROLL, now - timedelta(minutes=50), None, now).state is State.FAILING
    assert job_check(MAINTENANCE, None, None, now).state is State.WARNING


def test_the_page_shows_jobs_and_email_and_only_super_admins_see_it(env):
    root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
    assert _states(env, root)["send_payroll"] == "warning"
    assert env.container.health.run_job(PAYROLL, lambda: 3) == 3
    assert _states(env, root)["send_payroll"] == "ok"

    env.clock.advance(minutes=1)

    def crash() -> None:
        raise KeyError("x")

    with pytest.raises(KeyError):
        env.container.health.run_job(PAYROLL, crash)
    states = _states(env, root)
    assert states["send_payroll"] == "failing" and states["errors"] == "warning" and states["database"] == "ok"

    f.run(env.conn, "INSERT INTO notifications_outbox (recipient, template, available_at) VALUES ('a@b.com','welcome',%s)",
          (env.clock.now() - timedelta(hours=1),))
    assert _states(env, root)["email"] == "failing"

    group = env.sign_in(env.staff("group", Preset.GROUP_ADMIN))
    assert env.client.get("/api/admin/health", headers=group).status_code == 403
    assert env.client.get("/api/admin/health").status_code == 401
