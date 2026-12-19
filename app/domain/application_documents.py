"""The papers and pictures that go with a vehicle request. One of each kind; sending the same kind again replaces it."""
from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence

PICTURES = tuple(f"picture_{i}" for i in range(1, 9))
KINDS_BY_CATEGORY: dict[str, tuple[str, ...]] = {
    "vehicle": ("delivery_order", "registration_certificate", "cnic_front", "cnic_back", *PICTURES),
    "travel": ("passport", "cnic_front", "cnic_back"),
}
KINDS = tuple(dict.fromkeys(kind for kinds in KINDS_BY_CATEGORY.values() for kind in kinds))
CATEGORIES_WITH_DOCUMENTS = frozenset(KINDS_BY_CATEGORY)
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
