"""The policy history that staff search: every policy ever approved, who bought it and what became of it. Read only.

Every query takes a `PolicyReach`, so none can be written without saying whose policies it may return."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.domain.policy_search import DateKind, PolicyReach, PolicySearch
from app.domain.records import Row, Rows
from app.repositories.base import Repository, like_pattern, provider_clause, scope_clause

_COLS = (
    "po.id, po.company_id, po.provider_id, po.application_id, po.status, po.policy_number, po.start_date, po.end_date, po.premium_net, "
    "po.issued_at, po.created_at, po.cancellation_requested_at, a.premium_charges, a.premium_period, a.frequency, a.submitted_at, "
    "pr.name AS product, pr.category, pl.name AS plan, pv.name AS provider, "
    "pe.id AS person_id, pe.full_name AS employee_name, e.employee_no, e.department, co.name AS company, "
    "(SELECT count(*) FROM application_members m WHERE m.application_id=a.id) AS members_count"
)
_DETAIL_COLS = (
    f"{_COLS}, po.cancelled_at, po.cancel_effective_date, po.cancel_refund, po.cancellation_reason, e.status AS employment_status, "
    "a.insured_dependent_id IS NOT NULL AS bought_for_family"
)
_FROM = (
    "FROM policies po JOIN applications a ON a.id=po.application_id AND a.company_id=po.company_id "
    "JOIN plans pl ON pl.id=po.plan_id JOIN products pr ON pr.id=pl.product_id JOIN providers pv ON pv.id=po.provider_id "
    "JOIN employments e ON e.id=po.employment_id AND e.company_id=po.company_id JOIN persons pe ON pe.id=e.person_id "
    "JOIN companies co ON co.id=po.company_id"
)
# Only what the filters and the ordering look at. Searching and counting run on this; the joins above are for the rows shown.
_FILTERED = "FROM policies po JOIN plans pl ON pl.id=po.plan_id"
# Name, employee number or policy number. PostgreSQL may not use an index for ILIKE on a table with row level security (it must check
# the row's policy first), so each table is read once and matched through a hash. Written as joins or a UNION, the planner guesses far
# too few matches and compares every policy with every match: 5 seconds instead of 0.04 with 30,000 employees.
_TEXT_MATCH = (
    "(po.policy_number ILIKE %s OR po.employment_id IN (SELECT m.id FROM employments m WHERE m.employee_no ILIKE %s "
    "OR m.person_id IN (SELECT n.id FROM persons n WHERE n.full_name ILIKE %s)))"
)
# The whole of that day counts, whatever the time of issue.
_DATES = {DateKind.ISSUED: "(po.issued_at AT TIME ZONE 'UTC')::date", DateKind.STARTS: "po.start_date", DateKind.ENDS: "po.end_date"}


class PolicyHistoryRepository(Repository):
    @staticmethod
    def _within(reach: PolicyReach) -> tuple[list[str], list[Any]]:
        company, company_params = scope_clause(reach.companies, "po.company_id")
        provider, provider_params = provider_clause(reach.providers, "po.provider_id")
        return [company, provider], company_params + provider_params

    def _matching(self, reach: PolicyReach, search: PolicySearch) -> tuple[list[str], list[Any]]:
        """Everything but the status, because the counts per status ignore it."""
        where, params = self._within(reach)
        if search.text:
            where.append(_TEXT_MATCH)
            params += [like_pattern(search.text)] * 3
        if search.company_id:
            where.append("po.company_id=%s")
            params.append(search.company_id)
        if search.product_id:
            where.append("pl.product_id=%s")
            params.append(search.product_id)
        for value, comparison in ((search.date_from, " >= %s"), (search.date_to, " <= %s")):
            if value:
                where.append(_DATES[search.date_kind] + comparison)
                params.append(value)
        return where, params

    def count_by_status(self, reach: PolicyReach, search: PolicySearch) -> dict[str, int]:
        where, params = self._matching(reach, search)
        rows = self._all(f"SELECT po.status, count(*) AS n {_FILTERED} WHERE {' AND '.join(where)} GROUP BY po.status", params)  # nosec B608
        return {r["status"]: r["n"] for r in rows}

    def search(self, reach: PolicyReach, search: PolicySearch, *, limit: int, offset: int) -> Rows:
        """Newest first; policies looked up by when they end come in the order they end."""
        where, params = self._matching(reach, search)
        if search.status:
            where.append("po.status=%s")
            params.append(search.status.value)
        order = "po.end_date, po.id" if search.date_kind is DateKind.ENDS else "po.created_at DESC, po.id"
        page = f"SELECT po.id {_FILTERED} WHERE {' AND '.join(where)} ORDER BY {order} LIMIT %s OFFSET %s"  # nosec B608 - fixed fragments only
        return self._all(f"SELECT {_COLS} {_FROM} WHERE po.id = ANY(ARRAY({page})) ORDER BY {order}", [*params, limit, offset])  # nosec B608

    def find(self, reach: PolicyReach, policy_id: UUID) -> Row | None:
        where, params = self._within(reach)
        return self._one(f"SELECT {_DETAIL_COLS} {_FROM} WHERE {' AND '.join(where)} AND po.id=%s", [*params, policy_id])  # nosec B608

    def others_of(self, reach: PolicyReach, person_id: UUID, except_policy: UUID) -> Rows:
        """The same employee's other policies, as far as the caller may see them."""
        where, params = self._within(reach)
        return self._all(
            f"SELECT {_COLS} {_FROM} WHERE {' AND '.join(where)} AND pe.id=%s AND po.id<>%s ORDER BY po.created_at DESC, po.id",  # nosec B608
            [*params, person_id, except_policy])

    # ------------------------------------------------------------------ the choices in the filters
    def companies(self, reach: PolicyReach) -> Rows:
        clause, params = scope_clause(reach.companies, "id")
        return self._all(f"SELECT id, name FROM companies WHERE {clause} ORDER BY name", params)  # nosec B608 - fixed fragments only

    def products(self, reach: PolicyReach) -> Rows:
        clause, params = provider_clause(reach.providers, "provider_id")
        return self._all(f"SELECT id, name FROM products WHERE {clause} ORDER BY name", params)  # nosec B608 - fixed fragments only

    # ------------------------------------------------------------------ what belongs to one policy (after `find` has allowed it)
    def instalments(self, policy_id: UUID) -> Row:
        row = self._one(
            "SELECT count(*) FILTER (WHERE status<>'cancelled') AS planned, count(*) FILTER (WHERE status='deducted') AS taken, "
            "COALESCE(sum(amount) FILTER (WHERE status<>'cancelled'), 0) AS total, "
            "COALESCE(sum(amount) FILTER (WHERE status='deducted'), 0) AS collected, "
            "min(period) FILTER (WHERE status IN ('scheduled','approved')) AS next_period FROM deduction_lines WHERE policy_id=%s", (policy_id,))
        assert row is not None
        return row

    def claims(self, policy_id: UUID) -> Rows:
        return self._all("SELECT id, reference, claim_type, status, incident_date FROM claims WHERE policy_id=%s ORDER BY created_at DESC, id",
                         (policy_id,))
