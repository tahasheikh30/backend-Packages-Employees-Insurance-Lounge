"""Requests to open an IGI Securities account: three pictures, encrypted before they are stored. Who the employee is comes from SAP."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.core.crypto import FieldCipher
from app.domain.access import CurrentUser
from app.domain.errors import Conflict, Forbidden
from app.domain.ports import Clock
from app.domain.securities import KINDS, ensure_distinct, inspect_picture
from app.domain.serialization import json_safe
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.employment_pick import pick_employment
from app.services.idempotency import CreateResult, fingerprint, run_once

PICTURE_CONTEXT = "securities_documents.content"


@dataclass(frozen=True)
class Picture:
    filename: str | None
    declared_type: str | None
    content: bytes


class SecuritiesService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, cipher: FieldCipher) -> None:
        self._uow, self._clock, self._cipher = uow, clock, cipher

    def request(self, actor: CurrentUser, *, key: str, pictures: dict[str, Picture], employment_id: UUID | None) -> CreateResult:
        person = actor.person_id
        if person is None:
            raise Forbidden("Only employees can ask for a securities account")
        # All three are checked before anything is written, so a bad picture never leaves a half-made request behind.
        infos = {k: inspect_picture(pictures[k].filename, pictures[k].declared_type, pictures[k].content) for k in KINDS}
        ensure_distinct({k: i.sha256 for k, i in infos.items()})
        request_hash = fingerprint("securities.request", **{k: infos[k].sha256 for k in KINDS},
                                   employment=str(employment_id) if employment_id else None)
        with self._uow() as uow:
            return run_once(uow, actor, key, request_hash, lambda: self._create(uow, actor, person, pictures, infos, employment_id))

    def _create(self, uow: UnitOfWork, actor: CurrentUser, person: UUID, pictures: dict[str, Picture], infos: Any,
                employment_id: UUID | None) -> dict[str, Any]:
        now = self._clock.now()
        employment = pick_employment(uow, person, employment_id)
        if uow.securities.has_open(employment["id"]):
            raise Conflict("You already have an open request with IGI Securities")
        row = uow.securities.create(company_id=employment["company_id"], employment_id=employment["id"], now=now)
        for kind in KINDS:
            uow.securities.add_document(employment["company_id"], row["id"], kind, infos[kind],
                                        self._cipher.encrypt_bytes(pictures[kind].content, PICTURE_CONTEXT), actor.id, now)
        # The audit trail records that pictures were added and how big they were, never what is in them.
        audit.record(uow, actor, "securities_request.created", company_id=employment["company_id"], entity_type="securities_request",
                     entity_id=row["id"], pictures=len(KINDS), total_bytes=sum(infos[k].size_bytes for k in KINDS))
        uow.outbox.enqueue(employment["work_email"], "securities_request_received", {}, now)
        docs = uow.securities.documents_for([row["id"]])[row["id"]]
        return json_safe({"id": row["id"], "status": row["status"], "created_at": row["created_at"], "documents": docs})

    def list_own(self, actor: CurrentUser) -> list[dict[str, Any]]:
        if actor.person_id is None:
            raise Forbidden("Only employees can see securities requests")
        with self._uow() as uow:
            rows = uow.securities.list_for_person(actor.person_id)
            docs = uow.securities.documents_for([r["id"] for r in rows])
            return [json_safe({**r, "documents": docs[r["id"]]}) for r in rows]
