from __future__ import annotations

from decimal import Decimal

import pytest

from app.domain.errors import ValidationFailed
from app.domain.money import Money


def test_rounds_half_up_to_two_places():
    assert Money.of("10.005").amount == Decimal("10.01")
    assert Money.of("10.004").amount == Decimal("10.00")


def test_float_is_refused():
    with pytest.raises(ValidationFailed):
        Money(0.1)  # type: ignore[arg-type]


def test_negative_is_refused():
    with pytest.raises(ValidationFailed):
        Money.of("-1")
    with pytest.raises(ValidationFailed):
        Money.of("5") - Money.of("6")


def test_flat_discount_example_from_the_brief():
    assert Money.of(75000).apply_discount(15) == Money.of("63750.00")


@pytest.mark.parametrize("pct", [-1, 100.01, 101])
def test_discount_out_of_range(pct):
    with pytest.raises(ValidationFailed):
        Money.of(100).apply_discount(pct)


def test_discount_edges():
    assert Money.of(100).apply_discount(0) == Money.of(100)
    assert Money.of(100).apply_discount(100) == Money.of(0)


def test_percent_and_times():
    assert Money.of(3_200_000).percent("1.5") == Money.of(48000)
    assert Money.of("2400").times(3) == Money.of(7200)


@pytest.mark.parametrize("amount,parts", [("100", 3), ("0.01", 4), ("12345.67", 12), ("5", 1), ("9999999.99", 7)])
def test_split_adds_up_exactly(amount, parts):
    pieces = Money.of(amount).split(parts)
    assert len(pieces) == parts
    assert sum((p.amount for p in pieces), Decimal(0)) == Money.of(amount).amount
    assert max(p.amount for p in pieces) - min(p.amount for p in pieces) <= Decimal("0.01")


def test_split_rejects_zero_parts():
    with pytest.raises(ValidationFailed):
        Money.of(10).split(0)


def test_money_is_immutable_and_ordered():
    m = Money.of(10)
    with pytest.raises(Exception):
        m.amount = Decimal(5)  # type: ignore[misc]
    assert Money.of(5) < Money.of(6)


def test_str_format():
    assert str(Money.of(1234567.5)) == "Rs 1,234,567.50"
