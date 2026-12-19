"""Pricing: how a plan's rate table and the employee's answers become a premium.

Each product names a pricing STRATEGY (an object); the rate tables are data that underwriters edit.
Adding a product normally means data only; a genuinely new way of pricing means one new strategy class
registered in STRATEGIES. Nothing here touches the database or the framework.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.domain.errors import ValidationFailed
from app.domain.money import Money

PERIODS = ("year", "month", "trip")
MAX_VEHICLE_VALUE = Decimal(100_000_000)
# Only these categories can cover family members. The value applies when the plan does not say: family health
# was always sold for the family, life only once an underwriter allows it.
FAMILY_COVER_DEFAULTS = {"health": True, "life": False, "travel": True}

VEHICLE_COLORS = ["White", "Black", "Silver", "Grey", "Red", "Blue", "Green", "Brown", "Gold", "Beige", "Maroon", "Orange",
                  "Yellow", "Other"]
VEHICLE_USES = ["Private", "Commercial"]
FILER_STATUSES = ["Filer", "Non-filer"]
YES_NO = ["Yes", "No"]
VEHICLE_TEXT_LIMITS = {"registration_no": 80, "car_company": 80, "make_model": 80, "tracker_vendor": 80, "accessories": 200,
                       "description": 250, "engine_no": 40, "chassis_no": 40, "source_of_income": 60, "customer_profile": 60}
VEHICLE_CHOICES = {"vehicle_color": VEHICLE_COLORS, "vehicle_use": VEHICLE_USES, "filer": FILER_STATUSES,
                   "politically_exposed": YES_NO, "related_to_pep": YES_NO}
MIN_MODEL_YEAR, MAX_MODEL_YEAR = 1980, 2100


@dataclass(frozen=True)
class Rate:
    method: str  # fixed | percent_of_value
    criteria: Mapping[str, Any]
    amount: Decimal


@dataclass(frozen=True)
class MemberInfo:
    kind: str  # self | spouse | child | parent
    age: int | None
    label: str = ""


@dataclass(frozen=True)
class PriceBreakdown:
    gross: Money
    period: str
    lines: tuple[tuple[str, Money], ...] = ()


def select_rate(rates: Sequence[Rate], values: Mapping[str, Any]) -> Rate | None:
    """The most specific rate whose criteria all hold. age_min/age_max are a range test on values['age']."""
    best: Rate | None = None
    for r in rates:
        ok = True
        for key, want in r.criteria.items():
            if key == "age_min":
                ok = values.get("age") is not None and values["age"] >= want
            elif key == "age_max":
                ok = values.get("age") is not None and values["age"] <= want
            else:
                ok = key in values and values[key] == want
            if not ok:
                break
        if ok and (best is None or len(r.criteria) > len(best.criteria)):
            best = r
    return best


def _decimal(value: Any, name: str, *, lo: Decimal, hi: Decimal) -> Decimal:
    if isinstance(value, bool | float):
        raise ValidationFailed(f"{name} must be a number given as text or integer")
    try:
        d = Decimal(str(value))
    except Exception as exc:  # noqa: BLE001
        raise ValidationFailed(f"{name} is not a valid number") from exc
    if not d.is_finite() or d < lo or d > hi:
        raise ValidationFailed(f"{name} must be between {lo} and {hi}")
    return d


def family_cover_allowed(category: str, terms: Mapping[str, Any]) -> bool:
    default = FAMILY_COVER_DEFAULTS.get(category)
    return default is not None and bool(terms.get("family_cover", default))


def buy_for_family_allowed(terms: Mapping[str, Any]) -> bool:
    """An employee may buy the plan for a family member they pay for. On unless the underwriter turns it off."""
    return bool(terms.get("buy_for_family", True))


# What every travel plan asks besides the trip type, family and days (which price it): the start date and destination, the
# passport and mother's name the IGI form wants, the beneficiary, and the declarations. SAP supplies the rest of the customer.
TRAVEL_DETAILS = {
    "travel_from": "date", "destination": "text", "passport_no": "text", "mother_name": "text",
    "beneficiary_name": "text", "beneficiary_cnic": "text", "beneficiary_relationship": "text", "beneficiary_address": "long_text",
    "declaration_not_for_treatment": "declaration", "declaration_good_health": "declaration", "medical_history": "long_text",
}
TRAVEL_OPTIONAL = ["beneficiary_cnic", "medical_history"]
MAX_TRIP_LEAD_DAYS = 365
_TEXT_LIMITS = {"destination": 60, "passport_no": 20, "mother_name": 80, "beneficiary_name": 80, "beneficiary_cnic": 15,
                "beneficiary_relationship": 40, "beneficiary_address": 250, "medical_history": 250}


def effective_terms(category: str, strategy: str, terms: Mapping[str, Any]) -> Mapping[str, Any]:
    """The plan's terms plus what every plan of its category must ask. A phone is identified by its IMEI and a trip
    comes with its start date, beneficiary and declarations, whatever the underwriter listed (only fixed-amount pricing
    collects such details)."""
    if strategy != CriteriaFixedStrategy.name:
        return terms
    if category == "device":
        return {**terms, "detail_keys": {**terms.get("detail_keys", {}), "imei": "imei"}}
    if category == "travel":
        return {**terms, "detail_keys": {**terms.get("detail_keys", {}), **TRAVEL_DETAILS},
                "optional_keys": [*terms.get("optional_keys", []), *TRAVEL_OPTIONAL]}
    return terms


def check_trip_start(inputs: Mapping[str, Any], today: date) -> None:
    """A trip starts today or later, and no more than a year ahead."""
    if "travel_from" not in inputs:
        return
    start = date.fromisoformat(inputs["travel_from"])
    if not today <= start <= today + timedelta(days=MAX_TRIP_LEAD_DAYS):
        raise ValidationFailed("The trip must start between today and a year from now")


def _imei(value: Any) -> str:
    """15 digits with a valid check digit (Luhn). Spaces and dashes, as phones print them, are dropped."""
    digits = str(value).replace(" ", "").replace("-", "")
    if len(digits) != 15 or not (digits.isascii() and digits.isdigit()):
        raise ValidationFailed("IMEI must be 15 digits")
    total = sum(sum(divmod(int(d) * (1 + i % 2), 10)) for i, d in enumerate(digits))
    if total % 10:
        raise ValidationFailed("That IMEI is not valid. Check the digits (dial *#06# to see it)")
    return digits


def _date(value: Any, name: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValidationFailed(f"{name} must be a date written year-month-day") from exc


def _text(value: Any, name: str, limit: int) -> str:
    v = str(value).strip()
    if not v or len(v) > limit or any(ord(c) < 32 and c not in "\n" for c in v):
        raise ValidationFailed(f"{name} is not valid")
    if name == "passport_no" and not (v.isascii() and v.isalnum() and len(v) >= 5):
        raise ValidationFailed("Passport number must be letters and digits only")
    if name == "beneficiary_cnic" and len(v.replace("-", "")) != 13:
        raise ValidationFailed("Beneficiary CNIC must be 13 digits")
    return v


def _detail(key: str, kind: str, value: Any) -> Any:
    """One collected detail, checked by its kind."""
    if kind == "money":
        return _decimal(value, key, lo=Decimal(1), hi=Decimal(100_000_000))
    if kind == "imei":
        return _imei(value)
    if kind == "date":
        return _date(value, key).isoformat()
    if kind == "declaration":
        if value not in (True, "Yes"):
            raise ValidationFailed(f"{key} must be confirmed")
        return "Yes"
    return _text(value, key, _TEXT_LIMITS.get(key, 100))


def _reject_unknown(inputs: Mapping[str, Any], allowed: set[str]) -> None:
    extra = sorted(set(inputs) - allowed)
    if extra:
        raise ValidationFailed(f"Unexpected details: {', '.join(extra)}")


def _vehicle_extras(inputs: Mapping[str, Any], tracker: Any) -> dict[str, Any]:
    """The make, year, colour and other details the IGI form asks for, each checked on its own."""
    out: dict[str, Any] = {}
    for key, limit in VEHICLE_TEXT_LIMITS.items():
        if key in inputs:
            v = str(inputs[key]).strip()
            if not v or len(v) > limit or any(ord(c) < 32 for c in v):
                raise ValidationFailed(f"{key} is not valid")
            out[key] = v
    for key, allowed in VEHICLE_CHOICES.items():
        if key in inputs:
            if inputs[key] not in allowed:
                raise ValidationFailed(f"{key} must be one of: {', '.join(allowed)}")
            out[key] = inputs[key]
    if "model_year" in inputs:
        year = inputs["model_year"]
        if isinstance(year, bool) or not isinstance(year, int | str) or not str(year).isdigit() \
                or not MIN_MODEL_YEAR <= int(year) <= MAX_MODEL_YEAR:
            raise ValidationFailed("model_year is not valid")
        out["model_year"] = int(year)
    if out.get("tracker_vendor") and tracker is not True:
        raise ValidationFailed("tracker_vendor only applies when the car has a tracker")
    return out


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
        return {"period", "round_to", "buy_for_family", "benefits", "exclusions"}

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
        return {"period", "pricing_keys", "input_options", "detail_keys", "family_cover", "buy_for_family", "benefits", "exclusions"}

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
        return {"period", "age_basis", "adult_ages", "child_ages", "family_cover", "buy_for_family", "benefits", "exclusions"}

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
