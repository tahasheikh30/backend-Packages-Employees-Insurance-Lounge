from __future__ import annotations

from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.repositories.unit_of_work import UnitOfWork


def record(uow: UnitOfWork, actor: CurrentUser | UUID | None, action: str, *, company_id: UUID | None = None,
           entity_type: str | None = None, entity_id: Any = None, **details: Any) -> None:
    """Write an audit entry inside the caller's unit of work, so it commits or rolls back with the change.
    Details must never contain passwords, codes, CNICs or other secrets."""
    actor_id = actor.id if isinstance(actor, CurrentUser) else actor
    uow.audit.append(actor_id=actor_id, company_id=company_id, action=action, entity_type=entity_type,
                     entity_id=None if entity_id is None else str(entity_id), details=details)
