"""Single sign-on: what a validated SAML answer carries, why one is refused, and the short-lived values around a sign-in."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass

REQUEST_TTL_SECONDS = 600           # the employee has ten minutes to finish signing in at SAP
CODE_TTL_SECONDS = 60               # the frontend exchanges its one-time code at once


@dataclass(frozen=True)
class SamlIdentity:
    """What the identity provider vouched for, after its signature and every condition were checked."""

    subject: str                    # the SuccessFactors user ID
    in_response_to: str             # the id of the request we sent
    session_index: str | None = None


class SamlRejected(Exception):
    """The answer is not acceptable. `reason` is a short code for the log; it is never shown to the caller."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def new_request_id() -> str:
    return "_" + uuid.uuid4().hex                      # an XML ID must not start with a digit


def new_code() -> str:
    return secrets.token_urlsafe(32)


def hash_code(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()
