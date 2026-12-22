"""Database access: a pooled implementation for the app and a savepoint implementation for tests."""
from __future__ import annotations

import contextlib
import threading
import time
from collections import deque
from typing import Any, Protocol

import psycopg2

from app.domain.errors import ServiceBusy


class Database(Protocol):
    def acquire(self, *, read_only: bool = False) -> Any: ...
    def commit(self, conn: Any) -> None: ...
    def rollback(self, conn: Any) -> None: ...
    def release(self, conn: Any) -> None: ...


class PooledDatabase:
    """Hands out at most `maxconn` connections. Callers beyond that wait their turn for up to `acquire_timeout`
    seconds, then get ServiceBusy, which the API answers as 503.

    Connections are opened when first needed and then KEPT for the life of the process. (psycopg2's own pool closes a returned
    connection whenever more than `minconn` are idle, so under concurrent load every request paid for a new database connection:
    one user got 250 requests a second, four users together got 100.)"""

    # A connection that has sat idle this long is tested before reuse: a database restart or a firewall dropping quiet
    # connections would otherwise fail the next real request.
    RECHECK_AFTER = 30.0

    def __init__(self, dsn: str, minconn: int = 1, maxconn: int = 10, acquire_timeout: float = 10.0,
                 statement_timeout_ms: int = 30_000) -> None:
        self._dsn = dsn
        # A runaway query is cancelled instead of holding a pooled connection, and a request that dies mid-transaction cannot
        # keep its locks for ever.
        self._limits = f"SET statement_timeout = {int(statement_timeout_ms)}; SET idle_in_transaction_session_timeout = 60000"
        self._idle: deque[tuple[Any, float]] = deque()
        self._slots = threading.BoundedSemaphore(maxconn)
        self._timeout = acquire_timeout
        for _ in range(max(1, min(minconn, maxconn))):      # opened now so a wrong address fails at start, not at the first request
            self._idle.append((self._connect(), time.monotonic()))

    def _connect(self) -> Any:
        conn = psycopg2.connect(self._dsn, connect_timeout=5, keepalives=1, keepalives_idle=30,
                                keepalives_interval=10, keepalives_count=3)
        conn.autocommit = True
        with conn.cursor() as cur:          # set after connecting, not as a start-up option: PgBouncer refuses those
            cur.execute(self._limits)
        conn.autocommit = False
        return conn

    def _alive(self, conn: Any, idle_since: float) -> bool:
        if conn.closed:
            return False
        if time.monotonic() - idle_since < self.RECHECK_AFTER:
            return True
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            conn.rollback()
            return True
        except psycopg2.Error:
            with contextlib.suppress(psycopg2.Error):
                conn.close()
            return False

    def acquire(self, *, read_only: bool = False) -> Any:
        """`read_only` is for a use case that only reads: each statement stands alone, which at our isolation level (read committed)
        sees the same data, and it saves the BEGIN and COMMIT round trips. Those were half of what an ordinary page asked for."""
        if not self._slots.acquire(timeout=self._timeout):
            raise ServiceBusy("The service is busy, please try again in a moment")
        try:
            conn = self._take()
            conn.autocommit = read_only
            return conn
        except BaseException:
            self._slots.release()
            raise

    def _take(self) -> Any:
        while True:
            try:
                conn, since = self._idle.pop()       # the most recently used one is the warmest
            except IndexError:
                return self._connect()
            if self._alive(conn, since):
                return conn

    def commit(self, conn: Any) -> None:
        conn.commit()

    def rollback(self, conn: Any) -> None:
        conn.rollback()

    def release(self, conn: Any) -> None:
        try:
            if conn.closed:
                return
            if conn.info.transaction_status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                try:
                    conn.rollback()                    # never hand the next caller a half-finished transaction
                except psycopg2.Error:
                    conn.close()
                    return
            self._idle.append((conn, time.monotonic()))
        finally:
            self._slots.release()

    def close(self) -> None:
        while self._idle:
            with contextlib.suppress(IndexError, psycopg2.Error):
                self._idle.pop()[0].close()


class SavepointDatabase:
    """Wraps ONE connection whose outer transaction the test rolls back. Each unit of work becomes
    a savepoint, so commit and rollback behave for real while tests stay isolated."""

    def __init__(self, conn: psycopg2.extensions.connection) -> None:
        self._conn = conn
        self._n = 0
        self._stack: list[str] = []

    def acquire(self, *, read_only: bool = False) -> Any:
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
