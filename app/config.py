"""Settings. Read once at start-up, validated, immutable. Nothing else reads the environment."""
from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from dataclasses import dataclass

from app.domain.errors import ConfigError

_TRUE, _FALSE = {"true"}, {"false"}


def _strict_bool(raw: str | None, name: str, default: bool) -> bool:
    """Only the words true and false are accepted (the Attendance app's ATT-10, designed out)."""
    if raw is None or raw == "":
        return default
    v = raw.strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    raise ConfigError(f"{name} must be exactly 'true' or 'false'")


def _key(raw: str | None, name: str) -> bytes:
    if not raw:
        raise ConfigError(f"{name} is not set")
    try:
        key = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ConfigError(f"{name} must be base64") from exc
    if len(key) != 32:
        raise ConfigError(f"{name} must decode to exactly 32 bytes")
    return key


@dataclass(frozen=True)
class Settings:
    environment: str
    database_url: str
    jwt_secret: str
    field_encryption_key: bytes
    blind_index_key: bytes
    cors_origins: tuple[str, ...]
    enable_docs: bool
    trusted_proxies: int
    session_hours: int
    otp_ttl_seconds: int
    otp_max_attempts: int
    otp_resend_seconds: int
    bcrypt_rounds: int
    notifier: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    smtp_from: str
    rate_limit_per_ip: int
    auth_rate_limit_per_ip: int
    max_body_bytes: int

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        secret = env.get("JWT_SECRET", "")
        if len(secret) < 32:
            raise ConfigError("JWT_SECRET must be set and at least 32 characters")
        url = env.get("DATABASE_URL", "")
        if not url.startswith(("postgres://", "postgresql://")):
            raise ConfigError("DATABASE_URL must be a PostgreSQL URL")
        origins = tuple(o.strip() for o in env.get("CORS_ORIGINS", "").split(",") if o.strip())
        if any(o == "*" for o in origins):
            raise ConfigError("CORS_ORIGINS must list explicit origins, not '*'")
        environment = env.get("ENVIRONMENT", "production")
        notifier = env.get("NOTIFIER", "smtp").strip().lower()
        if notifier not in {"smtp", "console"}:
            raise ConfigError("NOTIFIER must be 'smtp' or 'console'")
        if notifier == "console" and environment == "production":
            raise ConfigError("The console notifier prints one-time codes and is not allowed in production")
        if notifier == "smtp" and not env.get("SMTP_HOST") :
            raise ConfigError("SMTP_HOST is required when NOTIFIER=smtp")
        if notifier == "smtp" and not env.get("SMTP_FROM"):
            raise ConfigError("SMTP_FROM is required when NOTIFIER=smtp")
        return cls(
            environment=environment,
            database_url=url,
            jwt_secret=secret,
            field_encryption_key=_key(env.get("FIELD_ENCRYPTION_KEY"), "FIELD_ENCRYPTION_KEY"),
            blind_index_key=_key(env.get("BLIND_INDEX_KEY"), "BLIND_INDEX_KEY"),
            cors_origins=origins,
            enable_docs=_strict_bool(env.get("ENABLE_DOCS"), "ENABLE_DOCS", False),
            trusted_proxies=_int(env, "TRUSTED_PROXIES", 1, 0, 5),
            session_hours=_int(env, "SESSION_HOURS", 12, 1, 72),
            otp_ttl_seconds=_int(env, "OTP_TTL_SECONDS", 600, 60, 1800),
            otp_max_attempts=_int(env, "OTP_MAX_ATTEMPTS", 5, 3, 10),
            otp_resend_seconds=_int(env, "OTP_RESEND_SECONDS", 60, 30, 600),
            bcrypt_rounds=_int(env, "BCRYPT_ROUNDS", 12, 4, 15),
            notifier=notifier,
            smtp_host=env.get("SMTP_HOST", ""),
            smtp_port=_int(env, "SMTP_PORT", 587, 1, 65535),
            smtp_user=env.get("SMTP_USER", ""),
            smtp_password=env.get("SMTP_PASSWORD", ""),
            smtp_from=env.get("SMTP_FROM", ""),
            rate_limit_per_ip=_int(env, "RATE_LIMIT_PER_IP", 2000, 10, 1_000_000),
            auth_rate_limit_per_ip=_int(env, "AUTH_RATE_LIMIT_PER_IP", 60, 5, 100_000),
            max_body_bytes=_int(env, "MAX_BODY_BYTES", 1_048_576, 1024, 50_000_000),
        )


def _int(env: Mapping[str, str], name: str, default: int, lo: int, hi: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if not lo <= value <= hi:
        raise ConfigError(f"{name} must be between {lo} and {hi}")
    return value
