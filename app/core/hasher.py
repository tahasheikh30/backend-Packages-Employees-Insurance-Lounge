from __future__ import annotations

import contextlib

import bcrypt


class BcryptHasher:
    def __init__(self, rounds: int = 12) -> None:
        self._rounds = rounds
        self._decoy = bcrypt.hashpw(b"decoy-password", bcrypt.gensalt(rounds))

    def hash(self, plain: str) -> str:
        return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt(self._rounds)).decode("ascii")

    def verify(self, plain: str, hashed: str) -> bool:
        try:
            return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("ascii"))
        except ValueError:      # over 72 bytes or a malformed hash: never a match, never a 500
            return False

    def verify_decoy(self, plain: str) -> None:
        with contextlib.suppress(ValueError):
            bcrypt.checkpw(plain.encode("utf-8"), self._decoy)
