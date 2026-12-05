"""Application factory. Builds the FastAPI app from Settings; routers are added per module."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import Settings
from app.domain.errors import AppError
from app.middleware.security import CatchAllMiddleware, NulGuardMiddleware, SecurityHeadersMiddleware


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(
        title="Packages Employees Insurance Lounge",
        docs_url="/api/docs" if settings.enable_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.enable_docs else None,
    )

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse({"detail": exc.message, "code": exc.code}, status_code=exc.status_code)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # Order matters: the last added is the outermost.
    app.add_middleware(CatchAllMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(NulGuardMiddleware)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        )
    return app
