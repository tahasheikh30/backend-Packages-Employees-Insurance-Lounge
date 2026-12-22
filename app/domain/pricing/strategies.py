"""The ways a premium can be worked out. Adding one is one new class, registered in STRATEGIES."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.domain.errors import ValidationFailed
from app.domain.money import Money
from app.domain.pricing.details import (
    MAX_VEHICLE_VALUE,
    VEHICLE_CHOICES,
    VEHICLE_TEXT_LIMITS,
    _detail,
    _reject_unknown,
    _vehicle_extras,
)
from app.domain.pricing.model import MemberInfo, PriceBreakdown, Rate, _decimal, select_rate


class PricingStrategy(ABC):
    name: str
    label: str            # shown when someone chooses how a product is priced
    summary: str
    rate_method: str      # the method every rate row must use
    rate_shape: str       # which columns a rate row has: tracker | pricing_keys | age_band

    @abstractmethod
    def normalise(self, inputs: Mapping[str, Any], terms: Mapping[str, Any]) -> dict[str, Any]:
        """Validate and clean the employee's answers; raise ValidationFailed for anything wrong."""

    @abstractmethod
    def price(
        self, rates: Sequence[Rate], inputs: dict[str, Any], members: Sequence[MemberInfo], terms: Mapping[str, Any]
    ) -> PriceBreakdown: ...

    @abstractmethod
    def validate_rate(self, rate: Rate, terms: Mapping[str, Any]) -> None:
        """Called when an underwriter saves a rate table, so a bad table can never be stored."""

    @abstractmethod
    def allowed_term_keys(self) -> set[str]: ...

    def describe_inputs(self, terms: Mapping[str, Any]) -> dict[str, Any]:
        """What the app must ask for a quote: choices (pricing_keys with input_options), details (name to kind), and which are optional.
        The default reads the plan's terms; a strategy whose questions are fixed by its maths overrides it."""
        return {
            "pricing_keys": list(terms.get("pricing_keys", [])),
            "input_options": dict(terms.get("input_options", {})),
            "detail_keys": dict(terms.get("detail_keys", {})),
            "optional_keys": list(terms.get("optional_keys", [])),
        }


class VehicleValueStrategy(PricingStrategy):
    """Premium = a percentage of the insured value (vehicle plus accessories), per year (motor, bike)."""

    name = "vehicle_value"
    label = "Percentage of the insured value"
    summary = "A percentage of the vehicle value plus accessories, per year. A rate can depend on whether a tracker is fitted."
    rate_method = "percent_of_value"
    rate_shape = "tracker"

    def allowed_term_keys(self) -> set[str]:
        return {"period", "round_to", "buy_for_family", "charges", "takaful", "wakala_fee_percent", "form", "documents", "benefits",
                "exclusions"}

    def describe_inputs(self, terms: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "pricing_keys": ["tracker"],
            "input_options": {"tracker": [True, False], **VEHICLE_CHOICES},
            "detail_keys": {
                "car_company": "car_make", "make_model": "text", "model_year": "year", "vehicle_color": "choice",
                "vehicle_use": "choice", "filer": "choice", "tracker_vendor": "text", "description": "long_text",
                "accessories": "text", "accessories_value": "money", "vehicle_value": "money", "engine_no": "text",
                "chassis_no": "text", "registration_no": "text",
                # SAP does not hold these four, so the employee answers them.
                "source_of_income": "text", "customer_profile": "text", "politically_exposed": "choice", "related_to_pep": "choice",
            },
            # The IGI form marks the make, year, colour, filer status and invoice price as needed; the rest may be left blank.
            "optional_keys": ["make_model", "vehicle_use", "tracker_vendor", "description", "accessories", "accessories_value",
                              "engine_no", "chassis_no", "registration_no"],
        }

    def normalise(self, inputs: Mapping[str, Any], terms: Mapping[str, Any]) -> dict[str, Any]:
        _reject_unknown(inputs, {"vehicle_value", "accessories_value", "tracker", "model_year", *VEHICLE_TEXT_LIMITS, *VEHICLE_CHOICES})
        out: dict[str, Any] = {
            "vehicle_value": _decimal(inputs.get("vehicle_value"), "vehicle_value", lo=Decimal(1), hi=MAX_VEHICLE_VALUE),
            "accessories_value": _decimal(inputs.get("accessories_value", 0), "accessories_value", lo=Decimal(0), hi=MAX_VEHICLE_VALUE),
        }
        if "tracker" in inputs:
            if not isinstance(inputs["tracker"], bool):
                raise ValidationFailed("tracker must be true or false")
            out["tracker"] = inputs["tracker"]
        out.update(_vehicle_extras(inputs, out.get("tracker")))
        return out

    def price(
        self, rates: Sequence[Rate], inputs: dict[str, Any], members: Sequence[MemberInfo], terms: Mapping[str, Any]
    ) -> PriceBreakdown:
        base = Money(inputs["vehicle_value"] + inputs["accessories_value"])
        rate = select_rate(rates, {k: inputs[k] for k in ("tracker",) if k in inputs})
        if rate is None:
            raise ValidationFailed("No rate is set for these details")
        premium = base.percent(rate.amount).amount
        step = terms.get("round_to")
        if step:
            premium = (premium / Decimal(step)).quantize(Decimal(1), rounding=ROUND_HALF_UP) * Decimal(step)
        return PriceBreakdown(Money(premium), "year", (("Insured value", base), ("Premium", Money(premium))))

    def validate_rate(self, rate: Rate, terms: Mapping[str, Any]) -> None:
        if rate.method != "percent_of_value" or not (Decimal(0) < rate.amount <= Decimal(100)):
            raise ValidationFailed("Vehicle rates must be a percentage above 0 and up to 100")
        if set(rate.criteria) - {"tracker"} or any(not isinstance(v, bool) for v in rate.criteria.values()):
            raise ValidationFailed("Vehicle rates may only depend on tracker (true or false)")


