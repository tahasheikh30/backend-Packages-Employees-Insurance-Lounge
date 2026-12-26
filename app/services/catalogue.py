"""What employees can buy and what it costs for them. Quoting writes nothing."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.core.ttl_cache import CachedValue
from app.domain.access import CurrentUser
from app.domain.deduction import CONSENT_TEXT_VERSION
from app.domain.errors import Forbidden, NotFound, ValidationFailed
from app.domain.money import Money
from app.domain.people import age_on
from app.domain.ports import Clock
from app.domain.pricing import (
    MemberInfo,
    PriceBreakdown,
    PricingStrategy,
    Rate,
    apply_charges,
    buy_for_family_allowed,
    charges_from,
    check_trip_start,
    describe,
    effective_terms,
    family_cover_allowed,
    is_takaful,
    strategy_for,
)
from app.domain.serialization import json_safe
from app.repositories.unit_of_work import UnitOfWork

FREQUENCIES = {"monthly": 12, "quarterly": 4, "half_yearly": 2, "annual": 1}
ALLOWED_FREQUENCIES = {"year": ("monthly", "quarterly", "half_yearly", "annual"), "month": ("monthly",), "trip": ("annual",)}


def _json(data: Any) -> bytes:
    return json.dumps(json_safe(data), ensure_ascii=False, separators=(",", ":")).encode()


def money_text(m: Money) -> str:
    return f"{m.amount:.2f}"


def instalment_options(period: str, net: Money) -> list[dict[str, Any]]:
    """What each payroll frequency would deduct each time (the first instalment carries any odd cents)."""
    out = []
    for freq in ALLOWED_FREQUENCIES[period]:
        count = FREQUENCIES[freq] if period == "year" else 1
        parts = net.split(count)
        out.append({"frequency": freq, "count": count, "first_amount": money_text(parts[0]), "total": money_text(net)})
    return out


def wakala_fee_of(p: Priced) -> str | None:
    """The wakala fee the operator keeps out of a takaful contribution, shown for disclosure; it is already inside the price."""
    pct = (p.plan["terms"] or {}).get("wakala_fee_percent")
    return money_text(p.net.percent(pct)) if is_takaful(p.plan["terms"] or {}) and pct is not None else None


@dataclass
class Priced:
    plan: dict[str, Any]
    strategy: PricingStrategy
    inputs: dict[str, Any]
    members: list[MemberInfo]
    dependent_ids: list[UUID]
    insured_id: UUID | None
    breakdown: PriceBreakdown
    discount: Decimal
    net: Money
    charges: list[tuple[str, Money]]

    @property
    def lines(self) -> list[tuple[str, Money]]:
        """The price breakdown as the employee reads it: a takaful plan has a contribution, not a premium."""
        taka = is_takaful(self.plan["terms"] or {})
        return [("Contribution" if taka and label == "Premium" else label, amount) for label, amount in self.breakdown.lines]

    @property
    def payable(self) -> Money:
        """What the employee pays: the premium after discount plus every tax and fee."""
        return Money(self.net.amount + sum((m.amount for _, m in self.charges), Decimal(0)))


class CatalogueService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, cache_seconds: float = 0) -> None:
        self._uow, self._clock = uow, clock
        self._products_json: CachedValue[bytes] = CachedValue(cache_seconds)
        self._icons_json: CachedValue[bytes] = CachedValue(cache_seconds)

    # ------------------------------------------------------------------ browsing
    def products_json(self) -> bytes:
        """The whole catalogue, ready to send. It is the same for every employee, so it is built once and kept for a few seconds
        (`CATALOGUE_CACHE_SECONDS`). Only what people browse comes from here: quotes and purchases always read the live plan."""
        return self._products_json.get(self._clock.now().date(), lambda: _json(self.products()))

    def icons_json(self) -> bytes:
        return self._icons_json.get(None, lambda: _json(self.icons()))

    def products(self) -> list[dict[str, Any]]:
        today = self._clock.now().date()
        with self._uow() as uow:
            plans = uow.catalogue.plans(only_current=True, today=today)
            discounts = uow.catalogue.discounts(today)
            out: dict[UUID, dict[str, Any]] = {}
            for p in plans:
                prod = out.setdefault(
                    p["product_id"],
                    {
                        "id": p["product_id"],
                        "code": p["product_code"],
                        "name": p["product_name"],
                        "category": p["category"],
                        "category_label": p["category_label"],
                        "category_chip": p["category_chip"],
                        "category_order": p["category_order"],
                        "icon": p["product_icon"],
                        "description": p["product_description"],
                        "provider": p["provider_code"],
                        "discount_percent": f"{discounts.get(p['product_id'], Decimal(0)):.2f}",
                        "plans": [],
                    },
                )
                prod["plans"].append(self._plan_view(p))
            return sorted(out.values(), key=lambda x: x["name"])

    def icons(self) -> dict[str, str]:
        with self._uow() as uow:
            return {i["code"]: i["path"] for i in uow.catalogue.icons()}

    def product(self, product_id: UUID) -> dict[str, Any]:
        found = [p for p in self.products() if p["id"] == product_id]
        if not found:
            raise NotFound("Product not found")
        return found[0]

    @staticmethod
    def _plan_view(p: dict[str, Any]) -> dict[str, Any]:
        terms = p["terms"] or {}
        return {
            "id": p["id"],
            "code": p["code"],
            "name": p["name"],
            "description": p["description"],
            "sum_insured": None if p["sum_insured"] is None else f"{Decimal(p['sum_insured']):.2f}",
            "period": terms.get("period", "year"),
            "benefits": terms.get("benefits", []),
            "exclusions": terms.get("exclusions", []),
            "inputs": strategy_for(p["pricing_strategy"]).describe_inputs(
                effective_terms(p["category"], p["pricing_strategy"], terms)
            ),
            "family_cover": family_cover_allowed(p["category"], terms),
            "buy_for_family": buy_for_family_allowed(terms),
            "charges": [dict(c) for c in terms.get("charges", [])],
            "takaful": is_takaful(terms),
            "form": describe(terms),
            "documents": terms.get("documents"),
            "wakala_fee_percent": terms.get("wakala_fee_percent"),
        }

    # ------------------------------------------------------------------ pricing (shared with applications)
    def price(
        self,
        uow: UnitOfWork,
        actor: CurrentUser,
        plan_id: UUID,
        raw_inputs: dict[str, Any],
        member_ids: Sequence[UUID],
        insured_dependent_id: UUID | None = None,
    ) -> Priced:
        if actor.person_id is None:
            raise Forbidden("Only employees can request a quote")
        today = self._clock.now().date()
        plan = uow.catalogue.plan(plan_id)
        if plan is None or not self._current(plan, today):
            raise NotFound("This plan is not available")
        strategy = strategy_for(plan["pricing_strategy"])
        terms = effective_terms(plan["category"], plan["pricing_strategy"], plan["terms"] or {})
        self._check_family_choice(plan["category"], terms, member_ids, insured_dependent_id)
        inputs = strategy.normalise(raw_inputs, terms)
        check_trip_start(inputs, today)
        members, dependent_ids, insured_id = self._people(uow, actor.person_id, member_ids, insured_dependent_id, today)
        rates = [Rate(r["method"], dict(r["criteria"]), Decimal(r["amount"])) for r in uow.catalogue.rates(plan_id)]
        breakdown = strategy.price(rates, inputs, members, terms)
        discount = uow.catalogue.discount(plan["product_id"], today)
        net = breakdown.gross.apply_discount(discount)
        return Priced(
            plan, strategy, inputs, members, dependent_ids, insured_id,
            breakdown, discount, net, apply_charges(net, charges_from(terms)),
        )

    @staticmethod
    def _check_family_choice(category: str, terms: Mapping[str, Any], member_ids: Sequence[UUID],
                             insured_dependent_id: UUID | None) -> None:
        if member_ids and not family_cover_allowed(category, terms):
            raise ValidationFailed("This plan does not cover family members")
        if insured_dependent_id is None:
            return
        if not buy_for_family_allowed(terms):
            raise ValidationFailed("This plan cannot be bought for a family member")
        if member_ids:
            raise ValidationFailed("Choose a family member to buy for, or add family cover, not both")

    @staticmethod
    def _people(uow: UnitOfWork, person_id: UUID, member_ids: Sequence[UUID], insured_dependent_id: UUID | None, today: date,
                ) -> tuple[list[MemberInfo], list[UUID], UUID | None]:
        """Everyone the price depends on, the insured person first; the dependents added; and the one it is bought for, if any."""
        def member(d: dict[str, Any]) -> MemberInfo:
            return MemberInfo(d["relation"], age_on(d["date_of_birth"], today), d["full_name"])

        ids = list(dict.fromkeys(member_ids))
        dependents = uow.dependents.get_many(person_id, ids)
        if len(dependents) != len(ids):
            raise ValidationFailed("One or more of the people you chose are not your dependents")
        added, added_ids = [member(d) for d in dependents], [d["id"] for d in dependents]
        if insured_dependent_id is not None:     # they are the insured person and price by their own age band
            insured = uow.dependents.get_many(person_id, [insured_dependent_id])
            if not insured:
                raise ValidationFailed("The family member you chose is not one of your dependents")
            return [member(insured[0]), *added], added_ids, insured[0]["id"]
        person = uow.dependents.person(person_id)
        assert person is not None
        age = age_on(person["date_of_birth"], today) if person["date_of_birth"] else None
        return [MemberInfo("self", age, person["full_name"]), *added], added_ids, None

    @staticmethod
    def _current(plan: dict[str, Any], today: date) -> bool:
        return (
            plan["is_active"]
            and plan["product_active"]
            and plan["effective_from"] <= today
            and (plan["effective_to"] is None or plan["effective_to"] >= today)
        )

    def quote(
        self, actor: CurrentUser, plan_id: UUID, raw_inputs: dict[str, Any], member_ids: Sequence[UUID],
        insured_dependent_id: UUID | None = None,
    ) -> dict[str, Any]:
        with self._uow() as uow:
            p = self.price(uow, actor, plan_id, raw_inputs, member_ids, insured_dependent_id)
            return self.view(p)

    @staticmethod
    def view(p: Priced) -> dict[str, Any]:
        b = p.breakdown
        return {
            "plan_id": p.plan["id"],
            "plan": p.plan["name"],
            "product": p.plan["product_name"],
            "period": b.period,
            "gross": money_text(b.gross),
            "discount_percent": f"{p.discount:.2f}",
            "net": money_text(p.net),
            "charges": [{"label": label, "amount": money_text(a)} for label, a in p.charges],
            "payable": money_text(p.payable),
            "takaful": is_takaful(p.plan["terms"] or {}),
            "wakala_fee": wakala_fee_of(p),
            "lines": [{"label": label, "amount": money_text(a)} for label, a in p.lines],
            "consent_text_version": CONSENT_TEXT_VERSION,
            "payroll_options": instalment_options(b.period, p.payable),
        }
