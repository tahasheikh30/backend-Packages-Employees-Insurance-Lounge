"""What keeps the service usable with thousands of people on it: slow work holds nothing others need, shared data is read once,
and an office behind one address does not share one allowance. Measurements are in docs/PERFORMANCE.md."""
from __future__ import annotations

import threading
import time

import pytest

from app.core.database import PooledDatabase
from app.core.ratelimit import SlidingWindowLimiter
from app.core.ttl_cache import CachedValue
from app.domain.privileges import Preset
from app.repositories.unit_of_work import UnitOfWork
from tests import factories as f
from tests.env import PASSWORD, Env


@pytest.fixture
def env(conn) -> Env:
    return Env(conn)


# ---------------------------------------------------------------- sign-in
def test_no_database_connection_is_held_while_a_password_is_checked(env, monkeypatch):
    env.staff("desk", Preset.GROUP_ADMIN)
    held: list[int] = []
    real = env.container.hasher.verify
    monkeypatch.setattr(env.container.hasher, "verify", lambda *a: (held.append(len(env.container.db._stack)), real(*a))[1])
    assert env.start_login("desk").status_code == 200 and held == [0]


@pytest.mark.parametrize("change", ["locked_until = now() + interval '100 years'", "is_active = false", "password_hash = 'x'"])
def test_a_right_password_does_not_count_if_the_account_changed_while_it_was_checked(env, monkeypatch, change):
    acct = env.staff("desk", Preset.GROUP_ADMIN)
    real = env.container.hasher.verify

    def verify(*a):
        f.run(env.conn, f"UPDATE users SET {change} WHERE id=%s", (acct.id,))
        return real(*a)
    monkeypatch.setattr(env.container.hasher, "verify", verify)
    assert env.start_login("desk").status_code == 401
    assert f.one(env.conn, "SELECT count(*) FROM otp_challenges") == 0


def test_five_wrong_passwords_still_lock_the_account(env):
    env.staff("desk", Preset.GROUP_ADMIN)
    for _ in range(5):
        assert env.client.post("/api/auth/login", json={"identifier": "desk", "password": "wrong"}).status_code == 401
    assert env.client.post("/api/auth/login", json={"identifier": "desk", "password": PASSWORD}).status_code == 401


# ---------------------------------------------------------------- catalogue kept in memory
def _seeded(conn, seconds: str) -> tuple[Env, dict[str, str]]:
    env = Env(conn, CATALOGUE_CACHE_SECONDS=seconds)
    env.seed()
    env.employee("amna", f.company(conn, "alpha"), "A1")
    return env, env.sign_in("amna")


def test_the_catalogue_is_read_once_for_everybody(conn, monkeypatch):
    env, h = _seeded(conn, "60")
    reads: list[int] = []
    real = env.container.catalogue.products
    monkeypatch.setattr(env.container.catalogue, "products", lambda: (reads.append(1), real())[1])
    first = env.client.get("/api/catalogue/products", headers=h)
    again = env.client.get("/api/catalogue/products", headers=h)
    assert first.status_code == 200 and first.json() and first.json() == again.json() and len(reads) == 1
    assert env.client.get("/api/catalogue/products").status_code == 401            # kept in memory, still only for people signed in


def test_a_plan_taken_off_sale_cannot_be_quoted_even_while_it_is_still_listed(conn):
    env, h = _seeded(conn, "60")
    product = next(p for p in env.client.get("/api/catalogue/products", headers=h).json() if p["code"] == "handset")
    f.run(conn, "UPDATE plans SET is_active=false WHERE id=%s", (product["plans"][0]["id"],))
    assert product in env.client.get("/api/catalogue/products", headers=h).json()
    r = env.client.post("/api/quotes", headers=h, json={"plan_id": product["plans"][0]["id"], "inputs": {}})
    assert r.status_code == 404


def test_only_one_caller_rebuilds_a_value_that_ran_out():
    built: list[int] = []

    def build() -> int:
        built.append(1)
        time.sleep(0.05)
        return 7
    cache: CachedValue[int] = CachedValue(60)
    got: list[int] = []
    threads = [threading.Thread(target=lambda: got.append(cache.get("k", build))) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert got == [7] * 20 and len(built) == 1


def test_a_value_is_rebuilt_when_it_is_old_when_the_key_changes_and_after_a_failure():
    now = [0.0]
    cache: CachedValue[str] = CachedValue(10, now=lambda: now[0])
    assert cache.get("mon", lambda: "a") == "a" and cache.get("mon", lambda: "b") == "a"
    now[0] = 10
    assert cache.get("mon", lambda: "c") == "c" and cache.get("tue", lambda: "d") == "d"
    now[0] = 20
    with pytest.raises(ZeroDivisionError):
        cache.get("tue", lambda: str(1 / 0))
    assert cache.get("tue", lambda: "e") == "e"


# ---------------------------------------------------------------- rate limits
def test_each_signed_in_person_has_their_own_allowance_behind_one_address(conn):
    env = Env(conn, RATE_LIMIT_PER_USER="10", RATE_LIMIT_PER_IP="100")
    co = f.company(conn, "alpha")
    for i in range(3):
        env.employee(f"emp{i}", co, f"A{i}")
    people = [env.sign_in(f"emp{i}") for i in range(3)]
    for h in people[1:]:
        assert [env.client.get("/api/me", headers=h).status_code for _ in range(10)] == [200] * 10
        assert env.client.get("/api/me", headers=h).status_code == 429
    assert env.client.get("/api/me", headers=people[0]).status_code == 200


def test_made_up_tokens_count_against_the_address(conn):
    env = Env(conn, RATE_LIMIT_PER_IP="10")
    codes = [env.client.get("/api/me", headers={"Authorization": f"Bearer made.up.{i}"}).status_code for i in range(12)]
    assert codes == [401] * 10 + [429] * 2


def test_a_token_does_not_lift_the_sign_in_limit(conn):
    env = Env(conn, AUTH_RATE_LIMIT_PER_IP="5")
    env.employee("amna", f.company(conn, "alpha"), "A1")
    h = env.sign_in("amna")                                                         # signing in used two of the five
    codes = [env.client.post("/api/auth/login", headers=h, json={"identifier": "x", "password": "y"}).status_code for _ in range(5)]
    assert codes[-1] == 429


def test_the_limiter_forgets_idle_callers_first_when_it_is_full(monkeypatch):
    now = [0.0]
    limiter = SlidingWindowLimiter(2, now=lambda: now[0])
    monkeypatch.setattr(SlidingWindowLimiter, "MAX_KEYS", 3)
    for k in ("old1", "old2"):
        limiter.check(k)
    now[0] = 61
    limiter.check("busy")
    limiter.check("busy")
    limiter.check("new")                                                            # the fourth caller: the two idle ones go
    assert set(limiter._hits) == {"busy", "new"} and limiter.check("busy")[0] is False


# ---------------------------------------------------------------- reading without a transaction
def test_a_reading_unit_opens_no_transaction_and_leaves_the_connection_ready_for_writes(db_url):
    db = PooledDatabase(db_url, 1, 1)
    try:
        with UnitOfWork(db).reading() as uow:
            uow.users.any_staff_exists()
            assert uow._conn.autocommit is True
        with pytest.raises(RuntimeError), UnitOfWork(db) as uow:                      # the same connection, now in a transaction
            assert uow._conn.autocommit is False
            uow.companies.create("scale-rollback", "x")
            raise RuntimeError
        with UnitOfWork(db).reading() as uow:
            assert not uow.companies._scalar("SELECT 1 FROM companies WHERE code='scale-rollback'")
    finally:
        db.close()
