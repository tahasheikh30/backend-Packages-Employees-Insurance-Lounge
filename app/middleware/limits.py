"""Request limits: rate limiting per person or per address, and a body size cap."""
from __future__ import annotations

import json
from collections.abc import Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.ratelimit import SlidingWindowLimiter


def client_ip(scope: Scope, trusted_proxies: int) -> str:
    """The address of the caller. With N trusted proxies in front, the real client is the Nth entry
    from the right of X-Forwarded-For; entries further left are attacker-controlled and ignored."""
    peer = (scope.get("client") or ("unknown", 0))[0]
    if trusted_proxies <= 0:
        return str(peer)
    for k, v in scope.get("headers", []):
        if k == b"x-forwarded-for":
            parts = [p.strip() for p in v.decode("latin-1").split(",") if p.strip()]
            if len(parts) >= trusted_proxies:
                return str(parts[-trusted_proxies])
            break
    return str(peer)


async def _reject(send: Send, status: int, code: str, detail: str, retry_after: int | None = None) -> None:
    body = json.dumps({"detail": detail, "code": code}).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    if retry_after:
        headers.append((b"retry-after", str(retry_after).encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class RateLimitMiddleware:
    """A signed-in person is counted on their own, so a whole office behind one address does not share one allowance. `identify`
    returns the person only for a token we signed ourselves; anything else, a made-up token included, counts against the address.
    The sign-in routes always count against the address."""

    def __init__(self, app: ASGIApp, general: SlidingWindowLimiter, auth: SlidingWindowLimiter, trusted_proxies: int,
                 person: SlidingWindowLimiter | None = None, identify: Callable[[str], str | None] | None = None) -> None:
        self.app, self.general, self.auth, self.trusted = app, general, auth, trusted_proxies
        self.person, self.identify = person, identify

    def _who(self, scope: Scope) -> str | None:
        if self.person is None or self.identify is None:
            return None
        for k, v in scope.get("headers", []):
            if k == b"authorization":
                return self.identify(v[7:].decode("latin-1").strip()) if v.startswith(b"Bearer ") and len(v) <= 2100 else None
        return None

    def _check(self, scope: Scope) -> tuple[bool, int]:
        sign_in = scope.get("path", "").startswith("/api/auth/")
        who = None if sign_in else self._who(scope)
        if who is not None and self.person is not None:
            return self.person.check(who)
        ip = client_ip(scope, self.trusted)
        ok, retry = self.general.check(ip)
        return self.auth.check(ip) if ok and sign_in else (ok, retry)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            ok, retry = self._check(scope)
            if not ok:
                await _reject(send, 429, "rate_limited", "Too many requests, try again shortly", retry)
                return
        await self.app(scope, receive, send)


SECURITIES_UPLOAD_MAX = 31 * 1024 * 1024        # three pictures of up to 10 MB each, plus the form framing


def _is_upload(path: str) -> bool:
    """The routes that take a file: the employee-master spreadsheet, a claim document and an application document."""
    return (path.endswith("/employments/upload") or (path.startswith("/api/claims/") and path.endswith("/documents"))
            or (path.startswith("/api/applications/") and "/documents/" in path))


def _limit_for(path: str, upload_max: int, general: int) -> int:
    if path == "/api/securities-requests":
        return max(upload_max, SECURITIES_UPLOAD_MAX)
    return upload_max if _is_upload(path) else general


class BodyLimitMiddleware:
    """Refuses bodies over the cap, by declared length and by bytes actually received."""

    def __init__(self, app: ASGIApp, max_bytes: int, upload_max_bytes: int = 11 * 1024 * 1024) -> None:
        self.app, self.max, self.upload_max = app, max_bytes, upload_max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:  # noqa: C901 - one linear guard
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = _limit_for(scope.get("path", ""), self.upload_max, self.max)
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    if int(v) > limit:
                        await _reject(send, 413, "payload_too_large", "Request body is too large")
                        return
                except ValueError:
                    await _reject(send, 400, "bad_request", "Invalid Content-Length")
                    return
        received = 0
        refused = False

        async def counting() -> Message:
            nonlocal received, refused
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit and not refused:
                    refused = True
                    await _reject(send, 413, "payload_too_large", "Request body is too large")
                if refused:
                    return {"type": "http.disconnect"}      # stop feeding the app; it can no longer answer
            return message

        async def guarded(message: Message) -> None:
            if not refused:                                  # after our 413, nothing else may be sent
                await send(message)

        await self.app(scope, counting, guarded)
