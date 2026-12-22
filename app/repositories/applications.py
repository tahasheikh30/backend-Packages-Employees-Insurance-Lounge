"""Purchase requests. Employees reach only their own (by person AND by company scope). Underwriters reach the applications of their
provider grants, HR reaches the operational view of their company; both still pass an AccessScope."""

from __future__ import annotations

import json
from collections.abc import Sequence, Set
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg2

from app.domain.access import AccessScope
from app.domain.claim import DocumentInfo
from app.repositories.base import Repository, scope_clause

_COLS = (
    "a.id, a.company_id, a.employment_id, a.plan_id, a.status, a.details, a.premium_gross, a.discount_percent, a.premium_net, a.premium_charges, "
    "a.premium_period, a.frequency, a.insured_dependent_id, a.insured_declared_at, a.review_note, a.reply_note, a.submitted_at, a.version, a.created_at, a.updated_at, "
    "COALESCE((pl.terms->>'takaful')::boolean, false) AS takaful, pl.terms->>'wakala_fee_percent' AS wakala_fee_percent, pl.terms->'documents' AS plan_documents, "
    "pl.name AS plan_name, pl.code AS plan_code, pr.name AS product_name, pr.code AS product_code, pr.category, "
    "EXISTS (SELECT 1 FROM deduction_consents dc WHERE dc.application_id=a.id) AS consent_given"
)
_FROM = (
    "FROM applications a JOIN employments e ON e.id=a.employment_id AND e.company_id=a.company_id "
    "JOIN plans pl ON pl.id=a.plan_id JOIN products pr ON pr.id=pl.product_id"
)


OPEN_STATUSES = ("submitted", "in_review", "info_requested", "approved")
ENROLLED_STATUSES = (*OPEN_STATUSES, "issued")
_REVIEW_COLS = (
    f"{_COLS}, pr.provider_id, e.work_email, e.employee_no, e.department, e.grade, p.mobile, c.name AS company_name, "
    "p.full_name AS employee_name, p.cnic_last4, p.date_of_birth AS employee_dob, a.reviewed_at"
)
_REVIEW_FROM = f"{_FROM} JOIN persons p ON p.id=e.person_id JOIN companies c ON c.id=a.company_id"


