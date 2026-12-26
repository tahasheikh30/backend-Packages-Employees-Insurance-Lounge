"""The database a script may write to: only one whose name says it is for tests."""
from __future__ import annotations

import os
import sys
from urllib.parse import urlparse

import psycopg2

from app.config import Settings
from app.container import Container, build_container


def open_target() -> tuple[Settings, Container, psycopg2.extensions.connection]:
    settings = Settings.from_env(os.environ)
    name = urlparse(settings.database_url).path.lstrip("/")
    if "test" not in name and "scratch" not in name:
        print(f"Refusing to run against database {name!r}: its name must contain 'test' or 'scratch'")
        sys.exit(2)
    conn = psycopg2.connect(settings.database_url)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SET app.access = 'all'")          # seeding writes every account's rows: see migration 0031
    return settings, build_container(settings), conn


def percentile(ordered: list[float], p: float) -> float:
    return ordered[min(len(ordered) - 1, int(len(ordered) * p))] if ordered else 0.0
