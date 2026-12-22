"""The figures on the staff dashboard. Each query adds up in the database and returns a handful of rows, however many records there are.

Every method takes the scope of the permission it belongs to, so a figure never counts something its reader could not open."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.domain.access import AccessScope, ProviderScope
from app.domain.records import Row, Rows
from app.repositories.base import Repository, provider_clause, scope_clause

_APPLICATIONS = "FROM applications a JOIN plans pl ON pl.id=a.plan_id JOIN products pr ON pr.id=pl.product_id"
# A monthly price is paid twelve times a year; a trip is paid once.
_ANNUAL = "sum(po.premium_net * CASE a.premium_period WHEN 'month' THEN 12 ELSE 1 END)"
_POLICIES = "FROM policies po JOIN applications a ON a.id=po.application_id AND a.company_id=po.company_id"
_BY_PRODUCT = "JOIN plans pl ON pl.id=po.plan_id JOIN products pr ON pr.id=pl.product_id"


class DashboardRepository(Repository):
    def _per_month(self, sql: str, params: Any) -> dict[str, int]:
        """The counts of a query that returns a `month` ('2026-12') and `n`."""
        return {r["month"]: r["n"] for r in self._all(sql, params)}

    # ------------------------------------------------------------------ requests (the insurer's side)
    def requests_waiting(self, scope: ProviderScope, statuses: tuple[str, ...]) -> Rows:
        clause, params = provider_clause(scope, "pr.provider_id")
        return self._all(
            f"SELECT a.status, count(*) AS n, min(a.submitted_at) AS oldest {_APPLICATIONS} "  # nosec B608 - fixed fragments only
            f"WHERE {clause} AND a.status = ANY(%s::text[]) GROUP BY a.status", [*params, list(statuses)])

    def requests_received(self, scope: ProviderScope, since: date) -> dict[str, int]:
        clause, params = provider_clause(scope, "pr.provider_id")
        return self._per_month(
            f"SELECT to_char(a.submitted_at AT TIME ZONE 'UTC', 'YYYY-MM') AS month, count(*) AS n {_APPLICATIONS} "  # nosec B608 - fixed fragments only
            f"WHERE {clause} AND a.submitted_at >= %s GROUP BY 1", [*params, since])

    def policies_issued(self, scope: ProviderScope, since: date) -> dict[str, int]:
        clause, params = provider_clause(scope, "po.provider_id")
        return self._per_month(
            "SELECT to_char(po.issued_at AT TIME ZONE 'UTC', 'YYYY-MM') AS month, count(*) AS n FROM policies po "  # nosec B608 - fixed fragments only
            f"WHERE {clause} AND po.issued_at >= %s GROUP BY 1", [*params, since])

    def days_to_issue(self, scope: ProviderScope, since: date) -> float | None:
        """The average wait from a request to its policy, for policies issued since then."""
        clause, params = provider_clause(scope, "po.provider_id")
        return self._optional(
            float, f"SELECT (avg(extract(epoch FROM po.issued_at - a.submitted_at)) / 86400)::float {_POLICIES} "  # nosec B608
                   f"WHERE {clause} AND po.issued_at >= %s", [*params, since])

    # ------------------------------------------------------------------ the book of policies
    def policy_totals(self, companies: AccessScope, providers: ProviderScope, today: date, ending_by: date) -> Row:
        clause, params = scope_clause(companies, "po.company_id")
        provider, provider_params = provider_clause(providers, "po.provider_id")
        row = self._one(
            "SELECT count(*) FILTER (WHERE po.status='active') AS active, count(*) FILTER (WHERE po.status='pending_number') AS awaiting_number, "  # nosec B608
            "count(*) FILTER (WHERE po.status='active' AND po.end_date BETWEEN %s AND %s) AS ending_soon, "
            "count(*) FILTER (WHERE po.status='active' AND po.cancellation_requested_at IS NOT NULL) AS cancellation_requests, "
            f"COALESCE({_ANNUAL} FILTER (WHERE po.status='active'), 0) AS annual_premium {_POLICIES} "
            f"WHERE {clause} AND {provider} AND po.status IN ('active','pending_number')", [today, ending_by, *params, *provider_params])
        assert row is not None
        return row

    def policies_by_product(self, companies: AccessScope, providers: ProviderScope) -> Rows:
        clause, params = scope_clause(companies, "po.company_id")
        provider, provider_params = provider_clause(providers, "po.provider_id")
        return self._all(
            f"SELECT pr.name, count(*) AS policies, {_ANNUAL} AS annual_premium {_POLICIES} {_BY_PRODUCT} "  # nosec B608 - fixed fragments only
            f"WHERE {clause} AND {provider} AND po.status='active' GROUP BY pr.id, pr.name ORDER BY policies DESC, pr.name",
            [*params, *provider_params])

    # ------------------------------------------------------------------ claims
    def claims_open(self, scope: ProviderScope, statuses: tuple[str, ...]) -> Rows:
        clause, params = provider_clause(scope, "c.routed_provider_id")
        return self._all(f"SELECT c.status, count(*) AS n, min(c.created_at) AS oldest FROM claims c "  # nosec B608 - fixed fragments only
                         f"WHERE {clause} AND c.status = ANY(%s::text[]) GROUP BY c.status", [*params, list(statuses)])

    def claims_reported(self, scope: ProviderScope, since: date) -> dict[str, int]:
        clause, params = provider_clause(scope, "c.routed_provider_id")
        return self._per_month(
            "SELECT to_char(c.created_at AT TIME ZONE 'UTC', 'YYYY-MM') AS month, count(*) AS n FROM claims c "  # nosec B608 - fixed fragments only
            f"WHERE {clause} AND c.created_at >= %s GROUP BY 1", [*params, since])

    def claims_settled(self, scope: ProviderScope, since: date) -> Row:
        clause, params = provider_clause(scope, "c.routed_provider_id")
        row = self._one("SELECT count(*) AS n, COALESCE(sum(c.settled_amount), 0) AS amount, "  # nosec B608 - fixed fragments only
                        "(avg(extract(epoch FROM c.settled_at - c.created_at)) / 86400)::float AS days "
                        f"FROM claims c WHERE {clause} AND c.settled_at >= %s", [*params, since])
        assert row is not None
        return row

    # ------------------------------------------------------------------ people and payroll (the employer's side)
    def take_up(self, scope: AccessScope, *, by_company: bool) -> Rows:
        """Active employees, and how many of them hold at least one active policy, per company or per department."""
        clause, params = scope_clause(scope, "e.company_id")
        name = "co.name" if by_company else "COALESCE(NULLIF(btrim(e.department), ''), 'No department')"
        return self._all(
            f"SELECT {name} AS name, count(*) AS employees, count(held.employment_id) AS covered FROM employments e "  # nosec B608
            "JOIN companies co ON co.id=e.company_id "
            "LEFT JOIN (SELECT DISTINCT employment_id FROM policies WHERE status='active') held ON held.employment_id=e.id "
            f"WHERE {clause} AND e.status='active' GROUP BY 1 ORDER BY employees DESC, 1", params)

    def deductions_by_month(self, scope: AccessScope, first: date, last: date) -> Rows:
        clause, params = scope_clause(scope, "dl.company_id")
        return self._all(
            "SELECT to_char(dl.period, 'YYYY-MM') AS month, dl.status, count(*) AS n, sum(dl.amount) AS amount FROM deduction_lines dl "  # nosec B608
            f"WHERE {clause} AND dl.period BETWEEN %s AND %s AND dl.status<>'cancelled' GROUP BY 1, 2", [*params, first, last])

    # ------------------------------------------------------------------ the Securities desk and administration
    def securities_open(self, statuses: tuple[str, ...]) -> Rows:
        return self._all("SELECT status, count(*) AS n, min(created_at) AS oldest FROM securities_requests WHERE status = ANY(%s::text[]) "
                         "GROUP BY status", (list(statuses),))

    def securities_received(self, since: date) -> dict[str, int]:
        return self._per_month("SELECT to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM') AS month, count(*) AS n "
                               "FROM securities_requests WHERE created_at >= %s GROUP BY 1", (since,))

    def accounts(self, now: datetime, signed_in_since: datetime) -> Row:
        row = self._one(
            "SELECT count(*) FILTER (WHERE kind='staff') AS staff, count(*) FILTER (WHERE kind='employee') AS employees, "
            "count(*) FILTER (WHERE last_login_at >= %s) AS signed_in_lately, count(*) FILTER (WHERE last_login_at IS NULL) AS never_signed_in, "
            "count(*) FILTER (WHERE locked_until > %s) AS locked FROM users WHERE is_active", (signed_in_since, now))
        assert row is not None
        return row

    def emails(self) -> dict[str, int]:
        rows = self._all("SELECT status, count(*) AS n FROM notifications_outbox WHERE status IN ('pending','failed') GROUP BY status")
        return {r["status"]: r["n"] for r in rows}
