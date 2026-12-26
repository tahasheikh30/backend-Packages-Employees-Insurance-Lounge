"""Small rules about people: ages and dependents (a spouse, children and up to two parents)."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.domain.errors import ValidationFailed

RELATIONS = ("spouse", "child", "parent")
MAX_DEPENDENTS = 8
MAX_PARENTS = 2
_FORMULA = ("=", "+", "-", "@")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._@-]{2,79}")


def is_email(value: str) -> bool:
    """Exactly one plausible address, so nothing extra can reach a mail header."""
    return len(value) <= 254 and _EMAIL.fullmatch(value) is not None


def clean_email(value: str) -> str:
    email = value.strip().lower()
    if not is_email(email):
        raise ValidationFailed("Email is not valid")
    return email


def clean_username(value: str) -> str:
    username = value.strip().lower()
    if not _USERNAME.fullmatch(username):
        raise ValidationFailed("Username must be 3 to 80 characters: letters, digits and . _ @ -")
    return username


def age_on(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def clean_name(value: Any, field: str = "full_name") -> str:
    name = str(value or "").strip()
    if not 2 <= len(name) <= 120 or any(ord(c) < 32 or ord(c) == 127 for c in name) or name.startswith(_FORMULA):
        raise ValidationFailed(f"{field} must be 2 to 120 characters without control characters or a leading = + - @")
    return name


def check_dependent(relation: str, dob: date, today: date) -> None:
    if relation not in RELATIONS:
        raise ValidationFailed("Relation must be spouse, child or parent")
    age = age_on(dob, today)
    if dob > today or age > 100:
        raise ValidationFailed("Date of birth is not plausible")
    if relation == "spouse" and age < 18:
        raise ValidationFailed("A spouse must be at least 18")
    if relation == "parent" and age < 18:
        raise ValidationFailed("A parent must be at least 18")
    if relation == "child" and age > 30:
        raise ValidationFailed("A child dependent must be 30 or younger")


def normalise_id_number(value: str) -> str:
    """CNIC or B-form: 13 digits."""
    if not re.fullmatch(r"[0-9 -]+", value or ""):
        raise ValidationFailed("ID number may contain only digits, spaces and dashes")
    digits = re.sub(r"\D", "", value)
    if len(digits) != 13:
        raise ValidationFailed("ID number must have 13 digits")
    return digits
