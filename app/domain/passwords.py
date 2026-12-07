"""Password rules and temporary password generation."""
from __future__ import annotations

import secrets

from app.domain.errors import ValidationFailed

MIN_LENGTH = 10
MAX_BYTES = 72          # bcrypt silently ignores anything longer, so refuse it instead
_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no look-alike characters


def validate_new_password(new: str, *, username: str = "", old: str | None = None) -> None:
    if len(new) < MIN_LENGTH:
        raise ValidationFailed(f"Password must be at least {MIN_LENGTH} characters")
    if len(new.encode("utf-8")) > MAX_BYTES:
        raise ValidationFailed("Password is too long")
    if any(ord(c) < 32 or ord(c) == 127 for c in new):
        raise ValidationFailed("Password contains invalid characters")
    if not any(c.isalpha() for c in new) or not any(c.isdigit() for c in new):
        raise ValidationFailed("Password must contain at least one letter and one digit")
    if len(username) >= 4 and username.lower() in new.lower():
        raise ValidationFailed("Password must not contain your username")
    if old is not None and new == old:
        raise ValidationFailed("New password must be different from the current one")


def generate_temporary_password(length: int = 12) -> str:
    while True:
        pw = "".join(secrets.choice(_ALPHABET) for _ in range(length))
        if any(c.isdigit() for c in pw) and any(c.islower() for c in pw) and any(c.isupper() for c in pw):
            return pw
