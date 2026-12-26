"""The few questions health checks ask of the database."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.repositories.base import Repository


class HealthRepository(Repository):
    def revision(self) -> str:
        return self._value(str, "SELECT version_num FROM alembic_version")

    def emails_overdue(self, due_before: datetime) -> int:
        return self._value(int, "SELECT count(*) FROM notifications_outbox WHERE status='pending' AND available_at < %s", (due_before,))

    def emails_failed(self, since: datetime) -> int:
        return self._value(int, "SELECT count(*) FROM notifications_outbox WHERE status='failed' AND created_at > %s", (since,))

    def job_runs(self) -> dict[str, dict[str, Any]]:
        return {r["job"]: r for r in self._all("SELECT job, succeeded_at, failed_at FROM job_runs")}

    def job_succeeded(self, job: str, now: datetime) -> None:
        self._exec("INSERT INTO job_runs (job, succeeded_at) VALUES (%s,%s) "
                   "ON CONFLICT (job) DO UPDATE SET succeeded_at=EXCLUDED.succeeded_at", (job, now))

    def job_failed(self, job: str, now: datetime) -> None:
        self._exec("INSERT INTO job_runs (job, failed_at) VALUES (%s,%s) "
                   "ON CONFLICT (job) DO UPDATE SET failed_at=EXCLUDED.failed_at", (job, now))

    def open_faults(self) -> int:
        return self._value(int, "SELECT count(*) FROM error_reports WHERE resolved_at IS NULL")
