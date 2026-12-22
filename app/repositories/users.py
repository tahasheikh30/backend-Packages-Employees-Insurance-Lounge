from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.domain.privileges import DIMENSION, AccountKind, Dimension, Grant, Permission, expand
from app.domain.records import UserRecord
from app.repositories.base import Repository

_COLS = ("u.id, u.username, u.email, u.kind, u.person_id, u.password_hash, u.must_change_password, "
         "u.is_active, u.failed_attempts, u.locked_until, u.sessions_valid_after")


def _rec(r: dict[str, Any] | None) -> UserRecord | None:
    if r is None:
        return None
    return UserRecord(r["id"], r["username"], r["email"], AccountKind(r["kind"]), r["person_id"], r["password_hash"],
                      r["must_change_password"], r["is_active"], r["failed_attempts"], r["locked_until"],
                      r["sessions_valid_after"])

_GRANT_SQL = ("SELECT g.user_id, g.permission, g.all_targets, t.company_id, t.provider_id FROM user_privileges g "
              "LEFT JOIN user_privilege_targets t ON t.user_id = g.user_id AND t.permission = g.permission")


class UserRepository(Repository):
    def get(self, user_id: UUID, *, for_update: bool = False) -> UserRecord | None:
        suffix = " FOR UPDATE OF u" if for_update else ""
        return _rec(self._one(f"SELECT {_COLS} FROM users u WHERE u.id=%s{suffix}", (user_id,)))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def for_session(self, user_id: UUID) -> tuple[UserRecord, frozenset[UUID]] | None:
        """The account and the companies it is employed by, in one round trip: this runs on every request."""
        row = self._one(f"SELECT {_COLS}, ARRAY(SELECT DISTINCT e.company_id FROM employments e "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
                        "WHERE e.person_id=u.person_id AND e.status='active') AS company_ids FROM users u WHERE u.id=%s", (user_id,))
        user = _rec(row)
        return None if user is None or row is None else (user, frozenset(row["company_ids"]))

    def with_preferences(self, user_id: UUID) -> tuple[UserRecord, dict[str, Any]] | None:
        row = self._one(f"SELECT {_COLS}, u.preferences FROM users u WHERE u.id=%s", (user_id,))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
        user = _rec(row)
        return None if user is None or row is None else (user, row["preferences"] if isinstance(row["preferences"], dict) else {})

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
            "WHERE lower(e.employee_no)=%s AND e.status='active' AND u.kind='employee'", (ident,))
        return _rec(rows[0]) if len(rows) == 1 else None

    def find_by_username_or_email(self, username: str, email: str) -> UserRecord | None:
        return _rec(self._one(f"SELECT {_COLS} FROM users u WHERE lower(u.username)=%s OR lower(u.email)=%s",  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
                              (username.lower(), email.lower())))

    def find_by_email(self, email: str) -> UserRecord | None:
        return _rec(self._one(f"SELECT {_COLS} FROM users u WHERE lower(u.email)=%s", (email.lower(),)))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def for_person(self, person_id: UUID) -> UserRecord | None:
        return _rec(self._one(f"SELECT {_COLS} FROM users u WHERE u.person_id=%s", (person_id,)))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def create(self, *, username: str, email: str, kind: AccountKind, password_hash: str, person_id: UUID | None,
               now: datetime, must_change: bool = True) -> UUID:
        return self._scalar(
            "INSERT INTO users (username, email, kind, password_hash, person_id, must_change_password, "
            "pwd_changed_at, sessions_valid_after) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (username, email, kind.value, password_hash, person_id, must_change, now, now - timedelta(seconds=1)))

    def list(self, *, kind: AccountKind | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        where, params = ("", [])
        if kind is not None:
            where, params = "WHERE kind = %s", [kind.value]
        return self._all(
            "SELECT id, username, email, kind, is_active, must_change_password, last_login_at, created_at "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
            f"FROM users {where} ORDER BY created_at DESC, id LIMIT %s", [*params, limit])        # LIMIT NULL means no limit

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

    def preferences(self, user_id: UUID) -> dict[str, Any]:
        value = self._scalar("SELECT preferences FROM users WHERE id=%s", (user_id,))
        return value if isinstance(value, dict) else {}

    def set_preferences(self, user_id: UUID, preferences: dict[str, Any]) -> None:
        self._exec("UPDATE users SET preferences=%s::jsonb WHERE id=%s", (json.dumps(preferences), user_id))

    def count_active_privilege_managers(self) -> int:
        """Active staff who hold privilege.manage for everything: the people who can still repair anyone's access."""
        return self._scalar(
            "SELECT count(*) FROM user_privileges p JOIN users u ON u.id = p.user_id "
            "WHERE p.permission = 'privilege.manage' AND p.all_targets AND u.is_active")

    def any_staff_exists(self) -> bool:
        return self._scalar("SELECT EXISTS (SELECT 1 FROM users WHERE kind = 'staff')") is True

    def lock_first_admin(self) -> None:
        """Two people running the first-admin command at the same moment must not both succeed."""
        self._exec("SELECT pg_advisory_xact_lock(7305001)")

    def lock_privilege_managers(self) -> None:
        """Serialises changes to the holders of privilege.manage so two admins cannot remove each other at once."""
        self._all("SELECT user_id FROM user_privileges WHERE permission = 'privilege.manage' ORDER BY user_id FOR UPDATE")

    # ---- privileges
    def grants(self, user_id: UUID) -> list[Grant]:
        """The grants as they were stored (implied reads are added by expand when a request loads them)."""
        return self._build_grants(self._all(_GRANT_SQL + " WHERE g.user_id = %s ORDER BY g.permission", (user_id,)))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def all_staff_grants(self) -> dict[UUID, list[Grant]]:
        rows = self._all(_GRANT_SQL + " JOIN users u ON u.id = g.user_id WHERE u.kind = 'staff' ORDER BY g.user_id, g.permission")  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
        by_user: dict[UUID, list[dict[str, Any]]] = {}
        for r in rows:
            by_user.setdefault(r["user_id"], []).append(r)
        return {uid: self._build_grants(rs) for uid, rs in by_user.items()}

    @staticmethod
    def _build_grants(rows: list[dict[str, Any]]) -> list[Grant]:
        out: dict[str, Grant] = {}
        for r in rows:
            perm = Permission(r["permission"])
            prior = out.get(r["permission"])
            targets = set(prior.targets) if prior else set()
            tid = r["company_id"] or r["provider_id"]
            if tid is not None:
                targets.add(tid)
            out[r["permission"]] = Grant(perm, bool(r["all_targets"]), frozenset(targets))
        return list(out.values())

    def effective_grants(self, user_id: UUID) -> dict[Permission, Grant]:
        return expand(self.grants(user_id))

    def replace_grants(self, user_id: UUID, grants: list[Grant], granted_by: UUID) -> None:
        self._exec("DELETE FROM user_privileges WHERE user_id=%s", (user_id,))
        for g in sorted(grants, key=lambda x: x.permission.value):
            self._exec("INSERT INTO user_privileges (user_id, permission, all_targets, granted_by) VALUES (%s,%s,%s,%s)",
                       (user_id, g.permission.value, g.everything, granted_by))
            for tid in sorted(g.targets):
                column = "company_id" if self._is_company(g.permission) else "provider_id"
                self._exec(f"INSERT INTO user_privilege_targets (user_id, permission, {column}) VALUES (%s,%s,%s)",  # nosec B608 - column is one of two fixed names
                           (user_id, g.permission.value, tid))

    @staticmethod
    def _is_company(permission: Permission) -> bool:
        return DIMENSION[permission] is Dimension.COMPANY

    def existing_provider_ids(self, ids: set[UUID]) -> set[UUID]:
        if not ids:
            return set()
        return {r["id"] for r in self._all("SELECT id FROM providers WHERE id = ANY(%s::uuid[])", (list(ids),))}
