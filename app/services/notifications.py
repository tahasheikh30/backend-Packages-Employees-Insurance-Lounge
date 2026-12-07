"""Delivers queued emails. Runs after requests (best effort) and from the worker."""
from __future__ import annotations

import logging
from collections.abc import Callable

from app.domain.ports import Clock, Notifier
from app.repositories.unit_of_work import UnitOfWork

log = logging.getLogger("lounge.notifications")
GIVE_UP_AFTER = 5


class NotificationService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, notifier: Notifier) -> None:
        self._uow, self._clock, self._notifier = uow, clock, notifier

    def deliver_due(self, limit: int = 20) -> int:
        sent = 0
        with self._uow() as uow:
            now = self._clock.now()
            for item in uow.outbox.claim_due(now, limit):
                try:
                    self._notifier.send(item["recipient"], item["template"], item["payload"])
                except Exception:                              # noqa: BLE001 - a failing mailbox must not stop the batch
                    log.warning("delivery failed template=%s attempt=%s", item["template"], item["attempts"] + 1)
                    uow.outbox.mark_failed(item["id"], item["attempts"] + 1, now, give_up_after=GIVE_UP_AFTER)
                else:
                    uow.outbox.mark_sent(item["id"], now)
                    sent += 1
        return sent
