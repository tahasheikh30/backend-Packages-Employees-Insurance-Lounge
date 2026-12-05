from __future__ import annotations

import hashlib
import json

import psycopg2

from tests import factories as f
from tests.helpers import db_error


def log(conn, action: str, **details) -> int:
    return f.one(conn, "INSERT INTO audit_log (action, entity_type, entity_id, details) VALUES (%s,'x','1',%s) RETURNING id",
                 (action, json.dumps(details)))


def test_audit_log_blocks_update_and_delete(conn):
    i = log(conn, "a")
    with db_error(conn, psycopg2.errors.RaiseException):
        f.run(conn, "UPDATE audit_log SET action='tampered' WHERE id=%s", (i,))
    with db_error(conn, psycopg2.errors.RaiseException):
        f.run(conn, "DELETE FROM audit_log WHERE id=%s", (i,))


def test_audit_log_blocks_truncate(conn):
    """TRUNCATE was the gap found in the Attendance app (ATT-05). Here it is blocked from day one."""
    log(conn, "a")
    with db_error(conn, psycopg2.errors.RaiseException):
        f.run(conn, "TRUNCATE audit_log")


def test_audit_chain_links_each_row_to_the_previous(conn):
    a, b, c = log(conn, "one"), log(conn, "two"), log(conn, "three")
    with conn.cursor() as cur:
        cur.execute("SELECT id, prev_hash, hash FROM audit_log WHERE id = ANY(%s) ORDER BY id", ([a, b, c],))
        r = cur.fetchall()
    assert r[1][1] == r[0][2] and r[2][1] == r[1][2]
    assert len({x[2] for x in r}) == 3


def test_audit_hash_covers_the_content(conn):
    i = log(conn, "login", ip="1.2.3.4")
    with conn.cursor() as cur:
        cur.execute("SELECT prev_hash, hash, details::text FROM audit_log WHERE id=%s", (i,))
        prev, h, details = cur.fetchone()
    payload = f"{prev}|||login|x|1|{details}"
    assert h == hashlib.sha256(payload.encode()).hexdigest()


def test_first_row_chains_from_zeroes_or_existing_head(conn):
    i = log(conn, "first")
    with conn.cursor() as cur:
        cur.execute("SELECT prev_hash FROM audit_log WHERE id=%s", (i,))
        assert len(cur.fetchone()[0]) == 64
