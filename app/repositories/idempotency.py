"""Idempotency keys: a retried request returns the stored answer instead of doing the work twice."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from app.repositories.base import Repository


class IdempotencyRepository(Repository):
    def claim(self, user_id: UUID, key: str, request_hash: str) -> bool:
        """True if this call is the first to use the key. A concurrent duplicate waits here until the first commits."""
        return (
            self._exec(
                "INSERT INTO idempotency_keys (user_id, key, request_hash) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                (user_id, key, request_hash),
            )
            == 1
        )

    def existing(self, user_id: UUID, key: str) -> dict[str, Any] | None:
        return self._one("SELECT request_hash, status_code, response FROM idempotency_keys WHERE user_id=%s AND key=%s", (user_id, key))

    def store(self, user_id: UUID, key: str, status_code: int, response: dict[str, Any]) -> None:
        self._exec(
            "UPDATE idempotency_keys SET status_code=%s, response=%s WHERE user_id=%s AND key=%s",
            (status_code, json.dumps(response, default=str), user_id, key),
        )
