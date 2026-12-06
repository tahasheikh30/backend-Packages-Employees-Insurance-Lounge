"""Database access: a pooled implementation for the app and a savepoint implementation for tests."""
from __future__ import annotations

from typing import Any, Protocol

import psycopg2
from psycopg2.pool import ThreadedConnectionPool


class Database(Protocol):
    def acquire(self) -> Any: ...
    def commit(self, conn: Any) -> None: ...
    def rollback(self, conn: Any) -> None: ...
    def release(self, conn: Any) -> None: ...


class PooledDatabase:
    def __init__(self, dsn: str, minconn: int = 1, maxconn: int = 10) -> None:
        self._pool = ThreadedConnectionPool(minconn, maxconn, dsn, connect_timeout=5)

    def acquire(self) -> Any:
        conn = self._pool.getconn()
        conn.autocommit = False
        return conn

    def commit(self, conn: Any) -> None:
        conn.commit()

    def rollback(self, conn: Any) -> None:
        conn.rollback()

    def release(self, conn: Any) -> None:
        self._pool.putconn(conn)

    def close(self) -> None:
        self._pool.closeall()


class SavepointDatabase:
    """Wraps ONE connection whose outer transaction the test rolls back. Each unit of work becomes
    a savepoint, so commit and rollback behave for real while tests stay isolated."""

    def __init__(self, conn: psycopg2.extensions.connection) -> None:
        self._conn = conn
        self._n = 0
        self._stack: list[str] = []

    def acquire(self) -> Any:
        self._n += 1
        name = f"uow_{self._n}"
        with self._conn.cursor() as cur:
            cur.execute(f"SAVEPOINT {name}")
        self._stack.append(name)
        return self._conn

    def commit(self, conn: Any) -> None:
        name = self._stack.pop()
        with conn.cursor() as cur:
            cur.execute(f"RELEASE SAVEPOINT {name}")

    def rollback(self, conn: Any) -> None:
        name = self._stack.pop()
        with conn.cursor() as cur:
            cur.execute(f"ROLLBACK TO SAVEPOINT {name}")
            cur.execute(f"RELEASE SAVEPOINT {name}")

    def release(self, conn: Any) -> None:
        return None
