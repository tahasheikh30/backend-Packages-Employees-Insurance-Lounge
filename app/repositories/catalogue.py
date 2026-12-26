"""Providers, products, plans, rates and discounts. The catalogue is global (not owned by a company)."""

from __future__ import annotations

import json
from collections.abc import Sequence, Set
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.repositories.base import Repository

_PLAN = (
    "pl.id, pl.product_id, pl.code, pl.name, pl.description, pl.sum_insured, pl.terms, pl.is_active, "
    "pl.effective_from, pl.effective_to, pl.version, pr.code AS product_code, pr.name AS product_name, "
    "pr.category, pr.pricing_strategy, pr.provider_id, pr.is_active AS product_active, pv.code AS provider_code, "
    "pr.description AS product_description, pr.icon AS product_icon, "
    "cat.label AS category_label, cat.chip AS category_chip, cat.sort_order AS category_order"
)


class CatalogueRepository(Repository):
    # ------------------------------------------------------------------ reads
    def products(self, *, provider_ids: Set[UUID] | None = None) -> list[dict[str, Any]]:
        where, params = "", []
        if provider_ids is not None:
            where, params = "WHERE pr.provider_id = ANY(%s::uuid[])", [list(provider_ids)]
        return self._all(
            "SELECT pr.id, pr.code, pr.name, pr.category, pr.pricing_strategy, pr.is_active, pr.provider_id, pr.description, pr.icon, pv.code AS provider_code, "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
            f"pv.name AS provider_name FROM products pr JOIN providers pv ON pv.id=pr.provider_id {where} ORDER BY pr.name",
            params,
        )

    def product(self, product_id: UUID) -> dict[str, Any] | None:
        return self._one(
            "SELECT pr.id, pr.code, pr.name, pr.category, pr.pricing_strategy, pr.is_active, pr.provider_id, pr.description, pr.icon "
            "FROM products pr WHERE pr.id=%s",
            (product_id,),
        )

    def plans(
        self, *, product_id: UUID | None = None, provider_ids: Set[UUID] | None = None, only_current: bool, today: date
    ) -> list[dict[str, Any]]:
        where = ["TRUE"]
        params: list[Any] = []
        if product_id:
            where.append("pl.product_id = %s")
            params.append(product_id)
        if provider_ids is not None:
            where.append("pr.provider_id = ANY(%s::uuid[])")
            params.append(list(provider_ids))
        if only_current:
            where.append("pl.is_active AND pr.is_active AND pl.effective_from <= %s AND (pl.effective_to IS NULL OR pl.effective_to >= %s)")
            params += [today, today]
        return self._all(
            f"SELECT {_PLAN} FROM plans pl JOIN products pr ON pr.id=pl.product_id JOIN providers pv ON pv.id=pr.provider_id JOIN product_categories cat ON cat.code=pr.category "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
            f"WHERE {' AND '.join(where)} ORDER BY pr.name, pl.sum_insured NULLS LAST, pl.name",
            params,
        )

    def plan(self, plan_id: UUID, *, for_update: bool = False) -> dict[str, Any] | None:
        suffix = " FOR UPDATE OF pl" if for_update else ""
        return self._one(
            f"SELECT {_PLAN} FROM plans pl JOIN products pr ON pr.id=pl.product_id JOIN providers pv ON pv.id=pr.provider_id JOIN product_categories cat ON cat.code=pr.category "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
            f"WHERE pl.id=%s{suffix}",
            (plan_id,),
        )

    def rates(self, plan_id: UUID) -> list[dict[str, Any]]:
        return self.rates_of([plan_id]).get(plan_id, [])

    def rates_of(self, plan_ids: Sequence[UUID]) -> dict[UUID, list[dict[str, Any]]]:
        """The rate tables of several plans in one query."""
        found: dict[UUID, list[dict[str, Any]]] = {}
        for r in self._all("SELECT id, plan_id, method, criteria, amount FROM plan_rates WHERE plan_id = ANY(%s::uuid[]) ORDER BY id",
                           (list(plan_ids),)):
            found.setdefault(r["plan_id"], []).append(r)
        return found

    def discount(self, product_id: UUID, on: date) -> Decimal:
        row = self._one(
            "SELECT percent FROM product_discounts WHERE product_id=%s AND effective_from <= %s " "ORDER BY effective_from DESC LIMIT 1",
            (product_id, on),
        )
        return Decimal(row["percent"]) if row else Decimal(0)

    def discounts(self, on: date) -> dict[UUID, Decimal]:
        rows = self._all(
            "SELECT DISTINCT ON (product_id) product_id, percent FROM product_discounts WHERE effective_from <= %s "
            "ORDER BY product_id, effective_from DESC",
            (on,),
        )
        return {r["product_id"]: Decimal(r["percent"]) for r in rows}

    def provider_by_code(self, code: str) -> dict[str, Any] | None:
        return self._one("SELECT id, code, name, kind FROM providers WHERE code=%s", (code,))

    def providers(self, provider_ids: Set[UUID] | None = None) -> list[dict[str, Any]]:
        """Providers with their alert mailboxes; None means all of them."""
        cols = "id, code, name, kind, underwriting_email, claims_email"
        if provider_ids is None:
            return self._all(f"SELECT {cols} FROM providers ORDER BY name")  # nosec B608 - fixed column list
        return self._all(f"SELECT {cols} FROM providers WHERE id = ANY(%s::uuid[]) ORDER BY name", (list(provider_ids),))  # nosec B608

    def provider(self, provider_id: UUID, *, for_update: bool = False) -> dict[str, Any] | None:
        suffix = " FOR UPDATE" if for_update else ""
        return self._one(
            f"SELECT id, code, name, kind, underwriting_email, claims_email FROM providers WHERE id=%s{suffix}", (provider_id,))  # nosec B608

    def set_provider_mailboxes(self, provider_id: UUID, underwriting_email: str, claims_email: str) -> None:
        self._exec("UPDATE providers SET underwriting_email=%s, claims_email=%s WHERE id=%s",
                   (underwriting_email, claims_email, provider_id))

    # ------------------------------------------------------------------ writes (underwriting and seeding)
    def create_provider(self, code: str, name: str, kind: str) -> UUID:
        return self._value(UUID, "INSERT INTO providers (code, name, kind) VALUES (%s,%s,%s) RETURNING id", (code, name, kind))

    def create_product(
        self, *, provider_id: UUID, code: str, name: str, category: str, strategy: str, description: str | None = None, icon: str | None = None
    ) -> UUID:
        return self._value(
            UUID,
            "INSERT INTO products (provider_id, code, name, category, pricing_strategy, description, icon) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (provider_id, code, name, category, strategy, description, icon),
        )

    def product_code_taken(self, code: str) -> bool:
        return bool(self._scalar("SELECT 1 FROM products WHERE code=%s", (code,)))

    def update_product(self, product_id: UUID, fields: dict[str, Any]) -> None:
        allowed = {"name", "category", "description", "icon", "is_active"}
        cols = [k for k in fields if k in allowed]
        if cols:
            sets = ", ".join(f"{c}=%s" for c in cols)
            self._exec(f"UPDATE products SET {sets} WHERE id=%s", [fields[c] for c in cols] + [product_id])  # nosec B608 - `c` comes from the fixed allow-list above, values bound

    # ------------------------------------------------------------------ categories and icons
    def categories(self, *, only_active: bool = False) -> list[dict[str, Any]]:
        where = "WHERE is_active " if only_active else ""
        return self._all(f"SELECT code, label, chip, sort_order, is_active FROM product_categories {where}ORDER BY sort_order, label")  # nosec B608 - fixed fragments only

    def category(self, code: str) -> dict[str, Any] | None:
        return self._one("SELECT code, label, chip, sort_order, is_active FROM product_categories WHERE code=%s", (code,))

    def create_category(self, code: str, label: str, chip: str, sort_order: int) -> None:
        self._exec("INSERT INTO product_categories (code, label, chip, sort_order) VALUES (%s,%s,%s,%s)", (code, label, chip, sort_order))

    def update_category(self, code: str, fields: dict[str, Any]) -> None:
        allowed = {"label", "chip", "sort_order", "is_active"}
        cols = [k for k in fields if k in allowed]
        if cols:
            sets = ", ".join(f"{c}=%s" for c in cols)
            self._exec(f"UPDATE product_categories SET {sets} WHERE code=%s", [fields[c] for c in cols] + [code])  # nosec B608 - `c` comes from the fixed allow-list above, values bound

    def icons(self) -> list[dict[str, Any]]:
        return self._all("SELECT code, label, path FROM product_icons ORDER BY label")

    def icon(self, code: str) -> dict[str, Any] | None:
        return self._one("SELECT code, label, path FROM product_icons WHERE code=%s", (code,))

    def create_icon(self, code: str, label: str, path: str) -> None:
        self._exec("INSERT INTO product_icons (code, label, path) VALUES (%s,%s,%s)", (code, label, path))

    def update_icon(self, code: str, label: str, path: str) -> None:
        self._exec("UPDATE product_icons SET label=%s, path=%s WHERE code=%s", (label, path, code))

    def delete_icon(self, code: str) -> None:
        self._exec("DELETE FROM product_icons WHERE code=%s", (code,))

    def icon_in_use(self, code: str) -> bool:
        return bool(self._scalar("SELECT 1 FROM products WHERE icon=%s", (code,)))

    def plan_code_taken(self, product_id: UUID, code: str) -> bool:
        return bool(self._scalar("SELECT 1 FROM plans WHERE product_id=%s AND code=%s", (product_id, code)))

    def create_plan(
        self,
        *,
        product_id: UUID,
        code: str,
        name: str,
        description: str | None,
        sum_insured: Decimal | None,
        terms: dict[str, Any],
        effective_from: date,
        created_by: UUID | None,
    ) -> UUID:
        return self._value(
            UUID,
            "INSERT INTO plans (product_id, code, name, description, sum_insured, terms, effective_from, created_by) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (product_id, code, name, description, sum_insured, json.dumps(terms), effective_from, created_by),
        )

    def update_plan(self, plan_id: UUID, version: int, fields: dict[str, Any]) -> bool:
        """Optimistic locking: succeeds only if nobody changed the plan since `version` was read."""
        allowed = {"name", "description", "sum_insured", "terms", "is_active", "effective_from", "effective_to"}
        cols = [k for k in fields if k in allowed]
        sets = ", ".join(f"{c}=%s" for c in cols) + (", " if cols else "") + "version=version+1"
        vals = [json.dumps(fields[c]) if c == "terms" else fields[c] for c in cols]
        return self._exec(f"UPDATE plans SET {sets} WHERE id=%s AND version=%s", vals + [plan_id, version]) == 1  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def replace_rates(self, plan_id: UUID, rates: list[tuple[str, dict[str, Any], Decimal]], effective_from: date) -> None:
        self._exec("DELETE FROM plan_rates WHERE plan_id=%s", (plan_id,))
        for method, criteria, amount in rates:
            self._exec(
                "INSERT INTO plan_rates (plan_id, method, criteria, amount, effective_from) VALUES (%s,%s,%s,%s,%s)",
                (plan_id, method, json.dumps(criteria), amount, effective_from),
            )

    def set_discount(self, product_id: UUID, percent: Decimal, effective_from: date, set_by: UUID | None) -> None:
        self._exec(
            "INSERT INTO product_discounts (product_id, percent, effective_from, set_by) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (product_id, effective_from) DO UPDATE SET percent=EXCLUDED.percent, set_by=EXCLUDED.set_by",
            (product_id, percent, effective_from, set_by),
        )
