"""Which kinds of account are asked for an emailed code when signing in."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from app.domain.privileges import AccountKind
from app.repositories.base import Repository


class SignInRuleRepository(Repository):
    def code_required(self) -> dict[AccountKind, bool]:
        """Every kind of account. One without a saved choice is asked for a code."""
        saved = {r["kind"]: r["required"] for r in self._all("SELECT kind, required FROM sign_in_code_rules")}
        return {kind: saved.get(kind.value, True) for kind in AccountKind}

    def set(self, kind: AccountKind, required: bool, user_id: UUID, now: datetime) -> None:
        self._exec(
            "INSERT INTO sign_in_code_rules (kind, required, updated_by, updated_at) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (kind) DO UPDATE SET required=EXCLUDED.required, updated_by=EXCLUDED.updated_by, updated_at=EXCLUDED.updated_at",
            (kind.value, required, user_id, now),
        )
