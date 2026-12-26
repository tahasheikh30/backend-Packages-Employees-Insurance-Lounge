from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg2


@contextmanager
def db_error(conn: psycopg2.extensions.connection, *expected: type[Exception]) -> Iterator[None]:
    """Assert the block fails inside the database, then roll back to a savepoint so the
    surrounding test transaction stays usable."""
    expected = expected or (psycopg2.Error,)
    with conn.cursor() as cur:
        cur.execute("SAVEPOINT expect_error")
    try:
        yield
    except expected:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT expect_error")
        return
    with conn.cursor() as cur:
        cur.execute("ROLLBACK TO SAVEPOINT expect_error")
    raise AssertionError(f"Expected one of {[e.__name__ for e in expected]} but the statement succeeded")


def workbook_bytes(rows, header=("Employee ID", "Name", "CNIC", "Email", "Department")) -> bytes:
    import io

    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    if header:
        ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


CLAIM_REFERENCE = re.compile(r"^CLM-\d{4}-[A-HJKMNP-Z2-9]{8}$")
