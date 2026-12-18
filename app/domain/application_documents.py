"""The papers and pictures that go with a vehicle request. One of each kind; sending the same kind again replaces it."""
from __future__ import annotations

PICTURES = tuple(f"picture_{i}" for i in range(1, 9))
KINDS = ("delivery_order", "registration_certificate", "cnic_front", "cnic_back", *PICTURES)
CATEGORIES_WITH_DOCUMENTS = frozenset({"vehicle"})
UPLOAD_STATUSES = frozenset({"submitted", "in_review", "info_requested"})
CONTEXT = "application_documents.content"
