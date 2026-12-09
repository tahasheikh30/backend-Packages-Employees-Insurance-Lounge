"""Requests to open an IGI Securities account. The IBAN is only ever stored encrypted, with its last four digits beside it."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg2.errors

from app.domain.errors import Conflict
from app.domain.securities import OPEN_STATUSES
from app.repositories.base import Repository


class SecuritiesRepository(Repository):
    def has_open(self, employment_id: UUID) -> bool:
        return bool(self._scalar("SELECT EXISTS (SELECT 1 FROM securities_requests WHERE employment_id=%s AND status = ANY(%s::text[]))",
                                 (employment_id, list(OPEN_STATUSES))))

    def create(
        self,
        *,
        company_id: UUID,
        employment_id: UUID,
        iban_enc: bytes,
        iban_last4: str,
        nominee_name: str,
        nominee_relation: str,
        experience: str,
        risk_comfort: str,
        now: datetime,
    ) -> dict[str, Any]:
        try:
            row = self._one(
                "INSERT INTO securities_requests (company_id, employment_id, iban_enc, iban_last4, nominee_name, nominee_relation, "
                "experience, risk_comfort, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "RETURNING id, status, iban_last4, nominee_name, nominee_relation, experience, risk_comfort, created_at",
                (company_id, employment_id, psycopg2.Binary(iban_enc), iban_last4, nominee_name, nominee_relation, experience, risk_comfort, now),
            )
        except psycopg2.errors.UniqueViolation as exc:
            raise Conflict("You already have an open request with IGI Securities") from exc
        assert row is not None
        return row
