"""Underwriting review: the queue, one application, and the moves start review, request info, approve, reject,
then issue (policy number and dates by hand) and correct. Everything is limited to the underwriter's provider grants."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.core.crypto import FieldCipher
from app.domain import application_documents
from app.domain.access import AccessScope, CurrentUser
from app.domain.application import ApplicationStatus, ensure_transition
from app.domain.deduction import first_deduction_period, schedule
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.money import Money
from app.domain.policy import PolicyStatus, ensure_policy_transition, validate_policy_number, validate_term
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.domain.serialization import json_object
from app.repositories.applications import OPEN_STATUSES
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.idempotency import CreateResult, fingerprint, run_once

STATUSES = {s.value for s in ApplicationStatus}


def _money(value: Any) -> str:
    return f"{Decimal(value):.2f}"


def policy_view(p: dict[str, Any]) -> dict[str, Any]:
    return json_object(
        {
            "id": p["id"],
            "application_id": p["application_id"],
            "status": p["status"],
            "policy_number": p["policy_number"],
            "start_date": p["start_date"],
            "end_date": p["end_date"],
            "premium_net": _money(p["premium_net"]),
            "premium_charges": _money(p["premium_charges"]),
            "frequency": p["frequency"],
            "product": p["product_name"],
            "plan": p["plan_name"],
            "provider": p["provider_name"],
            "version": p["version"],
        }
    )


class UnderwritingService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, cipher: FieldCipher | None = None) -> None:
        self._uow, self._clock, self._cipher = uow, clock, cipher

    # ------------------------------------------------------------------ reads
    def queue(self, actor: CurrentUser, *, status: str | None, limit: int, offset: int) -> dict[str, Any]:
        actor.require(Permission.APPLICATION_READ)
        if status is not None and status not in STATUSES:
            raise ValidationFailed("Unknown status")
        statuses = (status,) if status else OPEN_STATUSES
        with self._uow() as uow:
            rows, total = uow.applications.queue(
                AccessScope.everything(), actor.provider_scope(Permission.APPLICATION_READ).provider_ids, statuses,
                limit=limit, offset=offset
            )
            return {"total": total, "items": [self._item(r) for r in rows]}

    def get(self, actor: CurrentUser, application_id: UUID) -> dict[str, Any]:
        actor.require(Permission.APPLICATION_READ)
        with self._uow() as uow:
            a = self._find(uow, actor, application_id, Permission.APPLICATION_READ)
            audit.record(uow, actor, "application.viewed", company_id=a["company_id"], entity_type="application", entity_id=application_id)
            policy = uow.policies.for_application(application_id)
            return json_object(
                {
                    "documents": [{**d, "label": application_documents.label_for(d["kind"], a["plan_documents"])}
                                  for d in uow.applications.documents(application_id)],
                    "id": a["id"],
                    "status": a["status"],
                    "product": a["product_name"],
                    "plan": a["plan_name"],
                    "category": a["category"],
                    "premium_gross": _money(a["premium_gross"]),
                    "discount_percent": f"{a['discount_percent']:.2f}",
                    "premium_net": _money(a["premium_net"]),
                    "premium_charges": _money(a["premium_charges"]),
                    "premium_period": a["premium_period"],
                    "frequency": a["frequency"],
                    "details": a["details"],
                    "review_note": a["review_note"],
                    "reply_note": a["reply_note"],
                    "reviewed_at": a["reviewed_at"],
                    "submitted_at": a["submitted_at"],
                    "version": a["version"],
                    "consent_given": a["consent_given"],
                    "employee": {
                        "full_name": a["employee_name"],
                        "employee_no": a["employee_no"],
                        "department": a["department"],
                        "company": a["company_name"],
                        "cnic_last4": a["cnic_last4"],
                        "date_of_birth": a["employee_dob"],
                    },
                    "members": [{**m, "relation": m["relation"] or "self"} for m in uow.applications.members_for_review(application_id)],
                    "policy": None
                    if policy is None
                    else {"id": policy["id"], "status": policy["status"], "policy_number": policy["policy_number"]},
                }
            )

    # ------------------------------------------------------------------ review moves
    def start_review(self, actor: CurrentUser, application_id: UUID) -> dict[str, Any]:
        return self._move(actor, application_id, ApplicationStatus.IN_REVIEW, "application.review_started")

    def request_info(self, actor: CurrentUser, application_id: UUID, note: str) -> dict[str, Any]:
        return self._move(
            actor,
            application_id,
            ApplicationStatus.INFO_REQUESTED,
            "application.info_requested",
            note=note,
            template="application_info_requested",
        )

    def approve(self, actor: CurrentUser, application_id: UUID) -> dict[str, Any]:
        return self._move(actor, application_id, ApplicationStatus.APPROVED, "application.approved", template="application_approved")

    def reject(self, actor: CurrentUser, application_id: UUID, note: str) -> dict[str, Any]:
        return self._move(
            actor, application_id, ApplicationStatus.REJECTED, "application.rejected", note=note, template="application_rejected"
        )

    def _move(
        self,
        actor: CurrentUser,
        application_id: UUID,
        target: ApplicationStatus,
        action: str,
        *,
        note: str | None = None,
        template: str | None = None,
    ) -> dict[str, Any]:
        actor.require(Permission.APPLICATION_REVIEW)
        now = self._clock.now()
        with self._uow() as uow:
            # the row lock makes two reviewers take turns
            a = self._find(uow, actor, application_id, Permission.APPLICATION_REVIEW, for_update=True)
            ensure_transition(a["status"], target)
            if not uow.applications.review(application_id, target.value, a["version"], reviewer_id=actor.id, note=note, now=now):
                raise Conflict("The application was changed by someone else; reload and try again")
            if target is ApplicationStatus.APPROVED:
                uow.policies.create_pending(
                    company_id=a["company_id"],
                    employment_id=a["employment_id"],
                    application_id=application_id,
                    plan_id=a["plan_id"],
                    provider_id=a["provider_id"],
                    premium_net=a["premium_net"],
                )
            audit.record(uow, actor, action, company_id=a["company_id"], entity_type="application", entity_id=application_id)
            if template:
                uow.outbox.enqueue(a["work_email"], template, {"product": a["product_name"], "reason": note}, now)
            return {"id": str(application_id), "status": target.value, "review_note": note or a["review_note"], "version": a["version"] + 1}

    # ------------------------------------------------------------------ issue
    def issue(
        self, actor: CurrentUser, application_id: UUID, *, key: str, policy_number: str, start_date: date, end_date: date
    ) -> CreateResult:
        actor.require(Permission.POLICY_ISSUE)
        number = validate_policy_number(policy_number)
        validate_term(start_date, end_date)
        request_hash = fingerprint("policy.issue", application=str(application_id), number=number, start=start_date, end=end_date)
        with self._uow() as uow:
            return run_once(uow, actor, key, request_hash, lambda: self._issue(uow, actor, application_id, number, start_date, end_date))

    def _issue(self, uow: UnitOfWork, actor: CurrentUser, application_id: UUID, number: str, start: date, end: date) -> dict[str, Any]:
        now = self._clock.now()
        a = self._find(uow, actor, application_id, Permission.POLICY_ISSUE, for_update=True)
        ensure_transition(a["status"], ApplicationStatus.ISSUED)
        if not a["consent_given"]:
            raise Conflict("The employee must consent to the payroll deduction before the policy is issued")
        policy = uow.policies.for_application(application_id, for_update=True)
        if policy is None:
            raise Conflict("This application has no policy waiting for a number")
        ensure_policy_transition(policy["status"], PolicyStatus.ACTIVE)
        uow.policies.activate(policy["id"], policy["version"], number=number, start=start, end=end, issued_by=actor.id, now=now)
        if not uow.applications.set_status(application_id, ApplicationStatus.ISSUED.value, a["version"]):
            raise Conflict("The application was changed by someone else; reload and try again")
        payable = Money(a["premium_net"] + a["premium_charges"])
        items = schedule(a["premium_period"], a["frequency"], payable, first_deduction_period(now.date()))
        uow.deductions.create_lines(company_id=a["company_id"], employment_id=a["employment_id"], policy_id=policy["id"], items=items)
        audit.record(
            uow, actor, "policy.issued", company_id=a["company_id"], entity_type="policy", entity_id=policy["id"], deductions=len(items)
        )
        uow.outbox.enqueue(
            a["work_email"],
            "policy_issued",
            {"product": a["product_name"], "policy_number": number, "start_date": start.isoformat(), "end_date": end.isoformat()},
            now,
        )
        issued = uow.policies.for_application(application_id)
        assert issued is not None
        return policy_view(issued)

    # ------------------------------------------------------------------ correct an issued policy
    def amend_policy(
        self,
        actor: CurrentUser,
        policy_id: UUID,
        *,
        version: int,
        policy_number: str | None,
        start_date: date | None,
        end_date: date | None,
    ) -> dict[str, Any]:
        actor.require(Permission.POLICY_ISSUE)
        if policy_number is None and start_date is None and end_date is None:
            raise ValidationFailed("Give a policy number or a date to change")
        with self._uow() as uow:
            p = uow.policies.get_for_provider(actor.provider_scope(Permission.POLICY_ISSUE).provider_ids, policy_id, for_update=True)
            if p is None:
                raise NotFound("Policy not found")
            if p["status"] != PolicyStatus.ACTIVE.value:
                raise Conflict("Only an issued policy can be corrected; a policy waiting for its number is issued instead")
            if p["version"] != version:
                raise Conflict("The policy was changed by someone else; reload and try again")
            number = validate_policy_number(policy_number) if policy_number is not None else p["policy_number"]
            start, end = start_date or p["start_date"], end_date or p["end_date"]
            validate_term(start, end)
            uow.policies.amend(policy_id, version, number=number, start=start, end=end)
            changed = [
                n for n, v in (("policy_number", policy_number), ("start_date", start_date), ("end_date", end_date)) if v is not None
            ]
            audit.record(
                uow, actor, "policy.updated", company_id=p["company_id"], entity_type="policy", entity_id=policy_id, fields=changed
            )
            updated = uow.policies.get_for_provider(actor.provider_scope(Permission.POLICY_ISSUE).provider_ids, policy_id)
            assert updated is not None
            return policy_view(updated)

    # ------------------------------------------------------------------ helpers
    def read_document(self, actor: CurrentUser, application_id: UUID, kind: str) -> tuple[dict[str, Any], bytes]:
        """One uploaded paper or picture, opened for the provider's underwriter. Every opening is recorded."""
        actor.require(Permission.APPLICATION_READ)
        if not application_documents.KIND_PATTERN.match(kind) or self._cipher is None:
            raise NotFound("Document not found")
        with self._uow() as uow:
            a = self._find(uow, actor, application_id, Permission.APPLICATION_READ)
            doc = uow.applications.document(application_id, kind)
            if doc is None:
                raise NotFound("Document not found")
            audit.record(uow, actor, "application.document_viewed", company_id=a["company_id"], entity_type="application",
                         entity_id=application_id, kind=kind)
            return ({"filename": doc["filename"], "mime_type": doc["mime_type"]},
                    self._cipher.decrypt_bytes(bytes(doc["content_enc"]), application_documents.CONTEXT))

    @staticmethod
    def _find(
        uow: UnitOfWork, actor: CurrentUser, application_id: UUID, permission: Permission, *, for_update: bool = False
    ) -> dict[str, Any]:
        a = uow.applications.get_for_review(
            AccessScope.everything(), actor.provider_scope(permission).provider_ids, application_id, for_update=for_update
        )
        if a is None:
            raise NotFound("Application not found")  # also the answer for another provider's application
        return a

    @staticmethod
    def _item(r: dict[str, Any]) -> dict[str, Any]:
        return json_object(
            {
                "id": r["id"],
                "status": r["status"],
                "product": r["product_name"],
                "plan": r["plan_name"],
                "company": r["company_name"],
                "employee_name": r["employee_name"],
                "employee_no": r["employee_no"],
                "premium_net": _money(r["premium_net"]),
                "frequency": r["frequency"],
                "submitted_at": r["submitted_at"],
            }
        )
