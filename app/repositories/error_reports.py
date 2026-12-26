"""Failures, one row per distinct fault."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.error_tracking import ErrorEvent
from app.repositories.base import Repository


class ErrorReportRepository(Repository):
    def seen_again(self, event: ErrorEvent, now: datetime) -> tuple[bool, bool]:
        """Counts a repeat. Returns (was it known, had it been marked fixed); a fixed one that returns is open again."""
        known = self._one("SELECT resolved_at FROM error_reports WHERE fingerprint=%s FOR UPDATE", (event.fingerprint,))
        if known is None:
            return False, False
        self._exec("UPDATE error_reports SET occurrences = occurrences + 1, last_seen=%s, message=%s, stack=%s, "
                   "resolved_at=NULL, resolved_by=NULL WHERE fingerprint=%s", (now, event.message, event.stack, event.fingerprint))
        return True, known["resolved_at"] is not None

    def add(self, event: ErrorEvent, now: datetime) -> bool:
        """False when another request added the same fault at the same moment."""
        return self._exec(
            "INSERT INTO error_reports (fingerprint, source, kind, message, location, stack, first_seen, last_seen) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (fingerprint) DO NOTHING",
            (event.fingerprint, event.source.value, event.kind, event.message, event.location, event.stack, now, now)) == 1

    def count(self) -> int:
        return self._value(int, "SELECT count(*) FROM error_reports")

    def drop_oldest_fixed(self) -> bool:
        return self._exec("DELETE FROM error_reports WHERE id = (SELECT id FROM error_reports WHERE resolved_at IS NOT NULL "
                          "ORDER BY last_seen LIMIT 1)") == 1

    def alerts_since(self, since: datetime) -> int:
        return self._value(int, "SELECT count(*) FROM error_reports WHERE notified_at > %s", (since,))

    def mark_alerted(self, fingerprint: str, now: datetime) -> None:
        self._exec("UPDATE error_reports SET notified_at=%s WHERE fingerprint=%s", (now, fingerprint))

    def list(self, *, fixed: bool, limit: int) -> list[dict[str, Any]]:
        return self._all("SELECT id, source, kind, message, location, stack, occurrences, first_seen, last_seen, resolved_at "
                         "FROM error_reports WHERE (resolved_at IS NOT NULL) = %s ORDER BY last_seen DESC LIMIT %s", (fixed, limit))

    def resolve(self, report_id: UUID, user_id: UUID, now: datetime) -> bool:
        return self._exec("UPDATE error_reports SET resolved_at=%s, resolved_by=%s WHERE id=%s AND resolved_at IS NULL",
                          (now, user_id, report_id)) == 1
