"""Pricing strategies, rate selection and the application state machine: pure, no database."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.domain.application import TRANSITIONS, ApplicationStatus, ensure_transition
from app.domain.errors import Conflict, ValidationFailed
from app.domain.money import Money
from app.domain.pricing import (
    STRATEGIES,
    AgeBandStrategy,
    CriteriaFixedStrategy,
    MemberInfo,
    Rate,
    VehicleValueStrategy,
    check_rate_table,
    select_rate,
    strategy_for,
    validate_terms,
)

D = Decimal


def rate(amount, method="fixed", **criteria):
    return Rate(method, criteria, D(str(amount)))


# ================================================================ rate selection
def test_the_most_specific_matching_rate_wins():
    rates = [rate(1, method="percent_of_value"), rate(2, method="percent_of_value", tracker=True)]
    assert select_rate(rates, {"tracker": True}).amount == 2
    assert select_rate(rates, {"tracker": False}).amount == 1
    assert select_rate(rates, {}).amount == 1


def test_no_matching_rate_returns_none():
    assert select_rate([rate(5, trip="single")], {"trip": "annual"}) is None
    assert select_rate([], {"x": 1}) is None


def test_age_ranges_are_inclusive_at_both_ends():
    rates = [rate(10, age_min=18, age_max=44), rate(20, age_min=45, age_max=59)]
    assert [select_rate(rates, {"age": a}).amount for a in (18, 44, 45, 59)] == [10, 10, 20, 20]
    assert select_rate(rates, {"age": 17}) is None and select_rate(rates, {"age": 60}) is None
    assert select_rate(rates, {}) is None


# ================================================================ vehicle value (motor, bike)
VEH = VehicleValueStrategy()
MOTOR_RATES = [rate("1.5", method="percent_of_value", tracker=True), rate("1.75", method="percent_of_value", tracker=False)]


def veh(inputs, rates=MOTOR_RATES, terms=None):
    clean = VEH.normalise(inputs, terms or {})
    return VEH.price(rates, clean, [], terms or {})


def test_motor_matches_the_prototype_rates():
    assert veh({"vehicle_value": "3200000", "tracker": True}).gross == Money.of(48000)
    assert veh({"vehicle_value": "3200000", "tracker": False}).gross == Money.of(56000)


def test_accessories_are_insured_too():
    assert veh({"vehicle_value": "3000000", "accessories_value": "200000", "tracker": True}).gross == Money.of(48000)


def test_rounding_to_the_nearest_step_as_in_the_prototype():
    p = veh({"vehicle_value": "1234567", "tracker": True}, terms={"round_to": 10})          # 18518.505 -> 18520
    assert p.gross == Money.of(18520) and p.period == "year"


def test_vehicle_inputs_are_validated():
    for bad in ({}, {"vehicle_value": 0}, {"vehicle_value": -5}, {"vehicle_value": "abc"}, {"vehicle_value": 1.5},
                {"vehicle_value": True}, {"vehicle_value": "1e400"}, {"vehicle_value": "NaN"}, {"vehicle_value": "Infinity"},
                {"vehicle_value": 100_000_001}, {"vehicle_value": 100, "tracker": "yes"}, {"vehicle_value": 100, "tracker": 1},
                {"vehicle_value": 100, "accessories_value": -1}, {"vehicle_value": 100, "extra": 1},
                {"vehicle_value": 100, "registration_no": "A" * 81}, {"vehicle_value": 100, "make_model": "bad\x00"},
                {"vehicle_value": 100, "car_company": "x" * 81}, {"vehicle_value": 100, "car_company": "Toyota\x00"}):
        with pytest.raises(ValidationFailed):
            VEH.normalise(bad, {})


def test_vehicle_without_a_matching_rate_is_refused():
    with pytest.raises(ValidationFailed):
        veh({"vehicle_value": "1000"}, rates=[rate("1.5", method="percent_of_value", tracker=True)])


def test_vehicle_rate_rules():
    ok = rate("1.5", method="percent_of_value", tracker=True)
    VEH.validate_rate(ok, {})
    for bad in (rate(5), rate(0, method="percent_of_value"), rate(101, method="percent_of_value"),
                rate(1, method="percent_of_value", colour="red"), rate(1, method="percent_of_value", tracker="yes")):
        with pytest.raises(ValidationFailed):
            VEH.validate_rate(bad, {})


# ================================================================ criteria fixed (handset, travel, term life)
CF = CriteriaFixedStrategy()
TRAVEL_TERMS = {"period": "trip", "pricing_keys": ["trip", "traveller", "duration_days"],
                "input_options": {"trip": ["single", "annual"], "traveller": ["individual", "family"], "duration_days": [5, 7, 14, 365]}}
TRAVEL_RATES = [rate(5550, trip="single", traveller="individual", duration_days=14), rate(8700, trip="single", traveller="family", duration_days=14),
                rate(20250, trip="annual", traveller="individual", duration_days=365)]


def cf(inputs, rates, terms):
    clean = CF.normalise(inputs, terms)
    return CF.price(rates, clean, [], terms)


def test_travel_prices_match_the_prototype_table():
    p = cf({"trip": "single", "traveller": "individual", "duration_days": 14}, TRAVEL_RATES, TRAVEL_TERMS)
    assert p.gross == Money.of(5550) and p.period == "trip"
    assert cf({"trip": "single", "traveller": "family", "duration_days": 14}, TRAVEL_RATES, TRAVEL_TERMS).gross == Money.of(8700)


@pytest.mark.parametrize("bad", [{}, {"trip": "single"}, {"trip": "weekly", "traveller": "individual", "duration_days": 14},
                                 {"trip": "single", "traveller": "individual", "duration_days": 15},
                                 {"trip": "single", "traveller": "individual", "duration_days": True},
                                 {"trip": "single", "traveller": "individual", "duration_days": 14, "extra": 1},
                                 {"trip": ["single"], "traveller": "individual", "duration_days": 14}])
def test_travel_inputs_are_validated(bad):
    with pytest.raises(ValidationFailed):
        CF.normalise(bad, TRAVEL_TERMS)


def test_a_missing_combination_is_refused():
    with pytest.raises(ValidationFailed):
        cf({"trip": "annual", "traveller": "family", "duration_days": 365}, TRAVEL_RATES, TRAVEL_TERMS)


def test_a_tier_plan_has_one_monthly_amount_and_collects_device_details():
    terms = {"period": "month", "detail_keys": {"device_model": "text", "device_value": "money"}}
    p = cf({"device_model": "Galaxy A55", "device_value": "90000"}, [rate(138)], terms)
    assert p.gross == Money.of(138) and p.period == "month"
    for bad in ({}, {"device_model": "x"}, {"device_model": "x", "device_value": 0}, {"device_model": "", "device_value": 5},
                {"device_model": "x" * 101, "device_value": 5}, {"device_model": "x", "device_value": 5, "surprise": 1}):
        with pytest.raises(ValidationFailed):
            CF.normalise(bad, terms)


def test_criteria_rate_rules():
    CF.validate_rate(rate(5550, trip="single"), TRAVEL_TERMS)
    for bad in (rate(0), rate(5, method="percent_of_value"), rate(5, colour="red"), rate(5, trip="weekly"), rate(5, trip=True)):
        with pytest.raises(ValidationFailed):
            CF.validate_rate(bad, TRAVEL_TERMS)


# ================================================================ age bands (family health)
AB = AgeBandStrategy()
HEALTH_TERMS = {"age_basis": "next_birthday", "adult_ages": [18, 64], "child_ages": [2, 24]}
HEALTH_RATES = [rate(5850, age_min=2, age_max=17), rate(11115, age_min=18, age_max=44), rate(19240, age_min=45, age_max=59), rate(28340, age_min=60, age_max=64), rate(69550, age_min=65, age_max=69)]


def health(members, include_self=True, rates=HEALTH_RATES, terms=HEALTH_TERMS):
    return AB.price(rates, AB.normalise({"include_self": include_self}, terms), members, terms)


def test_health_prices_each_person_by_age_next_birthday():
    p = health([MemberInfo("self", 30, "Ayesha"), MemberInfo("spouse", 43, "Bilal"), MemberInfo("child", 8, "Sana")])
    assert p.gross == Money.of(11115 + 11115 + 5850)                       # 43 -> next birthday 44, still the 18-44 band
    assert len(p.lines) == 3
    assert health([MemberInfo("self", 44)]).gross == Money.of(19240)       # 44 -> 45: next band


def test_health_age_limits_are_enforced():
    for m in (MemberInfo("self", 17), MemberInfo("self", 65), MemberInfo("spouse", 70), MemberInfo("parent", 70), MemberInfo("parent", 17), MemberInfo("child", 1), MemberInfo("child", 25)):
        with pytest.raises(ValidationFailed):
            health([m])
    health([MemberInfo("self", 18)]); health([MemberInfo("self", 64)]); health([MemberInfo("child", 2)]); health([MemberInfo("child", 24)]); health([MemberInfo("parent", 60)])


def test_health_needs_someone_covered_and_dates_of_birth():
    with pytest.raises(ValidationFailed):
        health([MemberInfo("self", 30)], include_self=False)
    with pytest.raises(ValidationFailed):
        health([MemberInfo("self", None)])


def test_health_can_exclude_the_employee():
    assert health([MemberInfo("self", 30), MemberInfo("child", 8)], include_self=False).gross == Money.of(5850)


def test_health_include_self_is_a_strict_boolean():
    for bad in ("yes", 1, "true", None):
        with pytest.raises(ValidationFailed):
            AB.normalise({"include_self": bad}, HEALTH_TERMS)
    with pytest.raises(ValidationFailed):
        AB.normalise({"surprise": True}, HEALTH_TERMS)


def test_health_rate_rules_and_overlap_detection():
    AB.validate_rate(rate(100, age_min=0, age_max=17), {})
    for bad in (rate(100), rate(100, age_min=18), rate(100, age_min=30, age_max=20), rate(100, age_min=-1, age_max=5),
                rate(100, age_min=1, age_max=500), rate(0, age_min=1, age_max=5), rate(100, age_min=True, age_max=5)):
        with pytest.raises(ValidationFailed):
            AB.validate_rate(bad, {})
    with pytest.raises(ValidationFailed):
        check_rate_table(AB, [rate(1, age_min=2, age_max=17), rate(2, age_min=17, age_max=44)], {})


def test_duplicate_criteria_are_refused():
    with pytest.raises(ValidationFailed):
        check_rate_table(CF, [rate(5, trip="single"), rate(6, trip="single")], {"pricing_keys": ["trip"]})
    check_rate_table(CF, [rate(5, trip="single"), rate(6, trip="annual")], {"pricing_keys": ["trip"]})


# ================================================================ discount
def test_the_flat_employee_discount_example_from_the_brief():
    assert Money.of(75000).apply_discount(15) == Money.of(63750)
    assert veh({"vehicle_value": "5000000", "tracker": True}).gross.apply_discount(15) == Money.of("63750.00")


# ================================================================ registry and terms
def test_registry_and_unknown_strategy():
    assert set(STRATEGIES) == {"vehicle_value", "criteria_fixed", "age_band"} and type(strategy_for("age_band")) is AgeBandStrategy
    with pytest.raises(ValidationFailed):
        strategy_for("magic")


def test_plan_terms_are_a_fixed_shape():
    assert validate_terms(VEH, {"round_to": 10, "benefits": ["Theft"]}) == {"round_to": 10, "benefits": ["Theft"]}
    for bad in ({"colour": "red"}, {"period": "decade"}, {"benefits": "x"}, {"benefits": [""]}, {"benefits": ["x"] * 41},
                {"round_to": 0}, {"round_to": True}, {"round_to": 5000}):
        with pytest.raises(ValidationFailed):
            validate_terms(VEH, bad)
    for bad in ({"pricing_keys": ["not valid"]}, {"pricing_keys": "x"}, {"input_options": {"a": "b"}}, {"detail_keys": {"a": "image"}}):
        with pytest.raises(ValidationFailed):
            validate_terms(CF, bad)
    for bad in ({"age_basis": "someday"}, {"adult_ages": [30, 20]}, {"adult_ages": [1]}, {"child_ages": ["a", "b"]}):
        with pytest.raises(ValidationFailed):
            validate_terms(AB, bad)


def test_terms_of_one_strategy_are_not_accepted_by_another():
    with pytest.raises(ValidationFailed):
        validate_terms(VEH, {"pricing_keys": ["trip"]})
    with pytest.raises(ValidationFailed):
        validate_terms(AB, {"round_to": 10})


# ================================================================ application lifecycle
S = ApplicationStatus


def test_the_happy_path_is_allowed():
    for a, b in ((S.SUBMITTED, S.IN_REVIEW), (S.IN_REVIEW, S.APPROVED), (S.APPROVED, S.ISSUED), (S.IN_REVIEW, S.INFO_REQUESTED),
                 (S.INFO_REQUESTED, S.SUBMITTED), (S.SUBMITTED, S.WITHDRAWN), (S.APPROVED, S.WITHDRAWN)):
        ensure_transition(a.value, b)


def test_every_illegal_transition_is_refused():
    legal = {(a, b) for a, nxt in TRANSITIONS.items() for b in nxt}
    for a in S:
        for b in S:
            if (a, b) not in legal:
                with pytest.raises(Conflict):
                    ensure_transition(a.value, b)


def test_terminal_states_have_no_exits_and_cannot_be_withdrawn():
    terminal = {s for s, onward in TRANSITIONS.items() if not onward}
    assert {S.REJECTED, S.WITHDRAWN, S.ISSUED} == terminal
    for t in terminal:
        with pytest.raises(Conflict):
            ensure_transition(t.value, S.WITHDRAWN)


def test_unknown_status_is_refused():
    with pytest.raises(Conflict):
        ensure_transition("whatever", S.WITHDRAWN)


def test_issuing_needs_approval_first():
    for start in (S.SUBMITTED, S.IN_REVIEW, S.INFO_REQUESTED):
        with pytest.raises(Conflict):
            ensure_transition(start.value, S.ISSUED)
