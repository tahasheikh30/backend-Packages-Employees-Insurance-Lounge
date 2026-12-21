"""Policies: created (waiting for a number) when an application is approved, activated by the underwriter."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import UUID

import psycopg2.errors

from app.domain.access import AccessScope
from app.domain.errors import Conflict
from app.repositories.base import Repository, scope_clause

_COLS = (
    "po.id, po.company_id, po.application_id, po.status, po.policy_number, po.start_date, po.end_date, po.premium_net, a.premium_charges, po.version, "
    "po.provider_id, po.employment_id, po.issued_at, pr.code AS product_code, a.frequency, a.premium_period, COALESCE((pl.terms->>'takaful')::boolean, false) AS takaful, pl.name AS plan_name, pr.name AS product_name, pr.category AS product_category, pr.icon AS product_icon, pv.name AS provider_name"
)
_FROM = (
    "FROM policies po JOIN applications a ON a.id=po.application_id AND a.company_id=po.company_id "
    "JOIN plans pl ON pl.id=po.plan_id JOIN products pr ON pr.id=pl.product_id JOIN providers pv ON pv.id=po.provider_id"
)
_TAKEN = "That policy number is already used for this provider"


class PolicyRepository(Repository):
    def create_pending(
        self, *, company_id: UUID, employment_id: UUID, application_id: UUID, plan_id: UUID, provider_id: UUID, premium_net: Any
    ) -> UUID:
        return self._scalar(
            "INSERT INTO policies (company_id, employment_id, application_id, plan_id, provider_id, premium_net) "
            "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
            (company_id, employment_id, application_id, plan_id, provider_id, premium_net),
        )

    def discard_pending(self, application_id: UUID) -> int:
        """A policy still waiting for its number has no number, dates or deductions, and the schema only allows a missing number while
        it is pending, so it is removed (not cancelled) when its application is withdrawn."""
        return self._exec("DELETE FROM policies WHERE application_id=%s AND status='pending_number'", (application_id,))

    def for_application(self, application_id: UUID, *, for_update: bool = False) -> dict[str, Any] | None:
        suffix = " FOR UPDATE OF po" if for_update else ""
        return self._one(f"SELECT {_COLS} {_FROM} WHERE po.application_id=%s{suffix}", (application_id,))

    def get_for_provider(self, provider_ids: set[UUID] | None, policy_id: UUID, *, for_update: bool = False) -> dict[str, Any] | None:
        where, params = ["po.id = %s"], [policy_id]
        if provider_ids is not None:
            where.append("po.provider_id = ANY(%s::uuid[])")
            params.append(list(provider_ids))
        suffix = " FOR UPDATE OF po" if for_update else ""
        return self._one(f"SELECT {_COLS} {_FROM} WHERE {' AND '.join(where)}{suffix}", params)  # nosec B608 - fixed fragments only

    def activate(self, policy_id: UUID, version: int, *, number: str, start: date, end: date, issued_by: UUID, now: Any) -> None:
        self._write(
            "UPDATE policies SET status='active', policy_number=%s, start_date=%s, end_date=%s, issued_by=%s, issued_at=%s, version=version+1 "
            "WHERE id=%s AND version=%s AND status='pending_number'",
            (number, start, end, issued_by, now, policy_id, version),
        )

    def amend(self, policy_id: UUID, version: int, *, number: str, start: date, end: date) -> None:
        self._write(
            "UPDATE policies SET policy_number=%s, start_date=%s, end_date=%s, version=version+1 WHERE id=%s AND version=%s AND status='active'",
            (number, start, end, policy_id, version),
        )

    def _write(self, sql: str, params: tuple[Any, ...]) -> None:
        try:
            changed = self._exec(sql, params)
        except psycopg2.errors.UniqueViolation as exc:
            raise Conflict(_TAKEN) from exc
        if changed != 1:
            raise Conflict("The policy was changed by someone else; reload and try again")

    # ------------------------------------------------------------------ the employee's wallet
    def list_for_person(self, scope: AccessScope, person_id: UUID) -> list[dict[str, Any]]:
        clause, params = scope_clause(scope, "po.company_id")
        return self._all(
            f"SELECT {_COLS} {_FROM} JOIN employments e ON e.id=po.employment_id AND e.company_id=po.company_id "  # nosec B608 - fixed fragments only
            f"WHERE {clause} AND e.person_id=%s ORDER BY po.created_at DESC, po.id",
            params + [person_id],
        )

    def get_for_person(self, scope: AccessScope, person_id: UUID, policy_id: UUID) -> dict[str, Any] | None:
        clause, params = scope_clause(scope, "po.company_id")
        return self._one(
            f"SELECT {_COLS} {_FROM} JOIN employments e ON e.id=po.employment_id AND e.company_id=po.company_id "  # nosec B608 - fixed fragments only
            f"WHERE {clause} AND e.person_id=%s AND po.id=%s",
            params + [person_id, policy_id],
        )

    # ------------------------------------------------------------------ lifecycle (the daily run)
    def ended(self, today: date) -> list[dict[str, Any]]:
        """Active policies whose last day has passed, locked for the run."""
        return self._all(
            "SELECT po.id, po.company_id, po.policy_number, po.end_date, po.version, e.work_email, pr.name AS product_name "
            "FROM policies po JOIN employments e ON e.id=po.employment_id AND e.company_id=po.company_id "
            "JOIN plans pl ON pl.id=po.plan_id JOIN products pr ON pr.id=pl.product_id "
            "WHERE po.status='active' AND po.end_date < %s ORDER BY po.end_date, po.id FOR UPDATE OF po", (today,))

    def expire(self, policy_id: UUID, version: int) -> bool:
        return self._exec("UPDATE policies SET status='expired', version=version+1 WHERE id=%s AND version=%s AND status='active'",
                          (policy_id, version)) == 1

    def cancel_deductions_after(self, policy_id: UUID, end: date) -> int:
        """Instalments not yet taken that fall after the policy's last day are not owed."""
        return self._exec("UPDATE deduction_lines SET status='cancelled', version=version+1 "
                          "WHERE policy_id=%s AND status='scheduled' AND period > %s", (policy_id, end))

    def ending_within(self, today: date, days: int) -> list[dict[str, Any]]:
        rows = self._all(
            "SELECT po.id, po.company_id, po.policy_number, po.end_date, e.work_email, pr.name AS product_name, pl.name AS plan_name, "
            "COALESCE((SELECT array_agg(r.days) FROM policy_reminders r WHERE r.policy_id=po.id), '{}') AS sent "
            "FROM policies po JOIN employments e ON e.id=po.employment_id AND e.company_id=po.company_id "
            "JOIN plans pl ON pl.id=po.plan_id JOIN products pr ON pr.id=pl.product_id "
            "WHERE po.status='active' AND po.end_date >= %s AND po.end_date <= %s ORDER BY po.end_date, po.id",
            (today, today + timedelta(days=days)))
        return rows

    def mark_reminded(self, company_id: UUID, policy_id: UUID, days: int, now: Any) -> bool:
        return self._exec("INSERT INTO policy_reminders (company_id, policy_id, days, sent_at) VALUES (%s,%s,%s,%s) "
                          "ON CONFLICT DO NOTHING", (company_id, policy_id, days, now)) == 1
