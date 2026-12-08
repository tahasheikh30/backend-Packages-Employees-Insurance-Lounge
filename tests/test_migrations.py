"""Migrations run on a scratch database: up, down, up again."""
from __future__ import annotations

from urllib.parse import urlparse, urlunparse

import psycopg2
import pytest
from alembic import command
from alembic.config import Config

from tests.conftest import get_test_database_url


@pytest.fixture
def scratch_url(db_url):
    base = urlparse(get_test_database_url())
    name = "lounge_test_migrations"
    admin = urlunparse(base._replace(path="/postgres"))
    c = psycopg2.connect(admin)
    c.autocommit = True
    with c.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {name}")
        cur.execute(f"CREATE DATABASE {name}")
    try:
        yield urlunparse(base._replace(path="/" + name))
    finally:
        with c.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s", (name,))
            cur.execute(f"DROP DATABASE IF EXISTS {name}")
        c.close()


def cfg(url):
    c = Config("alembic.ini")
    c.set_main_option("sqlalchemy.url", url)
    return c


def tables(url):
    c = psycopg2.connect(url)
    try:
        with c.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")
            return {r[0] for r in cur.fetchall()}
    finally:
        c.close()


def test_upgrade_downgrade_upgrade(scratch_url):
    command.upgrade(cfg(scratch_url), "head")
    full = tables(scratch_url)
    assert {"companies", "employments", "applications", "audit_log"} <= full
    command.downgrade(cfg(scratch_url), "base")
    assert tables(scratch_url) <= {"alembic_version"}
    command.upgrade(cfg(scratch_url), "head")
    assert tables(scratch_url) == full


def test_upgrade_is_a_no_op_when_already_at_head(scratch_url):
    command.upgrade(cfg(scratch_url), "head")
    before = tables(scratch_url)
    command.upgrade(cfg(scratch_url), "head")
    assert tables(scratch_url) == before


def test_single_migration_head():
    from alembic.script import ScriptDirectory
    assert len(ScriptDirectory.from_config(cfg("postgresql://x/y")).get_heads()) == 1


def test_audit_functions_are_removed_on_downgrade(scratch_url):
    command.upgrade(cfg(scratch_url), "head")
    command.downgrade(cfg(scratch_url), "base")
    c = psycopg2.connect(scratch_url)
    try:
        with c.cursor() as cur:
            cur.execute("SELECT count(*) FROM pg_proc WHERE proname IN ('audit_log_chain','audit_log_immutable')")
            assert cur.fetchone()[0] == 0
    finally:
        c.close()


def test_each_revision_can_be_undone_on_its_own(scratch_url):
    command.upgrade(cfg(scratch_url), "head")
    command.downgrade(cfg(scratch_url), "0002")

    def columns(table):
        c = psycopg2.connect(scratch_url)
        try:
            with c.cursor() as cur:
                cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name=%s", (table,))
                return {r[0] for r in cur.fetchall()}
        finally:
            c.close()
    assert "pricing_strategy" not in columns("products") and "premium_period" not in columns("applications")
    assert "sessions_valid_after" in columns("users")                       # revision 0002 is still in place
    command.downgrade(cfg(scratch_url), "0001")
    assert "sessions_valid_after" not in columns("users")
    command.upgrade(cfg(scratch_url), "head")
    assert "pricing_strategy" in columns("products")
