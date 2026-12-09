"""Requests to open an IGI Securities account. The IBAN is validated, encrypted before it is stored, and never shown again in full."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.core.crypto import FieldCipher
from app.domain.access import CurrentUser
from app.domain.errors import Conflict, Forbidden
from app.domain.ports import Clock
from app.domain.securities import mask_iban, validate_iban
from app.domain.serialization import json_safe
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.employment_pick import pick_employment
from app.services.idempotency import CreateResult, fingerprint, run_once

IBAN_CONTEXT = "securities_requests.iban_enc"


class SecuritiesService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, cipher: FieldCipher) -> None:
        self._uow, self._clock, self._cipher = uow, clock, cipher

    def request(
        self,
        actor: CurrentUser,
        *,
        key: str,
        iban: str,
        nominee_name: str,
        nominee_relation: str,
        experience: str,
        risk_comfort: str,
        employment_id: UUID | None,
    ) -> CreateResult:
        if actor.person_id is None:
            raise Forbidden("Only employees can ask for a securities account")
        clean = validate_iban(iban)
        request_hash = fingerprint(
            "securities.request", iban=hashlib.sha256(clean.encode()).hexdigest(), nominee=nominee_name, relation=nominee_relation,
            experience=experience, risk=risk_comfort, employment=str(employment_id) if employment_id else None,
        )
        with self._uow() as uow:
            return run_once(
                uow, actor, key, request_hash,
                lambda: self._create(
                    uow, actor, actor.person_id, clean, nominee_name, nominee_relation, experience, risk_comfort, employment_id
                ),
            )

    def _create(
        self, uow: UnitOfWork, actor: CurrentUser, person: UUID | None, iban: str, nominee: str, relation: str, experience: str,
        risk: str, employment_id: UUID | None,
    ) -> dict[str, Any]:
        assert person is not None
        now = self._clock.now()
        employment = pick_employment(uow, person, employment_id)
        if uow.securities.has_open(employment["id"]):
            raise Conflict("You already have an open request with IGI Securities")
        row = uow.securities.create(
            company_id=employment["company_id"], employment_id=employment["id"], iban_enc=self._cipher.encrypt(iban, IBAN_CONTEXT),
            iban_last4=iban[-4:], nominee_name=nominee, nominee_relation=relation, experience=experience, risk_comfort=risk, now=now,
        )
        audit.record(uow, actor, "securities_request.created", company_id=employment["company_id"], entity_type="securities_request",
                     entity_id=row["id"])
        uow.outbox.enqueue(employment["work_email"], "securities_request_received", {}, now)
        out: dict[str, Any] = json_safe({
            "id": row["id"], "status": row["status"], "iban_masked": mask_iban(row["iban_last4"]), "iban_last4": row["iban_last4"],
            "nominee_name": row["nominee_name"], "nominee_relation": row["nominee_relation"], "experience": row["experience"],
            "risk_comfort": row["risk_comfort"], "created_at": row["created_at"],
        })
        return out