class CriteriaFixedStrategy(PricingStrategy):
    """A fixed amount chosen by matching the answers to rate rows (handset tiers, travel, term life).
    The plan's terms say which answers matter (pricing_keys), which values are allowed (input_options),
    which extra details are collected for underwriting (detail_keys), and the period (year/month/trip)."""

    name = "criteria_fixed"
    label = "Fixed amount from the answers"
    summary = "The premium is a fixed amount picked by matching the employee's answers (a tier, a trip type, a cover amount) to a rate row."
    rate_method = "fixed"
    rate_shape = "pricing_keys"

    def allowed_term_keys(self) -> set[str]:
        return {"period", "pricing_keys", "input_options", "detail_keys", "family_cover", "buy_for_family", "charges",
                "takaful", "wakala_fee_percent", "form", "documents", "benefits", "exclusions"}

    def normalise(self, inputs: Mapping[str, Any], terms: Mapping[str, Any]) -> dict[str, Any]:
        keys: list[str] = list(terms.get("pricing_keys", []))
        options: Mapping[str, list[Any]] = terms.get("input_options", {})
        details: Mapping[str, str] = terms.get("detail_keys", {})
        _reject_unknown(inputs, set(keys) | set(details))
        out: dict[str, Any] = {}
        for k in keys:
            if k not in inputs:
                raise ValidationFailed(f"{k} is required")
            v = inputs[k]
            if k in options and v not in options[k]:
                raise ValidationFailed(f"{k} must be one of: {', '.join(map(str, options[k]))}")
            if isinstance(v, bool) or not isinstance(v, str | int):
                raise ValidationFailed(f"{k} is not valid")
            out[k] = v
        optional = set(terms.get("optional_keys", []))
        for k, kind in details.items():
            if k not in inputs or (k in optional and not str(inputs[k]).strip()):
                if k in optional:
                    continue
                raise ValidationFailed(f"{k} is required")
            out[k] = _detail(k, kind, inputs[k])
        return out

    def price(
        self, rates: Sequence[Rate], inputs: dict[str, Any], members: Sequence[MemberInfo], terms: Mapping[str, Any]
    ) -> PriceBreakdown:
        keys = list(terms.get("pricing_keys", []))
        rate = select_rate(rates, {k: inputs[k] for k in keys})
        if rate is None:
            raise ValidationFailed("No rate is set for these details")
        amount = Money(rate.amount)
        period = str(terms.get("period", "year"))
        return PriceBreakdown(amount, period, (("Premium", amount),))

    def validate_rate(self, rate: Rate, terms: Mapping[str, Any]) -> None:
        if rate.method != "fixed" or rate.amount <= 0:
            raise ValidationFailed("This product uses fixed amounts above zero")
        allowed = set(terms.get("pricing_keys", []))
        if set(rate.criteria) - allowed:
            raise ValidationFailed(f"Rates may only depend on: {', '.join(sorted(allowed)) or 'nothing (one amount)'}")
        for k, v in rate.criteria.items():
            if isinstance(v, bool) or not isinstance(v, str | int):
                raise ValidationFailed(f"Criteria {k} is not valid")
            if k in terms.get("input_options", {}) and v not in terms["input_options"][k]:
                raise ValidationFailed(f"Criteria {k} must be one of the plan's allowed values")


