"""Which emails a person may switch off. Anything not named here always sends: codes, passwords, a policy issued, lapsed or
cancelled, and whatever waits for the person to act."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

REQUEST_UPDATES = "email_request_updates"
CLAIM_UPDATES = "email_claim_updates"
RENEWAL_REMINDERS = "email_renewal_reminders"
CHOICE_KEYS = (REQUEST_UPDATES, CLAIM_UPDATES, RENEWAL_REMINDERS)

_OPTIONAL: dict[str, str] = {
    "application_approved": REQUEST_UPDATES,
    "application_rejected": REQUEST_UPDATES,
    "securities_request_received": REQUEST_UPDATES,
    "securities_status_changed": REQUEST_UPDATES,
    "claim_intimated": CLAIM_UPDATES,
    "claim_status_changed": CLAIM_UPDATES,
    "policy_renewal_due": RENEWAL_REMINDERS,
}


def opt_out_key(template: str, payload: Mapping[str, Any]) -> str | None:
    """The preference that can stop this email, or None when it must be sent."""
    if template == "claim_status_changed" and payload.get("status") == "documents_requested":
        return None
    return _OPTIONAL.get(template)
