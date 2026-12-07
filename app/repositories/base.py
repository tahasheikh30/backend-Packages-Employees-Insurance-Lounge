"""Shared plumbing for repositories, including the one place a scope becomes SQL."""
from __future__ import annotations

from typing import Any

import psycopg2.extras

from app.domain.access import AccessScope

psycopg2.extras.register_uuid()


def scope_clause(scope: AccessScope, column: str) -> tuple[str, list[Any]]:
    """The only translation from AccessScope to SQL. `column` is always a literal from our own code."""
    if scope.company_ids is None:
        return "TRUE", []
    if not scope.company_ids:
        return "FALSE", []
    return f"{column} = ANY(%s::uuid[])", [list(scope.company_ids)]


class Repository:
    def __init__(self, conn: Any) -> None:
        self.conn = conn

    def _all(self, sql: str, params: Any = None) -> list[dict[str, Any]]:
        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]

    def _one(self, sql: str, params: Any = None) -> dict[str, Any] | None:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    def _exec(self, sql: str, params: Any = None) -> int:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount

    def _scalar(self, sql: str, params: Any = None) -> Any:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row[0] if row else None
