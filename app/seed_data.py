"""ILLUSTRATIVE catalogue and rates from the concept prototype (Jazz/FikrFree handset prices, the IGI travel,
health and term-life sheets). These are placeholders to exercise the system: IGI underwriting replaces them
through the underwriting API before real use. Bike has a product but no plan until real rates exist."""
from __future__ import annotations

from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

PROVIDERS = [("igi-general", "IGI General", "general"), ("igi-life", "IGI Life", "life")]

# (code, name, provider, category, strategy)
PRODUCTS = [
    ("motor", "Motor Comprehensive (Car)", "igi-general", "vehicle", "vehicle_value"),
    ("bike", "Motor Comprehensive (Bike)", "igi-general", "vehicle", "vehicle_value"),
    ("handset", "Handset Insurance", "igi-general", "device", "criteria_fixed"),
    ("travel", "Travel Sure", "igi-general", "travel", "criteria_fixed"),
    ("health-takaful", "Family Health (Takaful)", "igi-life", "health", "age_band"),
    ("health-conventional", "Family Health (Conventional)", "igi-life", "health", "age_band"),
    ("term-life", "Term Life", "igi-life", "life", "criteria_fixed"),
]

# How each product is drawn and described for employees (the staff portal edits these once the products exist).
PRESENTATION = {
    "motor": ("car", "Comprehensive cover for your car against accidents, theft and natural events."),
    "bike": ("car", "Comprehensive cover for your bike against accidents, theft and natural events."),
    "handset": ("handset", "Theft and screen cover for your phone, in tiers to match its value."),
    "travel": ("plane", "Medical cover and trip protection abroad."),
    "health-takaful": ("heart", "Hospital cover for you and your family."),
    "health-conventional": ("heart", "Hospital cover for you and your family."),
    "term-life": ("umbrella", "Looking after the people who depend on you."),
}

HANDSET = [("Bronze", 5000, 35), ("Silver", 10000, 69), ("Gold", 20000, 138), ("Platinum", 30000, 224), ("Diamond", 40000, 293),
           ("Crown", 50000, 362), ("Ace", 70000, 500), ("Legend", 100000, 725), ("Titanium Mini", 150000, 1208), ("Titanium", 175000, 1380),
           ("Titanium Max", 200000, 1553), ("Royal Mini", 225000, 1725), ("Royal", 250000, 1898), ("Royal Max", 275000, 2070),
           ("300K cover", 300000, 2243), ("325K cover", 325000, 2415), ("Quartz Max", 350000, 2588), ("Sapphire Mini", 375000, 2760),
           ("Sapphire", 400000, 2933), ("Sapphire Max", 425000, 3105), ("Imperial Mini", 450000, 3278), ("Imperial", 475000, 3450),
           ("Imperial Max", 500000, 3623)]

TRAVEL_DAYS = [5, 7, 10, 14, 21, 30, 60, 90, 120, 150, 180, 365]          # the last entry is the annual multi-trip
TRAVEL_IND = {"maj": [3000, 3650, 4400, 5550, 7900, 8900, 15000, 21250, 30800, 39600, 45500, 20250],
              "ni": [1800, 1850, 2500, 2650, 3300, 4200, 5550, 6800, 8250, 9350, 11250, 14350]}
TRAVEL_FAM = {"maj": [4700, 5250, 6850, 8700, 11650, 14550, 22400, 28850, 35750, 42550, 53700, 55500],
              "ni": [2800, 3000, 3350, 3550, 4750, 5750, 7200, 8250, 9750, 10450, 12150, 19750]}


def majestic_plus(maj: int) -> int:
    """The prototype derives Majestic+ from Majestic: round(maj * 4250 / 3650 / 50) * 50."""
    return int((Decimal(maj) * 4250 / 3650 / 50).quantize(Decimal(1), rounding=ROUND_HALF_UP)) * 50


