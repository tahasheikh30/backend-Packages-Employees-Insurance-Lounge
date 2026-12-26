"""Settings. Read once at start-up, validated, immutable. Nothing else reads the environment."""
from __future__ import annotations

import base64
import binascii
import re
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
class SamlSettings:
    """Single sign-on with the SAP identity provider (SAML 2.0, HTTP-Redirect out, HTTP-POST back)."""

    idp_sso_url: str
    idp_entity_id: str
    idp_cert_pem: str
    sp_entity_id: str
    acs_url: str
    frontend_url: str
    id_attribute: str
    clock_skew_seconds: int


@dataclass(frozen=True)
class SuccessFactorsSettings:
    """Read access to Employee Central through the OData API, using OAuth 2.0 with a SAML bearer assertion."""

    api_base_url: str
    company_id: str
    client_id: str
    api_user: str
    signing_key_pem: str
    signing_cert_pem: str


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
    underwriting_email: str   # where new-request and renewal alerts go; empty switches them off
    errors_email: str         # told once about each new fault until an administrator saves one in the portal; empty = off
    securities_email: str     # where securities-account alerts go until an administrator saves one in the portal; empty = off
    claims_email: str         # where submitted-claim alerts go; empty switches them off
    rate_limit_per_ip: int         # requests a minute from one address that carry no valid session
    rate_limit_per_user: int       # requests a minute from one signed-in person, wherever they are
    auth_rate_limit_per_ip: int
    max_body_bytes: int
    db_pool_max: int
    sign_in_threads: int           # password checks at once, per worker; they are pure CPU
    catalogue_cache_seconds: int   # how long the browsing catalogue is kept in memory; 0 reads it every time
    email_senders: int             # emails going out at once, per worker
    db_statement_timeout_ms: int   # a query running longer than this is cancelled; 0 switches the limit off
    audit_full_verify_seconds: int
    saml: SamlSettings | None = None
    successfactors: SuccessFactorsSettings | None = None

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
        field_key = _key(env.get("FIELD_ENCRYPTION_KEY"), "FIELD_ENCRYPTION_KEY")
        blind_key = _key(env.get("BLIND_INDEX_KEY"), "BLIND_INDEX_KEY")
        if environment not in _LOCAL and (field_key in PUBLIC_DEMO_KEYS or blind_key in PUBLIC_DEMO_KEYS):
            raise ConfigError("FIELD_ENCRYPTION_KEY or BLIND_INDEX_KEY is one of the public demo keys (demo/demo.env); generate your own")
        return cls(
            environment=environment,
            database_url=url,
            jwt_secret=secret,
            field_encryption_key=field_key,
            blind_index_key=blind_key,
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
            underwriting_email=_mailbox(env, "UNDERWRITING_EMAIL"),
            claims_email=_mailbox(env, "CLAIMS_EMAIL"),
            securities_email=_mailbox(env, "SECURITIES_EMAIL"),
            errors_email=_mailbox(env, "ERRORS_EMAIL"),
            rate_limit_per_ip=_int(env, "RATE_LIMIT_PER_IP", 2000, 10, 1_000_000),
            rate_limit_per_user=_int(env, "RATE_LIMIT_PER_USER", 600, 10, 100_000),
            auth_rate_limit_per_ip=_int(env, "AUTH_RATE_LIMIT_PER_IP", 60, 5, 100_000),
            max_body_bytes=_int(env, "MAX_BODY_BYTES", 1_048_576, 1024, 50_000_000),
            db_pool_max=_int(env, "DB_POOL_MAX", 20, 2, 100),
            sign_in_threads=_int(env, "SIGN_IN_THREADS", 1, 1, 64),
            catalogue_cache_seconds=_int(env, "CATALOGUE_CACHE_SECONDS", 15, 0, 3600),
            email_senders=_int(env, "EMAIL_SENDERS", 2, 1, 20),
            db_statement_timeout_ms=_int(env, "DB_STATEMENT_TIMEOUT_MS", 30_000, 0, 600_000),
            audit_full_verify_seconds=_int(env, "AUDIT_FULL_VERIFY_SECONDS", 300, 0, 86_400),
            saml=_saml(env, environment),
            successfactors=_successfactors(env, environment),
        )


