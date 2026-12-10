"""Error hierarchy. Each class maps to exactly one HTTP status, so services never import FastAPI."""
from __future__ import annotations


class AppError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(self, message: str = "") -> None:
        super().__init__(message or self.code)
        self.message = message or self.code


class ServiceBusy(AppError):
    """Every database connection stayed busy for the whole wait. Asking again in a moment will work."""
    status_code = 503
    code = "busy"


class ValidationFailed(AppError):
    status_code = 422
    code = "validation_failed"


class BadRequest(AppError):
    status_code = 400
    code = "bad_request"


class Unauthorized(AppError):
    status_code = 401
    code = "unauthorized"


class Forbidden(AppError):
    status_code = 403
    code = "forbidden"


class NotFound(AppError):
    status_code = 404
    code = "not_found"


class Conflict(AppError):
    status_code = 409
    code = "conflict"


class RateLimited(AppError):
    status_code = 429
    code = "rate_limited"


class BadGateway(AppError):
    status_code = 502
    code = "bad_gateway"


class DirectoryUnavailable(Exception):
    """The employee directory (SuccessFactors) could not be read. The message is safe to log and show."""


class ConfigError(Exception):
    """Raised at start-up when configuration is missing or unsafe. The app refuses to start."""
