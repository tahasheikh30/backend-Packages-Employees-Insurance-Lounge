"""Run a state-changing request once per Idempotency-Key. A retry gets the stored answer; the same key with a
different request is refused. The key is claimed inside the request's own transaction, so a failed request
rolls it back and the caller may retry with the same key."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.domain.access import CurrentUser
from app.domain.errors import Conflict
from app.repositories.unit_of_work import UnitOfWork


@dataclass(frozen=True)
class CreateResult:
    status_code: int
    body: dict[str, Any]
    replayed: bool


def fingerprint(operation: str, **parts: Any) -> str:
    """A stable hash of what the request asks for, including which operation it is."""
    canonical = json.dumps({"op": operation, **parts}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def run_once(
    uow: UnitOfWork, actor: CurrentUser, key: str, request_hash: str, work: Callable[[], dict[str, Any]], *, status_code: int = 201
) -> CreateResult:
    if not uow.idempotency.claim(actor.id, key, request_hash):
        prior = uow.idempotency.existing(actor.id, key)
        assert prior is not None
        if prior["request_hash"] != request_hash:
            raise Conflict("This Idempotency-Key was already used for a different request")
        if prior["response"] is None:
            raise Conflict("A request with this key is still being processed")
        return CreateResult(prior["status_code"], prior["response"], True)
    body = work()
    uow.idempotency.store(actor.id, key, status_code, body)
    return CreateResult(status_code, body, False)
