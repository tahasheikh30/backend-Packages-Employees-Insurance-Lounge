"""Claims: the lifecycle, the rules for what may be claimed and when, the claim reference, and the checks on
uploaded documents. Pure: nothing here touches a database or a web framework."""

from __future__ import annotations

import hashlib
import re
import secrets
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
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
@dataclass(frozen=True)
class Detail:
    """A fact the claim type asks for. Free text typed by the employee: kept with the claim, never put in an email."""
    key: str
    label: str
    required: bool = True
    pattern: str | None = None


@dataclass(frozen=True)
class Slot:
    """One line of a claim type's document checklist."""
    kind: str
    label: str
    required: bool = True


@dataclass(frozen=True)
class ClaimKind:
    details: tuple[Detail, ...] = ()
    documents: tuple[Slot, ...] = ()
    amount_required: bool = True      # a death claim is for the sum assured, so the amount is not asked
    by_staff: bool = False            # only the claims team can register it (the employee it is about cannot)


HOSPITAL = Detail("hospital", "Hospital or clinic")
POLICE_REPORT = Detail("police_report_no", "Police report (FIR) number")
_MAYBE_FIR = replace(POLICE_REPORT, required=False)
_FIR = Slot("fir_copy", "Copy of the police report (FIR)")
_DAMAGE = Slot("damage_photos", "Photos of the damage")
_REGISTRATION = Slot("registration_copy", "Vehicle registration copy")
_LICENCE = Slot("driving_licence", "Driver's licence")
_INVOICE = Slot("purchase_invoice", "Purchase invoice")
_PASSPORT = Slot("passport_copy", "Passport copy")
_BILLS = Slot("hospital_bills", "Hospital bills")

_MOTOR: dict[str, ClaimKind] = {
    "Accident damage": ClaimKind((_MAYBE_FIR,), (_LICENCE, _REGISTRATION, _DAMAGE, Slot("repair_estimate", "Repair estimate"),
                                                 replace(_FIR, required=False))),
    "Theft or snatching": ClaimKind((POLICE_REPORT,), (_FIR, _REGISTRATION)),
    "Total loss": ClaimKind((_MAYBE_FIR,), (_REGISTRATION, _DAMAGE, _LICENCE)),
    "Fire or natural event": ClaimKind((), (_REGISTRATION, _DAMAGE, Slot("fire_brigade_report", "Fire brigade report", False))),
}
_HEALTH: dict[str, ClaimKind] = {
    "Cashless hospitalisation": ClaimKind((HOSPITAL,), (Slot("doctor_advice", "Doctor's advice for admission"),)),
    "Reimbursement": ClaimKind((HOSPITAL,), (Slot("discharge_summary", "Discharge summary"), _BILLS,
                                             Slot("lab_reports", "Lab reports", False), Slot("prescriptions", "Prescriptions", False))),
    "Day-care procedure": ClaimKind((HOSPITAL,), (Slot("doctor_advice", "Doctor's advice for the procedure"), _BILLS)),
}
CLAIM_KINDS: dict[str, dict[str, ClaimKind]] = {
    "motor": _MOTOR,
    "bike": _MOTOR,
    "handset": {"Theft or burglary": ClaimKind((POLICE_REPORT,), (_FIR, _INVOICE)),
                "Screen damage": ClaimKind((), (_DAMAGE, _INVOICE))},
    "travel": {
        "Medical emergency abroad": ClaimKind((HOSPITAL,), (Slot("medical_report", "Medical report"), _BILLS, _PASSPORT)),
        "Lost baggage": ClaimKind((), (Slot("airline_report", "Airline loss report (PIR)"), Slot("baggage_list", "List of lost items"),
                                       Slot("boarding_pass", "Boarding pass"))),
        "Lost passport": ClaimKind((POLICE_REPORT,), (_FIR, replace(_PASSPORT, required=False))),
        "Flight delay": ClaimKind((), (Slot("delay_certificate", "Airline delay certificate"), Slot("boarding_pass", "Boarding pass"))),
        "Trip cancellation": ClaimKind((), (Slot("cancellation_proof", "Proof of the reason for cancelling"), Slot("tickets", "Tickets"))),
    },
    "health-takaful": _HEALTH,
    "health-conventional": _HEALTH,
    "term-life": {
        "Death claim by nominee": ClaimKind(
            (Detail("claimant_name", "Name of the person claiming"), Detail("claimant_relation", "Relationship to the insured"),
             Detail("claimant_mobile", "Claimant's mobile number", pattern=r"^[0-9+ -]{7,20}$")),
            (Slot("death_certificate", "Death certificate"), Slot("claimant_cnic", "Claimant's CNIC copy"),
             Slot("medical_report", "Medical or hospital report", False), replace(_FIR, required=False)),
            amount_required=False, by_staff=True),
    },
}
# The names an employee may choose from, by product. A claim only the claims team registers is left out.
CLAIM_TYPES: dict[str, tuple[str, ...]] = {
    code: tuple(n for n, k in kinds.items() if not k.by_staff) for code, kinds in CLAIM_KINDS.items()}
