"""Application factory. Builds the FastAPI app from Settings and an optional Container."""
from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache

from anyio import CapacityLimiter
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routers import admin, auth, employee, errors, hr, sso, staff, underwriting
from app.config import Settings
from app.container import Container
from app.core.ratelimit import SlidingWindowLimiter
from app.domain.errors import AppError, Unauthorized
from app.middleware.limits import BodyLimitMiddleware, RateLimitMiddleware
from app.middleware.security import CatchAllMiddleware, NulGuardMiddleware, SecurityHeadersMiddleware


def _identify(container: Container | None) -> Callable[[str], str | None]:
    """Whose token this is, by its signature alone (no database). Whether the session still stands is checked later as always."""
    @lru_cache(maxsize=20_000)         # a token always names the same person, and people send the same one all day
    def known(token: str) -> str:
        if container is None:
            raise Unauthorized("The service is not configured")
        return str(container.tokens.decode(token).user_id)

    def who(token: str) -> str | None:
        try:
            return known(token)
        except Unauthorized:           # not remembered, so made-up tokens cannot fill the cache
            return None
    return who


def create_app(settings: Settings, container: Container | None = None) -> FastAPI:
    app = FastAPI(
        title="Packages Employees Insurance Lounge",
        docs_url="/api/docs" if settings.enable_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.enable_docs else None,
    )
    app.state.container = container
    app.state.password_checks = CapacityLimiter(settings.sign_in_threads)      # see app/api/routers/auth.py

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse({"detail": exc.message, "code": exc.code}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Field names and plain reasons only; the submitted values are never echoed back.
        problems = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": "Validation failed", "code": "validation_failed", "errors": problems}, status_code=422)

    @app.get("/api/health")
    async def health() -> dict[str, str]:    # async: answers from the event loop even when every request thread is busy
        return {"status": "ok"}

    @app.get("/api/ready")
    def ready(request: Request) -> JSONResponse:
        """For load balancers and deployment checks: 200 only when the database answers."""
        c: Container | None = request.app.state.container
        if c is None:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        conn = None
        try:
            conn = c.db.acquire()
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            return JSONResponse({"status": "ok"})
        except Exception:    # noqa: BLE001 - any failure means "not ready"; the detail stays out of the response
            return JSONResponse({"status": "unavailable"}, status_code=503)
        finally:
            if conn is not None:
                c.db.release(conn)

    app.include_router(auth.router)          # routes are tried in this order, so the ones employees use come first
    app.include_router(employee.router)
    app.include_router(sso.router)
    app.include_router(hr.router)
    app.include_router(staff.router)
    app.include_router(admin.router)
    app.include_router(underwriting.router)
    app.include_router(underwriting.desk)
    app.include_router(errors.router)

    # Order matters: the first added is the innermost, the last the outermost.
    app.add_middleware(CatchAllMiddleware, report=container.errors.exception if container else None)
    app.add_middleware(NulGuardMiddleware)
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(RateLimitMiddleware, general=SlidingWindowLimiter(settings.rate_limit_per_ip),
                       auth=SlidingWindowLimiter(settings.auth_rate_limit_per_ip), trusted_proxies=settings.trusted_proxies,
                       person=SlidingWindowLimiter(settings.rate_limit_per_user), identify=_identify(container))
    app.add_middleware(SecurityHeadersMiddleware)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        )
    return app
