"""Database access: a pooled implementation for the app and a savepoint implementation for tests."""
from __future__ import annotations

import threading
from typing import Any, Protocol

import psycopg2
from psycopg2.pool import ThreadedConnectionPool

from app.domain.errors import ServiceBusy


class Database(Protocol):
    def acquire(self) -> Any: ...
    def commit(self, conn: Any) -> None: ...
    def rollback(self, conn: Any) -> None: ...
    def release(self, conn: Any) -> None: ...


class PooledDatabase:
    """Hands out at most `maxconn` connections. Callers beyond that wait their turn for up to `acquire_timeout`
    seconds (the pool itself would raise at once), then get ServiceBusy, which the API answers as 503."""

    def __init__(self, dsn: str, minconn: int = 1, maxconn: int = 10, acquire_timeout: float = 10.0) -> None:
        self._pool = ThreadedConnectionPool(minconn, maxconn, dsn, connect_timeout=5)
        self._slots = threading.BoundedSemaphore(maxconn)
        self._timeout = acquire_timeout

    def acquire(self) -> Any:
        if not self._slots.acquire(timeout=self._timeout):
            raise ServiceBusy("The service is busy, please try again in a moment")
        try:
            conn = self._pool.getconn()
            conn.autocommit = False
            return conn
        except BaseException:
            self._slots.release()
            raise

    def commit(self, conn: Any) -> None:
        conn.commit()

    def rollback(self, conn: Any) -> None:
        conn.rollback()

    def release(self, conn: Any) -> None:
        try:
            self._pool.putconn(conn)
        finally:
            self._slots.release()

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
