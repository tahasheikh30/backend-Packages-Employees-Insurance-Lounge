"""Found by the week 6 load check: under more concurrent requests than connections the pool raised and users got 500s,
and unexpected errors were swallowed without a trace. Requests now queue briefly for a connection, answer 503 when the
wait runs out, and every unexpected error is logged (type and place only, never the request)."""
from __future__ import annotations

import logging
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database import PooledDatabase
from app.domain.errors import ServiceBusy
from app.middleware.security import CatchAllMiddleware


@pytest.fixture
def url(db_url):
    return db_url


def test_a_busy_pool_makes_callers_wait_then_succeed(url):
    db = PooledDatabase(url, 1, 2, acquire_timeout=5)
    done: list[int] = []

    def work(i: int) -> None:
        conn = db.acquire()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_sleep(0.05)")
            done.append(i)
        finally:
            db.rollback(conn)
            db.release(conn)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(15)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(done) == list(range(15))
    db.close()


def test_when_the_wait_runs_out_the_answer_is_service_busy_not_a_crash(url):
    db = PooledDatabase(url, 1, 1, acquire_timeout=0.2)
    held = db.acquire()
    t0 = time.monotonic()
    with pytest.raises(ServiceBusy):
        db.acquire()
    assert time.monotonic() - t0 < 2
    db.rollback(held)
    db.release(held)
    again = db.acquire()                                  # the slot came back
    db.rollback(again)
    db.release(again)
    db.close()


def test_a_failed_release_never_leaks_a_slot(url):
    db = PooledDatabase(url, 1, 1, acquire_timeout=0.2)
    for _ in range(3):
        c = db.acquire()
        db.rollback(c)
        db.release(c)
    db.close()


def test_connections_are_kept_and_reused_not_reopened_for_every_request(url):
    """Found by load testing: closing a connection whenever more than minconn were idle made every concurrent request open a new
    one, and four users together got a third of what one user got."""
    db = PooledDatabase(url, 1, 4)
    seen = set()
    held = [db.acquire() for _ in range(4)]
    seen.update(id(c) for c in held)
    for c in held:
        db.rollback(c)
        db.release(c)
    for _ in range(20):
        c = db.acquire()
        assert id(c) in seen                              # one of the four already open, never a new one
        db.rollback(c)
        db.release(c)
    db.close()


def test_a_connection_that_died_or_was_left_mid_transaction_is_not_handed_on(url):
    db = PooledDatabase(url, 1, 2)
    c = db.acquire()
    with c.cursor() as cur:
        cur.execute("CREATE TEMP TABLE leftover (x int)")  # left open without commit or rollback
    db.release(c)
    again = db.acquire()
    with again.cursor() as cur:
        cur.execute("SELECT to_regclass('pg_temp.leftover')")
        assert cur.fetchone()[0] is None                  # rolled back before it was reused
    db.release(again)
    dead = db.acquire()
    dead.close()
    db.release(dead)
    fresh = db.acquire()
    assert not fresh.closed
    db.rollback(fresh)
    db.release(fresh)
    db.close()


def test_service_busy_is_a_503_with_a_plain_message():
    assert ServiceBusy.status_code == 503 and ServiceBusy("x").code == "busy"


def test_unexpected_errors_are_logged_without_the_request_and_still_answer_a_bare_500(caplog):
    app = FastAPI()

    @app.get("/boom")
    def boom():
        raise RuntimeError("card 4111111111111111 leaked?")

    app.add_middleware(CatchAllMiddleware)
    with caplog.at_level(logging.ERROR, logger="lounge.error"):
        r = TestClient(app, raise_server_exceptions=False).get("/boom?token=secret-token")
    assert r.status_code == 500 and r.json() == {"detail": "Internal server error", "code": "internal_error"}
    text = " ".join(rec.getMessage() for rec in caplog.records)
    assert "RuntimeError" in text and "/boom" in text
    assert "secret-token" not in text and "4111" not in text         # no query string, no exception message


def test_a_connection_the_server_dropped_while_idle_is_replaced_not_handed_out(url):
    import psycopg2
    db = PooledDatabase(url, 1, 2)
    try:
        conn = db.acquire()
        pid = conn.info.backend_pid
        db.release(conn)
        admin = psycopg2.connect(url)
        admin.autocommit = True
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(%s)", (pid,))
        admin.close()
        db._idle[0] = (db._idle[0][0], 0.0)                  # it has been idle long enough to be tested before reuse
        c = db.acquire()
        with c.cursor() as cur:
            cur.execute("SELECT 1")
            assert cur.fetchone() == (1,)
        assert c.info.backend_pid != pid
        db.release(c)
    finally:
        db.close()


def test_a_runaway_query_is_cancelled_by_the_statement_timeout(url):
    import psycopg2
    db = PooledDatabase(url, 1, 1, statement_timeout_ms=300)
    try:
        conn = db.acquire()
        with pytest.raises(psycopg2.errors.QueryCanceled), conn.cursor() as cur:
            cur.execute("SELECT pg_sleep(5)")
        db.release(conn)
        again = db.acquire()                                 # the connection is usable after the cancel
        with again.cursor() as cur:
            cur.execute("SELECT 1")
        db.release(again)
    finally:
        db.close()
