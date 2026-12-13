"""Field-level protection for CNIC, B-form and IBAN numbers.

* FieldCipher: AES-256-GCM, a fresh random nonce per value, and the column name bound in as
  associated data so a ciphertext copied into another column fails to decrypt.
* BlindIndex: keyed HMAC-SHA256 of the normalised value. Lets us enforce uniqueness and look a
  person up by CNIC without ever storing it in the clear.
* mask_id_number: what HR screens and logs may show.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.domain.errors import ValidationFailed

_NONCE = 12


def normalise_id_number(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if not digits:
        raise ValidationFailed("Identity number is empty")
    return digits


class FieldCipher:
    def __init__(self, key: bytes) -> None:
        if len(key) != 32:
            raise ValueError("key must be 32 bytes")
        self._aead = AESGCM(key)

    def encrypt(self, plaintext: str, context: str) -> bytes:
        nonce = os.urandom(_NONCE)
        return nonce + self._aead.encrypt(nonce, plaintext.encode("utf-8"), context.encode("utf-8"))

    def encrypt_bytes(self, plaintext: bytes, context: str) -> bytes:
        nonce = os.urandom(_NONCE)
        return nonce + self._aead.encrypt(nonce, plaintext, context.encode("utf-8"))

    def decrypt_bytes(self, blob: bytes, context: str) -> bytes:
        try:
            return self._aead.decrypt(blob[:_NONCE], blob[_NONCE:], context.encode("utf-8"))
        except InvalidTag as exc:
            raise ValidationFailed("Protected value could not be read") from exc

    def decrypt(self, blob: bytes, context: str) -> str:
        try:
            return self._aead.decrypt(blob[:_NONCE], blob[_NONCE:], context.encode("utf-8")).decode("utf-8")
        except InvalidTag as exc:
            raise ValidationFailed("Protected value could not be read") from exc


class BlindIndex:
    def __init__(self, key: bytes) -> None:
        if len(key) != 32:
            raise ValueError("key must be 32 bytes")
        self._key = key

    def compute(self, value: str) -> bytes:
        return hmac.new(self._key, normalise_id_number(value).encode("ascii"), hashlib.sha256).digest()


def mask_id_number(value: str) -> str:
    """Show only the last four digits: 42101-1234567-1 becomes *********5671, never the rest."""
    digits = normalise_id_number(value)
    return "*" * max(len(digits) - 4, 0) + digits[-4:]
