"""Records failures from the server and the browser, and emails once when a new one appears."""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.core.ratelimit import SlidingWindowLimiter
from app.domain.access import CurrentUser
from app.domain.error_tracking import ErrorEvent, from_browser, from_exception
from app.domain.errors import NotFound
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

log = logging.getLogger("lounge.error")

FAULTS_KEPT = 500          # distinct ones; repeats only raise a count
ALERTS_PER_HOUR = 10       # a bad release must not flood the mailbox
LISTED = 200


class ErrorTracker:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, default_email: str) -> None:
        self._uow, self._clock, self._default_email = uow, clock, default_email
        self._writes = SlidingWindowLimiter(30)                          # per fault: a failing page cannot hammer the database
        self._from_person = SlidingWindowLimiter(20, window_seconds=3600)

    def exception(self, exc: BaseException, location: str, message: str = "") -> None:
        self._record(from_exception(exc, location, message))

    def browser(self, user_id: UUID, *, kind: str, message: str, stack: str, page: str) -> None:
        if self._from_person.check(str(user_id))[0]:
            self._record(from_browser(kind, message, stack, page))

    def _record(self, event: ErrorEvent) -> None:
        """Never raises: keeping track of a failure must not cause another."""
        if not self._writes.check(event.fingerprint)[0]:
            return
        try:
            with self._uow() as uow:
                now = self._clock.now()
                known, returned = uow.error_reports.seen_again(event, now)
                if not known and not self._add(uow, event, now):
                    return
                if not known or returned:
                    self._alert(uow, event, now)
        except Exception as exc:  # noqa: BLE001 - the database may be the thing that failed
            log.error("could not record an error: %s", type(exc).__name__)

    @staticmethod
    def _add(uow: UnitOfWork, event: ErrorEvent, now: datetime) -> bool:
        if uow.error_reports.count() >= FAULTS_KEPT and not uow.error_reports.drop_oldest_fixed():
            log.error("error list is full: a new fault was not recorded")
            return False
        return uow.error_reports.add(event, now)

    def _alert(self, uow: UnitOfWork, event: ErrorEvent, now: datetime) -> None:
        to = uow.settings.all().get("errors_email", self._default_email)
        if to and uow.error_reports.alerts_since(now - timedelta(hours=1)) < ALERTS_PER_HOUR:
            uow.outbox.enqueue(to, "staff_error", {"source": event.source.value, "kind": event.kind, "location": event.location}, now)
            uow.error_reports.mark_alerted(event.fingerprint, now)

    # ------------------------------------------------------------------ the Errors page
    def listed(self, actor: CurrentUser, *, fixed: bool) -> list[dict[str, Any]]:
        actor.require(Permission.ERROR_READ)
        with self._uow() as uow:
            return uow.error_reports.list(fixed=fixed, limit=LISTED)

    def resolve(self, actor: CurrentUser, report_id: UUID) -> None:
        actor.require(Permission.ERROR_MANAGE)
        with self._uow() as uow:
            if not uow.error_reports.resolve(report_id, actor.id, self._clock.now()):
                raise NotFound("That error is not open")
            audit.record(uow, actor, "error.resolved", entity_type="error_report", entity_id=report_id)
