"""Consent to payroll deduction (employee) and the HR side: enrollments, the month's deductions, and approval."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.application import ApplicationStatus
from app.domain.deduction import (
    CONSENT_TEXT_VERSION,
    DeductionStatus,
    ensure_deduction_transition,
    first_deduction_period,
    instalment_count,
    parse_period,
    schedule,
)
from app.domain.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.domain.money import Money
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.domain.serialization import json_object
from app.repositories.applications import ENROLLED_STATUSES
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.idempotency import CreateResult, fingerprint, run_once

CONSENT_OPEN = (ApplicationStatus.SUBMITTED, ApplicationStatus.IN_REVIEW, ApplicationStatus.INFO_REQUESTED, ApplicationStatus.APPROVED)
STATUSES = {s.value for s in ApplicationStatus}


def _money(value: Any) -> str:
    return f"{Decimal(value):.2f}"


def check_consent_wording(text_version: str) -> None:
    if text_version != CONSENT_TEXT_VERSION:
        raise ValidationFailed("The consent wording has changed; reload the page and read it again")


def record_consent(
    uow: UnitOfWork, actor: CurrentUser, application: dict[str, Any], text_version: str, client_ip: str | None, now: datetime
) -> dict[str, Any]:
    """Store the employee's consent to the payroll deduction for one application, with its audit entry."""
    application_id = application["id"]
    count = instalment_count(application["premium_period"], application["frequency"])
    uow.deductions.create_consent(
        company_id=application["company_id"],
        employment_id=application["employment_id"],
        application_id=application_id,
        text_version=text_version,
        instalments=count,
        ip=client_ip,
        now=now,
    )
    audit.record(
        uow,
        actor,
        "consent.given",
        company_id=application["company_id"],
        entity_type="application",
        entity_id=application_id,
        text_version=text_version,
        instalments=count,
    )
    return json_object({"application_id": application_id, "text_version": text_version, "instalments": count, "consented_at": now})


