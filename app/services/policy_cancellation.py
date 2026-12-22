"""Underwriting's side of a cancellation: see who has asked, preview the settlement, and cancel from a date."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.cancellation import Settlement, check_effective_date, settle
from app.domain.errors import Conflict, NotFound
from app.domain.policy import PolicyStatus, ensure_policy_transition
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.domain.serialization import json_object
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit


def _settlement_view(s: Settlement, effective: date) -> dict[str, Any]:
    return {
        "effective_date": effective.isoformat(), "basis": s.basis, "term_premium": f"{s.term_premium:.2f}",
        "collected": f"{s.collected:.2f}", "earned": f"{s.earned:.2f}", "refund": f"{s.refund:.2f}", "shortfall": f"{s.shortfall:.2f}",
    }


class PolicyCancellationService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    def requests(self, actor: CurrentUser, *, limit: int) -> list[dict[str, Any]]:
        """Active policies whose employee has asked to cancel, oldest first. The reason is shown here, never emailed."""
        actor.require(Permission.POLICY_ISSUE)
        with self._uow() as uow:
            rows = uow.policies.cancellation_requests(actor.provider_scope(Permission.POLICY_ISSUE).provider_ids, limit)
            return [json_object({
                "id": r["id"], "version": r["version"], "policy_number": r["policy_number"], "product": r["product_name"],
                "plan": r["plan_name"], "employee_name": r["employee_name"], "employee_no": r["employee_no"],
                "company": r["company_name"], "start_date": r["start_date"], "end_date": r["end_date"],
                "requested_at": r["cancellation_requested_at"], "reason": r["cancellation_reason"],
            }) for r in rows]

    def preview(self, actor: CurrentUser, policy_id: UUID, effective: date | None) -> dict[str, Any]:
        actor.require(Permission.POLICY_ISSUE)
        with self._uow() as uow:
            p, when, s = self._work(uow, actor, policy_id, effective, for_update=False)
            return {**_settlement_view(s, when), "in_flight": bool(uow.policies.instalment_totals(policy_id)["in_flight"])}

    def cancel(self, actor: CurrentUser, policy_id: UUID, *, version: int, effective: date | None, note: str | None) -> dict[str, Any]:
        actor.require(Permission.POLICY_ISSUE)
        with self._uow() as uow:
            p, when, s = self._work(uow, actor, policy_id, effective, for_update=True)
            if p["version"] != version:
                raise Conflict("The policy was changed by someone else; reload and try again")
            if uow.policies.instalment_totals(policy_id)["in_flight"]:
                raise Conflict("A payroll deduction for this policy is being processed; cancel once it has been completed or reconciled")
            now = self._clock.now()
            ensure_policy_transition(p["status"], PolicyStatus.CANCELLED)
            if not uow.policies.cancel(policy_id, version, by=actor.id, now=now, effective=when, basis=s.basis, earned=s.earned,
                                       refund=s.refund, shortfall=s.shortfall, note=note):
                raise Conflict("The policy was changed by someone else; reload and try again")
            uow.policies.cancel_scheduled_instalments(policy_id)
            audit.record(uow, actor, "policy.cancelled", company_id=p["company_id"], entity_type="policy", entity_id=policy_id,
                         basis=s.basis, effective=when.isoformat(), refund=str(s.refund))
            email = uow.policies.employee_email(policy_id)
            if email:
                uow.outbox.enqueue(email, "policy_cancelled", {
                    "product": p["product_name"], "policy_number": p["policy_number"], "effective_date": when.isoformat(),
                    "basis": s.basis, "refund": f"{s.refund:.2f}"}, now)
            return {"policy_id": str(policy_id), "status": "cancelled", **_settlement_view(s, when), "note": note}

    def _work(self, uow: UnitOfWork, actor: CurrentUser, policy_id: UUID, effective: date | None, *, for_update: bool
              ) -> tuple[dict[str, Any], date, Settlement]:
        p = uow.policies.get_for_provider(actor.provider_scope(Permission.POLICY_ISSUE).provider_ids, policy_id, for_update=for_update)
        if p is None:
            raise NotFound("Policy not found")
        if p["status"] != PolicyStatus.ACTIVE.value:
            raise Conflict("Only an active policy can be cancelled")
        today = self._clock.now().date()
        when = effective or (p["cancellation_requested_at"].date() if p["cancellation_requested_at"] else today)
        check_effective_date(p["start_date"], p["end_date"], when, today)
        totals = uow.policies.instalment_totals(policy_id)
        s = settle(start=p["start_date"], end=p["end_date"], issued_on=p["issued_at"].date(), effective=when,
                   term_premium=Decimal(totals["term"]), collected=Decimal(totals["collected"]),
                   claims_made=uow.policies.claims_made(policy_id) > 0)
        return p, when, s