def _like(text: str) -> str:
    """A user's search text as a literal LIKE pattern: the wildcard characters lose their meaning."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class ApplicationRepository(Repository):
    def create(
        self,
        *,
        company_id: UUID,
        employment_id: UUID,
        plan_id: UUID,
        details: dict[str, Any],
        gross: Decimal,
        discount: Decimal,
        net: Decimal,
        period: str,
        frequency: str,
        now: Any,
        insured_dependent_id: UUID | None = None,
        charges: Any = 0,
        insured_declared_at: Any = None,
    ) -> UUID:
        return self._value(
            UUID,
            "INSERT INTO applications (company_id, employment_id, plan_id, status, details, premium_gross, discount_percent, premium_net, "
            "premium_period, frequency, submitted_at, insured_dependent_id, insured_declared_at, premium_charges) "
            "VALUES (%s,%s,%s,'submitted',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (company_id, employment_id, plan_id, json.dumps(details, default=str), gross, discount, net, period, frequency, now,
             insured_dependent_id, insured_declared_at, charges),
        )

    def add_member(self, company_id: UUID, application_id: UUID, dependent_id: UUID | None) -> None:
        self._exec(
            "INSERT INTO application_members (company_id, application_id, dependent_id) VALUES (%s,%s,%s)",
            (company_id, application_id, dependent_id),
        )

    def members(self, scope: AccessScope, application_id: UUID) -> list[dict[str, Any]]:
        """Who is covered. The employee themself (no dependent row) is named from their person record."""
        return self.members_of(scope, [application_id]).get(application_id, [])

    def members_of(self, scope: AccessScope, application_ids: Sequence[UUID]) -> dict[UUID, list[dict[str, Any]]]:
        """The same for several applications at once, keyed by application."""
        if not application_ids:
            return {}
        clause, params = scope_clause(scope, "m.company_id")
        rows = self._all(
            "SELECT m.application_id, m.dependent_id, d.relation, COALESCE(d.full_name, p.full_name) AS full_name, (m.dependent_id IS NOT NULL AND m.dependent_id=a.insured_dependent_id) AS insured "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
            "FROM application_members m JOIN applications a ON a.id=m.application_id AND a.company_id=m.company_id "
            "JOIN employments e ON e.id=a.employment_id AND e.company_id=a.company_id JOIN persons p ON p.id=e.person_id "
            f"LEFT JOIN dependents d ON d.id=m.dependent_id WHERE {clause} AND m.application_id = ANY(%s::uuid[]) "
            "ORDER BY d.relation NULLS FIRST, 4",
            params + [list(application_ids)],
        )
        out: dict[UUID, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r.pop("application_id"), []).append(r)
        return out

    def list_for_person(self, scope: AccessScope, person_id: UUID, *, limit: int, offset: int) -> list[dict[str, Any]]:
        clause, params = scope_clause(scope, "a.company_id")
        return self._all(
            f"SELECT {_COLS} {_FROM} WHERE {clause} AND e.person_id=%s ORDER BY a.created_at DESC, a.id LIMIT %s OFFSET %s",
            params + [person_id, limit, offset],
        )

    def get_for_person(
        self, scope: AccessScope, person_id: UUID, application_id: UUID, *, for_update: bool = False
    ) -> dict[str, Any] | None:
        clause, params = scope_clause(scope, "a.company_id")
        suffix = " FOR UPDATE OF a" if for_update else ""
        return self._one(
            f"SELECT {_COLS} {_FROM} WHERE {clause} AND e.person_id=%s AND a.id=%s{suffix}", params + [person_id, application_id]
        )

    def set_status(self, application_id: UUID, status: str, version: int) -> bool:
        return (
            self._exec(
                "UPDATE applications SET status=%s, version=version+1, updated_at=now() WHERE id=%s AND version=%s",
                (status, application_id, version),
            )
            == 1
        )

    def reply(self, application_id: UUID, version: int, message: str, now: Any) -> bool:
        return (
            self._exec(
                "UPDATE applications SET status='submitted', reply_note=%s, version=version+1, updated_at=%s "
                "WHERE id=%s AND version=%s AND status='info_requested'",
                (message, now, application_id, version),
            )
            == 1
        )

    def active_employments(self, person_id: UUID) -> list[dict[str, Any]]:
        return self._all(
            "SELECT e.id, e.company_id, e.work_email FROM employments e JOIN companies c ON c.id=e.company_id "
            "WHERE e.person_id=%s AND e.status='active' AND c.is_active ORDER BY e.created_at",
            (person_id,),
        )

    # ------------------------------------------------------------------ underwriting
    def queue(self, scope: AccessScope, provider_ids: Set[UUID] | None, statuses: tuple[str, ...], *, limit: int, offset: int
              ) -> tuple[list[dict[str, Any]], int]:
        clause, params = scope_clause(scope, "a.company_id")
        where, params = [clause, "a.status = ANY(%s::text[])"], params + [list(statuses)]
        if provider_ids is not None:
            where.append("pr.provider_id = ANY(%s::uuid[])")
            params.append(list(provider_ids))
        total = self._value(int, f"SELECT count(*) {_REVIEW_FROM} WHERE {' AND '.join(where)}", params)  # nosec B608 - fixed fragments only
        rows = self._all(
            f"SELECT {_REVIEW_COLS} {_REVIEW_FROM} WHERE {' AND '.join(where)} ORDER BY a.submitted_at, a.id LIMIT %s OFFSET %s",  # nosec B608
            params + [limit, offset],
        )
        return rows, int(total)

    def get_for_review(self, scope: AccessScope, provider_ids: Set[UUID] | None, application_id: UUID, *, for_update: bool = False
                       ) -> dict[str, Any] | None:
        clause, params = scope_clause(scope, "a.company_id")
        where, params = [clause, "a.id = %s"], params + [application_id]
        if provider_ids is not None:
            where.append("pr.provider_id = ANY(%s::uuid[])")
            params.append(list(provider_ids))
        suffix = " FOR UPDATE OF a" if for_update else ""
        return self._one(f"SELECT {_REVIEW_COLS} {_REVIEW_FROM} WHERE {' AND '.join(where)}{suffix}", params)  # nosec B608

    def identity_for_application(self, application_id: UUID) -> dict[str, Any] | None:
        """The employee's encrypted CNIC. Only for the underwriting email, which seals it again before it is queued."""
        return self._one("SELECT p.cnic_enc, p.gender, p.profile_enc FROM applications a JOIN employments e ON e.id=a.employment_id AND e.company_id=a.company_id "
                         "JOIN persons p ON p.id=e.person_id WHERE a.id=%s", (application_id,))

    def claim_notification(self, application_id: UUID, now: Any) -> bool:
        """Mark underwriting as told. True only the first time, so a retry never sends a second email."""
        return self._scalar("UPDATE applications SET staff_notified_at=%s WHERE id=%s AND staff_notified_at IS NULL RETURNING id",
                            (now, application_id)) is not None

    def documents_with_content(self, application_id: UUID) -> list[dict[str, Any]]:
        return self._all("SELECT kind, mime_type, content_enc FROM application_documents WHERE application_id=%s ORDER BY kind",
                         (application_id,))

    def members_for_review(self, application_id: UUID) -> list[dict[str, Any]]:
        """Reviewers also need dates of birth. Reached only after get_for_review has checked the caller's scope."""
        return self._all(
            "SELECT d.relation, d.id_number_enc, COALESCE(d.full_name, p.full_name) AS full_name, COALESCE(d.date_of_birth, p.date_of_birth) AS date_of_birth, "
            "(m.dependent_id IS NOT NULL AND m.dependent_id=a.insured_dependent_id) AS insured "
            "FROM application_members m JOIN applications a ON a.id=m.application_id AND a.company_id=m.company_id "
            "JOIN employments e ON e.id=a.employment_id AND e.company_id=a.company_id JOIN persons p ON p.id=e.person_id "
            "LEFT JOIN dependents d ON d.id=m.dependent_id WHERE m.application_id=%s ORDER BY d.relation NULLS FIRST, 2",
            (application_id,),
        )

    def review(self, application_id: UUID, status: str, version: int, *, reviewer_id: UUID, note: str | None, now: Any) -> bool:
        return (
            self._exec(
                "UPDATE applications SET status=%s, version=version+1, updated_at=%s, reviewed_by=%s, reviewed_at=%s, "
                "review_note=COALESCE(%s, review_note), reply_note=CASE WHEN %s='info_requested' THEN NULL ELSE reply_note END "
                "WHERE id=%s AND version=%s",
                (status, now, reviewer_id, now, note, status, application_id, version),
            )
            == 1
        )

    # ------------------------------------------------------------------ HR
    def enrollments(self, scope: AccessScope, company_id: UUID, *, statuses: tuple[str, ...], q: str | None, limit: int, offset: int
                    ) -> tuple[list[dict[str, Any]], int]:
        """Operational facts only: no answers from the form, no dependent names, no identity numbers."""
        clause, params = scope_clause(scope, "a.company_id")
        where, params = [clause, "a.company_id = %s", "a.status = ANY(%s::text[])"], params + [company_id, list(statuses)]
        if q:
            where.append("(p.full_name ILIKE %s ESCAPE '\\' OR e.employee_no ILIKE %s ESCAPE '\\')")
            params += [_like(q), _like(q)]
        base = f"{_FROM} JOIN persons p ON p.id=e.person_id LEFT JOIN policies pol ON pol.application_id=a.id WHERE {' AND '.join(where)}"
        total = self._value(int, f"SELECT count(*) {base}", params)  # nosec B608 - fixed fragments only, values bound
        rows = self._all(
            "SELECT a.id AS application_id, p.full_name AS employee_name, e.employee_no, e.department, pr.name AS product, pl.name AS plan, "  # nosec B608
            "a.status AS application_status, a.premium_net, a.premium_charges, a.premium_period, a.frequency, a.submitted_at, pol.policy_number, "
            "pol.status AS policy_status, (SELECT count(*) FROM application_members m WHERE m.application_id=a.id) AS members_count "
            f"{base} ORDER BY a.submitted_at, a.id LIMIT %s OFFSET %s",
            params + [limit, offset],
        )
        return rows, int(total)

    # ------------------------------------------------------------------ documents (stored encrypted)
    def put_document(self, company_id: UUID, application_id: UUID, kind: str, info: DocumentInfo, content_enc: bytes,
                     uploaded_by: UUID, now: Any) -> None:
        self._exec(
            "INSERT INTO application_documents (company_id, application_id, kind, filename, mime_type, size_bytes, sha256, "
            "content_enc, uploaded_by, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (application_id, kind) DO UPDATE SET filename=EXCLUDED.filename, mime_type=EXCLUDED.mime_type, "
            "size_bytes=EXCLUDED.size_bytes, sha256=EXCLUDED.sha256, content_enc=EXCLUDED.content_enc, "
            "uploaded_by=EXCLUDED.uploaded_by, created_at=EXCLUDED.created_at",
            (company_id, application_id, kind, info.filename, info.mime_type, info.size_bytes, info.sha256,
             psycopg2.Binary(content_enc), uploaded_by, now),
        )

    def documents(self, application_id: UUID) -> list[dict[str, Any]]:
        return self._all("SELECT kind, filename, mime_type, size_bytes, created_at FROM application_documents "
                         "WHERE application_id=%s ORDER BY kind", (application_id,))

    def document(self, application_id: UUID, kind: str) -> dict[str, Any] | None:
        return self._one("SELECT filename, mime_type, content_enc FROM application_documents WHERE application_id=%s AND kind=%s",
                         (application_id, kind))
