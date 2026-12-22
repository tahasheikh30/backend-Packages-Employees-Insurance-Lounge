"""Requests to open an IGI Securities account: three pictures, encrypted before they are stored. Who the employee is comes from SAP."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.core.crypto import FieldCipher
from app.domain.access import CurrentUser
from app.domain.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.domain.securities import (
    KINDS,
    OPEN_STATUSES,
    SecuritiesStatus,
    ensure_distinct,
    ensure_securities_transition,
    inspect_picture,
    require_securities_note,
)
from app.domain.serialization import json_object
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.employment_pick import pick_employment
from app.services.idempotency import CreateResult, fingerprint, run_once
from app.services.staff_alerts import StaffAlerts

PICTURE_CONTEXT = "securities_documents.content"


@dataclass(frozen=True)
class Picture:
    filename: str | None
    declared_type: str | None
    content: bytes


class SecuritiesService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, cipher: FieldCipher, alerts: StaffAlerts | None = None) -> None:
        self._uow, self._clock, self._cipher = uow, clock, cipher
        self._alerts = alerts or StaffAlerts("", "")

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
        who = uow.securities.get_for_desk(row["id"])
        assert who is not None
        self._alerts.securities_requested(uow, {"full_name": who["full_name"], "company_name": who["company_name"],
                                                "employee_no": who["employee_no"]}, now)
        docs = uow.securities.documents_for([row["id"]])[row["id"]]
        return json_object({"id": row["id"], "status": row["status"], "created_at": row["created_at"], "documents": docs})

    def list_own(self, actor: CurrentUser) -> list[dict[str, Any]]:
        if actor.person_id is None:
            raise Forbidden("Only employees can see securities requests")
        with self._uow() as uow:
            rows = uow.securities.list_for_person(actor.person_id)
            docs = uow.securities.documents_for([r["id"] for r in rows])
            return [json_object({**r, "documents": docs[r["id"]]}) for r in rows]

    # ------------------------------------------------------------------ the IGI Securities desk
    def queue(self, actor: CurrentUser, *, status: str | None, limit: int, offset: int) -> dict[str, Any]:
        actor.require(Permission.SECURITIES_READ)
        if status is not None and status not in {s.value for s in SecuritiesStatus}:
            raise ValidationFailed("Unknown status")
        statuses = (status,) if status else OPEN_STATUSES[:2]
        with self._uow() as uow:
            rows, total = uow.securities.queue(statuses, limit=limit, offset=offset)
            docs = uow.securities.documents_for([r["id"] for r in rows])
            return {"total": total, "items": [self._desk_item(r, docs[r["id"]]) for r in rows]}

    def read_picture(self, actor: CurrentUser, request_id: UUID, kind: str) -> tuple[dict[str, Any], bytes]:
        """The desk opening one picture. Every view is audited, by kind and size only."""
        actor.require(Permission.SECURITIES_READ)
        if kind not in KINDS:
            raise ValidationFailed("Unknown picture")
        with self._uow() as uow:
            req = uow.securities.get_for_desk(request_id)
            pic = uow.securities.picture(request_id, kind) if req is not None else None
            if req is None or pic is None:
                raise NotFound("Picture not found")
            audit.record(uow, actor, "securities.document_viewed", company_id=req["company_id"], entity_type="securities_request",
                         entity_id=request_id, picture=kind)
            return ({"filename": pic["filename"], "mime_type": pic["mime_type"]},
                    self._cipher.decrypt_bytes(bytes(pic["content_enc"]), PICTURE_CONTEXT))

    def move(self, actor: CurrentUser, request_id: UUID, status: str, note: str | None) -> dict[str, Any]:
        actor.require(Permission.SECURITIES_PROCESS)
        try:
            target = SecuritiesStatus(status)
        except ValueError as exc:
            raise ValidationFailed("Unknown status") from exc
        text = require_securities_note(target, note)
        now = self._clock.now()
        with self._uow() as uow:
            req = uow.securities.get_for_desk(request_id, for_update=True)
            if req is None:
                raise NotFound("Request not found")
            ensure_securities_transition(req["status"], target)
            if not uow.securities.set_status(request_id, req["version"], target.value, text, now):
                raise Conflict("The request was changed by someone else; reload and try again")
            audit.record(uow, actor, f"securities_request.status.{target.value}", company_id=req["company_id"],
                         entity_type="securities_request", entity_id=request_id, from_status=req["status"])
            uow.outbox.enqueue(req["work_email"], "securities_status_changed", {"status": target.value, "note": text}, now)
            return {"id": str(request_id), "status": target.value, "review_note": text or req["review_note"], "version": req["version"] + 1}

    @staticmethod
    def _desk_item(r: dict[str, Any], docs: list[dict[str, Any]]) -> dict[str, Any]:
        return json_object({
            "id": r["id"], "status": r["status"], "review_note": r["review_note"], "version": r["version"],
            "created_at": r["created_at"], "updated_at": r["updated_at"],
            "employee": {"full_name": r["full_name"], "employee_no": r["employee_no"], "company_name": r["company_name"],
                         "work_email": r["work_email"], "mobile": r["mobile"], "cnic_last4": r["cnic_last4"]},
            "documents": docs,
        })
