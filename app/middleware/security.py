"""Pure ASGI middleware: NUL-byte guard and security headers."""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from urllib.parse import unquote

from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("lounge.error")

SECURITY_HEADERS = {
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"strict-origin-when-cross-origin",
    b"permissions-policy": b"camera=(), microphone=(), geolocation=()",
    b"strict-transport-security": b"max-age=63072000; includeSubDomains",
    b"cross-origin-opener-policy": b"same-origin",
    b"cross-origin-resource-policy": b"same-origin",
    b"x-permitted-cross-domain-policies": b"none",
    b"content-security-policy": b"default-src 'none'; frame-ancestors 'none'",
    b"cache-control": b"no-store",
}


class NulGuardMiddleware:
    """A NUL (0x00) in the path or query makes PostgreSQL drivers raise and the server answer 500
    (Attendance app finding ATT-01). Refuse it up front with a clean 400."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = unquote(scope.get("path", ""))
            query = unquote(scope.get("query_string", b"").decode("latin-1"))
            raw_path = scope.get("raw_path", b"").decode("latin-1")
            if "\x00" in path or "\x00" in query or "%00" in raw_path.lower():
                body = json.dumps({"detail": "Invalid characters in request", "code": "bad_request"}).encode()
                await send({"type": "http.response.start", "status": 400,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


class CatchAllMiddleware:
    """Turns any unexpected exception into a bare JSON 500. It sits INSIDE the security-headers
    middleware, so even error responses carry the headers (Starlette's own outermost handler would
    build the 500 outside them). No stack trace or detail ever leaves the server."""

    def __init__(self, app: ASGIApp, report: Callable[[Exception, str], None] | None = None) -> None:
        self.app, self._report = app, report

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking)
        except Exception as exc:  # noqa: BLE001 - last line of defence
            # What failed and where, never the request or the exception text (either may hold personal data).
            tb = exc.__traceback__
            while tb is not None and tb.tb_next is not None:
                tb = tb.tb_next
            where = f"{tb.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]}:{tb.tb_lineno}" if tb else "unknown"
            log.error("unhandled %s at %s on %s %s", type(exc).__name__, where, scope.get("method"), scope.get("path"))
            if self._report:
                # The route's pattern, not the address: an address holds ids.
                route = getattr(scope.get("route"), "path", "(unknown route)")
                await run_in_threadpool(self._report, exc, f"{scope.get('method')} {route}")
            if started:
                raise
            body = json.dumps({"detail": "Internal server error", "code": "internal_error"}).encode()
            await send({"type": "http.response.start", "status": 500,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() not in SECURITY_HEADERS]
                headers.extend(SECURITY_HEADERS.items())
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, wrapped)
