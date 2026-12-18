"""Pull the employee directory from SAP SuccessFactors and bring the Lounge in line with it.

One record at a time, each in its own transaction, so one bad record never blocks the rest. Per record:
* an active employee is created, or updated when something changed (employee number = SAP user ID);
* a record that says the employee has left ends their employment here, and their sign-in with it;
* anything unreadable or invalid is counted and listed by SAP user ID and field, never with the values.
Nobody is removed just because they are missing from the answer: only a record that says they left does that.
Only one run can be going at a time; a run that died is cleared after two hours.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.directory import DirectoryEmployee, SkippedRecord
from app.domain.employee_master import validate_row
from app.domain.errors import DirectoryUnavailable, NotFound
from app.domain.ports import Clock, EmployeeDirectory
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.employees import EmployeeService, RowRejected

MAX_DETAIL = 200


class _Counts:
    def __init__(self) -> None:
        self.fetched = self.created = self.updated = self.deactivated = self.rejected = 0
        self.detail: list[dict[str, Any]] = []

    def reject(self, ref: str | None, field: str, reason: str) -> None:
        self.rejected += 1
        if len(self.detail) < MAX_DETAIL:
            self.detail.append({"ref": ref, "field": field, "reason": reason})


class DirectorySyncService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, directory: EmployeeDirectory,
                 employees: EmployeeService) -> None:
        self._uow, self._clock, self._directory, self._employees = uow, clock, directory, employees

    # ------------------------------------------------------------------ running
    def begin(self, trigger: str, actor: CurrentUser | None) -> UUID:
        """Claim the single running slot (Conflict if a run is going). Committed at once so a second caller sees it."""
        with self._uow() as uow:
            run_id = uow.directory_runs.start(trigger, actor.id if actor else None, self._clock.now())
            audit.record(uow, actor, "directory.sync_started", entity_type="directory_sync_run", entity_id=run_id, trigger=trigger)
        return run_id

    def execute(self, run_id: UUID) -> None:
        counts = _Counts()
        try:
            for record in self._directory.fetch_all():
                counts.fetched += 1
                self._apply(record, counts)
        except DirectoryUnavailable:
            self._finish(run_id, counts, "failed", "The directory could not be read")
            return
        except Exception:
            self._finish(run_id, counts, "failed", "Unexpected error; see the server log")
            raise
        self._finish(run_id, counts, "succeeded", None)

    def run(self, trigger: str, actor: CurrentUser | None = None) -> dict[str, Any]:
        run_id = self.begin(trigger, actor)
        self.execute(run_id)
        return self.get(run_id)

    # ------------------------------------------------------------------ reads
    def list(self, limit: int, offset: int) -> dict[str, Any]:
        with self._uow() as uow:
            rows, total = uow.directory_runs.list(limit, offset)
        return {"total": total, "items": rows}

    def get(self, run_id: UUID) -> dict[str, Any]:
        with self._uow() as uow:
            row = uow.directory_runs.get(run_id)
        if row is None:
            raise NotFound("Sync run not found")
        return row

    # ------------------------------------------------------------------ one record
    def _apply(self, record: DirectoryEmployee | SkippedRecord, counts: _Counts) -> None:
        if isinstance(record, SkippedRecord):
            counts.reject(record.ref, "record", record.reason)
            return
        with self._uow() as uow:
            now = self._clock.now()
            if not record.is_active:
                if self._employees.offboard_directory_record(uow, record.sf_user_id, now):
                    counts.deactivated += 1
                return
            company = uow.companies.by_code(record.company_code) if record.company_code else None
            if company is None or not company["is_active"]:
                counts.reject(record.sf_user_id, "company", "The company is not set up here")
                return
            data, errors = validate_row(_as_row(record), 1, now.date())
            if data is None:
                for e in errors:
                    counts.reject(record.sf_user_id, e.field, e.message)
                return
            try:
                with uow.savepoint():
                    outcome = self._employees.apply_directory_record(uow, company["id"], data, record.sf_user_id, now)
            except RowRejected as exc:
                counts.reject(record.sf_user_id, exc.field, exc.message)
                return
            if outcome == "created":
                counts.created += 1
            elif outcome == "updated":
                counts.updated += 1

    def _finish(self, run_id: UUID, c: _Counts, status: str, error: str | None) -> None:
        with self._uow() as uow:
            uow.directory_runs.finish(run_id, self._clock.now(), status=status, fetched=c.fetched, created=c.created,
                                      updated=c.updated, deactivated=c.deactivated, rejected=c.detail, rejected_total=c.rejected,
                                      error=error)
            audit.record(uow, None, "directory.sync_finished", entity_type="directory_sync_run", entity_id=run_id, status=status,
                         fetched=c.fetched, created=c.created, updated=c.updated, deactivated=c.deactivated, rejected=c.rejected)


def _as_row(r: DirectoryEmployee) -> dict[str, Any]:
    return {"employee_no": r.sf_user_id, "full_name": r.full_name, "cnic": r.national_id, "work_email": r.work_email,
            "mobile": r.mobile, "department": r.department, "grade": r.grade, "joining_date": r.joining_date,
            "date_of_birth": r.date_of_birth, "gender": r.gender, **(r.profile or {})}
