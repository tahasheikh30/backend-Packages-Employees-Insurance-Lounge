"""Ports: what the services need from the outside world, as small interfaces.
Real adapters live in app/core; fakes for tests live in tests/. Both must pass the same contract tests."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from app.domain.directory import DirectoryEmployee, SkippedRecord
from app.domain.sso import SamlIdentity


class Clock(Protocol):
    def now(self) -> datetime: ...


class PasswordHasher(Protocol):
    def hash(self, plain: str) -> str: ...
    def verify(self, plain: str, hashed: str) -> bool: ...
    def verify_decoy(self, plain: str) -> None:
        """Spend the same time as a real check, so unknown accounts cannot be told apart by timing."""


class FieldEncryptor(Protocol):
    def encrypt(self, plaintext: str, context: str) -> bytes: ...
    def decrypt(self, blob: bytes, context: str) -> str: ...


class BlindIndexer(Protocol):
    def compute(self, value: str) -> bytes: ...


@dataclass(frozen=True)
class TokenClaims:
    user_id: UUID
    fingerprint: str
    issued_at: float


class TokenCodec(Protocol):
    def issue(self, user_id: UUID, fingerprint: str) -> str: ...
    def decode(self, token: str) -> TokenClaims:
        """Raises Unauthorized for anything invalid or expired."""


class Notifier(Protocol):
    def send(self, recipient: str, template: str, payload: Mapping[str, Any]) -> None: ...


class SpreadsheetReader(Protocol):
    def read_rows(self, data: bytes) -> list[dict[str, Any]]:
        """Rows of the first sheet keyed by header. Raises ValidationFailed for unsafe or broken files."""


class SamlAuthority(Protocol):
    """The identity provider's side of single sign-on, as the service needs it."""

    def login_url(self, request_id: str, now: datetime) -> str:
        """Where to send the employee, with our request in it."""

    def read_response(self, saml_response: str, now: datetime) -> SamlIdentity:
        """Check the signature and every condition. Raises SamlRejected for anything wrong."""

    def metadata(self) -> str:
        """Our service-provider metadata (XML) for the IdP administrator."""


class EmployeeDirectory(Protocol):
    def fetch_all(self) -> Iterable[DirectoryEmployee | SkippedRecord]:
        """Every employment the directory holds. Raises DirectoryUnavailable when it cannot be read."""
