"""Purchase requests from employees. Creating one is idempotent: a retry never makes a second request."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.core.crypto import FieldCipher
from app.domain import application_documents as docs
from app.domain.access import AccessScope, CurrentUser
from app.domain.application import ApplicationStatus, ensure_transition
from app.domain.claim import inspect_document
from app.domain.deduction import CONSENT_TEXT_VERSION
from app.domain.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.domain.ports import Clock
from app.domain.pricing import normalise_answers
from app.domain.privileges import Permission
from app.domain.serialization import json_object, json_safe
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.catalogue import ALLOWED_FREQUENCIES, CatalogueService, money_text
from app.services.deductions import check_consent_wording, record_consent
from app.services.employment_pick import pick_employment
from app.services.idempotency import CreateResult
from app.services.staff_alerts import StaffAlerts

__all__ = ["ApplicationService", "CreateResult"]


def _view(a: dict[str, Any], members: list[dict[str, Any]]) -> dict[str, Any]:
    out = json_object({
        "id": a["id"],
        "status": a["status"],
        "product": a["product_name"],
        "plan": a["plan_name"],
        "category": a["category"],
        "document_slots": [
            {"kind": s.kind, "label": s.label, "required": s.required} for s in docs.slots(a["category"], a["plan_documents"])
        ],
        "premium_gross": money_text_dec(a["premium_gross"]),
        "discount_percent": f"{a['discount_percent']:.2f}",
        "premium_net": money_text_dec(a["premium_net"]),
        "premium_charges": money_text_dec(a["premium_charges"]),
        "takaful": bool(a["takaful"]),
        "premium_payable": money_text_dec(a["premium_net"] + a["premium_charges"]),
        "premium_period": a["premium_period"],
        "frequency": a["frequency"],
        "details": a["details"],
        "review_note": a["review_note"],
        "reply_note": a["reply_note"],
        "consent_given": a["consent_given"],
        "consent_text_version": CONSENT_TEXT_VERSION,
        "submitted_at": a["submitted_at"],
        "version": a["version"],
        "members": [{"relation": m["relation"] or "self", "full_name": m["full_name"]} for m in members],
        "bought_for": next(({"relation": m["relation"], "full_name": m["full_name"]} for m in members if m.get("insured")), None),
    })
    return out


def money_text_dec(value: Any) -> str:
    return f"{value:.2f}"


@dataclass(frozen=True)
class ApplicationRequest:
    """Everything an employee submits to request a plan, kept together so it travels as one value."""

    plan_id: UUID
    inputs: dict[str, Any]
    member_ids: Sequence[UUID]
    frequency: str
    employment_id: UUID | None
    consent_text_version: str | None = None
    client_ip: str | None = None
    insured_dependent_id: UUID | None = None      # None: bought for the employee; else a dependent they pay for
    insured_declaration: bool = False             # the employee confirms the insured person knows and agrees
    answers: dict[str, Any] = field(default_factory=dict)   # answers to the plan's own questions

    def fingerprint(self) -> str:
        """Same request, same fingerprint: how a repeated Idempotency-Key is told from a different request under the same key."""
        canonical = json.dumps(
            {
                **({"consent": self.consent_text_version} if self.consent_text_version else {}),
                "plan": str(self.plan_id),
                "inputs": self.inputs,
                "members": sorted(str(m) for m in self.member_ids),
                **({"insured": str(self.insured_dependent_id)} if self.insured_dependent_id else {}),
                **({"answers": self.answers} if self.answers else {}),
                "frequency": self.frequency,
                "employment": str(self.employment_id) if self.employment_id else None,
            },
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(canonical.encode()).hexdigest()


class ApplicationService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, catalogue: CatalogueService,
                 alerts: StaffAlerts | None = None, cipher: FieldCipher | None = None) -> None:
        self._uow, self._clock, self._catalogue = uow, clock, catalogue
        self._alerts = alerts or StaffAlerts("", "")
        self._cipher = cipher

    # ------------------------------------------------------------------ create (idempotent)
    def create(
        self,
        actor: CurrentUser,
        *,
        key: str,
        plan_id: UUID,
        inputs: dict[str, Any],
        member_ids: Sequence[UUID],
        frequency: str,
        employment_id: UUID | None,
        consent_text_version: str | None = None,
        client_ip: str | None = None,
        insured_dependent_id: UUID | None = None,
        insured_declaration: bool = False,
        answers: dict[str, Any] | None = None,
    ) -> CreateResult:
        if actor.person_id is None:
            raise Forbidden("Only employees can request insurance")
        if consent_text_version is not None:
            actor.require(Permission.CONSENT_GIVE_OWN)
        req = ApplicationRequest(
            plan_id, inputs, member_ids, frequency, employment_id, consent_text_version, client_ip, insured_dependent_id,
            insured_declaration, dict(answers or {}),
        )
        request_hash = req.fingerprint()
        with self._uow() as uow:
            if not uow.idempotency.claim(actor.id, key, request_hash):
                prior = uow.idempotency.existing(actor.id, key)
                assert prior is not None
                if prior["request_hash"] != request_hash:
                    raise Conflict("This Idempotency-Key was already used for a different request")
                if prior["response"] is None:
                    raise Conflict("A request with this key is still being processed")
                return CreateResult(prior["status_code"], prior["response"], True)
            if consent_text_version is not None:
                check_consent_wording(consent_text_version)
            body = self._create(uow, actor, req)
            uow.idempotency.store(actor.id, key, 201, body)
            return CreateResult(201, body, False)

    @staticmethod
    def _check_family_purchase(uow: UnitOfWork, person_id: UUID, req: ApplicationRequest) -> None:
        """An insurer needs to know who is insured: their ID number, and the buyer's word that the person agrees."""
        if not req.insured_declaration:
            raise ValidationFailed("Confirm that the person you are buying for knows about this cover and agrees to it")
        dep = uow.dependents.get(person_id, req.insured_dependent_id)  # type: ignore[arg-type]
        if dep is not None and not dep["id_number_last4"]:
            raise ValidationFailed(f"Add {dep['full_name']}'s CNIC or B-form number under My family before buying for them")

    def _create(self, uow: UnitOfWork, actor: CurrentUser, req: ApplicationRequest) -> dict[str, Any]:
        assert actor.person_id is not None
        employment = self._employment(uow, actor.person_id, req.employment_id)
        if req.insured_dependent_id is not None:
            self._check_family_purchase(uow, actor.person_id, req)
        priced = self._catalogue.price(uow, actor, req.plan_id, req.inputs, req.member_ids, req.insured_dependent_id)
        period = priced.breakdown.period
        if req.frequency not in ALLOWED_FREQUENCIES[period]:
            raise ValidationFailed(f"For this plan the payroll frequency must be: {', '.join(ALLOWED_FREQUENCIES[period])}")
        now = self._clock.now()
        answers = normalise_answers(priced.plan["terms"] or {}, req.answers)
        details = {"inputs": priced.inputs, "answers": answers,
                   "lines": [{"label": lbl, "amount": money_text(a)} for lbl, a in priced.lines],
                   "charges": [{"label": lbl, "amount": money_text(a)} for lbl, a in priced.charges]}
        app_id = uow.applications.create(
            company_id=employment["company_id"],
            employment_id=employment["id"],
            plan_id=req.plan_id,
            details=details,
            gross=priced.breakdown.gross.amount,
            discount=priced.discount,
            net=priced.net.amount,
            period=period,
            frequency=req.frequency,
            now=now,
            insured_dependent_id=priced.insured_id,
            charges=priced.payable.amount - priced.net.amount,
            insured_declared_at=now if priced.insured_id is not None else None,
        )
        if priced.insured_id is not None:
            uow.applications.add_member(employment["company_id"], app_id, priced.insured_id)
        elif priced.inputs.get("include_self", True):
            uow.applications.add_member(employment["company_id"], app_id, None)
        for dep_id in priced.dependent_ids:
            uow.applications.add_member(employment["company_id"], app_id, dep_id)
        audit.record(
            uow,
            actor,
            "application.submitted",
            company_id=employment["company_id"],
            entity_type="application",
            entity_id=app_id,
            plan=priced.plan["code"],
            net=money_text(priced.net),
        )
        review_row = uow.applications.get_for_review(AccessScope.everything(), None, app_id)
        assert review_row is not None
        if req.consent_text_version is not None:          # given on the purchase form, saved with the request or not at all
            record_consent(uow, actor, review_row, req.consent_text_version, req.client_ip, now)
        if not docs.takes_documents(review_row["category"], review_row["plan_documents"]):
            uow.applications.claim_notification(app_id, now)
            self._alerts.new_request(uow, review_row, now)
        return self._read(uow, actor, app_id)         # a vehicle or travel request tells underwriting when its papers are sent

    # ------------------------------------------------------------------ reads and withdraw
    def list(self, actor: CurrentUser, *, limit: int, offset: int) -> list[dict[str, Any]]:
        person, scope = self._owner(actor)
        with self._uow() as uow:
            return [
                _view(a, uow.applications.members(scope, a["id"]))
                for a in uow.applications.list_for_person(scope, person, limit=limit, offset=offset)
            ]

    def get(self, actor: CurrentUser, application_id: UUID) -> dict[str, Any]:
        with self._uow() as uow:
            out = self._read(uow, actor, application_id)
            if out["document_slots"]:
                out["documents"] = json_safe(uow.applications.documents(application_id))
            return out

    def finish_documents(self, actor: CurrentUser, application_id: UUID) -> dict[str, Any]:
        """The employee is done sending papers (or sent none). Underwriting is told now, with whatever was sent. Once only."""
        person, scope = self._owner(actor)
        now = self._clock.now()
        with self._uow() as uow:
            a = uow.applications.get_for_person(scope, person, application_id, for_update=True)
            if a is None:
                raise NotFound("Application not found")
            if not docs.takes_documents(a["category"], a["plan_documents"]):
                raise ValidationFailed("This request does not take documents")
            sent = [d["kind"] for d in uow.applications.documents(application_id)]
            missing = docs.missing_required(a["category"], a["plan_documents"], sent)
            if missing:
                raise Conflict(f"Documents still needed: {', '.join(missing)}")
            first = uow.applications.claim_notification(application_id, now)
            if first:
                review_row = uow.applications.get_for_review(AccessScope.everything(), None, application_id)
                assert review_row is not None
                self._alerts.new_request(uow, review_row, now)
            return {"notified": first}

    def add_document(self, actor: CurrentUser, application_id: UUID, kind: str, *, filename: str | None,
                     declared_type: str | None, content: bytes) -> dict[str, Any]:
        """A paper or picture for the employee's own vehicle or travel request. Checked by its bytes, stored encrypted."""
        if not docs.KIND_PATTERN.match(kind):
            raise ValidationFailed("Unknown document")
        if self._cipher is None:
            raise Forbidden("Documents cannot be stored right now")
        person, scope = self._owner(actor)
        info = inspect_document(filename, declared_type, content)
        now = self._clock.now()
        with self._uow() as uow:
            a = uow.applications.get_for_person(scope, person, application_id, for_update=True)
            if a is None:
                raise NotFound("Application not found")
            allowed = {s.kind for s in docs.slots(a["category"], a["plan_documents"])}
            if not allowed:
                raise ValidationFailed("This request does not take documents")
            if kind not in allowed:
                raise ValidationFailed("This request does not take that document")
            if a["status"] not in docs.UPLOAD_STATUSES:
                raise Conflict("Documents can no longer be added to this request")
            uow.applications.put_document(a["company_id"], application_id, kind, info,
                                          self._cipher.encrypt_bytes(content, docs.CONTEXT), actor.id, now)
            audit.record(uow, actor, "application.document_added", company_id=a["company_id"], entity_type="application",
                         entity_id=application_id, kind=kind, size_bytes=info.size_bytes, mime_type=info.mime_type)
            return json_object({"kind": kind, "filename": info.filename, "mime_type": info.mime_type, "size_bytes": info.size_bytes})

    def withdraw(self, actor: CurrentUser, application_id: UUID) -> dict[str, Any]:
        person, scope = self._owner(actor)
        with self._uow() as uow:
            a = uow.applications.get_for_person(scope, person, application_id, for_update=True)
            if a is None:
                raise NotFound("Application not found")
            ensure_transition(a["status"], ApplicationStatus.WITHDRAWN)
            if not uow.applications.set_status(application_id, ApplicationStatus.WITHDRAWN.value, a["version"]):
                raise Conflict("The application was changed by someone else; reload and try again")
            uow.policies.discard_pending(application_id)      # an approved application has a policy still waiting for its number
            audit.record(
                uow, actor, "application.withdrawn", company_id=a["company_id"], entity_type="application", entity_id=application_id
            )
            return self._read(uow, actor, application_id)

    def reply(self, actor: CurrentUser, application_id: UUID, message: str) -> dict[str, Any]:
        """The employee's answer to a request for more information: the request goes back to the underwriters' queue."""
        person, scope = self._owner(actor)
        text = message.strip()
        if not 3 <= len(text) <= 1000:
            raise ValidationFailed("The reply must be between 3 and 1000 characters")
        with self._uow() as uow:
            a = uow.applications.get_for_person(scope, person, application_id, for_update=True)
            if a is None:
                raise NotFound("Application not found")
            ensure_transition(a["status"], ApplicationStatus.SUBMITTED)
            if a["status"] != ApplicationStatus.INFO_REQUESTED.value:
                raise Conflict("Only a request waiting for more information can be answered")
            if not uow.applications.reply(application_id, a["version"], text, self._clock.now()):
                raise Conflict("The application was changed by someone else; reload and try again")
            audit.record(
                uow, actor, "application.info_provided", company_id=a["company_id"], entity_type="application", entity_id=application_id
            )
            return self._read(uow, actor, application_id)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _owner(actor: CurrentUser) -> tuple[UUID, AccessScope]:
        if actor.person_id is None:
            raise Forbidden("Only employees have applications")
        return actor.person_id, actor.own_scope()

    def _read(self, uow: UnitOfWork, actor: CurrentUser, application_id: UUID) -> dict[str, Any]:
        person, scope = self._owner(actor)
        a = uow.applications.get_for_person(scope, person, application_id)
        if a is None:
            raise NotFound("Application not found")  # also the answer for someone else's application
        return _view(a, uow.applications.members(scope, application_id))

    @staticmethod
    def _employment(uow: UnitOfWork, person_id: UUID, employment_id: UUID | None) -> dict[str, Any]:
        return pick_employment(uow, person_id, employment_id)
