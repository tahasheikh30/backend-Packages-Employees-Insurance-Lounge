"""Week 4 domain rules: policy and deduction state machines, the deduction schedule, policy numbers and terms,
and the payroll file format. Plain objects, no database, fixed dates."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.domain.deduction import (
    CONSENT_TEXT_VERSION,
    DeductionStatus,
    add_months,
    ensure_deduction_transition,
    first_deduction_period,
    instalment_count,
    parse_period,
    schedule,
)
from app.domain.deduction import (
    TRANSITIONS as DEDUCTION_TRANSITIONS,
)
from app.domain.errors import Conflict, ValidationFailed
from app.domain.money import Money
from app.domain.payroll import DEFAULT_CONFIG, ExportRow, PayrollFormat, neutralise
from app.domain.policy import (
    TRANSITIONS as POLICY_TRANSITIONS,
)
from app.domain.policy import (
    PolicyStatus,
    ensure_policy_transition,
    validate_policy_number,
    validate_term,
)


# ================================================================ policy state machine
def test_a_policy_is_issued_once_and_never_returns_to_pending():
    ensure_policy_transition("pending_number", PolicyStatus.ACTIVE)
    ensure_policy_transition("active", PolicyStatus.EXPIRED)
    ensure_policy_transition("active", PolicyStatus.CANCELLED)
    for current, target in [
        ("active", PolicyStatus.PENDING_NUMBER),
        ("expired", PolicyStatus.ACTIVE),
        ("pending_number", PolicyStatus.CANCELLED),
        ("cancelled", PolicyStatus.ACTIVE),
        ("pending_number", PolicyStatus.EXPIRED),
    ]:
        with pytest.raises(Conflict):
            ensure_policy_transition(current, target)


def test_policy_transitions_cover_every_status_and_terminals_have_no_exit():
    assert set(POLICY_TRANSITIONS) == set(PolicyStatus)
    assert POLICY_TRANSITIONS[PolicyStatus.EXPIRED] == frozenset() and POLICY_TRANSITIONS[PolicyStatus.CANCELLED] == frozenset()


def test_an_unknown_policy_status_is_a_conflict_not_a_crash():
    with pytest.raises(Conflict):
        ensure_policy_transition("lapsed", PolicyStatus.ACTIVE)


@pytest.mark.parametrize("number", ["POL-2026-0001", "P/123/45", "abc.def_1", "A1B", "12345678901234567890123456789012345678"])
def test_reasonable_policy_numbers_are_accepted_and_trimmed(number):
    assert validate_policy_number(f"  {number} ") == number


@pytest.mark.parametrize(
    "number", ["", " ", "ab", "-lead", "has space", "x" * 41, "semi;colon", "quote'", "=SUM(A1)", "tab\there", "null\x00x", "ابج"]
)
def test_unsafe_or_malformed_policy_numbers_are_refused(number):
    with pytest.raises(ValidationFailed):
        validate_policy_number(number)


def test_a_term_must_run_forward_and_not_beyond_three_years():
    assert validate_term(date(2026, 1, 1), date(2026, 12, 31)) is None
    assert validate_term(date(2026, 1, 1), date(2026, 1, 1)) is None
    with pytest.raises(ValidationFailed):
        validate_term(date(2026, 1, 2), date(2026, 1, 1))
    with pytest.raises(ValidationFailed):
        validate_term(date(2026, 1, 1), date(2029, 1, 2))
    assert validate_term(date(2026, 1, 1), date(2028, 12, 31)) is None


# ================================================================ deduction state machine
def test_the_deduction_life_cycle_allows_only_forward_moves():
    ok = [
        ("scheduled", "approved"),
        ("scheduled", "cancelled"),
        ("approved", "deducted"),
        ("approved", "failed"),
        ("approved", "cancelled"),
        ("failed", "scheduled"),
        ("failed", "cancelled"),
    ]
    for a, b in ok:
        ensure_deduction_transition(a, DeductionStatus(b))
    bad = [
        ("scheduled", "deducted"),
        ("scheduled", "failed"),
        ("deducted", "approved"),
        ("deducted", "cancelled"),
        ("cancelled", "scheduled"),
        ("approved", "scheduled"),
        ("failed", "deducted"),
    ]
    for a, b in bad:
        with pytest.raises(Conflict):
            ensure_deduction_transition(a, DeductionStatus(b))


def test_deduction_transitions_cover_every_status():
    assert set(DEDUCTION_TRANSITIONS) == set(DeductionStatus)
    assert DEDUCTION_TRANSITIONS[DeductionStatus.DEDUCTED] == frozenset()


def test_an_unknown_deduction_status_is_a_conflict():
    with pytest.raises(Conflict):
        ensure_deduction_transition("reconciled", DeductionStatus.DEDUCTED)


# ================================================================ periods
@pytest.mark.parametrize("text,expected", [("2026-12", date(2026, 12, 1)), ("2027-01", date(2027, 1, 1)), ("2026-02", date(2026, 2, 1))])
def test_a_period_is_a_year_and_month(text, expected):
    assert parse_period(text) == expected


@pytest.mark.parametrize(
    "text", ["", "2026", "2026-13", "2026-00", "2026-1", "2026-12-01", "26-12", "abcd-ef", " 2026-12", "2026-12\n", "0000-01"]
)
def test_malformed_periods_are_refused(text):
    with pytest.raises(ValidationFailed):
        parse_period(text)


@pytest.mark.parametrize(
    "start,n,expected",
    [
        (date(2026, 11, 1), 1, date(2026, 12, 1)),
        (date(2026, 12, 1), 1, date(2027, 1, 1)),
        (date(2026, 1, 1), 12, date(2027, 1, 1)),
        (date(2026, 10, 1), 3, date(2027, 1, 1)),
        (date(2026, 8, 1), 6, date(2027, 2, 1)),
    ],
)
def test_adding_months_keeps_the_first_of_the_month(start, n, expected):
    assert add_months(start, n) == expected


@pytest.mark.parametrize(
    "issued,first",
    [
        (date(2026, 12, 8), date(2027, 1, 1)),
        (date(2026, 12, 31), date(2027, 1, 1)),
        (date(2026, 1, 1), date(2026, 2, 1)),
        (date(2026, 5, 15), date(2026, 6, 1)),
    ],
)
def test_the_first_deduction_is_in_the_month_after_issue(issued, first):
    assert first_deduction_period(issued) == first


# ================================================================ the schedule
def amounts(items):
    return [str(i.amount.amount) for i in items]


def periods(items):
    return [i.period.isoformat() for i in items]


def test_a_yearly_plan_paid_monthly_makes_twelve_instalments_that_add_up():
    items = schedule("year", "monthly", Money.of("40800.00"), date(2027, 1, 1))
    assert len(items) == 12 and amounts(items) == ["3400.00"] * 12
    assert periods(items)[0] == "2027-01-01" and periods(items)[-1] == "2027-12-01"
    assert sum((i.amount for i in items), Money.of(0)) == Money.of("40800.00")


def test_odd_cents_go_to_the_first_instalments_and_the_total_is_exact():
    items = schedule("year", "monthly", Money.of("10000.01"), date(2027, 1, 1))
    assert amounts(items) == ["833.34"] * 5 + ["833.33"] * 7
    assert sum((i.amount for i in items), Money.of(0)) == Money.of("10000.01")


@pytest.mark.parametrize("freq,count,step", [("quarterly", 4, 3), ("half_yearly", 2, 6), ("annual", 1, 12)])
def test_other_yearly_frequencies_space_the_instalments(freq, count, step):
    items = schedule("year", freq, Money.of("48000"), date(2027, 1, 1))
    assert len(items) == count == instalment_count("year", freq)
    assert [i.period for i in items] == [add_months(date(2027, 1, 1), step * k) for k in range(count)]
    assert sum((i.amount for i in items), Money.of(0)) == Money.of("48000")


def test_a_monthly_priced_plan_deducts_the_monthly_premium_for_twelve_months():
    items = schedule("month", "monthly", Money.of("250.00"), date(2027, 1, 1))
    assert len(items) == 12 and set(amounts(items)) == {"250.00"} and instalment_count("month", "monthly") == 12


def test_a_trip_is_one_deduction_of_the_whole_premium():
    items = schedule("trip", "annual", Money.of("5550"), date(2027, 1, 1))
    assert len(items) == 1 and amounts(items) == ["5550.00"] and instalment_count("trip", "annual") == 1


def test_the_schedule_crosses_the_year_end():
    items = schedule("year", "quarterly", Money.of("1000"), date(2026, 11, 1))
    assert periods(items) == ["2026-11-01", "2027-02-01", "2027-05-01", "2027-08-01"]


def test_a_free_policy_has_no_deductions_and_zero_amount_instalments_are_dropped():
    assert schedule("year", "monthly", Money.of(0), date(2027, 1, 1)) == []
    tiny = schedule("year", "monthly", Money.of("0.05"), date(2027, 1, 1))
    assert amounts(tiny) == ["0.01"] * 5 and tiny[0].period == date(2027, 1, 1)


@pytest.mark.parametrize("kind,freq", [("year", "weekly"), ("week", "monthly"), ("month", "quarterly"), ("trip", "monthly")])
def test_a_frequency_that_does_not_suit_the_plan_period_is_refused(kind, freq):
    with pytest.raises(ValidationFailed):
        schedule(kind, freq, Money.of(100), date(2027, 1, 1))


def test_the_first_period_must_be_the_first_of_a_month():
    with pytest.raises(ValidationFailed):
        schedule("year", "monthly", Money.of(100), date(2027, 1, 15))


def test_the_consent_text_version_is_a_stable_non_empty_label():
    assert CONSENT_TEXT_VERSION and CONSENT_TEXT_VERSION.strip() == CONSENT_TEXT_VERSION


# ================================================================ payroll file format
def row(**over):
    base = dict(
        employee_no="E-1",
        employee_name="Amna Raza",
        department="Finance",
        policy_number="POL-1",
        product="Motor",
        plan="Comprehensive",
        period=date(2027, 1, 1),
        amount=Money.of("3400"),
        company="Alpha",
    )
    base.update(over)
    return ExportRow(**base)


def test_the_default_format_renders_a_header_and_one_line_per_deduction():
    fmt = PayrollFormat.from_config(DEFAULT_CONFIG)
    text = fmt.render([row(), row(employee_no="E-2", amount=Money.of("12.5"))]).decode()
    lines = text.splitlines()
    assert lines[0] == "Employee ID,Employee name,Policy number,Product,Period,Amount"
    assert lines[1] == "E-1,Amna Raza,POL-1,Motor,2027-01,3400.00" and lines[2].endswith(",12.50") and len(lines) == 3


def test_a_custom_format_chooses_columns_titles_delimiter_and_header():
    fmt = PayrollFormat.from_config(
        {"delimiter": ";", "header": False, "columns": [{"field": "employee_no"}, {"field": "amount", "title": "PKR"}]}
    )
    assert fmt.render([row()]).decode().splitlines() == ["E-1;3400.00"]
    with_header = PayrollFormat.from_config(
        {"delimiter": "|", "header": True, "columns": [{"field": "employee_no"}, {"field": "amount", "title": "PKR"}]}
    )
    assert with_header.render([row()]).decode().splitlines() == ["Employee ID|PKR", "E-1|3400.00"]


def test_cells_that_could_run_as_spreadsheet_formulas_are_neutralised():
    fmt = PayrollFormat.from_config(
        {"columns": [{"field": f} for f in ("employee_no", "employee_name", "policy_number", "product", "plan", "amount")]}
    )
    out = fmt.render(
        [row(employee_name='=HYPERLINK("http://evil")', product="+cmd|' /C calc'!A0", plan="@SUM(1)", policy_number="-2+3")]
    ).decode()
    for dangerous in ('"=HYPERLINK', ",=HYPERLINK", ",+cmd", ",@SUM", ",-2+3"):
        assert dangerous not in out
    assert "'=HYPERLINK" in out and "'+cmd" in out and "'@SUM" in out and "'-2+3" in out


@pytest.mark.parametrize(
    "raw,safe",
    [
        ("=1+1", "'=1+1"),
        ("+1", "'+1"),
        ("-1", "'-1"),
        ("@x", "'@x"),
        ("\tx", "'\tx"),
        ("\rx", "'\rx"),
        ("normal", "normal"),
        ("a=b", "a=b"),
        ("", ""),
        ("Rs-5", "Rs-5"),
    ],
)
def test_neutralise_only_touches_a_dangerous_first_character(raw, safe):
    assert neutralise(raw) == safe


def test_commas_quotes_and_line_breaks_in_names_stay_inside_their_cell():
    fmt = PayrollFormat.from_config(DEFAULT_CONFIG)
    out = fmt.render([row(employee_name='Raza, "Amna"\nSecond')]).decode()
    import csv
    import io

    parsed = list(csv.reader(io.StringIO(out)))
    assert len(parsed) == 2 and parsed[1][1] == 'Raza, "Amna"\nSecond'


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"columns": []},
        {"columns": [{"field": "amount"}]},
        {"columns": [{"field": "employee_no"}]},
        {"columns": [{"field": "employee_no"}, {"field": "amount"}, {"field": "amount"}]},
        {"columns": [{"field": "employee_no"}, {"field": "amount"}, {"field": "cnic"}]},
        {"columns": [{"field": "employee_no"}, {"field": "amount", "title": ""}]},
        {"columns": [{"field": "employee_no"}, {"field": "amount", "title": "x" * 41}]},
        {"columns": [{"field": "employee_no"}, {"field": "amount", "title": "bad\x00"}]},
        {"columns": [{"field": "employee_no"}, {"field": "amount", "extra": 1}]},
        {"columns": [{"field": "employee_no"}, {"field": "amount"}], "delimiter": "ab"},
        {"columns": [{"field": "employee_no"}, {"field": "amount"}], "delimiter": "\n"},
        {"columns": [{"field": "employee_no"}, {"field": "amount"}], "header": "yes"},
        {"columns": [{"field": "employee_no"}, {"field": "amount"}], "header": 1},
        {"columns": [{"field": "employee_no"}, {"field": "amount"}], "surprise": True},
        {"columns": "employee_no,amount"},
        {"columns": [["employee_no"], ["amount"]]},
        {
            "columns": [
                {"field": f}
                for f in ["employee_no", "employee_name", "department", "policy_number", "product", "plan", "period", "amount", "company"]
            ]
            + [{"field": "amount"}]
        },
    ],
)
def test_a_format_that_is_incomplete_or_unsafe_is_refused(config):
    with pytest.raises(ValidationFailed):
        PayrollFormat.from_config(config)


def test_the_format_can_never_include_medical_or_identity_fields():
    from app.domain.payroll import FIELDS

    assert not set(FIELDS) & {"cnic", "dependents", "members", "details", "claim", "diagnosis", "date_of_birth", "email"}


def test_amounts_use_two_decimals_and_no_thousands_separator():
    fmt = PayrollFormat.from_config(DEFAULT_CONFIG)
    assert fmt.render([row(amount=Money.of("1234567.8"))]).decode().splitlines()[1].endswith(",1234567.80")


def test_an_empty_export_is_just_the_header():
    assert PayrollFormat.from_config(DEFAULT_CONFIG).render([]).decode().splitlines() == [
        "Employee ID,Employee name,Policy number,Product,Period,Amount"
    ]


def test_the_total_of_a_set_of_rows_is_exact():
    rows = [row(amount=Money.of("0.10")), row(amount=Money.of("0.20")), row(amount=Money.of("0.30"))]
    assert PayrollFormat.total(rows) == Money.of(Decimal("0.60"))


# ================================================================ email templates
@pytest.mark.parametrize(
    "template,payload,expect",
    [
        ("application_info_requested", {"product": "Motor", "reason": "Send the book number"}, ["Motor", "Send the book number"]),
        ("application_approved", {"product": "Motor", "reason": None}, ["Motor", "approved", "policy number"]),
        ("application_rejected", {"product": "Motor", "reason": "Too old"}, ["Motor", "Too old", "not approved"]),
        (
            "policy_issued",
            {"product": "Motor", "policy_number": "POL-1", "start_date": "2027-01-01", "end_date": "2027-12-31"},
            ["POL-1", "2027-01-01", "2027-12-31"],
        ),
    ],
)
def test_the_week_4_emails_say_what_they_should_and_leak_nothing_else(template, payload, expect):
    from app.domain.email_templates import render

    subject, body = render(template, payload)
    assert subject and all(e in body for e in expect) and "cnic" not in body.lower()
