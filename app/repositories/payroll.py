"""Each company's deduction file layouts, and the files generated from them."""

from __future__ import annotations

import json
from datetime import date
from typing import Any
from uuid import UUID

import psycopg2.errors

from app.domain.errors import Conflict
from app.repositories.base import Repository

_META = "x.id, x.period, x.row_count, x.total_amount, x.sha256, x.created_at, f.code AS format_code, c.code AS company_code"
_FROM = "FROM payroll_exports x JOIN payroll_export_formats f ON f.id=x.format_id AND f.company_id=x.company_id JOIN companies c ON c.id=x.company_id"


class PayrollRepository(Repository):
    # ------------------------------------------------------------------ formats
    def formats(self, company_id: UUID) -> list[dict[str, Any]]:
        return self._all(
            "SELECT id, code, name, config, is_active FROM payroll_export_formats WHERE company_id=%s ORDER BY code", (company_id,)
        )

    def format(self, company_id: UUID, format_id: UUID) -> dict[str, Any] | None:
        return self._one(
            "SELECT id, code, name, config, is_active FROM payroll_export_formats WHERE company_id=%s AND id=%s", (company_id, format_id)
        )

    def owner_of(self, format_id: UUID) -> UUID | None:
        """Which company holds this id, so an id that belongs to someone else is never overwritten."""
        return self._optional(UUID, "SELECT company_id FROM payroll_export_formats WHERE id=%s", (format_id,))

    def save_format(
        self, company_id: UUID, format_id: UUID, *, code: str, name: str, config: dict[str, Any], is_active: bool, create: bool
    ) -> None:
        try:
            if create:
                self._exec(
                    "INSERT INTO payroll_export_formats (id, company_id, code, name, config, is_active) VALUES (%s,%s,%s,%s,%s,%s)",
                    (format_id, company_id, code, name, json.dumps(config), is_active),
                )
            else:
                self._exec(
                    "UPDATE payroll_export_formats SET code=%s, name=%s, config=%s, is_active=%s WHERE id=%s AND company_id=%s",
                    (code, name, json.dumps(config), is_active, format_id, company_id),
                )
        except psycopg2.errors.UniqueViolation as exc:
            raise Conflict("Another format of this company already uses that code") from exc

    # ------------------------------------------------------------------ exports
    def create_export(
        self,
        *,
        company_id: UUID,
        format_id: UUID,
        period: date,
        user_id: UUID,
        row_count: int,
        total: Any,
        content: bytes,
        sha256: str,
        now: Any,
    ) -> UUID:
        return self._value(
            UUID,
            "INSERT INTO payroll_exports (company_id, format_id, period, generated_by, row_count, total_amount, content, sha256, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (company_id, format_id, period, user_id, row_count, total, content, sha256, now),
        )

    def add_standard_format(self, company_id: UUID, config: dict[str, Any]) -> UUID:
        """For a company that has no layout of its own yet."""
        return self._value(
            UUID,
            "INSERT INTO payroll_export_formats (company_id, code, name, config) VALUES (%s,'auto','Standard CSV',%s) "
            "ON CONFLICT (company_id, code) DO UPDATE SET is_active=true, config=EXCLUDED.config RETURNING id",
            (company_id, json.dumps(config)),
        )

    def meta(self, company_id: UUID, export_id: UUID) -> dict[str, Any] | None:
        return self._one(f"SELECT {_META} {_FROM} WHERE x.company_id=%s AND x.id=%s", (company_id, export_id))

    def content(self, company_id: UUID, export_id: UUID) -> bytes | None:
        value = self._scalar("SELECT content FROM payroll_exports WHERE company_id=%s AND id=%s", (company_id, export_id))
        return None if value is None else bytes(value)

    def exports(self, company_id: UUID, *, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        total = self._value(int, "SELECT count(*) FROM payroll_exports WHERE company_id=%s", (company_id,))
        rows = self._all(
            f"SELECT {_META} {_FROM} WHERE x.company_id=%s ORDER BY x.created_at DESC, x.id DESC LIMIT %s OFFSET %s",
            (company_id, limit, offset),
        )
        return rows, int(total)
