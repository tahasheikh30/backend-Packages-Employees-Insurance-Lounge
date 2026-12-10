"""Sign-ins in progress: the requests we sent to the identity provider and the one-time codes we hand the frontend."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from app.repositories.base import Repository


class SsoRepository(Repository):
    def create_request(self, request_id: str, now: datetime, expires_at: datetime) -> None:
        self._exec("INSERT INTO sso_requests (id, created_at, expires_at) VALUES (%s,%s,%s)", (request_id, now, expires_at))

    def consume_request(self, request_id: str, now: datetime) -> bool:
        """True once, for a request we sent that has not expired or been used."""
        return self._exec(
            "UPDATE sso_requests SET consumed_at=%s WHERE id=%s AND consumed_at IS NULL AND expires_at > %s", (now, request_id, now)
        ) == 1

    def create_code(self, code_hash: str, user_id: UUID, now: datetime, expires_at: datetime) -> None:
        self._exec("INSERT INTO sso_codes (code_hash, user_id, created_at, expires_at) VALUES (%s,%s,%s,%s)", (code_hash, user_id, now, expires_at))

    def consume_code(self, code_hash: str, now: datetime) -> UUID | None:
        row = self._one(
            "UPDATE sso_codes SET consumed_at=%s WHERE code_hash=%s AND consumed_at IS NULL AND expires_at > %s RETURNING user_id",
            (now, code_hash, now),
        )
        return row["user_id"] if row else None

    def purge(self, now: datetime) -> None:
        """Forget anything that expired more than a day ago."""
        cutoff = now - timedelta(days=1)
        self._exec("DELETE FROM sso_requests WHERE expires_at < %s", (cutoff,))
        self._exec("DELETE FROM sso_codes WHERE expires_at < %s", (cutoff,))
