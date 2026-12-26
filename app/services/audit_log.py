"""Reading the audit log, with proof that nobody has edited it."""
from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from app.domain.access import CurrentUser
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.repositories.unit_of_work import UnitOfWork


class AuditLogService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, full_verify_seconds: int) -> None:
        self._uow, self._clock = uow, clock
        self._full_verify_every = timedelta(seconds=full_verify_seconds)
        self._chain_lock = threading.Lock()
        self._chain_checkpoint: tuple[datetime, int, str] | None = None     # (when the whole chain was last checked, last id, its hash)

    def read(self, actor: CurrentUser, *, limit: int, offset: int, action: str | None) -> dict[str, Any]:
        actor.require(Permission.AUDIT_READ)
        with self._uow() as uow:
            ok, bad = self._check_chain(uow)
            return {"chain_ok": ok, "first_bad_id": bad,
                    "entries": uow.audit.list(actor.company_scope(Permission.AUDIT_READ), limit=limit, offset=offset, action=action)}

    def _check_chain(self, uow: UnitOfWork) -> tuple[bool, int | None]:
        """The whole chain is recomputed at most once per interval; between those, only entries added since the last check are.
        Re-reading the entire history on every page view cost a second at 100,000 entries and grew without limit."""
        with self._chain_lock:
            now, cp = self._clock.now(), self._chain_checkpoint
            if cp is not None and now - cp[0] < self._full_verify_every:
                full_at, result = cp[0], uow.audit.verify_chain(cp[1], cp[2])
            else:
                full_at, result = now, uow.audit.verify_chain()
            self._chain_checkpoint = (full_at, result.last_id, result.last_hash) if result.ok else None
            return result.ok, result.first_bad_id