# (code, name, how the price is read from a rate table at a position)
TRAVEL_PLANS: list[tuple[str, str, Callable[[dict[str, list[int]], int], int]]] = [("majestic-plus", "Majestic+", lambda t, i: majestic_plus(t["maj"][i])),
                ("majestic", "Majestic", lambda t, i: t["maj"][i]),
                ("no-icing", "No Icing", lambda t, i: t["ni"][i])]

HEALTH_BANDS = [(2, 17, 5850, 8515, 22750), (18, 44, 11115, 14170, 24830), (45, 59, 19240, 26910, 39000),
                (60, 64, 28340, 39910, 58695), (65, 69, 69550, 90740, 121550), (70, 75, 76960, 119340, 139880)]
HEALTH_PLANS = [("bronze", "Bronze", 200000, 2), ("silver", "Silver", 400000, 3), ("gold", "Gold", 600000, 4)]

TERM_LIFE = [("cover-250k", "Rs 250,000 cover", 250000, 130), ("cover-500k", "Rs 500,000 cover", 500000, 240), ("cover-750k", "Rs 750,000 cover", 750000, 360)]


def slug(text: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in text.lower()).strip("-").replace("--", "-")


def plans_for(product: str) -> list[dict[str, Any]]:
    """[{code, name, sum_insured, terms, rates:[(method, criteria, amount)]}]"""
    if product == "motor":
        return [{"code": "comprehensive", "name": "Comprehensive", "sum_insured": None,
                 "terms": {"period": "year", "round_to": 10, "benefits": ["Accident damage", "Theft and snatching", "Fire", "Natural perils"],
                           "exclusions": ["Wear and tear", "Mechanical breakdown"]},
                 "rates": [("percent_of_value", {"tracker": True}, Decimal("1.5")), ("percent_of_value", {"tracker": False}, Decimal("1.75"))]}]
    if product == "handset":
        return [{"code": slug(n), "name": f"{n} (up to Rs {c:,})", "sum_insured": Decimal(c),
                 "terms": {"period": "month", "detail_keys": {"device_model": "text", "device_value": "money"}},
                 "rates": [("fixed", {}, Decimal(m))]} for n, c, m in HANDSET]
    if product == "travel":
        out = []
        for code, name, fn in TRAVEL_PLANS:
            rates = []
            for i, days in enumerate(TRAVEL_DAYS):
                trip = "annual" if days == 365 else "single"
                rates.append(("fixed", {"trip": trip, "traveller": "individual", "duration_days": days}, Decimal(fn(TRAVEL_IND, i))))
                rates.append(("fixed", {"trip": trip, "traveller": "family", "duration_days": days}, Decimal(fn(TRAVEL_FAM, i))))
            out.append({"code": code, "name": name, "sum_insured": Decimal(35000), "rates": rates,
                        "terms": {"period": "trip", "pricing_keys": ["trip", "traveller", "duration_days"],
                                  "input_options": {"trip": ["single", "annual"], "traveller": ["individual", "family"], "duration_days": TRAVEL_DAYS}}})
        return out
    if product in ("health-takaful", "health-conventional"):
        return [{"code": code, "name": name, "sum_insured": Decimal(limit),
                 "terms": {"period": "year", "age_basis": "next_birthday", "adult_ages": [18, 64], "child_ages": [2, 24],
                           **({"takaful": True} if product == "health-takaful" else {})},
                 "rates": [("fixed", {"age_min": lo, "age_max": hi}, Decimal(band[col])) for band in HEALTH_BANDS for lo, hi in [band[:2]]]}
                for code, name, limit, col in HEALTH_PLANS]
    if product == "term-life":
        return [{"code": code, "name": name, "sum_insured": Decimal(cover), "terms": {"period": "month", "detail_keys": {"beneficiary_name": "text", "beneficiary_relationship": "text", "beneficiary_cnic": "text"},
                           "optional_keys": ["beneficiary_cnic"]},
                 "rates": [("fixed", {}, Decimal(m))]}
                for code, name, cover, m in TERM_LIFE]
    return []
