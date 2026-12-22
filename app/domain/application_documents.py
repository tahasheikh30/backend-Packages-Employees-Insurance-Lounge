"""The papers and pictures that go with a request. One of each kind; sending the same kind again replaces it.

Vehicle and travel requests take a standard set. An underwriter can give one plan its own list in the plan's terms (`documents`:
[{kind, label, required}]); that list then replaces the standard set for the plan, and works for any product."""
from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.domain.errors import ValidationFailed

PICTURES = tuple(f"picture_{i}" for i in range(1, 9))
KINDS_BY_CATEGORY: dict[str, tuple[str, ...]] = {
    "vehicle": ("delivery_order", "registration_certificate", "cnic_front", "cnic_back", *PICTURES),
    "travel": ("passport", "cnic_front", "cnic_back"),
}
KINDS = tuple(dict.fromkeys(kind for kinds in KINDS_BY_CATEGORY.values() for kind in kinds))
CATEGORIES_WITH_DOCUMENTS = frozenset(KINDS_BY_CATEGORY)
LABELS = {
    "delivery_order": "Delivery order", "registration_certificate": "Registration certificate", "cnic_front": "CNIC (front)",
    "cnic_back": "CNIC (back)", "passport": "Passport", **{f"picture_{i}": f"Vehicle picture {i}" for i in range(1, 9)},
}
MAX_DOCUMENTS = 12
KIND_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


@dataclass(frozen=True)
class Slot:
    """One paper a request takes. `required` is only ever true for a list an underwriter wrote."""
    kind: str
    label: str
    required: bool = False


def check_documents(terms: Mapping[str, Any]) -> None:
    """Called when an underwriter saves a plan, so a bad list can never be stored."""
    items = terms.get("documents")
    if items is None:
        return
    if not isinstance(items, list) or len(items) > MAX_DOCUMENTS:
        raise ValidationFailed(f"documents must be a list of up to {MAX_DOCUMENTS} papers")
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or set(item) - {"kind", "label", "required"}:
            raise ValidationFailed("Each document needs a kind, a label and whether it is required")
        kind, label = item.get("kind"), item.get("label")
        if not isinstance(kind, str) or not KIND_PATTERN.match(kind) or kind in seen:
            raise ValidationFailed("A document's kind must be unique, lowercase letters, digits and underscores, starting with a letter")
        seen.add(kind)
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80 or re.search(r"[\x00-\x1f\x7f]", label):
            raise ValidationFailed("A document's label must be 1 to 80 characters")
        if not isinstance(item.get("required", False), bool):
            raise ValidationFailed("required must be true or false")


def slots(category: str, plan_documents: Any) -> list[Slot]:
    """What this plan's request takes: the underwriter's own list when there is one, else the standard set for the category."""
    if isinstance(plan_documents, list):
        return [Slot(d["kind"], d["label"].strip(), bool(d.get("required", False))) for d in plan_documents]
    return [Slot(k, LABELS[k]) for k in KINDS_BY_CATEGORY.get(category, ())]


def takes_documents(category: str, plan_documents: Any) -> bool:
    return bool(slots(category, plan_documents))


def missing_required(category: str, plan_documents: Any, received: Sequence[str]) -> list[str]:
    return [s.label for s in slots(category, plan_documents) if s.required and s.kind not in received]


def label_for(kind: str, plan_documents: Any) -> str:
    own = next((d["label"] for d in plan_documents if d.get("kind") == kind), None) if isinstance(plan_documents, list) else None
    return own or LABELS.get(kind) or kind.replace("_", " ").capitalize()
UPLOAD_STATUSES = frozenset({"submitted", "in_review", "info_requested"})
CONTEXT = "application_documents.content"

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024       # mail servers refuse much more; a bigger bundle is left in the portal
_EXTENSIONS = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}


def bundle(items: Sequence[tuple[str, str, bytes]]) -> bytes | None:
    """The papers as one zip, each named by its kind (cnic_front.png), never by what the employee called the file.
    None when there is nothing, or when it would be too big to send by email."""
    if not items or sum(len(c) for _, _, c in items) > MAX_ATTACHMENT_BYTES:
        return None
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for kind, mime, content in items:
            z.writestr(kind + _EXTENSIONS.get(mime, ""), content)
    return out.getvalue()