AMOUNT_MAX = Decimal("1000000000")


def claim_kind(product_code: str, claim_type: str) -> ClaimKind:
    kind = CLAIM_KINDS.get(product_code, {}).get(claim_type)
    if kind is None:
        raise ValidationFailed("That kind of claim is not available for this policy")
    return kind


def claim_forms(product_code: str) -> dict[str, dict[str, object]]:
    """What the employee's claim form asks for, by claim type: the amount, the facts and the documents to bring."""
    return {
        name: {
            "amount_required": k.amount_required,
            "details": [{"key": d.key, "label": d.label, "required": d.required} for d in k.details],
            "documents": [{"kind": s.kind, "label": s.label, "required": s.required} for s in k.documents],
        }
        for name, k in CLAIM_KINDS.get(product_code, {}).items() if not k.by_staff
    }


def staff_claim_type(product_code: str) -> str | None:
    """The kind of claim only the claims team registers for this product (a death claim), if it has one."""
    return next((name for name, k in CLAIM_KINDS.get(product_code, {}).items() if k.by_staff), None)


def validate_claim_type(product_code: str, claim_type: str) -> str:
    if claim_type not in CLAIM_TYPES.get(product_code, ()):
        raise ValidationFailed("That kind of claim is not available for this policy")
    return claim_type


def clean_amount(value: Decimal | None, what: str, *, required: bool) -> Decimal | None:
    if value is None:
        if required:
            raise ValidationFailed(f"{what} is required")
        return None
    if not value.is_finite() or value <= 0 or value > AMOUNT_MAX or value != value.quantize(Decimal("0.01")):
        raise ValidationFailed(f"{what} must be an amount above zero, with at most two decimals")
    return value


def clean_details(kind: ClaimKind, details: Mapping[str, str]) -> dict[str, str]:
    """Only the facts this claim type asks for, trimmed; a missing required one or an unknown one is refused."""
    unknown = set(details) - {d.key for d in kind.details}
    if unknown:
        raise ValidationFailed(f"This kind of claim does not ask for: {', '.join(sorted(unknown))}")
    out: dict[str, str] = {}
    for d in kind.details:
        text = (details.get(d.key) or "").strip()
        if not text:
            if d.required:
                raise ValidationFailed(f"{d.label} is required")
            continue
        if len(text) > 120 or any(unicodedata.category(c) == "Cc" for c in text) or (d.pattern and not re.match(d.pattern, text)):
            raise ValidationFailed(f"{d.label} is not valid")
        out[d.key] = text
    return out


def checklist(kind: ClaimKind, received: Iterable[str]) -> list[dict[str, object]]:
    got = set(received)
    return [{"kind": s.kind, "label": s.label, "required": s.required, "received": s.kind in got} for s in kind.documents]


def missing_documents(kind: ClaimKind, received: Iterable[str]) -> list[str]:
    got = set(received)
    return [s.label for s in kind.documents if s.required and s.kind not in got]


def document_kind(kind: ClaimKind, value: str | None) -> str:
    """Which line of the checklist an upload answers; anything else is 'other'."""
    chosen = (value or "other").strip()
    if chosen != "other" and chosen not in {s.kind for s in kind.documents}:
        raise ValidationFailed("That document is not on this claim's checklist")
    return chosen


def settlement_amount(target: ClaimStatus, amount: Decimal | None, claimed: Decimal | None, approved: Decimal | None) -> Decimal | None:
    """What the claims team approves (never more than was claimed) and what is finally paid (never more than approved).
    Paying the approved amount is the default at settlement."""
    if target is S.APPROVED:
        value = clean_amount(amount, "The approved amount", required=True)
        if value is not None and claimed is not None and value > claimed:
            raise ValidationFailed("The approved amount cannot be more than the amount claimed")
        return value
    if target is S.SETTLED:
        if amount is None:
            return approved
        value = clean_amount(amount, "The settled amount", required=True)
        if value is not None and approved is not None and value > approved:
            raise ValidationFailed("The settled amount cannot be more than the approved amount")
        return value
    if amount is not None:
        raise ValidationFailed("An amount is only given when a claim is approved or settled")
    return None


def turnaround_days(reported: datetime, ended: datetime | None) -> int | None:
    """Whole days from the claim being reported to its decision (or settlement); None while it is still open."""
    return None if ended is None else (ended.date() - reported.date()).days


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
