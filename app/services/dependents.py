"""An employee's own dependents. ID numbers are encrypted and only ever shown masked."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.employee_master import masked_id
from app.domain.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.domain.people import MAX_DEPENDENTS, MAX_PARENTS, check_dependent, clean_name, normalise_id_number
from app.domain.ports import BlindIndexer, Clock, FieldEncryptor
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

ID_CONTEXT = "dependents.id_number"


class DependentService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, cipher: FieldEncryptor, blind: BlindIndexer) -> None:
        self._uow, self._clock, self._cipher, self._blind = uow, clock, cipher, blind

    @staticmethod
    def _person(actor: CurrentUser) -> UUID:
        if actor.person_id is None:
            raise Forbidden("Only employees have dependents")
        return actor.person_id

    @staticmethod
    def _view(d: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": d["id"],
            "relation": d["relation"],
            "full_name": d["full_name"],
            "date_of_birth": d["date_of_birth"],
            "id_number_masked": masked_id(d["id_number_last4"]) if d["id_number_last4"] else None,
        }

    def list(self, actor: CurrentUser) -> list[dict[str, Any]]:
        with self._uow() as uow:
            return [self._view(d) for d in uow.dependents.list(self._person(actor))]

    def create(self, actor: CurrentUser, raw: Mapping[str, Any]) -> dict[str, Any]:
        person = self._person(actor)
        relation, name, dob = str(raw.get("relation")), clean_name(raw.get("full_name")), raw.get("date_of_birth")
        if not isinstance(dob, date):
            raise ValidationFailed("date_of_birth is required")
        check_dependent(relation, dob, self._clock.now().date())
        enc, bidx, last4 = self._id_fields(raw.get("id_number"))
        with self._uow() as uow:
            existing = uow.dependents.list(person)
            if len(existing) >= MAX_DEPENDENTS:
                raise Conflict(f"You can have at most {MAX_DEPENDENTS} dependents")
            if any(d["full_name"].lower() == name.lower() and d["date_of_birth"] == dob and d["relation"] == relation for d in existing):
                raise Conflict("This dependent is already on your list")
            if relation == "spouse" and any(d["relation"] == "spouse" for d in existing):
                raise Conflict("You already have a spouse on your list")
            if relation == "parent" and sum(d["relation"] == "parent" for d in existing) >= MAX_PARENTS:
                raise Conflict(f"You can list at most {MAX_PARENTS} parents")
            dep_id = uow.dependents.create(
                person_id=person, relation=relation, full_name=name, dob=dob, id_enc=enc, id_bidx=bidx, id_last4=last4
            )
            audit.record(uow, actor, "dependent.created", entity_type="dependent", entity_id=dep_id)
            created = uow.dependents.get(person, dep_id)
            assert created is not None
            return self._view(created)

    def update(self, actor: CurrentUser, dependent_id: UUID, raw: Mapping[str, Any]) -> dict[str, Any]:
        person = self._person(actor)
        with self._uow() as uow:
            current = uow.dependents.get(person, dependent_id, for_update=True)
            if current is None or not current["is_active"]:
                raise NotFound("Dependent not found")
            fields: dict[str, Any] = {}
            if "full_name" in raw:
                fields["full_name"] = clean_name(raw["full_name"])
            if "date_of_birth" in raw:
                fields["date_of_birth"] = raw["date_of_birth"]
            check_dependent(current["relation"], fields.get("date_of_birth", current["date_of_birth"]), self._clock.now().date())
            if "id_number" in raw:
                enc, bidx, last4 = self._id_fields(raw["id_number"])
                fields.update(id_number_enc=enc, id_number_bidx=bidx, id_number_last4=last4)
            uow.dependents.update(dependent_id, fields)
            audit.record(uow, actor, "dependent.updated", entity_type="dependent", entity_id=dependent_id, fields=sorted(raw))
            fresh = uow.dependents.get(person, dependent_id)
            assert fresh is not None
            return self._view(fresh)

    def remove(self, actor: CurrentUser, dependent_id: UUID) -> None:
        person = self._person(actor)
        with self._uow() as uow:
            current = uow.dependents.get(person, dependent_id, for_update=True)
            if current is None or not current["is_active"]:
                raise NotFound("Dependent not found")
            if uow.dependents.has_open_application(dependent_id):
                raise Conflict("This person is covered by a request that is still open")
            uow.dependents.deactivate(dependent_id)
            audit.record(uow, actor, "dependent.removed", entity_type="dependent", entity_id=dependent_id)

    def _id_fields(self, value: Any) -> tuple[bytes | None, bytes | None, str | None]:
        if value in (None, ""):
            return None, None, None
        digits = normalise_id_number(str(value))
        return self._cipher.encrypt(digits, ID_CONTEXT), self._blind.compute(digits), digits[-4:]
