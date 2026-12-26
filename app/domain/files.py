"""Rules shared by every file that comes in or goes out."""
from __future__ import annotations

from app.domain.errors import ValidationFailed

MAX_FILE_BYTES = 10 * 1024 * 1024
# A cell that starts with one of these is run as a formula by Excel.
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def check_size(content: bytes, what: str = "The file") -> None:
    if len(content) > MAX_FILE_BYTES:
        raise ValidationFailed(f"{what} is larger than 10 MB")
