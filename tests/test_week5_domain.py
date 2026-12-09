"""Week 5 rules that need no database: the claim lifecycle, claim types and dates, the reference,
document inspection and IBAN checks."""
from __future__ import annotations

import hashlib
from datetime import date

import pytest

from app.domain.claim import (
    CLAIM_TYPES,
    MAX_DOCUMENT_BYTES,
    NOTE_REQUIRED,
    REFERENCE_RE,
    TRANSITIONS,
    ClaimStatus,
    clean_description,
    ensure_claim_transition,
    inspect_document,
    new_reference,
    require_note,
    safe_filename,
    validate_claim_type,
    validate_incident_date,
)
from app.domain.errors import Conflict, ValidationFailed
from app.domain.securities import mask_iban, normalise_iban, validate_iban

PDF = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 20
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
GOOD_IBAN = "PK36SCBL0000001123456702"


# ================================================================ lifecycle
def test_every_status_has_a_row_and_closed_is_the_only_dead_end():
    assert set(TRANSITIONS) == set(ClaimStatus)
    assert [s for s, nxt in TRANSITIONS.items() if not nxt] == [ClaimStatus.CLOSED]


@pytest.mark.parametrize("src,dst", [(s, d) for s, nxt in TRANSITIONS.items() for d in nxt])
def test_every_listed_move_is_allowed(src, dst):
    ensure_claim_transition(src.value, dst)


@pytest.mark.parametrize("src,dst", [(s, d) for s in ClaimStatus for d in ClaimStatus if d not in TRANSITIONS[s]])
def test_every_other_move_is_a_conflict(src, dst):
    with pytest.raises(Conflict):
        ensure_claim_transition(src.value, dst)


def test_a_claim_cannot_go_back_to_intimated_or_skip_review():
    for src in ClaimStatus:
        with pytest.raises(Conflict):
            ensure_claim_transition(src.value, ClaimStatus.INTIMATED)
    with pytest.raises(Conflict):
        ensure_claim_transition("intimated", ClaimStatus.APPROVED)
    with pytest.raises(Conflict):
        ensure_claim_transition("intimated", ClaimStatus.SETTLED)


def test_an_unknown_status_is_a_conflict_not_a_crash():
    with pytest.raises(Conflict):
        ensure_claim_transition("bogus", ClaimStatus.CLOSED)


def test_notes_are_required_when_the_employee_must_be_told_something():
    assert {ClaimStatus.DOCUMENTS_REQUESTED, ClaimStatus.REJECTED} == NOTE_REQUIRED
    for target in NOTE_REQUIRED:
        for bad in (None, "", "  ", "ab"):
            with pytest.raises(ValidationFailed):
                require_note(target, bad)
    assert require_note(ClaimStatus.REJECTED, "  Not covered  ") == "Not covered"
    assert require_note(ClaimStatus.APPROVED, None) is None and require_note(ClaimStatus.APPROVED, " ok ") == "ok"
    with pytest.raises(ValidationFailed):
        require_note(ClaimStatus.APPROVED, "x" * 1001)


# ================================================================ what can be claimed
def test_each_product_has_its_own_claim_types():
    assert "Screen damage" in CLAIM_TYPES["handset"] and CLAIM_TYPES["motor"] == CLAIM_TYPES["bike"] and "Total loss" in CLAIM_TYPES["motor"]
    assert validate_claim_type("handset", "Screen damage") == "Screen damage"
    assert validate_claim_type("term-life", "Death claim by nominee")
    for product, kind in (("handset", "Total loss"), ("motor", "Screen damage"), ("nope", "Fire or natural event"), ("motor", ""), ("motor", "accident damage")):
        with pytest.raises(ValidationFailed):
            validate_claim_type(product, kind)


def test_the_incident_must_be_today_or_earlier_and_inside_the_cover():
    start, end, today = date(2026, 1, 1), date(2026, 12, 31), date(2026, 6, 15)
    assert validate_incident_date(today, today, start, end) == today
    assert validate_incident_date(start, today, start, end) == start
    for bad in (date(2026, 6, 16), date(2025, 12, 31), date(2027, 1, 1)):
        with pytest.raises(ValidationFailed):
            validate_incident_date(bad, today, start, end)
    with pytest.raises(ValidationFailed):                  # the cover has already ended
        validate_incident_date(date(2026, 7, 1), date(2026, 7, 2), date(2025, 1, 1), date(2025, 12, 31))


def test_descriptions_are_trimmed_bounded_and_free_of_control_characters():
    assert clean_description("  Rear-ended on Mall Road  ") == "Rear-ended on Mall Road"
    assert clean_description(None) is None and clean_description("   ") is None
    assert clean_description("line one\nline two") == "line one\nline two"
    for bad in ("x" * 2001, "bell\x07", "nul\x00byte"):
        with pytest.raises(ValidationFailed):
            clean_description(bad)


