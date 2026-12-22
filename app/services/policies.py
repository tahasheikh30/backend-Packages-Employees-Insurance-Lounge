"""The employee's policy wallet."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import AccessScope, CurrentUser
from app.domain.claim import CLAIM_TYPES, claim_forms
from app.domain.errors import Conflict, Forbidden, NotFound
from app.domain.policy import PolicyStatus, renewable
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.domain.records import Rows
from app.domain.serialization import json_object, json_safe
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.idempotency import CreateResult, run_once
from app.services.staff_alerts import StaffAlerts


class PolicyService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, alerts: StaffAlerts | None = None) -> None:
        self._uow, self._clock = uow, clock
        self._alerts = alerts or StaffAlerts("", "")

    def request_cancellation(self, actor: CurrentUser, policy_id: UUID, reason: str, *, key: str) -> CreateResult:
        """The employee asks to cancel. The policy stays in force until underwriting confirms a date: they may need the insurer's
        own steps, and the refund depends on that date."""
        person = self._person(actor, Permission.POLICY_CANCEL_OWN)
        request_hash = hashlib.sha256(f"cancellation:{policy_id}:{reason}".encode()).hexdigest()
        with self._uow() as uow:
            return run_once(uow, actor, key, request_hash, lambda: self._cancellation(uow, actor, person, policy_id, reason))

    def _cancellation(self, uow: UnitOfWork, actor: CurrentUser, person: UUID, policy_id: UUID, reason: str) -> dict[str, Any]:
        policy = uow.policies.get_for_person(actor.own_scope(), person, policy_id)
        if policy is None:
            raise NotFound("Policy not found")
        if policy["status"] != PolicyStatus.ACTIVE.value:
            raise Conflict("Only an active policy can be cancelled")
        if policy["cancellation_requested_at"] is not None:
            raise Conflict("You have already asked to cancel this policy; underwriting will confirm the date")
        now = self._clock.now()
        who = uow.applications.get_for_review(AccessScope.everything(), None, policy["application_id"])
        assert who is not None
        uow.policies.request_cancellation(policy_id, reason, now)
        self._alerts.cancellation_request(uow, policy, who, now)
        audit.record(uow, actor, "policy.cancellation_requested", company_id=policy["company_id"], entity_type="policy",
                     entity_id=policy_id)
        return {"policy_id": policy_id, "requested": True}

    def request_renewal(self, actor: CurrentUser, policy_id: UUID, *, key: str) -> CreateResult:
        """The employee asks for their policy to be renewed. Nothing changes on the policy: underwriting is told and takes it
        from there."""
        person = self._person(actor, Permission.POLICY_RENEW_OWN)
        request_hash = hashlib.sha256(f"renewal:{policy_id}".encode()).hexdigest()
        with self._uow() as uow:
            return run_once(uow, actor, key, request_hash, lambda: self._renew(uow, actor, person, policy_id))

    def _renew(self, uow: UnitOfWork, actor: CurrentUser, person: UUID, policy_id: UUID) -> dict[str, Any]:
        policy = uow.policies.get_for_person(actor.own_scope(), person, policy_id)
        if policy is None:
            raise NotFound("Policy not found")  # also the answer for someone else's policy
        now = self._clock.now()
        if not renewable(policy["status"], policy["end_date"], now.date()):
            raise Conflict("Only an active policy, or one that ended in the last 30 days, can be renewed")
        who = uow.applications.get_for_review(AccessScope.everything(), None, policy["application_id"])
        assert who is not None
        self._alerts.renewal_request(uow, policy, who, now)
        audit.record(uow, actor, "policy.renewal_requested", company_id=policy["company_id"], entity_type="policy", entity_id=policy_id)
        return {"policy_id": policy_id, "requested": True}

    def list(self, actor: CurrentUser) -> Rows:
        person = self._person(actor)
        scope = actor.own_scope()
        with self._uow().reading() as uow:
            policies = uow.policies.list_for_person(scope, person)
            members = uow.applications.members_of(scope, [p["application_id"] for p in policies])
        return [self._card(p, members.get(p["application_id"], [])) for p in policies]

    def get(self, actor: CurrentUser, policy_id: UUID) -> dict[str, Any]:
        person = self._person(actor)
        scope = actor.own_scope()
        with self._uow() as uow:
            p = uow.policies.get_for_person(scope, person, policy_id)
            if p is None:
                raise NotFound("Policy not found")  # also the answer for someone else's policy
            card = self._card(p, uow.applications.members(scope, p["application_id"]))
            card["deductions"] = json_safe(
                [
                    {"period": r["period"].strftime("%Y-%m"), "amount": f"{Decimal(r['amount']):.2f}", "status": r["status"]}
                    for r in uow.deductions.for_policy(policy_id)
                ]
            )
            return card

    @staticmethod
    def _person(actor: CurrentUser, permission: Permission = Permission.POLICY_READ_OWN) -> UUID:
        actor.require(permission)
        if actor.person_id is None:
            raise Forbidden("Only employees have a policy wallet")
        return actor.person_id

    @staticmethod
    def _card(p: dict[str, Any], members: Rows) -> dict[str, Any]:
        end: date | None = p["end_date"]
        return json_object(
            {
                "id": p["id"],
                "status": p["status"],
                "policy_number": p["policy_number"],
                "product": p["product_name"],
                "product_category": p["product_category"],
                "product_icon": p["product_icon"],
                "plan": p["plan_name"],
                "provider": p["provider_name"],
                "premium_net": f"{Decimal(p['premium_net']):.2f}",
                "takaful": bool(p["takaful"]),
                "premium_charges": f"{Decimal(p['premium_charges']):.2f}",
                "premium_payable": f"{Decimal(p['premium_net']) + Decimal(p['premium_charges']):.2f}",
                "frequency": p["frequency"],
                "start_date": p["start_date"],
                "end_date": end,
                "renewal_date": end,
                "cancellation_requested": p["cancellation_requested_at"] is not None and p["status"] == "active",
                "cancellation": None if p["status"] != "cancelled" else {
                    "effective_date": p["cancel_effective_date"], "basis": p["cancel_basis"],
                    "refund": f"{Decimal(p['cancel_refund']):.2f}", "note": p["cancel_note"]},
                "claim_types": list(CLAIM_TYPES.get(p["product_code"], ())),
                "claim_forms": claim_forms(p["product_code"]),
                "members": [{"relation": m["relation"] or "self", "full_name": m["full_name"]} for m in members],
                "bought_for": next(({"relation": m["relation"], "full_name": m["full_name"]} for m in members if m.get("insured")), None),
            }
        )
