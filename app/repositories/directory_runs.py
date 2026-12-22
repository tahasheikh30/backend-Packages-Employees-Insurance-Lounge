"""The log of employee-directory sync runs. Not tenant data: a run covers every company."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg2.errors

from app.domain.errors import Conflict
from app.repositories.base import Repository

STALE_AFTER = timedelta(hours=2)
_COLS = "id, source, trigger, status, started_by, started_at, finished_at, fetched, created, updated, deactivated, rejected, rejected_detail, error"


class DirectoryRunRepository(Repository):
    def start(self, trigger: str, started_by: UUID | None, now: datetime) -> UUID:
        """A run that crashed leaves 'running' behind; after two hours it no longer blocks the next one."""
        self._exec("UPDATE directory_sync_runs SET status='failed', finished_at=%s, error='abandoned' WHERE status='running' AND started_at < %s",
                   (now, now - STALE_AFTER))
        try:
            return self._value(UUID, "INSERT INTO directory_sync_runs (trigger, started_by, started_at) VALUES (%s,%s,%s) RETURNING id",
                                (trigger, started_by, now))
        except psycopg2.errors.UniqueViolation as exc:
            raise Conflict("A sync is already running") from exc

    def finish(self, run_id: UUID, now: datetime, *, status: str, fetched: int = 0, created: int = 0, updated: int = 0,
               deactivated: int = 0, rejected: list[dict[str, Any]] | None = None, rejected_total: int = 0, error: str | None = None) -> None:
        self._exec(
            "UPDATE directory_sync_runs SET status=%s, finished_at=%s, fetched=%s, created=%s, updated=%s, deactivated=%s, rejected=%s, "
            "rejected_detail=%s::jsonb, error=%s WHERE id=%s",
            (status, now, fetched, created, updated, deactivated, rejected_total, json.dumps(rejected or []), error, run_id),
        )

    def get(self, run_id: UUID) -> dict[str, Any] | None:
        return self._one(f"SELECT {_COLS} FROM directory_sync_runs WHERE id=%s", (run_id,))  # nosec B608 - constant column list

    def list(self, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        total = self._value(int, "SELECT count(*) FROM directory_sync_runs")
        rows = self._all(f"SELECT {_COLS} FROM directory_sync_runs ORDER BY started_at DESC, id LIMIT %s OFFSET %s", (limit, offset))  # nosec B608 - constant column list
        return rows, int(total)
