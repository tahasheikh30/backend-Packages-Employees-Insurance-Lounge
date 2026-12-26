"""Is the system doing its work: for load balancers (ready), for the scheduled jobs and for the System health page."""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from app.core.schema_version import expected_revision
from app.domain import health
from app.domain.access import CurrentUser
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.repositories.unit_of_work import UnitOfWork
from app.services.error_tracking import ErrorTracker

log = logging.getLogger("lounge.health")


class HealthService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, errors: ErrorTracker) -> None:
        self._uow, self._clock, self._errors = uow, clock, errors
        self._expected = expected_revision()

    def ready(self) -> bool:
        """Can this copy serve people: the database answers and has every change the code needs."""
        try:
            with self._uow() as uow:
                check = health.database_check(uow.health.revision(), self._expected)
        except Exception as exc:  # noqa: BLE001 - any failure means "not ready"
            log.warning("not ready: %s", type(exc).__name__)
            return False
        if check.state is not health.State.OK:
            log.warning("not ready: %s", check.detail)
        return check.state is health.State.OK

    def run_job[T](self, job: health.Job, work: Callable[[], T]) -> T:
        """Runs a scheduled job and notes how it went. A failure is recorded as an error and still raised."""
        try:
            done = work()
        except Exception as exc:
            self._errors.exception(exc, f"job {job.key}")
            with self._uow() as uow:
                uow.health.job_failed(job.key, self._clock.now())
            raise
        with self._uow() as uow:
            uow.health.job_succeeded(job.key, self._clock.now())
        return done

    def report(self, actor: CurrentUser) -> dict[str, Any]:
        actor.require(Permission.ERROR_READ)
        now = self._clock.now()
        with self._uow() as uow:
            repo, runs = uow.health, uow.health.job_runs()
            checks = [
                health.database_check(repo.revision(), self._expected),
                health.email_check(repo.emails_overdue(now - health.EMAIL_OVERDUE), repo.emails_failed(now - health.EMAIL_FAILURES_SHOWN)),
                *(health.job_check(job, runs.get(job.key, {}).get("succeeded_at"), runs.get(job.key, {}).get("failed_at"), now)
                  for job in health.JOBS),
                health.error_check(repo.open_faults()),
            ]
        return {"checked_at": now, "checks": [vars(c) for c in checks]}
