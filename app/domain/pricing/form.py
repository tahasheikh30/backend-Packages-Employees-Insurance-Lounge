"""Questions an underwriter adds to one plan, beyond the ones that price it: "Hospital you prefer", "Date of the last service".

A plan's terms hold `form`, an ordered list of {key, label, type, required, options?, help?}. The employee's answers are checked
against it when the request is made and stored with their labels, so the review page and the PDF still read right after the
plan is edited. Answers are for underwriting: they go in the PDF, never in the email body."""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domain.errors import ValidationFailed

MAX_FIELDS = 20
MAX_OPTIONS = 12
TYPES = ("text", "long_text", "number", "date", "choice", "yes_no")
_TEXT_LIMIT = {"text": 120, "long_text": 500}
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_NUMBER_LIMIT = Decimal(1_000_000_000_000)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean(value: Any, what: str, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str):
        raise ValidationFailed(f"{what} must be text")
    text = value.strip()
    if (required and not text) or len(text) > limit or _CONTROL.search(text):
        raise ValidationFailed(f"{what} must be {'1 to ' if required else 'up to '}{limit} characters")
    return text


def check_form(terms: Mapping[str, Any]) -> None:
    """Called when an underwriter saves a plan, so a bad question can never be stored."""
    fields = terms.get("form", [])
    if not isinstance(fields, list) or len(fields) > MAX_FIELDS:
        raise ValidationFailed(f"form must be a list of up to {MAX_FIELDS} questions")
    seen: set[str] = set()
    for f in fields:
        if not isinstance(f, dict) or set(f) - {"key", "label", "type", "required", "options", "help"}:
            raise ValidationFailed("Each question has a key, label, type, and optionally required, options and help")
        key = f.get("key")
        if not isinstance(key, str) or not _KEY.match(key) or key in seen:
            raise ValidationFailed("Each question needs its own short key of lowercase letters, digits and underscores")
        seen.add(key)
        _check_field(f)


def _check_field(f: Mapping[str, Any]) -> None:
    _clean(f.get("label"), "A question's label", 80)
    if f.get("type") not in TYPES:
        raise ValidationFailed(f"A question's type must be one of: {', '.join(TYPES)}")
    if not isinstance(f.get("required", False), bool):
        raise ValidationFailed("required must be true or false")
    if "help" in f:
        _clean(f["help"], "A question's help text", 200, required=False)
    options = f.get("options")
    if f["type"] == "choice":
        if not isinstance(options, list) or not 2 <= len(options) <= MAX_OPTIONS:
            raise ValidationFailed(f"A dropdown needs between 2 and {MAX_OPTIONS} choices")
        cleaned = [_clean(o, "A choice", 40) for o in options]
        if len(set(cleaned)) != len(cleaned):
            raise ValidationFailed("The choices of a dropdown must all differ")
    elif options is not None:
        raise ValidationFailed("Only a dropdown has choices")


def describe(terms: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the employee's form shows."""
    return [{"key": f["key"], "label": f["label"].strip(), "type": f["type"], "required": bool(f.get("required", False)),
             "options": [o.strip() for o in f.get("options", [])], "help": (f.get("help") or "").strip()}
            for f in terms.get("form", [])]


def normalise_answers(terms: Mapping[str, Any], answers: Mapping[str, Any]) -> list[dict[str, str]]:
    """Check the answers against the plan's questions and return them as [{label, value}] in the plan's order, as text.
    An answer to a question the plan does not ask, or a missing required one, is refused."""
    fields = terms.get("form", [])
    unknown = set(answers) - {f["key"] for f in fields}
    if unknown:
        raise ValidationFailed(f"This plan does not ask: {', '.join(sorted(unknown))}")
    out: list[dict[str, str]] = []
    for f in fields:
        raw = answers.get(f["key"])
        label = f["label"].strip()
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if f.get("required"):
                raise ValidationFailed(f"{label} is required")
            continue
        out.append({"label": label, "value": _value(f, label, raw)})
    return out


def _value(f: Mapping[str, Any], label: str, raw: Any) -> str:
    kind = f["type"]
    if kind in _TEXT_LIMIT:
        return _clean(raw, label, _TEXT_LIMIT[kind])
    if kind == "yes_no":
        if not isinstance(raw, bool):
            raise ValidationFailed(f"{label} must be yes or no")
        return "Yes" if raw else "No"
    if kind == "choice":
        if raw not in [o.strip() for o in f["options"]]:
            raise ValidationFailed(f"{label}: choose one of the listed answers")
        return str(raw)
    if kind == "date":
        try:
            return date.fromisoformat(str(raw)).isoformat()
        except ValueError:
            raise ValidationFailed(f"{label} must be a date") from None
    return _number(label, raw)


def _number(label: str, raw: Any) -> str:
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        raise ValidationFailed(f"{label} must be a number")
    try:
        number = Decimal(str(raw).strip())
    except InvalidOperation:
        raise ValidationFailed(f"{label} must be a number") from None
    if not number.is_finite() or abs(number) > _NUMBER_LIMIT:
        raise ValidationFailed(f"{label} must be a reasonable number")
    return f"{number.normalize():f}"
