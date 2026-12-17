"""Underwriting maintains plans, rate tables and the flat employee discount, within its provider grants."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.ports import Clock
from app.domain.pricing import STRATEGIES, Rate, check_rate_table, strategy_for, validate_terms
from app.domain.privileges import Permission
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

_CODE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
MAX_RATES = 500
BUILTIN_ICONS = (
    ("car", "Car"), ("home", "Home"), ("plane", "Plane"), ("handset", "Phone"),
    ("heart", "Heart"), ("umbrella", "Umbrella"), ("shield", "Shield"),
)
_ICON_PATH = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9 ,.-]{5,4000}$")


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

    # ------------------------------------------------------------------ reads
    def list(self, actor: CurrentUser, *, product_id: UUID | None) -> list[dict[str, Any]]:
        scope = actor.provider_scope(Permission.PLAN_READ)
        if scope.provider_ids is not None and not scope.provider_ids:
            return []
        with self._uow() as uow:
            plans = uow.catalogue.plans(
                product_id=product_id, provider_ids=scope.provider_ids, only_current=False, today=self._clock.now().date()
            )
            return [{**_view(p), "rates": self._rates(uow, p["id"])} for p in plans]

    def products(self, actor: CurrentUser) -> list[dict[str, Any]]:
        scope = actor.provider_scope(Permission.PLAN_READ)
        if scope.provider_ids is not None and not scope.provider_ids:
            return []
        with self._uow() as uow:
            return [
                {
                    "id": p["id"],
                    "code": p["code"],
                    "name": p["name"],
                    "category": p["category"],
                    "provider": p["provider_code"],
                    "pricing_strategy": p["pricing_strategy"],
                    "description": p["description"],
                    "icon": p["icon"],
                    "provider_id": p["provider_id"],
                    "provider_name": p["provider_name"],
                    "is_active": p["is_active"],
                    "discount_percent": f"{uow.catalogue.discount(p['id'], self._clock.now().date()):.2f}",
                }
                for p in uow.catalogue.products(provider_ids=scope.provider_ids)
            ]

    def options(self, actor: CurrentUser) -> dict[str, Any]:
        """Everything the staff screens offer as a choice, so none of it is written into the frontend."""
        scope = actor.provider_scope(Permission.PLAN_MANAGE)
        with self._uow() as uow:
            providers = [] if scope.provider_ids is not None and not scope.provider_ids else uow.catalogue.providers(scope.provider_ids)
            categories, icons = uow.catalogue.categories(), uow.catalogue.icons()
        return {
            "providers": [{"id": p["id"], "code": p["code"], "name": p["name"], "kind": p["kind"]} for p in providers],
            "categories": [self._category(c) for c in categories if c["is_active"]],
            "icons": self._icons(icons),
            "strategies": [
                {
                    "name": st.name,
                    "label": st.label,
                    "summary": st.summary,
                    "rate_method": st.rate_method,
                    "rate_shape": st.rate_shape,
                    "term_keys": sorted(st.allowed_term_keys()),
                }
                for st in STRATEGIES.values()
            ],
        }

    @staticmethod
    def _rates(uow: UnitOfWork, plan_id: UUID) -> list[dict[str, Any]]:
        return [
            {"method": r["method"], "criteria": r["criteria"], "amount": f"{Decimal(r['amount']):.4f}".rstrip("0").rstrip(".")}
            for r in uow.catalogue.rates(plan_id)
        ]

    # ------------------------------------------------------------------ products
    def create_product(
        self,
        actor: CurrentUser,
        *,
        provider_id: UUID,
        code: str,
        name: str,
        category: str,
        strategy: str,
        description: str | None,
        icon: str | None,
    ) -> dict[str, Any]:
        code = code.strip().lower()
        if not _CODE.match(code):
            raise ValidationFailed("Product code must be 2 to 40 characters: lowercase letters, digits and -")
        strategy_for(strategy)
        with self._uow() as uow:
            self._presentation(uow, category, icon)
            if uow.catalogue.provider(provider_id) is None:
                raise NotFound("Provider not found")
            actor.assert_provider_access(Permission.PLAN_MANAGE, provider_id)
            if uow.catalogue.product_code_taken(code):
                raise Conflict("That product code already exists")
            product_id = uow.catalogue.create_product(
                provider_id=provider_id, code=code, name=name.strip(), category=category, strategy=strategy,
                description=(description or "").strip() or None, icon=icon,
            )
            audit.record(uow, actor, "product.created", entity_type="product", entity_id=product_id, code=code, strategy=strategy)
            return self._product(uow, provider_id, product_id)

    def update_product(self, actor: CurrentUser, product_id: UUID, *, fields: Mapping[str, Any]) -> dict[str, Any]:
        """Name, category, description, icon and whether it is on sale. The code, provider and pricing method are fixed
        once plans and applications depend on them."""
        with self._uow() as uow:
            product = uow.catalogue.product(product_id)
            if product is None:
                raise NotFound("Product not found")
            actor.assert_provider_access(Permission.PLAN_MANAGE, product["provider_id"])
            changes = dict(fields)
            if "name" in changes:
                changes["name"] = str(changes["name"]).strip()
            if "description" in changes:
                changes["description"] = (changes["description"] or "").strip() or None
            self._presentation(uow, changes.get("category"), changes.get("icon"))
            uow.catalogue.update_product(product_id, changes)
            audit.record(uow, actor, "product.updated", entity_type="product", entity_id=product_id, fields=sorted(changes))
            return self._product(uow, product["provider_id"], product_id)

    def _product(self, uow: UnitOfWork, provider_id: UUID, product_id: UUID) -> dict[str, Any]:
        p = next(x for x in uow.catalogue.products(provider_ids={provider_id}) if x["id"] == product_id)
        return {
            "id": p["id"], "code": p["code"], "name": p["name"], "category": p["category"], "provider": p["provider_code"],
            "pricing_strategy": p["pricing_strategy"], "description": p["description"], "icon": p["icon"],
            "provider_id": p["provider_id"], "provider_name": p["provider_name"], "is_active": p["is_active"],
            "discount_percent": f"{uow.catalogue.discount(product_id, self._clock.now().date()):.2f}",
        }

    @staticmethod
    def _presentation(uow: UnitOfWork, category: str | None, icon: str | None) -> None:
        if category is not None:
            found = uow.catalogue.category(category)
            if found is None or not found["is_active"]:
                raise ValidationFailed("Choose one of the available categories")
        if icon is not None and icon not in {c for c, _ in BUILTIN_ICONS} and uow.catalogue.icon(icon) is None:
            raise ValidationFailed("Choose one of the available icons")

    # ------------------------------------------------------------------ categories and icons (shared by every company)
    @staticmethod
    def _category(c: dict[str, Any]) -> dict[str, Any]:
        return {"code": c["code"], "label": c["label"], "chip": c["chip"], "sort_order": c["sort_order"], "is_active": c["is_active"]}

    @staticmethod
    def _icons(custom: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"code": c, "label": n, "path": None} for c, n in BUILTIN_ICONS] + [
            {"code": i["code"], "label": i["label"], "path": i["path"]} for i in custom
        ]

    def categories(self) -> list[dict[str, Any]]:
        with self._uow() as uow:
            return [self._category(c) for c in uow.catalogue.categories()]

    def icons(self) -> list[dict[str, Any]]:
        with self._uow() as uow:
            return self._icons(uow.catalogue.icons())

    def create_category(self, actor: CurrentUser, *, code: str, label: str, chip: str, sort_order: int) -> dict[str, Any]:
        code = code.strip().lower()
        if not re.match(r"^[a-z0-9][a-z0-9-]{1,29}$", code):
            raise ValidationFailed("Category code must be 2 to 30 characters: lowercase letters, digits and -")
        label, chip = self._text(label, "Name"), self._text(chip or label, "Filter chip")
        with self._uow() as uow:
            if uow.catalogue.category(code) is not None:
                raise Conflict("That category already exists")
            uow.catalogue.create_category(code, label, chip, sort_order)
            audit.record(uow, actor, "category.created", entity_type="product_category", entity_id=None, code=code)
            return self._category(uow.catalogue.category(code) or {})

    def update_category(self, actor: CurrentUser, code: str, *, fields: Mapping[str, Any]) -> dict[str, Any]:
        changes = dict(fields)
        for key, name in (("label", "Name"), ("chip", "Filter chip")):
            if key in changes:
                changes[key] = self._text(str(changes[key]), name)
        with self._uow() as uow:
            if uow.catalogue.category(code) is None:
                raise NotFound("Category not found")
            uow.catalogue.update_category(code, changes)
            audit.record(uow, actor, "category.updated", entity_type="product_category", entity_id=None, code=code, fields=sorted(changes))
            return self._category(uow.catalogue.category(code) or {})

    def create_icon(self, actor: CurrentUser, *, code: str, label: str, path: str) -> dict[str, Any]:
        code = code.strip().lower()
        if not re.match(r"^[a-z0-9][a-z0-9-]{1,29}$", code):
            raise ValidationFailed("Icon code must be 2 to 30 characters: lowercase letters, digits and -")
        label, path = self._text(label, "Name"), self._path(path)
        with self._uow() as uow:
            if code in {c for c, _ in BUILTIN_ICONS} or uow.catalogue.icon(code) is not None:
                raise Conflict("That icon already exists")
            uow.catalogue.create_icon(code, label, path)
            audit.record(uow, actor, "icon.created", entity_type="product_icon", entity_id=None, code=code)
            return {"code": code, "label": label, "path": path}

    def update_icon(self, actor: CurrentUser, code: str, *, label: str, path: str) -> dict[str, Any]:
        label, path = self._text(label, "Name"), self._path(path)
        with self._uow() as uow:
            if uow.catalogue.icon(code) is None:
                raise NotFound("Icon not found")
            uow.catalogue.update_icon(code, label, path)
            audit.record(uow, actor, "icon.updated", entity_type="product_icon", entity_id=None, code=code)
            return {"code": code, "label": label, "path": path}

    def delete_icon(self, actor: CurrentUser, code: str) -> None:
        with self._uow() as uow:
            if uow.catalogue.icon(code) is None:
                raise NotFound("Icon not found")
            if uow.catalogue.icon_in_use(code):
                raise Conflict("A product still uses this icon. Give that product another icon first.")
            uow.catalogue.delete_icon(code)
            audit.record(uow, actor, "icon.deleted", entity_type="product_icon", entity_id=None, code=code)

    @staticmethod
    def _text(value: str, name: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 40:
            raise ValidationFailed(f"{name} must be 1 to 40 characters")
        return value

    @staticmethod
    def _path(value: str) -> str:
        value = " ".join(value.split())
        if not _ICON_PATH.match(value):
            raise ValidationFailed("The icon must be SVG path data only: letters like M, L, C, A, Z, numbers, spaces and commas")
        return value

    # ------------------------------------------------------------------ plans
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
        code = code.strip().lower()
        if not _CODE.match(code):
            raise ValidationFailed("Plan code must be 2 to 40 characters: lowercase letters, digits and -")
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

    # ------------------------------------------------------------------ discount
    def set_discount(self, actor: CurrentUser, product_id: UUID, *, percent: Decimal, effective_from: date | None) -> dict[str, Any]:
        today = self._clock.now().date()
        if not Decimal(0) <= percent <= Decimal(100) or percent != percent.quantize(Decimal("0.01")):
            raise ValidationFailed("Discount must be between 0 and 100 with at most two decimals")
        when = effective_from or today
        if when < today:
            raise ValidationFailed("A discount cannot start in the past")
        with self._uow() as uow:
            product = uow.catalogue.product(product_id)
            if product is None:
                raise NotFound("Product not found")
            actor.assert_provider_access(Permission.DISCOUNT_MANAGE, product["provider_id"])
            uow.catalogue.set_discount(product_id, percent, when, actor.id)
            audit.record(
                uow, actor, "discount.set", entity_type="product", entity_id=product_id, percent=str(percent), effective_from=str(when)
            )
            return {"product_id": product_id, "percent": f"{percent:.2f}", "effective_from": when}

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
        return {**_view(plan), "rates": self._rates(uow, plan_id)}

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
