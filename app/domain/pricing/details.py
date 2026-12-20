"""What each product asks the employee besides the rating questions, and how each answer is checked."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.domain.errors import ValidationFailed
from app.domain.pricing.model import _decimal

MAX_VEHICLE_VALUE = Decimal(100_000_000)


# Only these categories can cover family members. The value applies when the plan does not say: family health
# was always sold for the family, life only once an underwriter allows it.
# The strategy that asks for fixed detail fields (named here, not imported, so this module needs nothing from strategies).
CRITERIA_FIXED = "criteria_fixed"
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


def family_cover_allowed(category: str, terms: Mapping[str, Any]) -> bool:
    default = FAMILY_COVER_DEFAULTS.get(category)
    return default is not None and bool(terms.get("family_cover", default))


def is_takaful(terms: Mapping[str, Any]) -> bool:
    """A takaful plan is a contribution into a pool, not a premium paid to an insurer: the wording changes with it."""
    return bool(terms.get("takaful", False))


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
    if strategy != CRITERIA_FIXED:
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
