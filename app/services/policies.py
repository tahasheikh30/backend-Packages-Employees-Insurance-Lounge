"""The employee's policy wallet."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.errors import Forbidden, NotFound
from app.domain.ports import Clock
from app.domain.roles import Permission
from app.domain.serialization import json_safe
from app.repositories.unit_of_work import UnitOfWork


class PolicyService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    def list(self, actor: CurrentUser) -> list[dict[str, Any]]:
        person = self._person(actor)
        scope = actor.company_scope()
        with self._uow() as uow:
            return [self._card(uow, scope, p) for p in uow.policies.list_for_person(scope, person)]

    def get(self, actor: CurrentUser, policy_id: UUID) -> dict[str, Any]:
        person = self._person(actor)
        scope = actor.company_scope()
        with self._uow() as uow:
            p = uow.policies.get_for_person(scope, person, policy_id)
            if p is None:
                raise NotFound("Policy not found")  # also the answer for someone else's policy
            card = self._card(uow, scope, p)
            card["deductions"] = json_safe(
                [
                    {"period": r["period"].strftime("%Y-%m"), "amount": f"{Decimal(r['amount']):.2f}", "status": r["status"]}
                    for r in uow.deductions.for_policy(policy_id)
                ]
            )
            return card

    @staticmethod
    def _person(actor: CurrentUser) -> UUID:
        actor.require(Permission.POLICY_READ_OWN)
        if actor.person_id is None:
            raise Forbidden("Only employees have a policy wallet")
        return actor.person_id

    @staticmethod
    def _card(uow: UnitOfWork, scope: Any, p: dict[str, Any]) -> dict[str, Any]:
        members = uow.applications.members(scope, p["application_id"])
        end: date | None = p["end_date"]
        return json_safe(
            {
                "id": p["id"],
                "status": p["status"],
                "policy_number": p["policy_number"],
                "product": p["product_name"],
                "plan": p["plan_name"],
                "provider": p["provider_name"],
                "premium_net": f"{Decimal(p['premium_net']):.2f}",
                "frequency": p["frequency"],
                "start_date": p["start_date"],
                "end_date": end,
                "renewal_date": end,
                "members": [{"relation": m["relation"] or "self", "full_name": m["full_name"]} for m in members],
            }
        )
