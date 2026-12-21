"""Pricing: how a plan's rate table and the employee's answers become a premium.

Each product names a pricing STRATEGY (an object); the rate tables are data that underwriters edit.
Adding a product normally means data only; a genuinely new way of pricing means one new strategy class
registered in STRATEGIES. Nothing here touches the database or the framework.

The package is split by job: `model` (vocabulary), `details` (what each product asks and how answers are checked),
`strategies` (the maths) and `terms` (checks when an underwriter saves). Import from here; the split is internal.
"""

from app.domain.pricing.charges import Charge, apply_charges, charges_from, check_charges
from app.domain.pricing.details import (
    CRITERIA_FIXED,
    FAMILY_COVER_DEFAULTS,
    FILER_STATUSES,
    MAX_MODEL_YEAR,
    MAX_TRIP_LEAD_DAYS,
    MAX_VEHICLE_VALUE,
    MIN_MODEL_YEAR,
    TRAVEL_DETAILS,
    TRAVEL_OPTIONAL,
    VEHICLE_CHOICES,
    VEHICLE_COLORS,
    VEHICLE_TEXT_LIMITS,
    VEHICLE_USES,
    YES_NO,
    buy_for_family_allowed,
    check_trip_start,
    effective_terms,
    family_cover_allowed,
    is_takaful,
)
from app.domain.pricing.form import check_form, describe, normalise_answers
from app.domain.pricing.model import (
    PERIODS,
    MemberInfo,
    PriceBreakdown,
    Rate,
    select_rate,
)
from app.domain.pricing.strategies import (
    STRATEGIES,
    AgeBandStrategy,
    CriteriaFixedStrategy,
    PricingStrategy,
    VehicleValueStrategy,
    strategy_for,
)
from app.domain.pricing.terms import (
    check_rate_table,
    validate_terms,
)

__all__ = [
    "PERIODS",
    "Rate",
    "MemberInfo",
    "PriceBreakdown",
    "select_rate",
    "MAX_VEHICLE_VALUE",
    "CRITERIA_FIXED",
    "FAMILY_COVER_DEFAULTS",
    "VEHICLE_COLORS",
    "VEHICLE_USES",
    "FILER_STATUSES",
    "YES_NO",
    "VEHICLE_TEXT_LIMITS",
    "VEHICLE_CHOICES",
    "MIN_MODEL_YEAR",
    "MAX_MODEL_YEAR",
    "family_cover_allowed",
    "buy_for_family_allowed",
    "check_form",
    "describe",
    "normalise_answers",
    "is_takaful",
    "Charge",
    "apply_charges",
    "charges_from",
    "check_charges",
    "TRAVEL_DETAILS",
    "TRAVEL_OPTIONAL",
    "MAX_TRIP_LEAD_DAYS",
    "effective_terms",
    "check_trip_start",
    "PricingStrategy",
    "VehicleValueStrategy",
    "CriteriaFixedStrategy",
    "AgeBandStrategy",
    "STRATEGIES",
    "strategy_for",
    "check_rate_table",
    "validate_terms",
]
