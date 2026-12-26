"""Alembic environment. The URL comes from DATABASE_URL (or the config, for tests)."""
from __future__ import annotations

import os

from alembic import context
from sqlalchemy import create_engine, text

config = context.config


def _url() -> str:
    url = config.get_main_option("sqlalchemy.url") or os.environ.get("DATABASE_URL", "")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return url.replace("postgres://", "postgresql://", 1).replace("postgresql://", "postgresql+psycopg2://", 1)


def run_migrations_online() -> None:
    engine = create_engine(_url())
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=None)
            with context.begin_transaction():
                # A migration that changes rows must see them all, whatever the row level security policies say.
                connection.execute(text("SELECT set_config('app.access', 'all', true)"))
                context.run_migrations()
    finally:
        engine.dispose()


run_migrations_online()
