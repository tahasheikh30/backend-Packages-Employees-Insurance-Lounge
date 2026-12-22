"""Test environment for the HTTP layer: the real app and services over the real schema, with a fake
mailbox, a movable clock and a cheap password hasher. One connection, rolled back after each test."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient

from app.config import Settings
from app.container import Container, build_container
from app.core.clock import FixedClock
from app.core.database import SavepointDatabase
from app.core.hasher import BcryptHasher
from app.core.notifier import FakeNotifier
from app.domain.privileges import Preset
from app.factory import create_app
from tests import factories as f
from tests.conftest import valid_env

PASSWORD = "Sup3r-Secret-pw"


@dataclass
class Account:
    id: UUID
    username: str
    password: str = PASSWORD


class Env:
    def __init__(self, conn: Any, *, saml: Any = None, directory: Any = None, now: Any = None,
                 frontend_url: str = "https://localhost", **overrides: str) -> None:
        env = {**valid_env(), "CATALOGUE_CACHE_SECONDS": "0"}     # tests change a plan and read it straight back; the cache is tested in test_scale.py
        env.update(overrides)
        self.settings = Settings.from_env(env)
        self.conn = conn
        self.clock = FixedClock(now)
        self.notifier = FakeNotifier()
        self.container: Container = build_container(
            self.settings, db=SavepointDatabase(conn), clock=self.clock, notifier=self.notifier,
            hasher=BcryptHasher(4), saml=saml, directory=directory, frontend_url=frontend_url)
        self.app = create_app(self.settings, self.container)
        self.client = TestClient(self.app, raise_server_exceptions=False)

    # ---------------------------------------------------------------- accounts
    def staff(self, username: str, preset: Preset, *, companies: tuple[UUID, ...] = (), providers: tuple[UUID, ...] = (),
              must_change: bool = False, password: str = PASSWORD, grants=None) -> Account:
        """A staff account holding a preset's grants, or exactly `grants` when those are given."""
        uid = f.one(self.conn,
                    "INSERT INTO users (username, email, kind, password_hash, must_change_password, sessions_valid_after) "
                    "VALUES (%s,%s,'staff',%s,%s,%s) RETURNING id",
                    (username, f"{username}@example.com", self.container.hasher.hash(password),
                     must_change, self.clock.now() - timedelta(seconds=1)))
        if grants is None:
            f.give_preset(self.conn, uid, preset, companies, providers)
        else:
            f.give(self.conn, uid, grants)
        return Account(uid, username, password)

    def employee(self, username: str, company_id: UUID, employee_no: str, *, password: str = PASSWORD,
                 must_change: bool = False, age: int | None = 30) -> Account:
        pe = f.person(self.conn, username.title())
        if age is not None:
            f.run(self.conn, "UPDATE persons SET date_of_birth=%s WHERE id=%s", (self.dob_for_age(age), pe))
        f.employment(self.conn, company_id, pe, employee_no)
        uid = f.one(self.conn,
                    "INSERT INTO users (username, email, kind, password_hash, person_id, must_change_password, sessions_valid_after) "
                    "VALUES (%s,%s,'employee',%s,%s,%s,%s) RETURNING id",
                    (username, f"{username}@example.com", self.container.hasher.hash(password), pe, must_change, self.clock.now() - timedelta(seconds=1)))
        return Account(uid, username, password)

    def dob_for_age(self, years: int, extra_days: int = 100) -> date:
        """A birth date that makes someone exactly `years` old today (and not close to a birthday)."""
        today = self.clock.now().date()
        return today.replace(year=today.year - years) - timedelta(days=extra_days)

    def seed(self) -> dict[str, int]:
        from app.repositories.unit_of_work import UnitOfWork
        from app.seed import seed_catalogue
        return seed_catalogue(lambda: UnitOfWork(self.container.db), self.clock.now().date())

    def plan_id(self, product_code: str, plan_code: str) -> UUID:
        return f.one(self.conn, "SELECT pl.id FROM plans pl JOIN products pr ON pr.id=pl.product_id WHERE pr.code=%s AND pl.code=%s",
                     (product_code, plan_code))

    # ---------------------------------------------------------------- signing in
    def start_login(self, identifier: str, password: str = PASSWORD):
        return self.client.post("/api/auth/login", json={"identifier": identifier, "password": password})

    def last_code(self, template: str = "otp_login") -> str:
        return str(self.notifier.last(template)[2]["code"])

    def sign_in(self, who: Account | str, password: str | None = None) -> dict[str, str]:
        name = who.username if isinstance(who, Account) else who
        pw = password or (who.password if isinstance(who, Account) else PASSWORD)
        r = self.start_login(name, pw)
        assert r.status_code == 200, r.text
        v = self.client.post("/api/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": self.last_code()})
        assert v.status_code == 200, v.text
        return {"Authorization": f"Bearer {v.json()['access_token']}"}


def new_world(env: Env) -> dict[str, Any]:
    """Two companies with HR users, an employee each, plus a group admin, super admin and underwriter."""
    w = f.build_world(env.conn)
    return {"w": w}
