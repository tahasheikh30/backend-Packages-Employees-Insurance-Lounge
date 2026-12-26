"""Things that keep the application fast as data grows: the indexes list pages rely on, housekeeping of rows nobody reads
again, and an audit page whose cost does not grow with the whole history."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.domain.privileges import Preset
from tests import factories as f
from tests.conftest import as_owner
from tests.env import Env


@pytest.fixture
def env(conn) -> Env:
    return Env(conn)


# ---------------------------------------------------------------- indexes (found by timing every list page on 30,000 employees)
@pytest.mark.parametrize("name,table", [
    ("applications_queue_idx", "applications"), ("claims_queue_idx", "claims"), ("claims_employment_idx", "claims"),
    ("claims_policy_idx", "claims"), ("users_person_idx", "users"),
])
def test_list_pages_have_the_index_they_were_measured_with(conn, name, table):
    assert f.one(conn, "SELECT tablename FROM pg_indexes WHERE schemaname='public' AND indexname=%s", (name,)) == table


# ---------------------------------------------------------------- expired sign-in codes are removed
def test_old_sign_in_codes_are_deleted_when_a_new_one_is_issued(env):
    acct = env.staff("desk", Preset.GROUP_ADMIN)
    assert env.start_login("desk").status_code == 200
    old = env.clock.now() - timedelta(days=3)
    f.run(env.conn, "UPDATE otp_challenges SET created_at=%s WHERE user_id=%s", (old, acct.id))
    env.clock.advance(minutes=5)
    assert env.start_login("desk").status_code == 200
    rows = f.rows(env.conn, "SELECT created_at FROM otp_challenges WHERE user_id=%s", (acct.id,))
    assert len(rows) == 1 and rows[0][0] > old


def test_recent_sign_in_codes_are_kept(env):
    acct = env.staff("desk", Preset.GROUP_ADMIN)
    env.start_login("desk")
    env.clock.advance(minutes=5)
    env.start_login("desk")
    assert f.one(env.conn, "SELECT count(*) FROM otp_challenges WHERE user_id=%s", (acct.id,)) == 2


# ---------------------------------------------------------------- audit page: verify what is new, not the whole history every time
def spy_on_verification(env, monkeypatch) -> list[int]:
    starts: list[int] = []
    from app.repositories.audit import AuditRepository
    original = AuditRepository.verify_chain

    def spy(self, after_id: int = 0, prev_hash: str = "0" * 64):
        starts.append(after_id)
        return original(self, after_id, prev_hash)
    monkeypatch.setattr(AuditRepository, "verify_chain", spy)
    return starts


def read_audit(env, who):
    r = env.client.get("/api/admin/audit", headers=who)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_second_view_only_checks_entries_added_since_the_first(env, monkeypatch):
    root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
    starts = spy_on_verification(env, monkeypatch)
    assert read_audit(env, root)["chain_ok"] is True
    first_last = f.one(env.conn, "SELECT max(id) FROM audit_log")
    env.client.post("/api/admin/companies", headers=root, json={"code": "tri-pack", "name": "Tri-Pack"})
    assert read_audit(env, root)["chain_ok"] is True
    assert starts[0] == 0 and starts[1] >= first_last - 1 and starts[1] > 0


def test_the_whole_chain_is_rechecked_after_the_interval_so_tampering_is_still_found(env, monkeypatch):
    as_owner(env.conn)
    root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
    starts = spy_on_verification(env, monkeypatch)
    assert read_audit(env, root)["chain_ok"] is True
    f.run(env.conn, "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update")        # only a superuser could; rolled back after the test
    f.run(env.conn, "UPDATE audit_log SET action='nothing.happened' WHERE id=(SELECT min(id) FROM audit_log)")
    assert read_audit(env, root)["chain_ok"] is True           # still inside the interval: only new entries are checked
    env.clock.advance(seconds=env.settings.audit_full_verify_seconds + 1)
    out = read_audit(env, root)
    assert out["chain_ok"] is False and out["first_bad_id"] is not None and starts[-1] == 0


def test_with_the_interval_set_to_zero_every_view_checks_everything(conn, monkeypatch):
    env = Env(conn, AUDIT_FULL_VERIFY_SECONDS="0")
    root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
    starts = spy_on_verification(env, monkeypatch)
    read_audit(env, root)
    read_audit(env, root)
    assert starts == [0, 0]


def test_a_bad_chain_is_reported_on_every_view_until_fixed(env):
    as_owner(env.conn)
    root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
    f.run(env.conn, "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update")
    f.run(env.conn, "UPDATE audit_log SET action='nothing.happened' WHERE id=(SELECT min(id) FROM audit_log)")
    for _ in range(2):
        assert read_audit(env, root)["chain_ok"] is False


# ---------------------------------------------------------------- the account list does not load every employee account
def test_staff_without_the_employee_account_privilege_never_load_employee_rows(env, monkeypatch):
    from app.repositories.users import UserRepository
    env.employee("worker", f.company(env.conn, "alpha"), "1")
    group = env.sign_in(env.staff("group", Preset.GROUP_ADMIN))
    seen: list[object] = []
    original = UserRepository.list

    def spy(self, *a, **kw):
        rows = original(self, *a, **kw)
        seen.extend(r["kind"] for r in rows)
        return rows
    monkeypatch.setattr(UserRepository, "list", spy)
    out = env.client.get("/api/admin/users", headers=group).json()
    assert "employee" not in {u["kind"] for u in out} and "employee" not in seen


def test_employee_accounts_are_paged_in_the_database(env):
    co = f.company(env.conn, "alpha")
    for i in range(7):
        env.employee(f"w{i}", co, f"10{i}")
    root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
    page = lambda **p: env.client.get("/api/admin/users", headers=root, params={"kind": "employee", **p}).json()  # noqa: E731
    first, second = page(limit=3, offset=0), page(limit=3, offset=3)
    assert len(first) == 3 and len(second) == 3
    assert not {u["id"] for u in first} & {u["id"] for u in second}
    assert len({u["id"] for u in page(limit=50)}) == 7


def test_mixed_listing_keeps_newest_first_across_staff_and_employees(env):
    co = f.company(env.conn, "alpha")
    root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
    env.staff("hr-x", Preset.COMPANY_HR, companies=(co,))
    for i in range(4):
        env.employee(f"w{i}", co, f"10{i}")
    f.run(env.conn, "UPDATE users u SET created_at = now() - make_interval(mins => r.n::int) "
                    "FROM (SELECT id, row_number() OVER (ORDER BY md5(username)) n FROM users) r WHERE r.id = u.id")
    expected = [r[0] for r in f.rows(env.conn, "SELECT id::text FROM users ORDER BY created_at DESC, id")]
    allrows = env.client.get("/api/admin/users", headers=root, params={"limit": 200}).json()
    assert [u["id"] for u in allrows] == expected
    window = env.client.get("/api/admin/users", headers=root, params={"limit": 2, "offset": 1}).json()
    assert [u["id"] for u in window] == expected[1:3]
