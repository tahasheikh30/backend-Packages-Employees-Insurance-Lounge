"""One-time codes: generation, keyed hashing, and the policy numbers."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class OtpPolicy:
    ttl_seconds: int = 600
    max_attempts: int = 5
    resend_seconds: int = 60
    max_per_hour: int = 5


def generate_code() -> str:
    """Six digits from a cryptographically secure source."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_code(code: str, challenge_id: UUID, key: bytes) -> str:
    """Keyed hash bound to the challenge, so a stolen hash cannot be replayed on another challenge
    and the 10^6 possible codes cannot be precomputed without the server key."""
    return hmac.new(key, f"{challenge_id}:{code}".encode(), hashlib.sha256).hexdigest()


def code_matches(code: str, challenge_id: UUID, key: bytes, expected_hash: str) -> bool:
    if not (len(code) == 6 and code.isascii() and code.isdigit()):
        return False
    return hmac.compare_digest(hash_code(code, challenge_id, key), expected_hash)