class DeductionService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    # ------------------------------------------------------------------ employee consent
    def consent(self, actor: CurrentUser, application_id: UUID, *, key: str, text_version: str, client_ip: str | None) -> CreateResult:
        actor.require(Permission.CONSENT_GIVE_OWN)
        if actor.person_id is None:
            raise Forbidden("Only employees can give consent")
        check_consent_wording(text_version)
        request_hash = fingerprint("consent.give", application=str(application_id), text_version=text_version)
        with self._uow() as uow:
            return run_once(uow, actor, key, request_hash, lambda: self._consent(uow, actor, application_id, text_version, client_ip))

    def _consent(
        self, uow: UnitOfWork, actor: CurrentUser, application_id: UUID, text_version: str, client_ip: str | None
    ) -> dict[str, Any]:
        assert actor.person_id is not None
        a = uow.applications.get_for_person(actor.own_scope(), actor.person_id, application_id, for_update=True)
        if a is None:
            raise NotFound("Application not found")
        if ApplicationStatus(a["status"]) not in CONSENT_OPEN:
            raise Conflict("Consent can only be given while the request is open")
        if a["consent_given"]:
            raise Conflict("Consent has already been given for this request")
        return record_consent(uow, actor, a, text_version, client_ip, self._clock.now())

    # ------------------------------------------------------------------ HR: enrollments
    def enrollments(
        self, actor: CurrentUser, company_id: UUID, *, q: str | None, status: str | None, limit: int, offset: int
    ) -> dict[str, Any]:
        actor.require(Permission.ENROLLMENT_READ)
        if status is not None and status not in STATUSES:
            raise ValidationFailed("Unknown status")
        with self._uow() as uow:
            scope = self._scope(actor, uow, company_id, Permission.ENROLLMENT_READ)
            rows, total = uow.applications.enrollments(
                scope, company_id, statuses=(status,) if status else ENROLLED_STATUSES, q=q, limit=limit, offset=offset
            )
            return {"total": total, "items": [self._enrollment(r, self._clock.now().date()) for r in rows]}

    @staticmethod
    def _enrollment(r: dict[str, Any], today: Any) -> dict[str, Any]:
        items = schedule(r["premium_period"], r["frequency"], Money(r["premium_net"] + r["premium_charges"]), first_deduction_period(today))
        return json_object(
            {
                "application_id": r["application_id"],
                "employee_name": r["employee_name"],
                "employee_no": r["employee_no"],
                "department": r["department"],
                "product": r["product"],
                "plan": r["plan"],
                "application_status": r["application_status"],
                "policy_number": r["policy_number"],
                "policy_status": r["policy_status"],
                "premium_net": _money(r["premium_net"]),
                "premium_charges": _money(r["premium_charges"]),
                "frequency": r["frequency"],
                "instalment_amount": _money(items[0].amount.amount) if items else "0.00",
                "members_count": int(r["members_count"]),
                "submitted_at": r["submitted_at"],
            }
        )

    # ------------------------------------------------------------------ HR: the month's deductions
    def for_period(self, actor: CurrentUser, company_id: UUID, period_text: str, *, limit: int, offset: int) -> dict[str, Any]:
        actor.require(Permission.DEDUCTION_READ)
        period = parse_period(period_text)
        with self._uow() as uow:
            scope = self._scope(actor, uow, company_id, Permission.DEDUCTION_READ)
            by_status, amount = uow.deductions.period_summary(scope, company_id, period)
            rows = uow.deductions.for_period(scope, company_id, period, limit=limit, offset=offset)
            return json_object(
                {
                    "period": period_text,
                    "total": sum(by_status.values()),
                    "amount_total": _money(amount),
                    "by_status": by_status,
                    "items": [
                        {
                            "employee_no": r["employee_no"],
                            "employee_name": r["employee_name"],
                            "policy_number": r["policy_number"],
                            "product": r["product"],
                            "amount": _money(r["amount"]),
                            "status": r["status"],
                        }
                        for r in rows
                    ],
                }
            )

    def approve_period(self, actor: CurrentUser, company_id: UUID, *, key: str, period_text: str) -> CreateResult:
        actor.require(Permission.DEDUCTION_APPROVE)
        period = parse_period(period_text)
        request_hash = fingerprint("deductions.approve", company=str(company_id), period=period_text)
        with self._uow() as uow:

            def work() -> dict[str, Any]:
                scope = self._scope(actor, uow, company_id, Permission.DEDUCTION_APPROVE)
                count, total = uow.deductions.approve_period(scope, company_id, period, user_id=actor.id, now=self._clock.now())
                audit.record(
                    uow,
                    actor,
                    "deductions.approved",
                    company_id=company_id,
                    entity_type="deduction_period",
                    entity_id=period_text,
                    period=period_text,
                    approved=count,
                    amount_total=_money(total),
                )
                return {"period": period_text, "approved": count, "amount_total": _money(total)}

            return run_once(uow, actor, key, request_hash, work, status_code=200)

    def reconcile(self, actor: CurrentUser, company_id: UUID, *, key: str, period_text: str, rows: list[dict[str, str]]) -> CreateResult:
        """Payroll's answer for a month: each reported line is deducted or failed. Rows that match no approved line are reported back
        and skipped; the others are applied. Lines not mentioned stay approved."""
        actor.require(Permission.DEDUCTION_RECONCILE)
        period = parse_period(period_text)
        request_hash = fingerprint("deductions.reconcile", company=str(company_id), period=period_text, rows=rows)
        with self._uow() as uow:
            return run_once(
                uow, actor, key, request_hash, lambda: self._reconcile(uow, actor, company_id, period, period_text, rows), status_code=200
            )

    def _reconcile(
        self, uow: UnitOfWork, actor: CurrentUser, company_id: UUID, period: Any, period_text: str, rows: list[dict[str, str]]
    ) -> dict[str, Any]:
        scope = self._scope(actor, uow, company_id, Permission.DEDUCTION_RECONCILE)
        waiting = uow.deductions.approved_lines(scope, company_id, period)
        seen: set[tuple[str, str]] = set()
        decided: dict[str, list[Any]] = {"deducted": [], "failed": []}
        amounts = {"deducted": Decimal(0), "failed": Decimal(0)}
        skipped: list[dict[str, Any]] = []
        for number, row in enumerate(rows, start=1):
            ref = (row["employee_no"].strip(), row["policy_number"].strip())
            if ref in seen:
                skipped.append({"row": number, "reason": "duplicate"})
            elif ref in waiting:
                seen.add(ref)
                ensure_deduction_transition(DeductionStatus.APPROVED.value, DeductionStatus(row["outcome"]))
                decided[row["outcome"]].append(waiting[ref]["id"])
                amounts[row["outcome"]] += Decimal(waiting[ref]["amount"])
            else:
                exists = uow.deductions.line_exists(scope, company_id, period, *ref)
                skipped.append({"row": number, "reason": "not_approved" if exists else "not_found"})
        now = self._clock.now()
        for outcome, ids in decided.items():
            if ids:
                uow.deductions.mark(ids, outcome, now)
        remaining = len(waiting) - len(decided["deducted"]) - len(decided["failed"])
        audit.record(
            uow, actor, "deductions.reconciled", company_id=company_id, entity_type="deduction_period", entity_id=period_text,
            period=period_text, deducted=len(decided["deducted"]), failed=len(decided["failed"]), skipped=len(skipped),
            amount_deducted=_money(amounts["deducted"]), amount_failed=_money(amounts["failed"]),
        )
        return {
            "period": period_text, "deducted": len(decided["deducted"]), "failed": len(decided["failed"]),
            "amount_deducted": _money(amounts["deducted"]), "amount_failed": _money(amounts["failed"]),
            "skipped": skipped, "remaining_approved": remaining,
        }

    @staticmethod
    def _scope(actor: CurrentUser, uow: UnitOfWork, company_id: UUID, permission: Permission) -> Any:
        scope = actor.company_scope(permission).narrow(company_id)
        if actor.company_scope(permission).is_unrestricted and uow.companies.get(company_id) is None:
            raise NotFound("Company not found")
        return scope
