"""Searching every policy, past and present: which employee bought which policy, and what became of it.

The search is the same for everyone; what differs is whose policies it reaches and which details go with one policy. The two
subclasses hold exactly that difference: the insurer (underwriters) and the employer (HR), who is never told about claims, the people
covered or why a policy was cancelled."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from decimal import Decimal
from typing import Any, ClassVar
from uuid import UUID

from app.domain.access import AccessScope, CurrentUser, ProviderScope
from app.domain.errors import NotFound
from app.domain.policy import PolicyStatus
from app.domain.policy_search import PolicyReach, PolicySearch
from app.domain.privileges import Permission
from app.domain.records import Row
from app.domain.serialization import json_object
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

_LISTED = ("id", "status", "policy_number", "start_date", "end_date", "issued_at", "product", "category", "plan", "provider", "company",
           "employee_name", "employee_no", "department", "frequency", "premium_period", "members_count")


def _money(value: Any) -> str:
    return f"{Decimal(value):.2f}"


def _listed(p: Row) -> Row:
    return {**{k: p[k] for k in _LISTED}, "premium_net": _money(p["premium_net"]), "premium_charges": _money(p["premium_charges"]),
            "cancellation_requested": p["cancellation_requested_at"] is not None and p["status"] == PolicyStatus.ACTIVE}


class PolicyHistoryService(ABC):
    permission: ClassVar[Permission]

    def __init__(self, uow: Callable[[], UnitOfWork]) -> None:
        self._uow = uow

    @abstractmethod
    def _reach(self, actor: CurrentUser) -> PolicyReach:
        """Whose policies this caller may see."""

    @abstractmethod
    def _extras(self, uow: UnitOfWork, actor: CurrentUser, policy: Row) -> Row:
        """The details of one policy that only this side may see."""

    def search(self, actor: CurrentUser, search: PolicySearch, *, limit: int, offset: int) -> dict[str, Any]:
        actor.require(self.permission)
        reach = self._reach(actor)
        with self._uow().reading() as uow:
            counts = uow.policy_history.count_by_status(reach, search)
            return json_object({
                "total": counts.get(search.status, 0) if search.status else sum(counts.values()),
                "by_status": {s.value: counts.get(s, 0) for s in PolicyStatus},
                "items": [_listed(p) for p in uow.policy_history.search(reach, search, limit=limit, offset=offset)],
            })

    def choices(self, actor: CurrentUser) -> dict[str, Any]:
        """The companies and products to filter by."""
        actor.require(self.permission)
        reach = self._reach(actor)
        with self._uow().reading() as uow:
            return json_object({"companies": uow.policy_history.companies(reach), "products": uow.policy_history.products(reach)})

    def get(self, actor: CurrentUser, policy_id: UUID) -> dict[str, Any]:
        actor.require(self.permission)
        reach = self._reach(actor)
        with self._uow() as uow:
            p = uow.policy_history.find(reach, policy_id)
            if p is None:
                raise NotFound("Policy not found")
            audit.record(uow, actor, "policy.viewed", company_id=p["company_id"], entity_type="policy", entity_id=policy_id)
            return json_object({
                **_listed(p), "employment_status": p["employment_status"], "bought_for_family": p["bought_for_family"],
                "requested_at": p["submitted_at"], "approved_at": p["created_at"],
                "cancellation_requested_at": p["cancellation_requested_at"], "cancelled_at": p["cancelled_at"],
                "cancel_effective_date": p["cancel_effective_date"],
                "others": [_listed(o) for o in uow.policy_history.others_of(reach, p["person_id"], policy_id)],
                **self._extras(uow, actor, p),
            })

    @staticmethod
    def _instalments(uow: UnitOfWork, policy: Row) -> Row:
        i = uow.policy_history.instalments(policy["id"])
        return {**i, "total": _money(i["total"]), "collected": _money(i["collected"])}


class InsurerPolicyHistory(PolicyHistoryService):
    permission = Permission.APPLICATION_READ

    def _reach(self, actor: CurrentUser) -> PolicyReach:
        return PolicyReach(AccessScope.everything(), actor.provider_scope(self.permission))

    def _extras(self, uow: UnitOfWork, actor: CurrentUser, policy: Row) -> Row:
        out: Row = {
            "application_id": policy["application_id"],
            "cancellation_reason": policy["cancellation_reason"],
            "cancel_refund": None if policy["cancel_refund"] is None else _money(policy["cancel_refund"]),
            "members": [{"full_name": m["full_name"], "relation": m["relation"] or "self"}
                        for m in uow.applications.members_for_review(policy["application_id"])],
        }
        if actor.provider_scope(Permission.POLICY_ISSUE).includes(policy["provider_id"]):
            out["instalments"] = self._instalments(uow, policy)
        if actor.provider_scope(Permission.CLAIM_READ).includes(policy["provider_id"]):
            out["claims"] = uow.policy_history.claims(policy["id"])
        return out


class EmployerPolicyHistory(PolicyHistoryService):
    permission = Permission.ENROLLMENT_READ

    def _reach(self, actor: CurrentUser) -> PolicyReach:
        return PolicyReach(actor.company_scope(self.permission), ProviderScope.everything())

    def _extras(self, uow: UnitOfWork, actor: CurrentUser, policy: Row) -> Row:
        may_see = actor.company_scope(Permission.DEDUCTION_READ).includes(policy["company_id"])
        return {"instalments": self._instalments(uow, policy)} if may_see else {}
