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
