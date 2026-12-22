from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.repositories.base import Repository


class OutboxRepository(Repository):
    def enqueue(self, recipient: str, template: str, payload: dict[str, Any], now: datetime) -> UUID:
        return self._value(UUID, "INSERT INTO notifications_outbox (recipient, template, payload, available_at) "
                            "VALUES (%s,%s,%s,%s) RETURNING id", (recipient, template, json.dumps(payload), now))

    def claim_next(self, now: datetime, lease: timedelta) -> dict[str, Any] | None:
        """Takes the oldest email that is due and hides it from other senders for `lease`. The caller commits at once and sends
        with no transaction open; if it dies before marking the row, the email becomes due again when the lease runs out."""
        return self._one("UPDATE notifications_outbox SET available_at=%s WHERE id = (SELECT id FROM notifications_outbox "
                         "WHERE status='pending' AND available_at <= %s ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) "
                         "RETURNING id, recipient, template, payload, attempts", (now + lease, now))

    def mark_sent(self, outbox_id: UUID, now: datetime) -> None:
        """The payload may hold a one-time code or a temporary password: scrub it once delivered."""
        self._exec("UPDATE notifications_outbox SET status='sent', sent_at=%s, payload='{}'::jsonb WHERE id=%s", (now, outbox_id))

    def mark_failed(self, outbox_id: UUID, attempts: int, now: datetime, *, give_up_after: int) -> None:
        if attempts >= give_up_after:
            self._exec("UPDATE notifications_outbox SET status='failed', attempts=%s, payload='{}'::jsonb WHERE id=%s",
                       (attempts, outbox_id))
        else:
            self._exec("UPDATE notifications_outbox SET attempts=%s, available_at=%s WHERE id=%s",
                       (attempts, now + timedelta(minutes=2 ** attempts), outbox_id))
