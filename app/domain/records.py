"""Plain records returned by repositories. Immutable, no behaviour beyond what the data implies."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.privileges import AccountKind

# A database row, and several. Named because repositories and services have a method called `list`, which hides the built-in type
# from the signatures written after it.
type Row = dict[str, Any]
type Rows = list[Row]


@dataclass(frozen=True)
class UserRecord:
    id: UUID
    username: str
    email: str
    kind: AccountKind
    person_id: UUID | None
    password_hash: str
    must_change_password: bool
    is_active: bool
    failed_attempts: int
    locked_until: datetime | None
    sessions_valid_after: datetime

    def is_locked(self, now: datetime) -> bool:
        return self.locked_until is not None and self.locked_until > now

    @property
    def fingerprint(self) -> str:
        """Changes whenever the password changes, which ends every older token."""
        import hashlib
        return hashlib.sha256(self.password_hash.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class OtpChallenge:
    id: UUID
    user_id: UUID
    purpose: str
    code_hash: str
    expires_at: datetime
    attempts: int
    max_attempts: int
    consumed_at: datetime | None
    created_at: datetime
