"""Shared fixtures.

* The test database is rebuilt from the Alembic migrations once per session, so the tests always
  run against the real schema.
* Each test runs inside a transaction that is rolled back, so tests never see each other's data.
* Safety guard (as in the Attendance app): the suite refuses to run unless the database name
  contains "test", so it can never wipe a real database.
* Without a reachable PostgreSQL the DB tests are skipped locally; in CI set REQUIRE_DB=1 so a
  missing database fails the build instead.
"""
from __future__ import annotations

import base64
import os
from collections.abc import Iterator
from urllib.parse import urlparse

import psycopg2
import pytest
from alembic import command
from alembic.config import Config

from tests import factories

DEFAULT_URL = "postgresql://lounge:lounge@localhost:5433/lounge_test"


def get_test_database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_URL)
    name = urlparse(url).path.lstrip("/")
    if "test" not in name:
        pytest.exit(f"Refusing to run: database name {name!r} does not contain 'test'", returncode=2)
    return url


def valid_env() -> dict[str, str]:
    key = base64.b64encode(b"k" * 32).decode()
    key2 = base64.b64encode(b"b" * 32).decode()
    return {
        "ENVIRONMENT": "test",
        "NOTIFIER": "console",
        "BCRYPT_ROUNDS": "4",
        "DATABASE_URL": DEFAULT_URL,
        "JWT_SECRET": "j" * 48,
        "FIELD_ENCRYPTION_KEY": key,
        "BLIND_INDEX_KEY": key2,
        "CORS_ORIGINS": "https://lounge.example.org",
    }


@pytest.fixture(scope="session")
def db_url() -> str:
    url = get_test_database_url()
    try:
        c = psycopg2.connect(url, connect_timeout=3)
    except psycopg2.OperationalError as exc:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    c.autocommit = True
    with c.cursor() as cur:
        cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    c.close()
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    return url


@pytest.fixture
def conn(db_url: str) -> Iterator[psycopg2.extensions.connection]:
    c = psycopg2.connect(db_url)
    try:
        yield c
    finally:
        c.rollback()
        c.close()


@pytest.fixture
def world(conn: psycopg2.extensions.connection) -> factories.World:
    return factories.build_world(conn)


@pytest.fixture
def env(conn):
    from tests.env import Env
    return Env(conn)