class AgeBandStrategy(PricingStrategy):
    """A yearly amount per covered person from an age band (family health). Age counts on the NEXT birthday
    when the plan says so, which is how the health brochure prices it."""

    name = "age_band"
    label = "Per person, by age band"
    summary = "A yearly amount for each covered person, from the age band they fall in (family health)."
    rate_method = "fixed"
    rate_shape = "age_band"

    def allowed_term_keys(self) -> set[str]:
        return {"period", "age_basis", "adult_ages", "child_ages", "family_cover", "buy_for_family", "charges", "takaful",
                "wakala_fee_percent", "form", "documents", "benefits", "exclusions"}

    def normalise(self, inputs: Mapping[str, Any], terms: Mapping[str, Any]) -> dict[str, Any]:
        _reject_unknown(inputs, {"include_self"})
        include = inputs.get("include_self", True)
        if not isinstance(include, bool):
            raise ValidationFailed("include_self must be true or false")
        return {"include_self": include}

    def price(
        self, rates: Sequence[Rate], inputs: dict[str, Any], members: Sequence[MemberInfo], terms: Mapping[str, Any]
    ) -> PriceBreakdown:
        covered = [m for m in members if m.kind != "self" or inputs["include_self"]]
        if not covered:
            raise ValidationFailed("Choose at least one person to cover")
        adult_lo, adult_hi = terms.get("adult_ages", [18, 64])
        child_lo, child_hi = terms.get("child_ages", [2, 24])
        lines: list[tuple[str, Money]] = []
        total = Money(Decimal(0))
        for m in covered:
            if m.age is None:
                raise ValidationFailed(f"Date of birth is missing for {m.label or m.kind}")
            lo, hi = (child_lo, child_hi) if m.kind == "child" else (adult_lo, adult_hi)
            if not lo <= m.age <= hi:
                raise ValidationFailed(f"{m.label or m.kind} (age {m.age}) is outside the eligible ages {lo} to {hi}")
            basis = m.age + 1 if terms.get("age_basis") == "next_birthday" else m.age
            rate = select_rate(rates, {"age": basis})
            if rate is None:
                raise ValidationFailed(f"No rate is set for {m.label or m.kind} (age {m.age})")
            amount = Money(rate.amount)
            lines.append((f"{m.label or m.kind}, age {m.age}", amount))
            total = total + amount
        return PriceBreakdown(total, "year", tuple(lines))

    def validate_rate(self, rate: Rate, terms: Mapping[str, Any]) -> None:
        if rate.method != "fixed" or rate.amount <= 0:
            raise ValidationFailed("Age-band rates are fixed amounts above zero")
        keys = set(rate.criteria)
        if keys != {"age_min", "age_max"}:
            raise ValidationFailed("Each age-band rate needs age_min and age_max")
        lo, hi = rate.criteria["age_min"], rate.criteria["age_max"]
        if isinstance(lo, bool) or isinstance(hi, bool) or not isinstance(lo, int) or not isinstance(hi, int) or not 0 <= lo <= hi <= 120:
            raise ValidationFailed("age_min and age_max must be whole ages with age_min not above age_max")


STRATEGIES: dict[str, PricingStrategy] = {s.name: s for s in (VehicleValueStrategy(), CriteriaFixedStrategy(), AgeBandStrategy())}


def strategy_for(name: str) -> PricingStrategy:
    try:
        return STRATEGIES[name]
    except KeyError as exc:
        raise ValidationFailed(f"Unknown pricing strategy {name}") from exc
