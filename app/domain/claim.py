"""Claims: the lifecycle, the rules for what may be claimed and when, the claim reference, and the checks on
uploaded documents. Pure: nothing here touches a database or a web framework."""

from __future__ import annotations

import hashlib
import re
import secrets
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import PurePath

from app.domain.errors import Conflict, ValidationFailed


class ClaimStatus(StrEnum):
    INTIMATED = "intimated"
    DOCUMENTS_REQUESTED = "documents_requested"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    SETTLED = "settled"
    CLOSED = "closed"


S = ClaimStatus

TRANSITIONS: dict[ClaimStatus, frozenset[ClaimStatus]] = {
    S.INTIMATED: frozenset({S.DOCUMENTS_REQUESTED, S.UNDER_REVIEW, S.REJECTED}),
    S.DOCUMENTS_REQUESTED: frozenset({S.UNDER_REVIEW, S.REJECTED, S.CLOSED}),
    S.UNDER_REVIEW: frozenset({S.DOCUMENTS_REQUESTED, S.APPROVED, S.REJECTED}),
    S.APPROVED: frozenset({S.SETTLED, S.CLOSED}),
    S.REJECTED: frozenset({S.CLOSED}),
    S.SETTLED: frozenset({S.CLOSED}),
    S.CLOSED: frozenset(),
}
OPEN = (S.INTIMATED, S.DOCUMENTS_REQUESTED, S.UNDER_REVIEW)           # still being worked: default queue; documents may be added
NOTE_REQUIRED = frozenset({S.DOCUMENTS_REQUESTED, S.REJECTED})        # the employee must be told what is needed, or why not
NOTE_MAX = 1000
DESCRIPTION_MAX = 2000


def ensure_claim_transition(current: str, target: ClaimStatus) -> None:
    try:
        cur = ClaimStatus(current)
    except ValueError as exc:
        raise Conflict(f"Unknown claim status {current!r}") from exc
    if target not in TRANSITIONS[cur]:
        raise Conflict(f"A claim that is {cur.value} cannot become {target.value}")


def require_note(target: ClaimStatus, note: str | None) -> str | None:
    text = (note or "").strip()
    if target in NOTE_REQUIRED and len(text) < 3:
        raise ValidationFailed(f"A note is required when a claim becomes {target.value}")
    if len(text) > NOTE_MAX:
        raise ValidationFailed(f"The note must be at most {NOTE_MAX} characters")
    return text or None


# ---------------------------------------------------------------- what can be claimed
_MOTOR = ("Accident damage", "Theft or snatching", "Total loss", "Fire or natural event")
_HEALTH = ("Cashless hospitalisation", "Reimbursement", "Day-care procedure")
CLAIM_TYPES: dict[str, tuple[str, ...]] = {
    "motor": _MOTOR,
    "bike": _MOTOR,
    "handset": ("Theft or burglary", "Screen damage"),
    "travel": ("Medical emergency abroad", "Lost baggage", "Lost passport", "Flight delay", "Trip cancellation"),
    "health-takaful": _HEALTH,
    "health-conventional": _HEALTH,
    "term-life": ("Death claim by nominee",),
}


def validate_claim_type(product_code: str, claim_type: str) -> str:
    allowed = CLAIM_TYPES.get(product_code, ())
    if claim_type not in allowed:
        raise ValidationFailed("That kind of claim is not available for this policy")
    return claim_type


def validate_incident_date(incident: date, today: date, start: date, end: date) -> date:
    if incident > today:
        raise ValidationFailed("The incident date cannot be in the future")
    if not start <= incident <= end:
        raise ValidationFailed("The incident date is outside the period this policy covers")
    return incident


def clean_description(text: str | None) -> str | None:
    value = (text or "").strip()
    if len(value) > DESCRIPTION_MAX:
        raise ValidationFailed(f"The description must be at most {DESCRIPTION_MAX} characters")
    if any(unicodedata.category(c) == "Cc" and c not in "\n\t" for c in value):
        raise ValidationFailed("The description contains characters that are not allowed")
    return value or None


# ---------------------------------------------------------------- the reference
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"        # no 0/O, 1/I/L: read out over the phone
REFERENCE_RE = re.compile(r"^CLM-\d{4}-[A-HJKMNP-Z2-9]{8}$")


def new_reference(year: int, pick: Callable[[str], str] = secrets.choice) -> str:
    """CLM-2026-K7Q2M9XA. Random, so a reference reveals nothing about how many claims exist."""
    return f"CLM-{year}-" + "".join(pick(_ALPHABET) for _ in range(8))


# ---------------------------------------------------------------- documents
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_DOCUMENTS_PER_CLAIM = 10
_SIGNATURES = ((b"%PDF-", "application/pdf", ".pdf"), (b"\xff\xd8\xff", "image/jpeg", ".jpg"), (b"\x89PNG\r\n\x1a\n", "image/png", ".png"))
_DECLARED_ALIASES = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}
# A PDF that runs code or opens other files has no place in a claim file.
_ACTIVE_PDF = re.compile(rb"/(JavaScript|JS|Launch|OpenAction|EmbeddedFile|RichMedia)(?![A-Za-z0-9])")


@dataclass(frozen=True)
class DocumentInfo:
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str


def safe_filename(name: str | None, extension: str) -> str:
    """The name we store and show: no path, no odd characters, the extension of what the bytes really are."""
    base = PurePath((name or "").replace("\\", "/")).name
    stem = PurePath(base).stem
    stem = re.sub(r"[^\w .()-]", "", stem, flags=re.ASCII).strip(" .-")[:100] or "document"
    return stem + extension


def inspect_document(
    filename: str | None, declared_type: str | None, content: bytes, *,
    allowed: tuple[str, ...] | None = None, what: str = "PDF, JPEG or PNG files",
) -> DocumentInfo:
    """Accept PDF, JPEG or PNG only, decided by the bytes themselves (the file name and the declared type are
    only checked for agreement), at most 10 MB, and no PDF with scripts or launch actions."""
    if not content:
        raise ValidationFailed("The file is empty")
    if len(content) > MAX_DOCUMENT_BYTES:
        raise ValidationFailed("The file is larger than 10 MB")
    found = next(((mime, ext) for magic, mime, ext in _SIGNATURES if content.startswith(magic)), None)
    if found is None or (allowed is not None and found[0] not in allowed):
        raise ValidationFailed(f"Only {what} can be uploaded")
    mime, ext = found
    declared = (declared_type or "").split(";")[0].strip().lower()
    declared = _DECLARED_ALIASES.get(declared, declared)
    if declared != mime:
        raise ValidationFailed("The file does not match its declared type")
    if mime == "application/pdf" and _ACTIVE_PDF.search(content):
        raise ValidationFailed("PDF files with scripts or launch actions are not accepted")
    return DocumentInfo(safe_filename(filename, ext), mime, len(content), hashlib.sha256(content).hexdigest())
