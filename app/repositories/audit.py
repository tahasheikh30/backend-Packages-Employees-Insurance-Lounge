from __future__ import annotations

import hashlib
import json
from typing import Any, NamedTuple
from uuid import UUID

import psycopg2.extras

from app.domain.access import AccessScope
from app.repositories.base import Repository, scope_clause

GENESIS = "0" * 64


class ChainCheck(NamedTuple):
    ok: bool
    first_bad_id: int | None
    last_id: int          # the last entry that checked out
    last_hash: str


class AuditRepository(Repository):
    def append(self, *, actor_id: UUID | None, company_id: UUID | None, action: str,
               entity_type: str | None = None, entity_id: str | None = None, details: dict[str, Any] | None = None) -> None:
        self._exec("INSERT INTO audit_log (actor_id, company_id, action, entity_type, entity_id, details) "
                   "VALUES (%s,%s,%s,%s,%s,%s)",
                   (actor_id, company_id, action, entity_type, entity_id, json.dumps(details or {}, default=str)))

    def sign_ins(self, user_id: UUID, *, limit: int) -> list[dict[str, Any]]:
        return self._all("SELECT ts, details FROM audit_log WHERE actor_id=%s AND action='auth.login' ORDER BY id DESC LIMIT %s",
                         (user_id, limit))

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

    def verify_chain(self, after_id: int = 0, prev_hash: str = GENESIS) -> ChainCheck:
        """Recompute the hashes of the entries after `after_id`, whose own hash is `prev_hash` (the default is the whole chain).
        Rows are streamed, so memory stays flat however long the history is."""
        prev, last_id = prev_hash, after_id
        with self.conn.cursor(name="audit_chain", cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.itersize = 2000
            cur.execute("SELECT id, actor_id, company_id, action, entity_type, entity_id, details::text AS details, prev_hash, hash "
                        "FROM audit_log WHERE id > %s ORDER BY id", (after_id,))
            for r in cur:
                payload = "|".join([prev, str(r["actor_id"] or ""), str(r["company_id"] or ""), r["action"],
                                    r["entity_type"] or "", r["entity_id"] or "", r["details"]])
                if r["prev_hash"] != prev or hashlib.sha256(payload.encode()).hexdigest() != r["hash"]:
                    return ChainCheck(False, r["id"], last_id, prev)
                prev, last_id = r["hash"], r["id"]
        return ChainCheck(True, None, last_id, prev)
