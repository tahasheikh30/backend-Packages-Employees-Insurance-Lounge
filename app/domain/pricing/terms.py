"""Checks run when an underwriter saves a plan: its terms and its rate table."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from app.domain.application_documents import check_documents
from app.domain.errors import ValidationFailed
from app.domain.pricing.charges import check_charges
from app.domain.pricing.form import check_form
from app.domain.pricing.model import PERIODS, Rate, _decimal
from app.domain.pricing.strategies import PricingStrategy


def check_rate_table(strategy: PricingStrategy, rates: Sequence[Rate], terms: Mapping[str, Any]) -> None:
    """Every row valid for the strategy, and no two rows with identical criteria or overlapping age bands."""
    seen: set[str] = set()
    bands: list[tuple[int, int]] = []
    for r in rates:
        strategy.validate_rate(r, terms)
        key = repr(sorted(r.criteria.items()))
        if key in seen:
            raise ValidationFailed("Two rates have exactly the same criteria")
        seen.add(key)
        if "age_min" in r.criteria:
            bands.append((r.criteria["age_min"], r.criteria["age_max"]))
    bands.sort()
    for (_a_lo, a_hi), (b_lo, _b_hi) in zip(bands, bands[1:], strict=False):
        if b_lo <= a_hi:
            raise ValidationFailed("Age bands overlap")


def _check_text_list(terms: Mapping[str, Any], key: str) -> None:
    items = terms.get(key, [])
    if not isinstance(items, list) or len(items) > 40 or any(not isinstance(i, str) or not 1 <= len(i) <= 300 for i in items):
        raise ValidationFailed(f"{key} must be a list of up to 40 short texts")


def _check_ages(terms: Mapping[str, Any], key: str) -> None:
    v = terms.get(key)
    if v is not None and (not isinstance(v, list) or len(v) != 2 or not all(isinstance(a, int) for a in v) or not 0 <= v[0] <= v[1] <= 120):
        raise ValidationFailed(f"{key} must be two ages, low then high")


def _check_takaful(terms: Mapping[str, Any]) -> None:
    if not isinstance(terms.get("takaful", False), bool):
        raise ValidationFailed("takaful must be true or false")
    fee = terms.get("wakala_fee_percent")
    if fee is not None:
        if not terms.get("takaful"):
            raise ValidationFailed("A wakala fee applies only to a takaful plan")
        _decimal(fee, "wakala_fee_percent", lo=Decimal(0), hi=Decimal(100))


def _check_shapes(terms: Mapping[str, Any]) -> None:
    step = terms.get("round_to")
    if step is not None and (not isinstance(step, int) or isinstance(step, bool) or not 1 <= step <= 1000):
        raise ValidationFailed("round_to must be a whole number from 1 to 1000")
    keys = terms.get("pricing_keys")
    if keys is not None and (
        not isinstance(keys, list) or len(keys) > 6 or any(not isinstance(k, str) or not k.isidentifier() for k in keys)
    ):
        raise ValidationFailed("pricing_keys must be a short list of names")
    opts = terms.get("input_options")
    if opts is not None and (
        not isinstance(opts, dict) or len(opts) > 6 or any(not isinstance(v, list) or len(v) > 50 for v in opts.values())
    ):
        raise ValidationFailed("input_options must map names to short lists")
    details = terms.get("detail_keys")
    if details is not None and (
        not isinstance(details, dict) or len(details) > 6 or any(v not in ("text", "money") for v in details.values())
    ):
        raise ValidationFailed("detail_keys must map names to text or money")
    if not isinstance(terms.get("family_cover", False), bool):
        raise ValidationFailed("family_cover must be true or false")
    if not isinstance(terms.get("buy_for_family", True), bool):
        raise ValidationFailed("buy_for_family must be true or false")
    check_charges(terms)
    _check_takaful(terms)
    check_form(terms)
    check_documents(terms)
    if terms.get("age_basis") not in (None, "next_birthday", "last_birthday"):
        raise ValidationFailed("age_basis must be next_birthday or last_birthday")


def validate_terms(strategy: PricingStrategy, terms: Mapping[str, Any]) -> dict[str, Any]:
    """Plan terms are a small fixed shape, not free-form JSON."""
    extra = set(terms) - strategy.allowed_term_keys()
    if extra:
        raise ValidationFailed(f"Unknown plan terms: {', '.join(sorted(extra))}")
    if terms.get("period", "year") not in PERIODS:
        raise ValidationFailed("period must be year, month or trip")
    for key in ("benefits", "exclusions"):
        _check_text_list(terms, key)
    for key in ("adult_ages", "child_ages"):
        _check_ages(terms, key)
    _check_shapes(terms)
    return dict(terms)
