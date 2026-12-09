"""IGI Securities account requests: the checks on the IBAN and the lists of allowed answers."""

from __future__ import annotations

import re

from app.domain.errors import ValidationFailed

EXPERIENCE = ("new", "some", "experienced")
RISK_COMFORT = ("cautious", "balanced", "growth")
OPEN_STATUSES = ("submitted", "in_progress", "opened")           # one open request per employment
_IBAN_RE = re.compile(r"^PK\d{2}[A-Z]{4}\d{16}$")


def normalise_iban(value: str) -> str:
    return re.sub(r"[\s-]", "", value or "").upper()


def _mod97(iban: str) -> int:
    rearranged = iban[4:] + iban[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97


def validate_iban(value: str) -> str:
    """A Pakistani IBAN: PK, two check digits, a four-letter bank code and 16 digits, with a valid check (ISO 13616)."""
    iban = normalise_iban(value)
    if not _IBAN_RE.match(iban) or _mod97(iban) != 1:
        raise ValidationFailed("Enter a valid Pakistani IBAN (24 characters, starting with PK)")
    return iban


def mask_iban(last4: str) -> str:
    return "PK" + "*" * 18 + last4
