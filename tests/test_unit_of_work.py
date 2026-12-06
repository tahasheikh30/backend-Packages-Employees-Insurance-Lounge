from __future__ import annotations

import os
from urllib.parse import urlparse, urlunparse

import psycopg2
import pytest
from alembic import command
from alembic.config import Config

from app.core.database import PooledDatabase, SavepointDatabase
from app.repositories.unit_of_work import UnitOfWork
from tests import factories as f
from tests.conftest import get_test_database_url


def count_companies(conn):
    return f.one(conn, "SELECT count(*) FROM companies")


def test_a_clean_exit_commits(conn):
    db = SavepointDatabase(conn)
    with UnitOfWork(db) as uow:
        uow.companies.create("alpha", "Alpha")
    assert count_companies(conn) == 1


def test_an_exception_rolls_everything_back(conn):
    db = SavepointDatabase(conn)
    with pytest.raises(RuntimeError), UnitOfWork(db) as uow:
        uow.companies.create("alpha", "Alpha")
        uow.audit.append(actor_id=None, company_id=None, action="x")
        raise RuntimeError("boom")
    assert count_companies(conn) == 0 and f.one(conn, "SELECT count(*) FROM audit_log") == 0


def test_a_database_error_rolls_back_the_whole_unit(conn):
    db = SavepointDatabase(conn)
    with pytest.raises(psycopg2.errors.UniqueViolation), UnitOfWork(db) as uow:
        uow.companies.create("alpha", "Alpha")
        uow.companies.create("alpha", "Again")
    assert count_companies(conn) == 0
    with UnitOfWork(db) as uow:                                          # and the connection is still usable
        uow.companies.create("beta", "Beta")
    assert count_companies(conn) == 1


def test_a_savepoint_discards_only_its_own_block(conn):
    db = SavepointDatabase(conn)
    with UnitOfWork(db) as uow:
        uow.companies.create("alpha", "Alpha")
        with pytest.raises(ValueError), uow.savepoint():
            uow.companies.create("beta", "Beta")
            raise ValueError("this row was bad")
        with uow.savepoint():
            uow.companies.create("gamma", "Gamma")
    assert {r[0] for r in _all(conn, "SELECT code FROM companies")} == {"alpha", "gamma"}


def test_units_of_work_do_not_leak_state_between_uses(conn):
    db = SavepointDatabase(conn)
    uow = UnitOfWork(db)
    with uow:
        uow.companies.create("alpha", "Alpha")
    with uow:
        assert uow.companies.get(uow.companies.list(__import__("app.domain.access", fromlist=["AccessScope"]).AccessScope.everything())[0]["id"])


def _all(conn, sql):
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()


# ---------------------------------------------------------------- the real pooled database
@pytest.fixture
def pooled(db_url):
    base = urlparse(get_test_database_url())
    name = "lounge_test_pool"
    admin = psycopg2.connect(urlunparse(base._replace(path="/postgres")))
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {name}")
        cur.execute(f"CREATE DATABASE {name}")
    url = urlunparse(base._replace(path="/" + name))
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    db = PooledDatabase(url, 1, 4)
    try:
        yield db, url
    finally:
        db.close()
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s", (name,))
            cur.execute(f"DROP DATABASE IF EXISTS {name}")
        admin.close()


def test_pooled_commit_is_visible_to_other_connections(pooled):
    db, url = pooled
    with UnitOfWork(db) as uow:
        uow.companies.create("alpha", "Alpha")
    other = psycopg2.connect(url)
    try:
        assert count_companies(other) == 1
    finally:
        other.close()


def test_pooled_rollback_leaves_nothing(pooled):
    db, url = pooled
    with pytest.raises(RuntimeError), UnitOfWork(db) as uow:
        uow.companies.create("alpha", "Alpha")
        raise RuntimeError
    other = psycopg2.connect(url)
    try:
        assert count_companies(other) == 0
    finally:
        other.close()


def test_pooled_connections_are_returned_after_errors(pooled):
    db, _ = pooled
    for _ in range(12):                                                   # more cycles than the pool holds
        with pytest.raises(RuntimeError), UnitOfWork(db):
            raise RuntimeError
    with UnitOfWork(db) as uow:
        uow.companies.create("alpha", "Alpha")


def test_audit_entries_commit_or_roll_back_with_the_change(pooled):
    db, url = pooled
    with pytest.raises(RuntimeError), UnitOfWork(db) as uow:
        uow.companies.create("alpha", "Alpha")
        uow.audit.append(actor_id=None, company_id=None, action="company.created")
        raise RuntimeError
    other = psycopg2.connect(url)
    try:
        assert f.one(other, "SELECT count(*) FROM audit_log") == 0
    finally:
        other.close()
    assert os.environ.get("ENVIRONMENT") != "production"
