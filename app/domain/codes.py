"""The short codes staff give products, plans, categories and icons."""
from __future__ import annotations

import re

from app.domain.errors import ValidationFailed


def clean_code(raw: str, what: str, *, longest: int = 40) -> str:
    code = raw.strip().lower()
    if not 2 <= len(code) <= longest or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", code):
        raise ValidationFailed(f"{what} code must be 2 to {longest} characters: lowercase letters, digits and -")
    return code
