"""Claims. The employee reports a claim on one of their own active policies and adds documents; it is routed to the provider that
issued the policy, whose claims team moves it along. Everything the employee writes stays out of the audit log and the emails."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import AccessScope, CurrentUser
from app.domain.claim import (
    MAX_DOCUMENTS_PER_CLAIM,
    OPEN,
    ClaimStatus,
    checklist,
    claim_kind,
    clean_amount,
    clean_description,
    clean_details,
    document_kind,
    ensure_claim_transition,
    inspect_document,
    missing_documents,
    new_reference,
    require_note,
    settlement_amount,
    staff_claim_type,
    turnaround_days,
    validate_incident_date,
)
from app.domain.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.domain.policy import PolicyStatus
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.domain.serialization import json_safe
from app.repositories.claims import ReferenceTaken
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.idempotency import CreateResult, fingerprint, run_once
from app.services.staff_alerts import StaffAlerts

STATUSES = {s.value for s in ClaimStatus}
_REFERENCE_TRIES = 5


def _json(value: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = json_safe(value)
    return out


def _document(d: dict[str, Any]) -> dict[str, Any]:
    return {k: d[k] for k in ("id", "filename", "mime_type", "size_bytes", "sha256", "created_at", "kind")}


def _nominee(inputs: dict[str, Any] | None) -> dict[str, str] | None:
    """The nominee a term life policy named when it was requested (the name and relationship only; the CNIC stays with the application)."""
    name = (inputs or {}).get("beneficiary_name")
    return {"name": str(name), "relationship": str((inputs or {}).get("beneficiary_relationship", ""))} if name else None


class ClaimService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, alerts: StaffAlerts | None = None) -> None:
        self._uow, self._clock = uow, clock
        self._alerts = alerts or StaffAlerts("", "")

    # ------------------------------------------------------------------ the employee reports a claim
    def intimate(
        self, actor: CurrentUser, *, key: str, policy_id: UUID, claim_type: str, incident_date: date, description: str | None,
        amount_claimed: Decimal | None = None, details: dict[str, str] | None = None,
    ) -> CreateResult:
        person, _ = self._owner(actor)
        text = clean_description(description)
        request_hash = fingerprint(
            "claim.intimate", policy=str(policy_id), kind=claim_type, incident=incident_date, description=text,
            amount=amount_claimed, details=details or {},
        )
        with self._uow() as uow:
            return run_once(
                uow, actor, key, request_hash,
                lambda: self._intimate(uow, actor, person, policy_id, claim_type, incident_date, text, amount_claimed, details or {}),
            )

    def _intimate(
        self, uow: UnitOfWork, actor: CurrentUser, person: UUID, policy_id: UUID, claim_type: str, incident: date, text: str | None,
        amount: Decimal | None, details: dict[str, str],
    ) -> dict[str, Any]:
        now = self._clock.now()
        policy = uow.policies.get_for_person(actor.own_scope(), person, policy_id)
        if policy is None:
            raise NotFound("Policy not found")  # also the answer for someone else's policy
        if policy["status"] != PolicyStatus.ACTIVE.value:
            raise Conflict("Claims can only be made on an active policy")
        kind = claim_kind(policy["product_code"], claim_type)
        if kind.by_staff:
            raise ValidationFailed("That kind of claim is not available for this policy")
        validate_incident_date(incident, now.date(), policy["start_date"], policy["end_date"])
        claimed = clean_amount(amount, "The amount claimed", required=kind.amount_required)
        facts = clean_details(kind, details)
        claim_id = self._create(uow, policy, claim_type, incident, text, claimed, facts, now)
        audit.record(
            uow, actor, "claim.intimated", company_id=policy["company_id"], entity_type="claim", entity_id=claim_id, claim_type=claim_type
        )
        claim = uow.claims.get_for_person(actor.own_scope(), person, claim_id)
        assert claim is not None
        uow.outbox.enqueue(claim["work_email"], "claim_intimated", {"reference": claim["reference"], "product": claim["product_name"]}, now)
        self._alerts.claim_submitted(uow, claim, now)
        return self._view(uow, claim)

    def _create(
        self, uow: UnitOfWork, policy: dict[str, Any], claim_type: str, incident: date, text: str | None, claimed: Decimal | None,
        facts: dict[str, str], now: Any,
    ) -> UUID:
        for _ in range(_REFERENCE_TRIES):
            reference = new_reference(now.year)
            try:
                with uow.savepoint():
                    claim_id = uow.claims.create(
                        company_id=policy["company_id"],
                        employment_id=policy["employment_id"],
                        policy_id=policy["id"],
                        provider_id=policy["provider_id"],
                        reference=reference,
                        claim_type=claim_type,
                        incident_date=incident,
                        description=text,
                        amount_claimed=claimed,
                        details=facts,
                        now=now,
                    )
                return claim_id
            except ReferenceTaken:
                continue
        raise Conflict("A claim reference could not be allocated; please try again")

    # ------------------------------------------------------------------ the employee's own claims
    def list_own(self, actor: CurrentUser, *, limit: int, offset: int) -> list[dict[str, Any]]:
        person, scope = self._owner(actor)
        with self._uow() as uow:
            rows = uow.claims.list_for_person(scope, person, limit=limit, offset=offset)
            docs = uow.claims.documents_for([r["id"] for r in rows])
            return [self._view(uow, r, docs[r["id"]]) for r in rows]

    def get(self, actor: CurrentUser, claim_id: UUID) -> dict[str, Any]:
        person, scope = self._owner(actor)
        with self._uow() as uow:
            claim = uow.claims.get_for_person(scope, person, claim_id)
            if claim is None:
                raise NotFound("Claim not found")  # someone else's claim gets the same answer
            return self._view(uow, claim)

    def add_document(
        self, actor: CurrentUser, claim_id: UUID, *, filename: str | None, declared_type: str | None, content: bytes,
        kind: str | None = None,
    ) -> dict[str, Any]:
        person, scope = self._owner(actor)
        info = inspect_document(filename, declared_type, content)
        now = self._clock.now()
        with self._uow() as uow:
            claim = uow.claims.get_for_person(scope, person, claim_id, for_update=True)  # the lock keeps the count and the status honest
            if claim is None:
                raise NotFound("Claim not found")
            if claim["status"] not in {s.value for s in OPEN}:
                raise Conflict("Documents can no longer be added to this claim")
            if claim["documents_count"] >= MAX_DOCUMENTS_PER_CLAIM:
                raise Conflict(f"A claim can hold at most {MAX_DOCUMENTS_PER_CLAIM} documents")
            line = document_kind(claim_kind(claim["product_code"], claim["claim_type"]), kind)
            doc_id = uow.claims.add_document(claim["company_id"], claim_id, info, content, actor.id, now, line)
            audit.record(uow, actor, "claim.document_added", company_id=claim["company_id"], entity_type="claim", entity_id=claim_id,
                         size_bytes=info.size_bytes, mime_type=info.mime_type)
            row = {"id": doc_id, "created_at": now, "filename": info.filename, "mime_type": info.mime_type,
                   "size_bytes": info.size_bytes, "sha256": info.sha256, "kind": line}
            return _json(_document(row))

    # ------------------------------------------------------------------ the provider's claims team
    def queue(self, actor: CurrentUser, *, status: str | None, limit: int, offset: int) -> dict[str, Any]:
        actor.require(Permission.CLAIM_READ)
        if status is not None and status not in STATUSES:
            raise ValidationFailed("Unknown status")
        statuses = (status,) if status else tuple(s.value for s in OPEN)
        with self._uow() as uow:
            providers = actor.provider_scope(Permission.CLAIM_READ).provider_ids
            rows, total = uow.claims.queue(AccessScope.everything(), providers, statuses, limit=limit, offset=offset)
            docs = uow.claims.documents_for([r["id"] for r in rows])
            return {"total": total, "items": [self._item(r, docs[r["id"]]) for r in rows]}

    def read_document(self, actor: CurrentUser, claim_id: UUID, document_id: UUID) -> tuple[dict[str, Any], bytes]:
        """The provider's team opening a document. Every view is audited."""
        actor.require(Permission.CLAIM_READ)
        with self._uow() as uow:
            providers = actor.provider_scope(Permission.CLAIM_READ).provider_ids
            claim = uow.claims.get_for_review(AccessScope.everything(), providers, claim_id)
            doc = uow.claims.document(claim_id, document_id) if claim is not None else None
            if claim is None or doc is None:
                raise NotFound("Document not found")  # another provider's claim gets the same answer
            audit.record(uow, actor, "claim.document_viewed", company_id=claim["company_id"], entity_type="claim_document",
                         entity_id=document_id, claim=str(claim_id))
            return {k: doc[k] for k in ("filename", "mime_type")}, bytes(doc["content"])

    def move(
        self, actor: CurrentUser, claim_id: UUID, status: str, note: str | None, amount: Decimal | None = None
    ) -> dict[str, Any]:
        actor.require(Permission.CLAIM_PROCESS)
        try:
            target = ClaimStatus(status)
        except ValueError as exc:
            raise ValidationFailed("Unknown status") from exc
        text = require_note(target, note)
        now = self._clock.now()
        with self._uow() as uow:
            providers = actor.provider_scope(Permission.CLAIM_PROCESS).provider_ids
            claim = uow.claims.get_for_review(AccessScope.everything(), providers, claim_id, for_update=True)
            if claim is None:
                raise NotFound("Claim not found")  # another provider's claim gets the same answer
            ensure_claim_transition(claim["status"], target)
            paid = settlement_amount(target, amount, claim["amount_claimed"], claim["approved_amount"])
            if target is ClaimStatus.APPROVED:
                received = [d["kind"] for d in uow.claims.documents_for([claim_id])[claim_id]]
                missing = missing_documents(claim_kind(claim["product_code"], claim["claim_type"]), received)
                if missing:
                    raise Conflict(f"Documents still needed before this claim can be approved: {', '.join(missing)}")
            approved, settled = (paid, None) if target is ClaimStatus.APPROVED else (None, paid)
            moved = uow.claims.set_status(
                claim_id, claim["version"], target.value, text, now, approved_amount=approved, settled_amount=settled)
            if not moved:
                raise Conflict("The claim was changed by someone else; reload and try again")
            audit.record(uow, actor, f"claim.status.{target.value}", company_id=claim["company_id"], entity_type="claim",
                         entity_id=claim_id, from_status=claim["status"])
            mail = {"reference": claim["reference"], "product": claim["product_name"], "status": target.value, "note": text}
            if paid is not None:
                mail["amount"] = f"{paid:.2f}"
            if not claim["claim_details"].get("registered_by_staff"):
                uow.outbox.enqueue(claim["work_email"], "claim_status_changed", mail, now)
            return {"id": str(claim_id), "reference": claim["reference"], "status": target.value,
                    "review_note": text or claim["review_note"], "version": claim["version"] + 1,
                    "approved_amount": None if approved is None else f"{approved:.2f}",
                    "settled_amount": None if settled is None else f"{settled:.2f}"}

    def register_death(
        self, actor: CurrentUser, policy_number: str, *, date_of_death: date, details: dict[str, str], description: str | None
    ) -> dict[str, Any]:
        """A nominee cannot sign in (only employees do), so the claims team registers the death claim for them. The employee is not
        emailed; the claim carries who is claiming and is checked against the same documents as any other."""
        actor.require(Permission.CLAIM_PROCESS)
        text = clean_description(description)
        now = self._clock.now()
        with self._uow() as uow:
            providers = actor.provider_scope(Permission.CLAIM_PROCESS).provider_ids
            found = uow.policies.find_by_number(providers, policy_number)
            if len(found) > 1:
                raise Conflict("More than one policy has that number; ask the provider's team to register it")
            policy = uow.policies.get_for_provider(providers, found[0]["id"], for_update=True) if found else None
            claim_type = staff_claim_type(policy["product_code"]) if policy else None
            if policy is None or claim_type is None:
                raise NotFound("Policy not found")      # another provider's policy, or a product with no death claim, gets the same answer
            if policy["status"] not in {PolicyStatus.ACTIVE.value, PolicyStatus.EXPIRED.value}:
                raise Conflict("A death claim can only be registered on an issued policy")
            kind = claim_kind(policy["product_code"], claim_type)
            validate_incident_date(date_of_death, now.date(), policy["start_date"], policy["end_date"])
            facts = {**clean_details(kind, details), "registered_by_staff": True}      # type: ignore[dict-item]
            if uow.claims.open_for_policy(policy["id"], claim_type):
                raise Conflict("A death claim is already open for this policy")
            claim_id = self._create(uow, policy, claim_type, date_of_death, text, None, facts, now)
            audit.record(uow, actor, "claim.registered_by_staff", company_id=policy["company_id"], entity_type="claim", entity_id=claim_id,
                         claim_type=claim_type)
            claim = uow.claims.get_for_review(AccessScope.everything(), providers, claim_id)
            assert claim is not None
            return self._item(claim, [])

    # ------------------------------------------------------------------ views
    @staticmethod
    def _facts(c: dict[str, Any], docs: list[dict[str, Any]]) -> dict[str, Any]:
        """What the claim captured and where it stands: the amounts, the facts asked for, the checklist and the turnaround."""
        kind = claim_kind(c["product_code"], c["claim_type"])
        ended = c["settled_at"] or c["decided_at"]
        return {
            "amount_claimed": None if c["amount_claimed"] is None else f"{c['amount_claimed']:.2f}",
            "details": {k: v for k, v in c["claim_details"].items() if k != "registered_by_staff"},
            "registered_by_staff": bool(c["claim_details"].get("registered_by_staff")),
            "approved_amount": None if c["approved_amount"] is None else f"{c['approved_amount']:.2f}",
            "settled_amount": None if c["settled_amount"] is None else f"{c['settled_amount']:.2f}",
            "turnaround_days": turnaround_days(c["created_at"], ended),
            "checklist": checklist(kind, [d["kind"] for d in docs]),
        }

    @staticmethod
    def _owner(actor: CurrentUser) -> tuple[UUID, AccessScope]:
        if actor.person_id is None:
            raise Forbidden("Only employees have claims")
        return actor.person_id, actor.own_scope()

    @staticmethod
    def _view(uow: UnitOfWork, c: dict[str, Any], documents: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        docs = documents if documents is not None else uow.claims.documents_for([c["id"]])[c["id"]]
        return _json({
            "id": c["id"],
            "reference": c["reference"],
            "status": c["status"],
            "claim_type": c["claim_type"],
            "incident_date": c["incident_date"],
            "description": c["description"],
            "review_note": c["review_note"],
            **ClaimService._facts(c, docs),
            "policy": {
                "id": c["policy_id"], "policy_number": c["policy_number"], "product": c["product_name"],
                "category": c["product_category"], "icon": c["product_icon"], "plan": c["plan_name"],
            },
            "provider": c["provider_name"],
            "documents": [_document(d) for d in docs],
            "version": c["version"],
            "created_at": c["created_at"],
            "updated_at": c["updated_at"],
        })

    @staticmethod
    def _item(c: dict[str, Any], documents: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return _json({
            "id": c["id"],
            "reference": c["reference"],
            "status": c["status"],
            "claim_type": c["claim_type"],
            "incident_date": c["incident_date"],
            "description": c["description"],
            "review_note": c["review_note"],
            "policy_number": c["policy_number"],
            "product": c["product_name"],
            "plan": c["plan_name"],
            "employee_name": c["employee_name"],
            "employee_no": c["employee_no"],
            "employee_mobile": c["employee_mobile"],
            "company": c["company_name"],
            "documents_count": c["documents_count"],
            "documents": [{k: d[k] for k in ("id", "filename", "mime_type", "size_bytes", "kind")} for d in documents or []],
            **ClaimService._facts(c, documents or []),
            "nominee": _nominee(c["policy_inputs"]),
            "version": c["version"],
            "created_at": c["created_at"],
            "updated_at": c["updated_at"],
        })
