"""Taxes and fees added on top of the premium: sales tax, federal insurance duty, stamp duty, a policy fee.

An underwriter lists them in the plan's terms as {"label": ..., "percent": "16"} (a share of the premium after the employee
discount) or {"label": ..., "amount": "50"} (a fixed amount). A plan with none charges none, so nothing changes until the
real rates are entered."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.domain.errors import ValidationFailed
from app.domain.money import Money
from app.domain.pricing.model import _decimal

MAX_CHARGES = 6


@dataclass(frozen=True)
class Charge:
    label: str
    percent: Decimal | None = None
    amount: Decimal | None = None

    def on(self, premium: Money) -> Money:
        return premium.percent(self.percent) if self.percent is not None else Money(self.amount or Decimal(0))


def check_charges(terms: Mapping[str, Any]) -> None:
    raw = terms.get("charges", [])
    if not isinstance(raw, list) or len(raw) > MAX_CHARGES:
        raise ValidationFailed(f"charges must be a list of up to {MAX_CHARGES} taxes or fees")
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"label", "percent", "amount"}:
            raise ValidationFailed("Each charge has a label and either a percent or an amount")
        label = item.get("label")
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 60:
            raise ValidationFailed("Each charge needs a short label")
        if ("percent" in item) == ("amount" in item):
            raise ValidationFailed(f"{label}: give either a percent or an amount, not both")
        if "percent" in item:
            _decimal(item["percent"], f"{label} percent", lo=Decimal(0), hi=Decimal(100))
        else:
            _decimal(item["amount"], f"{label} amount", lo=Decimal(0), hi=Decimal(1_000_000))


def charges_from(terms: Mapping[str, Any]) -> list[Charge]:
    out = []
    for item in terms.get("charges", []):
        pct = Decimal(str(item["percent"])) if "percent" in item else None
        amt = Decimal(str(item["amount"])) if "amount" in item else None
        out.append(Charge(item["label"].strip(), pct, amt))
    return out


def apply_charges(premium: Money, charges: Sequence[Charge]) -> list[tuple[str, Money]]:
    """Each charge worked out on the premium after discount, in the order the underwriter listed them."""
    return [(c.label, c.on(premium)) for c in charges]
