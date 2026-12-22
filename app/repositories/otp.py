from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from app.domain.records import OtpChallenge, Row
from app.repositories.base import Repository

_COLS = "id, user_id, purpose, code_hash, expires_at, attempts, max_attempts, consumed_at, created_at"


def _rec(r: Row | None) -> OtpChallenge | None:
    return None if r is None else OtpChallenge(**r)


class OtpRepository(Repository):
    def create(self, challenge_id: UUID, user_id: UUID, purpose: str, code_hash: str, now: datetime,
               expires_at: datetime, max_attempts: int) -> None:
        self._exec("INSERT INTO otp_challenges (id, user_id, purpose, code_hash, created_at, expires_at, max_attempts) "
                   "VALUES (%s,%s,%s,%s,%s,%s,%s)", (challenge_id, user_id, purpose, code_hash, now, expires_at, max_attempts))

    def get(self, challenge_id: UUID, *, for_update: bool = False) -> OtpChallenge | None:
        suffix = " FOR UPDATE" if for_update else ""
        return _rec(self._one(f"SELECT {_COLS} FROM otp_challenges WHERE id=%s{suffix}", (challenge_id,)))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def burn_open(self, user_id: UUID, purpose: str, now: datetime) -> None:
        """A new code replaces any earlier unused one."""
        self._exec("UPDATE otp_challenges SET consumed_at=%s WHERE user_id=%s AND purpose=%s AND consumed_at IS NULL",
                   (now, user_id, purpose))

    def add_attempt(self, challenge_id: UUID) -> int:
        return self._value(int, "UPDATE otp_challenges SET attempts=attempts+1 WHERE id=%s RETURNING attempts", (challenge_id,))

    def consume(self, challenge_id: UUID, now: datetime) -> None:
        self._exec("UPDATE otp_challenges SET consumed_at=%s WHERE id=%s", (now, challenge_id))

    def latest_created_at(self, user_id: UUID, purpose: str) -> datetime | None:
        return self._optional(datetime, "SELECT max(created_at) FROM otp_challenges WHERE user_id=%s AND purpose=%s", (user_id, purpose))

    def count_since(self, user_id: UUID, purpose: str, since: datetime) -> int:
        return self._value(int, "SELECT count(*) FROM otp_challenges WHERE user_id=%s AND purpose=%s AND created_at >= %s",
                            (user_id, purpose, since))

    def purge_old(self, now: datetime) -> int:
        return self._exec("DELETE FROM otp_challenges WHERE created_at < %s", (now - timedelta(days=2),))
