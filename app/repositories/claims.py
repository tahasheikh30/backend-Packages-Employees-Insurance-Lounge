"""Claims and their documents. Every read is limited to the caller's company scope, and the provider's reads to its grants."""

from __future__ import annotations

from collections.abc import Mapping, Set
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg2.errors
import psycopg2.extras

from app.domain.access import AccessScope
from app.domain.claim import DocumentInfo
from app.repositories.base import Repository, scope_clause

_COLS = (
    "c.id, c.company_id, c.employment_id, c.policy_id, c.reference, c.claim_type, c.incident_date, c.description, c.status, c.review_note, "
    "c.routed_provider_id, c.amount_claimed, c.claim_details, c.approved_amount, c.settled_amount, c.decided_at, c.settled_at, pr.code AS product_code, (SELECT a.details->'inputs' FROM applications a WHERE a.id=po.application_id) AS policy_inputs, c.version, c.created_at, c.updated_at, po.policy_number, pr.name AS product_name, pr.category AS product_category, pr.icon AS product_icon, pl.name AS plan_name, "
    "pv.name AS provider_name, pe.full_name AS employee_name, pe.mobile AS employee_mobile, e.employee_no, e.work_email, co.name AS company_name, "
    "(SELECT count(*) FROM claim_documents d WHERE d.claim_id=c.id AND d.company_id=c.company_id) AS documents_count"
)
_FROM = (
    "FROM claims c JOIN policies po ON po.id=c.policy_id AND po.company_id=c.company_id JOIN plans pl ON pl.id=po.plan_id "
    "JOIN products pr ON pr.id=pl.product_id JOIN providers pv ON pv.id=c.routed_provider_id "
    "JOIN employments e ON e.id=c.employment_id AND e.company_id=c.company_id JOIN persons pe ON pe.id=e.person_id "
    "JOIN companies co ON co.id=c.company_id"
)


class ReferenceTaken(Exception):
    """The random claim reference collided with an existing one; the caller draws another."""