# ================================================================ the reference
def test_references_have_the_agreed_shape_and_are_not_guessable_in_order():
    refs = {new_reference(2026) for _ in range(200)}
    assert len(refs) == 200 and all(REFERENCE_RE.match(r) for r in refs)
    assert all(not set("01OIL") & set(r[9:]) for r in refs)


def test_a_reference_can_be_made_from_a_fixed_picker_for_testing():
    assert new_reference(2031, lambda alphabet: alphabet[0]) == "CLM-2031-AAAAAAAA"


# ================================================================ documents
def test_a_real_pdf_jpeg_and_png_are_accepted_by_their_bytes():
    pdf = inspect_document("Bill.pdf", "application/pdf", PDF)
    assert (pdf.filename, pdf.mime_type, pdf.size_bytes, pdf.sha256) == ("Bill.pdf", "application/pdf", len(PDF), hashlib.sha256(PDF).hexdigest())
    assert inspect_document("p.jpeg", "image/jpeg", JPEG).filename == "p.jpg"           # the extension follows the real type
    assert inspect_document("s.PNG", "image/png; charset=binary", PNG).mime_type == "image/png"
    assert inspect_document("p.jpg", "image/jpg", JPEG).mime_type == "image/jpeg"


@pytest.mark.parametrize("content,declared", [
    (b"", "application/pdf"), (b"MZ\x90\x00 an executable", "application/pdf"), (b"<html><script>x</script></html>", "text/html"),
    (b"PK\x03\x04 a zip", "application/zip"), (b"GIF89a....", "image/gif"), (b"hello", "text/plain"),
    (PDF, "image/png"), (PNG, "application/pdf"), (JPEG, "application/octet-stream"), (PDF, None), (PDF, ""),
])
def test_anything_else_or_a_mismatched_type_is_refused(content, declared):
    with pytest.raises(ValidationFailed):
        inspect_document("x.pdf", declared, content)


def test_the_size_limit_is_ten_megabytes_exactly():
    ok = PDF + b"0" * (MAX_DOCUMENT_BYTES - len(PDF))
    assert inspect_document("big.pdf", "application/pdf", ok).size_bytes == MAX_DOCUMENT_BYTES
    with pytest.raises(ValidationFailed):
        inspect_document("big.pdf", "application/pdf", ok + b"0")


@pytest.mark.parametrize("active", [b"/JavaScript", b"/JS ", b"/Launch", b"/OpenAction", b"/EmbeddedFile", b"/RichMedia"])
def test_a_pdf_with_active_content_is_refused(active):
    with pytest.raises(ValidationFailed):
        inspect_document("x.pdf", "application/pdf", PDF + b"\n<< " + active + b" >>")


def test_a_pdf_that_only_mentions_similar_words_is_fine():
    assert inspect_document("x.pdf", "application/pdf", PDF + b"\n/JSON /Launcher /JavaScripture")


@pytest.mark.parametrize("name,expected", [
    ("../../etc/passwd", "passwd.pdf"), ("C:\\Users\\a\\bill.pdf", "bill.pdf"), ("bill<script>.pdf", "billscript.pdf"),
    ("", "document.pdf"), (None, "document.pdf"), ("...", "document.pdf"), ("a" * 300 + ".pdf", "a" * 100 + ".pdf"),
    ("rep\x00ort.pdf", "report.pdf"), ("Medical Report (final).pdf", "Medical Report (final).pdf"),
])
def test_file_names_are_cleaned_before_they_are_stored(name, expected):
    assert safe_filename(name, ".pdf") == expected


# ================================================================ IBAN
def test_a_valid_iban_is_accepted_in_any_spacing_and_case():
    assert validate_iban(GOOD_IBAN) == GOOD_IBAN
    assert validate_iban("pk36 scbl 0000 0011 2345 6702") == GOOD_IBAN
    assert normalise_iban(" pk36-scbl ") == "PK36SCBL"


@pytest.mark.parametrize("bad", [
    "", "PK36SCBL000000112345670", "PK36SCBL00000011234567022", "PK37SCBL0000001123456702", "GB82WEST12345698765432",
    "PK36SCBL000000112345670X", "PK36 SCB1 0000 0011 2345 6702", "36SCBL0000001123456702", "PK3SSCBL0000001123456702",
])
def test_a_malformed_or_miscalculated_iban_is_refused(bad):
    with pytest.raises(ValidationFailed):
        validate_iban(bad)


def test_the_masked_iban_shows_only_the_last_four_digits():
    assert mask_iban("6702") == "PK******************6702" and len(mask_iban("6702")) == 24
