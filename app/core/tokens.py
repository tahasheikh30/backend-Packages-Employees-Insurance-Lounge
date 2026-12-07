"""Signed session tokens. They carry identity and a password fingerprint only; role and grants are
read from the database on every request."""
from __future__ import annotations

from uuid import UUID

import jwt

from app.domain.errors import Unauthorized
from app.domain.ports import Clock, TokenClaims


class JwtCodec:
    def __init__(self, secret: str, ttl_hours: int, clock: Clock) -> None:
        self._secret, self._ttl, self._clock = secret, ttl_hours * 3600, clock

    def issue(self, user_id: UUID, fingerprint: str) -> str:
        now = self._clock.now().timestamp()
        return jwt.encode({"sub": str(user_id), "pwd": fingerprint, "iat": now, "exp": now + self._ttl},
                          self._secret, algorithm="HS256")

    def decode(self, token: str) -> TokenClaims:
        try:
            data = jwt.decode(token, self._secret, algorithms=["HS256"],
                              options={"require": ["exp", "iat", "sub", "pwd"], "verify_exp": False, "verify_iat": False})
            if float(data["exp"]) < self._clock.now().timestamp():
                raise Unauthorized("Invalid or expired session")
            return TokenClaims(UUID(str(data["sub"])), str(data["pwd"]), float(data["iat"]))
        except (jwt.PyJWTError, ValueError, TypeError, KeyError) as exc:
            raise Unauthorized("Invalid or expired session") from exc
