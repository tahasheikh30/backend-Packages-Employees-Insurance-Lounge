"""IGI Securities account requests: three pictures (CNIC front, CNIC back, cheque leaf) and the rules about them."""

from __future__ import annotations

from collections.abc import Mapping

from app.domain.claim import DocumentInfo, inspect_document
from app.domain.errors import ValidationFailed

KINDS = ("cnic_front", "cnic_back", "cheque_leaf")
LABELS = {"cnic_front": "CNIC front", "cnic_back": "CNIC back", "cheque_leaf": "Cheque leaf"}
OPEN_STATUSES = ("submitted", "in_progress", "opened")           # one open request per employment
PICTURE_TYPES = ("image/jpeg", "image/png")


def inspect_picture(filename: str | None, declared_type: str | None, content: bytes) -> DocumentInfo:
    """A JPEG or PNG decided by its bytes, at most 10 MB. A PDF is not a picture here."""
    return inspect_document(filename, declared_type, content, allowed=PICTURE_TYPES, what="JPEG or PNG pictures")


def ensure_distinct(hashes: Mapping[str, str]) -> None:
    """Front, back and cheque are three different pictures: one file used twice is a mistake, not an answer."""
    if len(set(hashes.values())) != len(hashes):
        raise ValidationFailed("The CNIC front, the CNIC back and the cheque leaf must be three different pictures")
