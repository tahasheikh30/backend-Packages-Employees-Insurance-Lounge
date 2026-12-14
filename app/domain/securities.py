"""IGI Securities account requests: three pictures (CNIC front, CNIC back, cheque leaf) and the rules about them."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from app.domain.claim import DocumentInfo, inspect_document
from app.domain.errors import Conflict, ValidationFailed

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


class SecuritiesStatus(StrEnum):
    SUBMITTED = "submitted"
    IN_PROGRESS = "in_progress"
    OPENED = "opened"
    REJECTED = "rejected"


_S = SecuritiesStatus
TRANSITIONS: dict[SecuritiesStatus, frozenset[SecuritiesStatus]] = {
    _S.SUBMITTED: frozenset({_S.IN_PROGRESS, _S.REJECTED}),
    _S.IN_PROGRESS: frozenset({_S.OPENED, _S.REJECTED}),
    _S.OPENED: frozenset(),
    _S.REJECTED: frozenset(),            # a rejected employee makes a new request instead
}
NOTE_MAX = 1000


def ensure_securities_transition(current: str, target: SecuritiesStatus) -> None:
    try:
        cur = SecuritiesStatus(current)
    except ValueError as exc:
        raise Conflict(f"Unknown request status {current!r}") from exc
    if target not in TRANSITIONS[cur]:
        raise Conflict(f"A request that is {cur.value} cannot become {target.value}")


def require_securities_note(target: SecuritiesStatus, note: str | None) -> str | None:
    """A rejection must say why, because the employee reads it; any note is bounded."""
    text = (note or "").strip()
    if target is SecuritiesStatus.REJECTED and len(text) < 3:
        raise ValidationFailed("A reason is required when a request is not accepted")
    if len(text) > NOTE_MAX:
        raise ValidationFailed(f"The note must be at most {NOTE_MAX} characters")
    return text or None
