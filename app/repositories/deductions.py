"""Payroll deduction consents and lines. Lines are written when a policy is issued and moved by HR approval."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import AccessScope
from app.domain.deduction import Instalment
from app.domain.money import Money
from app.domain.payroll import ExportRow
from app.repositories.base import Repository, scope_clause


class DeductionRepository(Repository):
    # ------------------------------------------------------------------ consent
    def consent(self, application_id: UUID) -> dict[str, Any] | None:
        return self._one(
            "SELECT text_version, instalments, consented_at FROM deduction_consents WHERE application_id=%s", (application_id,)
        )

    def create_consent(
        self, *, company_id: UUID, employment_id: UUID, application_id: UUID, text_version: str, instalments: int, ip: str | None, now: Any
    ) -> None:
        self._exec(
            "INSERT INTO deduction_consents (company_id, employment_id, application_id, text_version, instalments, consent_ip, consented_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (company_id, employment_id, application_id, text_version, instalments, ip, now),
        )

    # ------------------------------------------------------------------ lines
    def create_lines(self, *, company_id: UUID, employment_id: UUID, policy_id: UUID, items: list[Instalment]) -> None:
        for item in items:
            self._exec(
                "INSERT INTO deduction_lines (company_id, employment_id, policy_id, period, amount) VALUES (%s,%s,%s,%s,%s)",
                (company_id, employment_id, policy_id, item.period, item.amount.amount),
            )

    def for_policy(self, policy_id: UUID) -> list[dict[str, Any]]:
        return self._all("SELECT period, amount, status FROM deduction_lines WHERE policy_id=%s ORDER BY period", (policy_id,))

    def period_summary(self, scope: AccessScope, company_id: UUID, period: date) -> tuple[dict[str, int], Decimal]:
        """Counts per status (every status) and the money still expected (cancelled lines do not count)."""
        clause, params = scope_clause(scope, "dl.company_id")
        rows = self._all(
            f"SELECT dl.status, count(*) AS n, COALESCE(sum(dl.amount), 0) AS amount FROM deduction_lines dl "  # nosec B608 - fixed fragments only
            f"WHERE {clause} AND dl.company_id=%s AND dl.period=%s GROUP BY dl.status",
            params + [company_id, period],
        )
        by_status = {r["status"]: int(r["n"]) for r in rows}
        return by_status, sum((Decimal(r["amount"]) for r in rows if r["status"] != "cancelled"), Decimal(0))

    def for_period(self, scope: AccessScope, company_id: UUID, period: date, *, limit: int, offset: int) -> list[dict[str, Any]]:
        clause, params = scope_clause(scope, "dl.company_id")
        return self._all(
            "SELECT dl.id, e.employee_no, p.full_name AS employee_name, pol.policy_number, pr.name AS product, dl.amount, dl.status "  # nosec B608
            "FROM deduction_lines dl JOIN employments e ON e.id=dl.employment_id AND e.company_id=dl.company_id JOIN persons p ON p.id=e.person_id "
            "JOIN policies pol ON pol.id=dl.policy_id AND pol.company_id=dl.company_id JOIN plans pl ON pl.id=pol.plan_id "
            f"JOIN products pr ON pr.id=pl.product_id WHERE {clause} AND dl.company_id=%s AND dl.period=%s "
            "ORDER BY e.employee_no, pol.policy_number, dl.id LIMIT %s OFFSET %s",
            params + [company_id, period, limit, offset],
        )

    def approve_period(self, scope: AccessScope, company_id: UUID, period: date, *, user_id: UUID, now: Any) -> tuple[int, Decimal]:
        """One statement, so a concurrent approval cannot count the same line twice."""
        clause, params = scope_clause(scope, "company_id")
        rows = self._all(
            "UPDATE deduction_lines SET status='approved', approved_by=%s, approved_at=%s, version=version+1 "  # nosec B608 - fixed fragments only
            f"WHERE {clause} AND company_id=%s AND period=%s AND status='scheduled' RETURNING amount",
            [user_id, now] + params + [company_id, period],
        )
        return len(rows), sum((Decimal(r["amount"]) for r in rows), Decimal(0))

    def approved_rows(self, scope: AccessScope, company_id: UUID, period: date) -> list[ExportRow]:
        return self._export_rows(scope, company_id, period, ["approved"])

    def due_rows(self, company_id: UUID, period: date) -> list[ExportRow]:
        """Everything payroll has still to take that month, approved or not: what the scheduled email lists."""
        return self._export_rows(AccessScope.everything(), company_id, period, ["scheduled", "approved"])

    def _export_rows(self, scope: AccessScope, company_id: UUID, period: date, statuses: list[str]) -> list[ExportRow]:
        clause, params = scope_clause(scope, "dl.company_id")
        rows = self._all(
            "SELECT e.employee_no, p.full_name, e.department, pol.policy_number, pr.name AS product, pl.name AS plan, dl.period, dl.amount, c.name AS company "  # nosec B608
            "FROM deduction_lines dl JOIN employments e ON e.id=dl.employment_id AND e.company_id=dl.company_id JOIN persons p ON p.id=e.person_id "
            "JOIN policies pol ON pol.id=dl.policy_id AND pol.company_id=dl.company_id JOIN plans pl ON pl.id=pol.plan_id "
            "JOIN products pr ON pr.id=pl.product_id JOIN companies c ON c.id=dl.company_id "
            f"WHERE {clause} AND dl.company_id=%s AND dl.period=%s AND dl.status = ANY(%s) ORDER BY e.employee_no, pol.policy_number, dl.id",
            params + [company_id, period, statuses],
        )
        return [
            ExportRow(
                r["employee_no"],
                r["full_name"],
                r["department"] or "",
                r["policy_number"] or "",
                r["product"],
                r["plan"],
                r["period"],
                Money(r["amount"]),
                r["company"],
            )
            for r in rows
        ]

    def approved_lines(self, scope: AccessScope, company_id: UUID, period: date) -> dict[tuple[str, str], dict[str, Any]]:
        """The lines waiting for payroll's answer, by (employee number, policy number)."""
        clause, params = scope_clause(scope, "dl.company_id")
        rows = self._all(
            "SELECT dl.id, dl.amount, e.employee_no, pol.policy_number FROM deduction_lines dl "  # nosec B608 - fixed fragments only
            "JOIN employments e ON e.id=dl.employment_id AND e.company_id=dl.company_id "
            "JOIN policies pol ON pol.id=dl.policy_id AND pol.company_id=dl.company_id "
            f"WHERE {clause} AND dl.company_id=%s AND dl.period=%s AND dl.status='approved'",
            params + [company_id, period],
        )
        return {(r["employee_no"], r["policy_number"] or ""): r for r in rows}

    def line_exists(self, scope: AccessScope, company_id: UUID, period: date, employee_no: str, policy_number: str) -> bool:
        clause, params = scope_clause(scope, "dl.company_id")
        return bool(
            self._scalar(
                "SELECT EXISTS (SELECT 1 FROM deduction_lines dl "  # nosec B608 - fixed fragments only
                "JOIN employments e ON e.id=dl.employment_id AND e.company_id=dl.company_id "
                "JOIN policies pol ON pol.id=dl.policy_id AND pol.company_id=dl.company_id "
                f"WHERE {clause} AND dl.company_id=%s AND dl.period=%s AND e.employee_no=%s AND pol.policy_number=%s)",
                params + [company_id, period, employee_no, policy_number],
            )
        )

    def mark(self, line_ids: list[UUID], status: str, now: Any) -> int:
        """Only lines still approved move, so a concurrent report cannot change a line twice."""
        return self._exec(
            "UPDATE deduction_lines SET status=%s, deducted_at=CASE WHEN %s='deducted' THEN %s ELSE deducted_at END, version=version+1 "
            "WHERE id = ANY(%s::uuid[]) AND status='approved'",
            (status, status, now, line_ids),
        )
