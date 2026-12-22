"""The products of a provider and the flat employee discount on each, maintained by underwriting within its provider grants."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.codes import clean_code
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.ports import Clock
from app.domain.pricing import STRATEGIES, strategy_for
from app.domain.privileges import Permission
from app.domain.records import Row, Rows
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.catalogue_look import category_view, check_look, icon_views


def _view(p: Row, discount: Decimal) -> dict[str, Any]:
    return {
        "id": p["id"], "code": p["code"], "name": p["name"], "category": p["category"], "provider": p["provider_code"],
        "pricing_strategy": p["pricing_strategy"], "description": p["description"], "icon": p["icon"],
        "provider_id": p["provider_id"], "provider_name": p["provider_name"], "is_active": p["is_active"],
        "discount_percent": f"{discount:.2f}",
    }


class ProductService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    # ------------------------------------------------------------------ reads
    def list(self, actor: CurrentUser) -> Rows:
        scope = actor.provider_scope(Permission.PLAN_READ)
        if scope.provider_ids is not None and not scope.provider_ids:
            return []
        with self._uow().reading() as uow:
            discounts = uow.catalogue.discounts(self._clock.now().date())
            return [_view(p, discounts.get(p["id"], Decimal(0))) for p in uow.catalogue.products(provider_ids=scope.provider_ids)]

    def options(self, actor: CurrentUser) -> dict[str, Any]:
        """Everything the staff screens offer as a choice, so none of it is written into the frontend."""
        scope = actor.provider_scope(Permission.PLAN_MANAGE)
        with self._uow() as uow:
            providers = [] if scope.provider_ids is not None and not scope.provider_ids else uow.catalogue.providers(scope.provider_ids)
            categories, icons = uow.catalogue.categories(), uow.catalogue.icons()
        return {
            "providers": [{"id": p["id"], "code": p["code"], "name": p["name"], "kind": p["kind"]} for p in providers],
            "categories": [category_view(c) for c in categories if c["is_active"]],
            "icons": icon_views(icons),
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

    # ------------------------------------------------------------------ writes
    def create(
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
        code = clean_code(code, "Product")
        strategy_for(strategy)
        with self._uow() as uow:
            check_look(uow, category, icon)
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
            return self._read(uow, provider_id, product_id)

    def update(self, actor: CurrentUser, product_id: UUID, *, fields: Mapping[str, Any]) -> dict[str, Any]:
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
            check_look(uow, changes.get("category"), changes.get("icon"))
            uow.catalogue.update_product(product_id, changes)
            audit.record(uow, actor, "product.updated", entity_type="product", entity_id=product_id, fields=sorted(changes))
            return self._read(uow, product["provider_id"], product_id)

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

    def _read(self, uow: UnitOfWork, provider_id: UUID, product_id: UUID) -> dict[str, Any]:
        product = next(p for p in uow.catalogue.products(provider_ids={provider_id}) if p["id"] == product_id)
        return _view(product, uow.catalogue.discount(product_id, self._clock.now().date()))