class ClaimRepository(Repository):
    def create(
        self,
        *,
        company_id: UUID,
        employment_id: UUID,
        policy_id: UUID,
        provider_id: UUID,
        reference: str,
        claim_type: str,
        incident_date: date,
        description: str | None,
        amount_claimed: Decimal | None,
        details: Mapping[str, str],
        now: datetime,
    ) -> UUID:
        try:
            claim_id = self._value(
                UUID,
                "INSERT INTO claims (company_id, employment_id, policy_id, reference, claim_type, incident_date, description, "
                "routed_provider_id, amount_claimed, claim_details, created_at, updated_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (company_id, employment_id, policy_id, reference, claim_type, incident_date, description, provider_id, amount_claimed,
                 psycopg2.extras.Json(dict(details)), now, now),
            )
            return claim_id
        except psycopg2.errors.UniqueViolation as exc:
            raise ReferenceTaken(reference) from exc

    def open_for_policy(self, policy_id: UUID, claim_type: str) -> int:
        return int(self._scalar(
            "SELECT count(*) FROM claims WHERE policy_id=%s AND claim_type=%s AND status NOT IN ('rejected','closed')", (policy_id, claim_type)))

    # ------------------------------------------------------------------ the employee's own
    def list_for_person(self, scope: AccessScope, person_id: UUID, *, limit: int, offset: int) -> list[dict[str, Any]]:
        clause, params = scope_clause(scope, "c.company_id")
        return self._all(
            f"SELECT {_COLS} {_FROM} WHERE {clause} AND e.person_id=%s ORDER BY c.created_at DESC, c.id LIMIT %s OFFSET %s",  # nosec B608 - fixed fragments only
            params + [person_id, limit, offset],
        )

    def get_for_person(self, scope: AccessScope, person_id: UUID, claim_id: UUID, *, for_update: bool = False) -> dict[str, Any] | None:
        clause, params = scope_clause(scope, "c.company_id")
        suffix = " FOR UPDATE OF c" if for_update else ""
        return self._one(
            f"SELECT {_COLS} {_FROM} WHERE {clause} AND e.person_id=%s AND c.id=%s{suffix}",  # nosec B608 - fixed fragments only
            params + [person_id, claim_id],
        )

    # ------------------------------------------------------------------ the provider's
    @staticmethod
    def _provider_filter(scope: AccessScope, provider_ids: Set[UUID] | None) -> tuple[list[str], list[Any]]:
        clause, params = scope_clause(scope, "c.company_id")
        where = [clause]
        if provider_ids is not None:
            where.append("c.routed_provider_id = ANY(%s::uuid[])")
            params.append(list(provider_ids))
        return where, params

    def queue(
        self, scope: AccessScope, provider_ids: Set[UUID] | None, statuses: tuple[str, ...], *, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        where, params = self._provider_filter(scope, provider_ids)
        where.append("c.status = ANY(%s::text[])")
        params.append(list(statuses))
        total = self._value(int, f"SELECT count(*) FROM claims c WHERE {' AND '.join(where)}", params)  # nosec B608 - fixed fragments only
        rows = self._all(
            f"SELECT {_COLS} {_FROM} WHERE {' AND '.join(where)} ORDER BY c.created_at, c.id LIMIT %s OFFSET %s",  # nosec B608 - fixed fragments only
            params + [limit, offset],
        )
        return rows, int(total)

    def get_for_review(
        self, scope: AccessScope, provider_ids: Set[UUID] | None, claim_id: UUID, *, for_update: bool = False
    ) -> dict[str, Any] | None:
        where, params = self._provider_filter(scope, provider_ids)
        where.append("c.id = %s")
        suffix = " FOR UPDATE OF c" if for_update else ""
        return self._one(f"SELECT {_COLS} {_FROM} WHERE {' AND '.join(where)}{suffix}", params + [claim_id])  # nosec B608 - fixed fragments only

    def set_status(
        self, claim_id: UUID, version: int, status: str, note: str | None, now: datetime, *,
        approved_amount: Decimal | None = None, settled_amount: Decimal | None = None,
    ) -> bool:
        """The note stays as it was when the move carries none. The dates the turnaround is worked from are set once."""
        return (
            self._exec(
                "UPDATE claims SET status=%s, review_note=COALESCE(%s, review_note), version=version+1, updated_at=%s, "
                "approved_amount=COALESCE(%s, approved_amount), settled_amount=COALESCE(%s, settled_amount), "
                "decided_at=CASE WHEN %s IN ('approved','rejected') THEN COALESCE(decided_at, %s) ELSE decided_at END, "
                "settled_at=CASE WHEN %s = 'settled' THEN COALESCE(settled_at, %s) ELSE settled_at END "
                "WHERE id=%s AND version=%s",
                (status, note, now, approved_amount, settled_amount, status, now, status, now, claim_id, version),
            )
            == 1
        )

    # ------------------------------------------------------------------ documents
    def add_document(
        self, company_id: UUID, claim_id: UUID, info: DocumentInfo, content: bytes, uploaded_by: UUID, now: datetime, kind: str = "other"
    ) -> UUID:
        doc_id = self._value(
            UUID,
            "INSERT INTO claim_documents (company_id, claim_id, filename, mime_type, size_bytes, sha256, content, uploaded_by, created_at, kind) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (company_id, claim_id, info.filename, info.mime_type, info.size_bytes, info.sha256, psycopg2.Binary(content), uploaded_by, now, kind),
        )
        return doc_id

    def document(self, claim_id: UUID, document_id: UUID) -> dict[str, Any] | None:
        """One document with its bytes, only if it belongs to that claim."""
        return self._one(
            "SELECT id, claim_id, filename, mime_type, size_bytes, content FROM claim_documents WHERE claim_id=%s AND id=%s",
            (claim_id, document_id),
        )

    def documents_for(self, claim_ids: list[UUID]) -> dict[UUID, list[dict[str, Any]]]:
        rows = self._all(
            "SELECT id, claim_id, filename, mime_type, size_bytes, sha256, created_at, kind FROM claim_documents "
            "WHERE claim_id = ANY(%s::uuid[]) ORDER BY created_at, id",
            (claim_ids,),
        )
        out: dict[UUID, list[dict[str, Any]]] = {cid: [] for cid in claim_ids}
        for r in rows:
            out[r["claim_id"]].append(r)
        return out
