"""Shared plumbing for repositories, including the one place a scope becomes SQL."""
from __future__ import annotations

from typing import Any

import psycopg2.extras

from app.domain.access import AccessScope, ProviderScope

psycopg2.extras.register_uuid()


def scope_clause(scope: AccessScope, column: str) -> tuple[str, list[Any]]:
    """The only translation from AccessScope to SQL. `column` is always a literal from our own code."""
    if scope.company_ids is None:
        return "TRUE", []
    if not scope.company_ids:
        return "FALSE", []
    return f"{column} = ANY(%s::uuid[])", [list(scope.company_ids)]


def provider_clause(scope: ProviderScope, column: str) -> tuple[str, list[Any]]:
    """The same for the providers an insurer's account may act on."""
    if scope.provider_ids is None:
        return "TRUE", []
    return f"{column} = ANY(%s::uuid[])", [list(scope.provider_ids)]


def like_pattern(text: str) -> str:
    """A user's search text as a literal LIKE pattern: the wildcard characters lose their meaning."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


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
            return int(cur.rowcount)

    @staticmethod
    def _checked[T](kind: type[T], value: Any) -> T:
        if not isinstance(value, kind):
            raise TypeError("the database returned another type than expected", kind.__name__, type(value).__name__)
        return value

    def _value[T](self, kind: type[T], sql: str, params: Any = None) -> T:
        """The single value of a query that always has one (a new id, a count), checked to be what the caller expects."""
        return self._checked(kind, self._scalar(sql, params))

    def _optional[T](self, kind: type[T], sql: str, params: Any = None) -> T | None:
        """The same when there may be no row, or the value may be NULL."""
        return None if (value := self._scalar(sql, params)) is None else self._checked(kind, value)

    def _scalar(self, sql: str, params: Any = None) -> Any:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row[0] if row else None
