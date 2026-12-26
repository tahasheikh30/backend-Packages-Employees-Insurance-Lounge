"""Tells PostgreSQL, for one transaction, which rows its policies should let through (see migration 0031)."""
from __future__ import annotations

from typing import Any

from app.domain.row_access import RowAccess

_APPLY = ("SELECT set_config('app.access', %s, true), set_config('app.person_id', %s, true), "
          "set_config('app.company_ids', %s, true)")


def apply_row_access(conn: Any, access: RowAccess) -> None:
    """Transaction-local, so a pooled connection (or PgBouncer) can never carry one caller's rights to the next."""
    companies = "{" + ",".join(sorted(str(c) for c in access.company_ids)) + "}"
    with conn.cursor() as cur:
        cur.execute(_APPLY, ("all" if access.everything else "own", str(access.person_id or ""), companies))
