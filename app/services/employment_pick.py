"""Which of the caller's active employments a request is for."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.domain.errors import Forbidden, ValidationFailed
from app.repositories.unit_of_work import UnitOfWork


def pick_employment(uow: UnitOfWork, person_id: UUID, employment_id: UUID | None) -> dict[str, Any]:
    active = uow.applications.active_employments(person_id)
    if not active:
        raise Forbidden("You have no active employment")
    if employment_id is not None:
        match = [e for e in active if e["id"] == employment_id]
        if not match:
            raise ValidationFailed("That employment is not one of yours")
        return match[0]
    if len(active) > 1:
        raise ValidationFailed("You work for more than one company: choose which one this request is for (employment_id)")
    return active[0]
