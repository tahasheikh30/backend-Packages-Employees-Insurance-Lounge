"""The plans of a product and their rate tables, maintained by underwriting within its provider grants."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.codes import clean_code
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.ports import Clock
from app.domain.pricing import Rate, check_rate_table, strategy_for, validate_terms
from app.domain.privileges import Permission
from app.domain.records import Rows
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

MAX_RATES = 500


def _view(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": p["id"],
        "product_id": p["product_id"],
        "product": p["product_name"],
        "provider": p["provider_code"],
        "code": p["code"],
        "name": p["name"],
        "description": p["description"],
        "sum_insured": None if p["sum_insured"] is None else f"{Decimal(p['sum_insured']):.2f}",
        "terms": p["terms"],
        "is_active": p["is_active"],
        "effective_from": p["effective_from"],
        "effective_to": p["effective_to"],
        "version": p["version"],
    }


class PlanService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    def list(self, actor: CurrentUser, *, product_id: UUID | None) -> Rows:
        scope = actor.provider_scope(Permission.PLAN_READ)
        if scope.provider_ids is not None and not scope.provider_ids:
            return []
        with self._uow() as uow:
            plans = uow.catalogue.plans(
                product_id=product_id, provider_ids=scope.provider_ids, only_current=False, today=self._clock.now().date()
            )
            rates = uow.catalogue.rates_of([p["id"] for p in plans])
            return [{**_view(p), "rates": self._rates_view(rates.get(p["id"], []))} for p in plans]

    def create(
        self,
        actor: CurrentUser,
        *,
        product_id: UUID,
        code: str,
        name: str,
        description: str | None,
        sum_insured: Decimal | None,
        terms: Mapping[str, Any],
        effective_from: date | None,
    ) -> dict[str, Any]:
        code = clean_code(code, "Plan")
        self._money_field(sum_insured, "sum_insured")
        with self._uow() as uow:
            product = uow.catalogue.product(product_id)
            if product is None:
                raise NotFound("Product not found")
            actor.assert_provider_access(Permission.PLAN_MANAGE, product["provider_id"])
            clean = validate_terms(strategy_for(product["pricing_strategy"]), terms)
            if uow.catalogue.plan_code_taken(product_id, code):
                raise Conflict("That plan code already exists for this product")
            plan_id = uow.catalogue.create_plan(
                product_id=product_id,
                code=code,
                name=name.strip(),
                description=description,
                sum_insured=sum_insured,
                terms=clean,
                effective_from=effective_from or self._clock.now().date(),
                created_by=actor.id,
            )
            audit.record(uow, actor, "plan.created", entity_type="plan", entity_id=plan_id, product=product["code"], code=code)
            return self._read(uow, plan_id)

    def update(self, actor: CurrentUser, plan_id: UUID, *, version: int, fields: Mapping[str, Any]) -> dict[str, Any]:
        with self._uow() as uow:
            plan = self._owned(uow, actor, plan_id)
            changes = dict(fields)
            if "name" in changes:
                changes["name"] = str(changes["name"]).strip()
            if "terms" in changes:
                changes["terms"] = validate_terms(strategy_for(plan["pricing_strategy"]), changes["terms"])
            if "sum_insured" in changes:
                self._money_field(changes["sum_insured"], "sum_insured")
            start = changes.get("effective_from", plan["effective_from"])
            end = changes.get("effective_to", plan["effective_to"])
            if end is not None and end < start:
                raise ValidationFailed("effective_to cannot be before effective_from")
            if not uow.catalogue.update_plan(plan_id, version, changes):
                raise Conflict("The plan was changed by someone else; reload it and try again")
            audit.record(uow, actor, "plan.updated", entity_type="plan", entity_id=plan_id, fields=sorted(changes))
            return self._read(uow, plan_id)

    def retire(self, actor: CurrentUser, plan_id: UUID) -> dict[str, Any]:
        """Plans are never deleted: existing applications and policies keep pointing at them."""
        with self._uow() as uow:
            plan = self._owned(uow, actor, plan_id)
            if plan["is_active"]:
                uow.catalogue.update_plan(plan_id, plan["version"], {"is_active": False, "effective_to": self._clock.now().date()})
                audit.record(uow, actor, "plan.retired", entity_type="plan", entity_id=plan_id)
            return self._read(uow, plan_id)

    def replace_rates(self, actor: CurrentUser, plan_id: UUID, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if not 1 <= len(rows) <= MAX_RATES:
            raise ValidationFailed(f"Send between 1 and {MAX_RATES} rates")
        with self._uow() as uow:
            plan = self._owned(uow, actor, plan_id)
            rates = [Rate(str(r["method"]), dict(r["criteria"]), self._amount(r["amount"])) for r in rows]
            check_rate_table(strategy_for(plan["pricing_strategy"]), rates, plan["terms"] or {})
            uow.catalogue.replace_rates(plan_id, [(r.method, dict(r.criteria), r.amount) for r in rates], self._clock.now().date())
            uow.catalogue.update_plan(plan_id, plan["version"], {})  # bump the version: rates changed
            audit.record(uow, actor, "plan.rates_replaced", entity_type="plan", entity_id=plan_id, rows=len(rates))
            return self._read(uow, plan_id)

    # ------------------------------------------------------------------ helpers
    def _owned(self, uow: UnitOfWork, actor: CurrentUser, plan_id: UUID) -> dict[str, Any]:
        plan = uow.catalogue.plan(plan_id, for_update=True)
        if plan is None:
            raise NotFound("Plan not found")
        actor.assert_provider_access(Permission.PLAN_MANAGE, plan["provider_id"])
        return plan

    def _read(self, uow: UnitOfWork, plan_id: UUID) -> dict[str, Any]:
        plan = uow.catalogue.plan(plan_id)
        assert plan is not None
        return {**_view(plan), "rates": self._rates_view(uow.catalogue.rates(plan_id))}

    @staticmethod
    def _rates_view(rates: Rows) -> Rows:
        return [
            {"method": r["method"], "criteria": r["criteria"], "amount": f"{Decimal(r['amount']):.4f}".rstrip("0").rstrip(".")}
            for r in rates
        ]

    @staticmethod
    def _money_field(value: Any, name: str) -> None:
        if value is not None and (not Decimal(value).is_finite() or Decimal(value) < 0 or Decimal(value) > Decimal("99999999999.99")):
            raise ValidationFailed(f"{name} is not a valid amount")

    @staticmethod
    def _amount(value: Any) -> Decimal:
        if isinstance(value, bool | float):
            raise ValidationFailed("Amounts must be given as text or integers, not floating point")
        try:
            d = Decimal(str(value))
        except Exception as exc:  # noqa: BLE001
            raise ValidationFailed("A rate amount is not a number") from exc
        if not d.is_finite() or d < 0 or d > Decimal("9999999999.9999") or d != d.quantize(Decimal("0.0001")):
            raise ValidationFailed("A rate amount is out of range or has more than four decimals")
        return d