_MAILBOX = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$")


def _mailbox(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip().lower()
    if value and (len(value) > 254 or not _MAILBOX.match(value)):
        raise ConfigError(f"{name} must be an email address")
    return value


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


_LOCAL = {"test", "development"}
# The keys in demo/demo.env and in the test suite. They are public, so a real deployment must never use them.
PUBLIC_DEMO_KEYS = frozenset({b"k" * 32, b"b" * 32})
_SAML_REQUIRED = ("SAML_IDP_SSO_URL", "SAML_IDP_ENTITY_ID", "SAML_IDP_CERT", "SAML_SP_ENTITY_ID", "SAML_ACS_URL", "SSO_FRONTEND_URL")
_SF_REQUIRED = ("SF_API_BASE_URL", "SF_COMPANY_ID", "SF_CLIENT_ID", "SF_API_USER", "SF_SIGNING_KEY", "SF_SIGNING_CERT")


def _pem(raw: str) -> str:
    """A PEM in an environment variable often carries literal \\n instead of line breaks."""
    return raw.replace("\\n", "\n").strip()


def _all_or_none(env: Mapping[str, str], names: tuple[str, ...], what: str) -> bool:
    present = [n for n in names if env.get(n, "").strip()]
    if not present:
        return False
    missing = [n for n in names if n not in present]
    if missing:
        raise ConfigError(f"{what} is partly configured; also set {', '.join(missing)}")
    return True


def _https(value: str, name: str, environment: str) -> str:
    if not value.startswith("https://") and not (environment in _LOCAL and value.startswith("http://")):
        raise ConfigError(f"{name} must be an https:// URL")
    return value.rstrip("/") if name.endswith("_BASE_URL") else value


def _saml(env: Mapping[str, str], environment: str) -> SamlSettings | None:
    if not _all_or_none(env, _SAML_REQUIRED, "Single sign-on"):
        return None
    cert = _pem(env["SAML_IDP_CERT"])
    if "BEGIN CERTIFICATE" not in cert:
        raise ConfigError("SAML_IDP_CERT must be the identity provider's certificate in PEM form")
    return SamlSettings(
        idp_sso_url=_https(env["SAML_IDP_SSO_URL"].strip(), "SAML_IDP_SSO_URL", environment),
        idp_entity_id=env["SAML_IDP_ENTITY_ID"].strip(),
        idp_cert_pem=cert,
        sp_entity_id=env["SAML_SP_ENTITY_ID"].strip(),
        acs_url=_https(env["SAML_ACS_URL"].strip(), "SAML_ACS_URL", environment),
        frontend_url=_https(env["SSO_FRONTEND_URL"].strip(), "SSO_FRONTEND_URL", environment),
        id_attribute=env.get("SAML_ID_ATTRIBUTE", "").strip(),
        clock_skew_seconds=_int(env, "SAML_CLOCK_SKEW_SECONDS", 120, 0, 600),
    )


def _successfactors(env: Mapping[str, str], environment: str) -> SuccessFactorsSettings | None:
    if not _all_or_none(env, _SF_REQUIRED, "SuccessFactors"):
        return None
    key, cert = _pem(env["SF_SIGNING_KEY"]), _pem(env["SF_SIGNING_CERT"])
    if "PRIVATE KEY" not in key or "BEGIN CERTIFICATE" not in cert:
        raise ConfigError("SF_SIGNING_KEY and SF_SIGNING_CERT must be PEM text")
    return SuccessFactorsSettings(
        api_base_url=_https(env["SF_API_BASE_URL"].strip(), "SF_API_BASE_URL", environment),
        company_id=env["SF_COMPANY_ID"].strip(), client_id=env["SF_CLIENT_ID"].strip(), api_user=env["SF_API_USER"].strip(),
        signing_key_pem=key, signing_cert_pem=cert,
    )
