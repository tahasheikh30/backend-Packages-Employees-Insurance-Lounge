"""Purchase requests. Employees reach only their own (by person AND by company scope); underwriting reads arrive in week 4."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import AccessScope
from app.repositories.base import Repository, scope_clause

_COLS = (
    "a.id, a.company_id, a.employment_id, a.plan_id, a.status, a.details, a.premium_gross, a.discount_percent, a.premium_net, "
    "a.premium_period, a.frequency, a.review_note, a.submitted_at, a.version, a.created_at, a.updated_at, "
    "pl.name AS plan_name, pl.code AS plan_code, pr.name AS product_name, pr.code AS product_code, pr.category"
)
_FROM = (
    "FROM applications a JOIN employments e ON e.id=a.employment_id AND e.company_id=a.company_id "
    "JOIN plans pl ON pl.id=a.plan_id JOIN products pr ON pr.id=pl.product_id"
)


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
    ) -> UUID:
        return self._scalar(
            "INSERT INTO applications (company_id, employment_id, plan_id, status, details, premium_gross, discount_percent, premium_net, "
            "premium_period, frequency, submitted_at) VALUES (%s,%s,%s,'submitted',%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (company_id, employment_id, plan_id, json.dumps(details, default=str), gross, discount, net, period, frequency, now),
        )

    def add_member(self, company_id: UUID, application_id: UUID, dependent_id: UUID | None) -> None:
        self._exec(
            "INSERT INTO application_members (company_id, application_id, dependent_id) VALUES (%s,%s,%s)",
            (company_id, application_id, dependent_id),
        )

    def members(self, scope: AccessScope, application_id: UUID) -> list[dict[str, Any]]:
        """Who is covered. The employee themself (no dependent row) is named from their person record."""
        clause, params = scope_clause(scope, "m.company_id")
        return self._all(
            "SELECT m.dependent_id, d.relation, COALESCE(d.full_name, p.full_name) AS full_name "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
            "FROM application_members m JOIN applications a ON a.id=m.application_id AND a.company_id=m.company_id "
            "JOIN employments e ON e.id=a.employment_id AND e.company_id=a.company_id JOIN persons p ON p.id=e.person_id "
            f"LEFT JOIN dependents d ON d.id=m.dependent_id WHERE {clause} AND m.application_id=%s "
            "ORDER BY d.relation NULLS FIRST, 3",
            params + [application_id],
        )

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

    def active_employments(self, person_id: UUID) -> list[dict[str, Any]]:
        return self._all("SELECT id, company_id FROM employments WHERE person_id=%s AND status='active' ORDER BY created_at", (person_id,))
