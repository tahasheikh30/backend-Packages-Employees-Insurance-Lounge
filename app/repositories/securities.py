"""Requests to open an IGI Securities account and their pictures. The pictures are only ever stored encrypted."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg2.errors

from app.domain.claim import DocumentInfo
from app.domain.errors import Conflict
from app.domain.securities import OPEN_STATUSES
from app.repositories.base import Repository


class SecuritiesRepository(Repository):
    def has_open(self, employment_id: UUID) -> bool:
        return bool(self._scalar("SELECT EXISTS (SELECT 1 FROM securities_requests WHERE employment_id=%s AND status = ANY(%s::text[]))",
                                 (employment_id, list(OPEN_STATUSES))))

    def create(self, *, company_id: UUID, employment_id: UUID, now: datetime) -> dict[str, Any]:
        try:
            row = self._one(
                "INSERT INTO securities_requests (company_id, employment_id, created_at) VALUES (%s,%s,%s) RETURNING id, status, created_at",
                (company_id, employment_id, now),
            )
        except psycopg2.errors.UniqueViolation as exc:
            raise Conflict("You already have an open request with IGI Securities") from exc
        assert row is not None
        return row

    def add_document(
        self, company_id: UUID, request_id: UUID, kind: str, info: DocumentInfo, content_enc: bytes, uploaded_by: UUID, now: datetime
    ) -> None:
        self._exec(
            "INSERT INTO securities_documents (company_id, request_id, kind, filename, mime_type, size_bytes, sha256, content_enc, uploaded_by, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (company_id, request_id, kind, info.filename, info.mime_type, info.size_bytes, info.sha256, psycopg2.Binary(content_enc), uploaded_by, now),
        )

    def documents_for(self, request_ids: list[UUID]) -> dict[UUID, list[dict[str, Any]]]:
        out: dict[UUID, list[dict[str, Any]]] = {r: [] for r in request_ids}
        if not request_ids:
            return out
        for row in self._all(
            "SELECT request_id, kind, filename, mime_type, size_bytes FROM securities_documents WHERE request_id = ANY(%s::uuid[]) "
            "ORDER BY CASE kind WHEN 'cnic_front' THEN 1 WHEN 'cnic_back' THEN 2 ELSE 3 END", (request_ids,)
        ):
            out[row.pop("request_id")].append(row)
        return out

    def list_for_person(self, person_id: UUID) -> list[dict[str, Any]]:
        return self._all(
            "SELECT r.id, r.status, r.created_at, c.name AS company_name FROM securities_requests r "
            "JOIN employments e ON e.id=r.employment_id AND e.company_id=r.company_id JOIN companies c ON c.id=r.company_id "
            "WHERE e.person_id=%s ORDER BY r.created_at DESC, r.id", (person_id,)
        )
