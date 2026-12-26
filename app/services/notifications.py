"""Delivers queued emails. Runs after requests (best effort) and from the daily maintenance run."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import timedelta

from app.domain.ports import Clock, Notifier
from app.repositories.unit_of_work import UnitOfWork
from app.services.error_tracking import ErrorTracker

log = logging.getLogger("lounge.notifications")
GIVE_UP_AFTER = 5
LEASE = timedelta(minutes=5)      # far longer than one send can take (the mail server gets 15 seconds)


class NotificationService:
    """No database connection is held while the mail server is being talked to, and only a few request threads ever send: a slow
    mail server delays email, never the pages other people are opening."""

    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, notifier: Notifier, errors: ErrorTracker, senders: int = 2) -> None:
        self._errors = errors
        self._uow, self._clock, self._notifier = uow, clock, notifier
        self._senders = threading.BoundedSemaphore(senders)
        self._asked = threading.Event()

    def deliver_due(self, limit: int = 10_000) -> int:
        """Sends what is due, up to `limit`. When enough senders are busy already it leaves the work to them: `_asked` makes one of
        them look again before it stops, so an email queued just as they finish is not left behind."""
        sent = 0
        self._asked.set()
        while self._asked.is_set() and self._senders.acquire(blocking=False):
            try:
                self._asked.clear()
                sent += self._drain(limit - sent)
            finally:
                self._senders.release()
            if sent >= limit:
                break
        return sent

    def _drain(self, limit: int) -> int:
        sent = 0
        for _ in range(limit):
            with self._uow() as uow:
                item = uow.outbox.claim_next(self._clock.now(), LEASE)
            if item is None:
                break
            try:
                self._notifier.send(item["recipient"], item["template"], item["payload"])
            except Exception as exc:                       # noqa: BLE001 - a failing mailbox must not stop the batch
                log.warning("delivery failed template=%s attempt=%s", item["template"], item["attempts"] + 1)
                if item["template"] != "staff_error":      # an alert about a failing alert would feed itself
                    self._errors.exception(exc, f"email {item['template']}")
                with self._uow() as uow:
                    uow.outbox.mark_failed(item["id"], item["attempts"] + 1, self._clock.now(), give_up_after=GIVE_UP_AFTER)
            else:
                with self._uow() as uow:
                    uow.outbox.mark_sent(item["id"], self._clock.now())
                sent += 1
        return sent
