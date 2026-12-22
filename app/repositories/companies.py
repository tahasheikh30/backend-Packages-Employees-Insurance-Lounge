from __future__ import annotations

from typing import Any
from uuid import UUID

from app.domain.access import AccessScope
from app.repositories.base import Repository, scope_clause


class CompanyRepository(Repository):
    def list(self, scope: AccessScope) -> list[dict[str, Any]]:
        clause, params = scope_clause(scope, "id")
        return self._all(f"SELECT id, code, name, is_active FROM companies WHERE {clause} ORDER BY name", params)  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def get(self, company_id: UUID) -> dict[str, Any] | None:
        return self._one("SELECT id, code, name, is_active FROM companies WHERE id=%s", (company_id,))

    def exists(self, ids: set[UUID]) -> set[UUID]:
        if not ids:
            return set()
        return {r["id"] for r in self._all("SELECT id FROM companies WHERE id = ANY(%s::uuid[])", (list(ids),))}

    def create(self, code: str, name: str) -> UUID:
        return self._value(UUID, "INSERT INTO companies (code, name) VALUES (%s,%s) RETURNING id", (code, name))

    def update(self, company_id: UUID, name: str | None, is_active: bool | None) -> None:
        self._exec("UPDATE companies SET name=COALESCE(%s, name), is_active=COALESCE(%s, is_active) WHERE id=%s", (name, is_active, company_id))

    def code_taken(self, code: str) -> bool:
        return bool(self._scalar("SELECT 1 FROM companies WHERE code=%s", (code,)))

    def by_code(self, code: str) -> dict[str, Any] | None:
        return self._one("SELECT id, code, name, is_active FROM companies WHERE code=%s", (code,))
