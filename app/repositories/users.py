from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.domain.records import UserRecord
from app.domain.roles import Role
from app.repositories.base import Repository

_COLS = ("u.id, u.username, u.email, u.role, u.person_id, u.password_hash, u.must_change_password, "
         "u.is_active, u.failed_attempts, u.locked_until, u.sessions_valid_after")


def _rec(r: dict[str, Any] | None) -> UserRecord | None:
    if r is None:
        return None
    return UserRecord(r["id"], r["username"], r["email"], Role(r["role"]), r["person_id"], r["password_hash"],
                      r["must_change_password"], r["is_active"], r["failed_attempts"], r["locked_until"],
                      r["sessions_valid_after"])


class UserRepository(Repository):
    def get(self, user_id: UUID, *, for_update: bool = False) -> UserRecord | None:
        suffix = " FOR UPDATE OF u" if for_update else ""
        return _rec(self._one(f"SELECT {_COLS} FROM users u WHERE u.id=%s{suffix}", (user_id,)))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def find_for_login(self, identifier: str) -> UserRecord | None:
        """By username or email; failing that, by employee number if exactly one person holds it."""
        ident = identifier.strip().lower()
        rows = self._all(f"SELECT {_COLS} FROM users u WHERE lower(u.username)=%s OR lower(u.email)=%s", (ident, ident))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
        if len(rows) == 1:
            return _rec(rows[0])
        if rows or "@" in ident:
            return None
        rows = self._all(
            f"SELECT DISTINCT {_COLS} FROM employments e JOIN users u ON u.person_id=e.person_id "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
            "WHERE lower(e.employee_no)=%s AND e.status='active' AND u.role='employee'", (ident,))
        return _rec(rows[0]) if len(rows) == 1 else None

    def find_by_username_or_email(self, username: str, email: str) -> UserRecord | None:
        return _rec(self._one(f"SELECT {_COLS} FROM users u WHERE lower(u.username)=%s OR lower(u.email)=%s",  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
                              (username.lower(), email.lower())))

    def find_by_email(self, email: str) -> UserRecord | None:
        return _rec(self._one(f"SELECT {_COLS} FROM users u WHERE lower(u.email)=%s", (email.lower(),)))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def for_person(self, person_id: UUID) -> UserRecord | None:
        return _rec(self._one(f"SELECT {_COLS} FROM users u WHERE u.person_id=%s", (person_id,)))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def create(self, *, username: str, email: str, role: Role, password_hash: str, person_id: UUID | None,
               now: datetime, must_change: bool = True) -> UUID:
        return self._scalar(
            "INSERT INTO users (username, email, role, password_hash, person_id, must_change_password, "
            "pwd_changed_at, sessions_valid_after) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (username, email, role.value, password_hash, person_id, must_change, now, now - timedelta(seconds=1)))

    def list(self, *, roles: list[Role] | None, limit: int, offset: int) -> list[dict[str, Any]]:
        where, params = ("", [])
        if roles is not None:
            where, params = "WHERE role = ANY(%s)", [[r.value for r in roles]]
        return self._all(
            "SELECT id, username, email, role, is_active, must_change_password, last_login_at, created_at "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
            f"FROM users {where} ORDER BY created_at DESC, id LIMIT %s OFFSET %s", params + [limit, offset])

    # ---- sign-in state
    def register_failure(self, user_id: UUID, now: datetime, threshold: int, lock_minutes: int) -> None:
        self._exec(
            "UPDATE users SET failed_attempts = failed_attempts + 1 WHERE id=%s", (user_id,))
        self._exec(
            "UPDATE users SET locked_until=%s, failed_attempts=0 WHERE id=%s AND failed_attempts >= %s",
            (now + timedelta(minutes=lock_minutes), user_id, threshold))

    def register_success(self, user_id: UUID, now: datetime) -> None:
        self._exec("UPDATE users SET failed_attempts=0, locked_until=NULL, last_login_at=%s WHERE id=%s", (now, user_id))

    def set_password(self, user_id: UUID, password_hash: str, now: datetime, *, must_change: bool) -> None:
        # No sessions_valid_after here: the token's password fingerprint already ends every older token.
        self._exec("UPDATE users SET password_hash=%s, must_change_password=%s, pwd_changed_at=%s, "
                   "failed_attempts=0, locked_until=NULL WHERE id=%s", (password_hash, must_change, now, user_id))

    def clear_must_change(self, user_id: UUID) -> None:
        self._exec("UPDATE users SET must_change_password=false WHERE id=%s", (user_id,))

    def revoke_sessions(self, user_id: UUID, now: datetime) -> None:
        self._exec("UPDATE users SET sessions_valid_after=%s WHERE id=%s", (now, user_id))

    def set_active(self, user_id: UUID, active: bool, now: datetime) -> None:
        self._exec("UPDATE users SET is_active=%s, sessions_valid_after=%s WHERE id=%s", (active, now, user_id))

    def set_email(self, user_id: UUID, email: str) -> None:
        self._exec("UPDATE users SET email=%s WHERE id=%s", (email, user_id))

    def count_active_super_admins(self) -> int:
        return self._scalar("SELECT count(*) FROM users WHERE role='super_admin' AND is_active")

    def lock_super_admins(self) -> None:
        """Serialises changes to super admin accounts so two admins cannot remove each other at once."""
        self._all("SELECT id FROM users WHERE role='super_admin' ORDER BY id FOR UPDATE")

    # ---- grants
    def company_grants(self, user_id: UUID) -> frozenset[UUID]:
        return frozenset(r["company_id"] for r in self._all("SELECT company_id FROM user_company_access WHERE user_id=%s", (user_id,)))

    def provider_grants(self, user_id: UUID) -> frozenset[UUID]:
        return frozenset(r["provider_id"] for r in self._all("SELECT provider_id FROM user_provider_access WHERE user_id=%s", (user_id,)))

    def employment_company_ids(self, person_id: UUID) -> frozenset[UUID]:
        return frozenset(r["company_id"] for r in self._all(
            "SELECT DISTINCT company_id FROM employments WHERE person_id=%s AND status='active'", (person_id,)))

    def replace_company_grants(self, user_id: UUID, company_ids: set[UUID], granted_by: UUID) -> None:
        self._exec("DELETE FROM user_company_access WHERE user_id=%s", (user_id,))
        for cid in sorted(company_ids):
            self._exec("INSERT INTO user_company_access (user_id, company_id, granted_by) VALUES (%s,%s,%s)", (user_id, cid, granted_by))

    def replace_provider_grants(self, user_id: UUID, provider_ids: set[UUID]) -> None:
        self._exec("DELETE FROM user_provider_access WHERE user_id=%s", (user_id,))
        for pid in sorted(provider_ids):
            self._exec("INSERT INTO user_provider_access (user_id, provider_id) VALUES (%s,%s)", (user_id, pid))

    def existing_provider_ids(self, ids: set[UUID]) -> set[UUID]:
        if not ids:
            return set()
        return {r["id"] for r in self._all("SELECT id FROM providers WHERE id = ANY(%s::uuid[])", (list(ids),))}
