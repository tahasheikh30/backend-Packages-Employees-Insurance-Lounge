"""Money value object. Decimal only, never float; PKR rounded half-up to 2 places."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.domain.errors import ValidationFailed

_TWO = Decimal("0.01")


def _q(value: Decimal) -> Decimal:
    return value.quantize(_TWO, rounding=ROUND_HALF_UP)


@dataclass(frozen=True, order=True)
class Money:
    amount: Decimal

    def __post_init__(self) -> None:
        if isinstance(self.amount, float):
            raise ValidationFailed("Money cannot be built from a float")
        amt = _q(Decimal(self.amount))
        if amt < 0:
            raise ValidationFailed("Money cannot be negative")
        object.__setattr__(self, "amount", amt)

    @classmethod
    def of(cls, value: str | int | Decimal) -> Money:
        return cls(Decimal(value))

    def __add__(self, other: Money) -> Money:
        return Money(self.amount + other.amount)

    def __sub__(self, other: Money) -> Money:
        return Money(self.amount - other.amount)

    def percent(self, pct: Decimal | int | str) -> Money:
        return Money(self.amount * Decimal(pct) / Decimal(100))

    def apply_discount(self, pct: Decimal | int | str) -> Money:
        d = Decimal(pct)
        if not (Decimal(0) <= d <= Decimal(100)):
            raise ValidationFailed("Discount must be between 0 and 100 percent")
        return Money(self.amount * (Decimal(100) - d) / Decimal(100))

    def split(self, parts: int) -> list[Money]:
        """Split into `parts` instalments that add up exactly; the first ones absorb the cents."""
        if parts < 1:
            raise ValidationFailed("Instalments must be at least 1")
        cents = int((self.amount * 100).to_integral_value())
        base, extra = divmod(cents, parts)
        return [Money(Decimal(base + (1 if i < extra else 0)) / 100) for i in range(parts)]

    def __str__(self) -> str:
        return f"Rs {self.amount:,.2f}"


def money_text(value: Money | Decimal | int | str) -> str:
    """An amount as the API sends it: "1250.00"."""
    return f"{value.amount if isinstance(value, Money) else Decimal(value):.2f}"
