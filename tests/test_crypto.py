from __future__ import annotations

import pytest

from app.core.crypto import BlindIndex, FieldCipher, mask_id_number, normalise_id_number
from app.domain.errors import ValidationFailed

KEY = b"k" * 32
CNIC = "42101-1234567-1"


def test_round_trip():
    c = FieldCipher(KEY)
    assert c.decrypt(c.encrypt(CNIC, "persons.cnic"), "persons.cnic") == CNIC


def test_ciphertext_hides_the_value_and_is_never_repeated():
    c = FieldCipher(KEY)
    a, b = c.encrypt(CNIC, "persons.cnic"), c.encrypt(CNIC, "persons.cnic")
    assert a != b
    assert CNIC.encode() not in a and b"1234567" not in a


def test_wrong_context_fails():
    c = FieldCipher(KEY)
    blob = c.encrypt(CNIC, "persons.cnic")
    with pytest.raises(ValidationFailed):
        c.decrypt(blob, "dependents.id_number")


def test_tampering_fails():
    c = FieldCipher(KEY)
    blob = bytearray(c.encrypt(CNIC, "persons.cnic"))
    blob[-1] ^= 1
    with pytest.raises(ValidationFailed):
        c.decrypt(bytes(blob), "persons.cnic")


def test_wrong_key_fails():
    blob = FieldCipher(KEY).encrypt(CNIC, "x")
    with pytest.raises(ValidationFailed):
        FieldCipher(b"z" * 32).decrypt(blob, "x")


def test_keys_must_be_32_bytes():
    with pytest.raises(ValueError):
        FieldCipher(b"short")
    with pytest.raises(ValueError):
        BlindIndex(b"short")


def test_blind_index_is_deterministic_and_format_insensitive():
    bi = BlindIndex(b"b" * 32)
    assert bi.compute("42101-1234567-1") == bi.compute("4210112345671") == bi.compute(" 42101 1234567 1 ")
    assert bi.compute(CNIC) != bi.compute("42101-1234568-1")


def test_blind_index_depends_on_the_key():
    assert BlindIndex(b"a" * 32).compute(CNIC) != BlindIndex(b"b" * 32).compute(CNIC)


def test_blind_index_is_not_the_plain_hash():
    import hashlib
    assert BlindIndex(b"b" * 32).compute(CNIC) != hashlib.sha256(b"4210112345671").digest()


def test_mask_shows_only_last_four_digits():
    m = mask_id_number(CNIC)
    assert m == "*********5671"
    assert "42101" not in m


def test_empty_identity_is_rejected():
    for bad in ("", "---", "abc"):
        with pytest.raises(ValidationFailed):
            normalise_id_number(bad)
