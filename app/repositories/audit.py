from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID

from app.domain.access import AccessScope
from app.repositories.base import Repository, scope_clause


class AuditRepository(Repository):
    def append(self, *, actor_id: UUID | None, company_id: UUID | None, action: str,
               entity_type: str | None = None, entity_id: str | None = None, details: dict[str, Any] | None = None) -> None:
        self._exec("INSERT INTO audit_log (actor_id, company_id, action, entity_type, entity_id, details) "
                   "VALUES (%s,%s,%s,%s,%s,%s)",
                   (actor_id, company_id, action, entity_type, entity_id, json.dumps(details or {}, default=str)))

    def list(self, scope: AccessScope, *, limit: int, offset: int, action: str | None = None) -> list[dict[str, Any]]:
        """Entries for companies in scope, plus company-less (platform) entries for unrestricted scopes."""
        clause, params = scope_clause(scope, "company_id")
        if scope.is_unrestricted:
            clause = "TRUE"
        where = [clause]
        if action:
            where.append("action = %s")
            params.append(action)
        return self._all(
            "SELECT id, ts, actor_id, company_id, action, entity_type, entity_id, details FROM audit_log "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
            f"WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT %s OFFSET %s", params + [limit, offset])

    def verify_chain(self) -> tuple[bool, int | None]:
        """Recompute every hash in order. Returns (ok, first_bad_id)."""
        prev = "0" * 64
        for r in self._all("SELECT id, actor_id, company_id, action, entity_type, entity_id, details::text AS details, "
                           "prev_hash, hash FROM audit_log ORDER BY id"):
            if r["prev_hash"] != prev:
                return False, r["id"]
            payload = "|".join([prev, str(r["actor_id"] or ""), str(r["company_id"] or ""), r["action"],
                                r["entity_type"] or "", r["entity_id"] or "", r["details"]])
            if hashlib.sha256(payload.encode()).hexdigest() != r["hash"]:
                return False, r["id"]
            prev = r["hash"]
        return True, None
