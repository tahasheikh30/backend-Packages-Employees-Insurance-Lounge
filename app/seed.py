"""Load the ILLUSTRATIVE prototype catalogue: `python -m app.seed --illustrative`. Idempotent: it only adds what is missing
and never overwrites plans, rates or discounts that underwriting has already changed."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from datetime import date

from app.config import Settings
from app.core.database import PooledDatabase
from app.repositories.unit_of_work import UnitOfWork
from app.seed_data import PRESENTATION, PRODUCTS, PROVIDERS, plans_for


def seed_catalogue(uow_factory: Callable[[], UnitOfWork], today: date) -> dict[str, int]:
    added = {"providers": 0, "products": 0, "plans": 0}
    with uow_factory() as uow:
        cat = uow.catalogue
        provider_ids = {}
        for code, name, kind in PROVIDERS:
            existing = cat.provider_by_code(code)
            if existing:
                provider_ids[code] = existing["id"]
            else:
                provider_ids[code] = cat.create_provider(code, name, kind)
                added["providers"] += 1
        known = {p["code"]: p["id"] for p in cat.products()}
        for code, name, provider, category, strategy in PRODUCTS:
            if code in known:
                product_id = known[code]
            else:
                icon, description = PRESENTATION.get(code, (None, None))
                product_id = cat.create_product(
                    provider_id=provider_ids[provider], code=code, name=name, category=category, strategy=strategy,
                    description=description, icon=icon,
                )
                added["products"] += 1
            for plan in plans_for(code):
                if cat.plan_code_taken(product_id, plan["code"]):
                    continue
                plan_id = cat.create_plan(
                    product_id=product_id,
                    code=plan["code"],
                    name=plan["name"],
                    description=None,
                    sum_insured=plan["sum_insured"],
                    terms=plan["terms"],
                    effective_from=today,
                    created_by=None,
                )
                cat.replace_rates(plan_id, plan["rates"], today)
                added["plans"] += 1
    return added


def main() -> int:
    if "--illustrative" not in sys.argv:
        print("These are ILLUSTRATIVE prototype rates, not IGI's real rates. Re-run with --illustrative to load them.")  # noqa: T201
        return 2
    settings = Settings.from_env(os.environ)
    db = PooledDatabase(settings.database_url)
    try:
        print(seed_catalogue(lambda: UnitOfWork(db), date.today()))  # noqa: T201
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
