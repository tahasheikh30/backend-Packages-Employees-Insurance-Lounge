from __future__ import annotations

import base64

import pytest

from app.config import Settings
from app.domain.errors import ConfigError
from tests.conftest import valid_env


def env(**over: str) -> dict[str, str]:
    e = valid_env()
    e.update(over)
    return e


def test_valid_settings_load():
    s = Settings.from_env(valid_env())
    assert s.environment == "test" and s.enable_docs is False and s.trusted_proxies == 1
    assert s.cors_origins == ("https://lounge.example.org",)
    assert len(s.field_encryption_key) == 32


def test_settings_are_immutable():
    s = Settings.from_env(valid_env())
    with pytest.raises(Exception):
        s.enable_docs = True  # type: ignore[misc]


@pytest.mark.parametrize("secret", ["", "short", "x" * 31])
def test_short_jwt_secret_refuses_to_start(secret):
    with pytest.raises(ConfigError):
        Settings.from_env(env(JWT_SECRET=secret))


def test_missing_jwt_secret_refuses_to_start():
    e = valid_env()
    del e["JWT_SECRET"]
    with pytest.raises(ConfigError):
        Settings.from_env(e)


@pytest.mark.parametrize("name", ["FIELD_ENCRYPTION_KEY", "BLIND_INDEX_KEY"])
@pytest.mark.parametrize("bad", ["", "not base64!!", base64.b64encode(b"short").decode(), base64.b64encode(b"x" * 33).decode()])
def test_bad_keys_refuse_to_start(name, bad):
    with pytest.raises(ConfigError):
        Settings.from_env(env(**{name: bad}))


@pytest.mark.parametrize("url", ["", "mysql://x", "sqlite:///a.db", "http://x"])
def test_database_url_must_be_postgres(url):
    with pytest.raises(ConfigError):
        Settings.from_env(env(DATABASE_URL=url))


def test_wildcard_cors_is_refused():
    with pytest.raises(ConfigError):
        Settings.from_env(env(CORS_ORIGINS="*"))
    with pytest.raises(ConfigError):
        Settings.from_env(env(CORS_ORIGINS="https://a.example.org, *"))


@pytest.mark.parametrize("word", ["yes", "on", "1", "0", "maybe", "y", "2"])
def test_booleans_accept_only_true_or_false(word):
    """The Attendance app accepted yes/on/1 (ATT-10). Here those are refused."""
    with pytest.raises(ConfigError):
        Settings.from_env(env(ENABLE_DOCS=word))


@pytest.mark.parametrize("word,expected", [("true", True), ("false", False), ("True", True), (" FALSE ", False)])
def test_true_and_false_are_accepted(word, expected):
    assert Settings.from_env(env(ENABLE_DOCS=word)).enable_docs is expected


@pytest.mark.parametrize("name,value", [("TRUSTED_PROXIES", "9"), ("TRUSTED_PROXIES", "-1"), ("SESSION_HOURS", "0"),
                                        ("OTP_TTL_SECONDS", "5"), ("OTP_MAX_ATTEMPTS", "100"), ("OTP_RESEND_SECONDS", "x")])
def test_integer_settings_are_range_checked(name, value):
    with pytest.raises(ConfigError):
        Settings.from_env(env(**{name: value}))


# ---------------------------------------------------------------- week 2 settings
def test_console_notifier_is_refused_in_production():
    with pytest.raises(ConfigError):
        Settings.from_env(env(ENVIRONMENT="production", NOTIFIER="console"))


def test_smtp_notifier_needs_a_host_and_sender():
    base = {k: v for k, v in valid_env().items() if k != "NOTIFIER"}
    with pytest.raises(ConfigError):
        Settings.from_env(base)                                   # default is smtp, but no host
    with pytest.raises(ConfigError):
        Settings.from_env({**base, "SMTP_HOST": "mail.example.org"})
    s = Settings.from_env({**base, "SMTP_HOST": "mail.example.org", "SMTP_FROM": "lounge@example.org"})
    assert s.notifier == "smtp" and s.smtp_port == 587


def test_unknown_notifier_is_refused():
    with pytest.raises(ConfigError):
        Settings.from_env(env(NOTIFIER="carrier-pigeon"))


@pytest.mark.parametrize("name,value", [("BCRYPT_ROUNDS", "3"), ("BCRYPT_ROUNDS", "20"), ("RATE_LIMIT_PER_IP", "1"),
                                        ("AUTH_RATE_LIMIT_PER_IP", "0"), ("MAX_BODY_BYTES", "10"), ("SMTP_PORT", "70000")])
def test_week_2_integer_settings_are_range_checked(name, value):
    with pytest.raises(ConfigError):
        Settings.from_env(env(**{name: value}))


def test_production_defaults_are_safe():
    base = {k: v for k, v in valid_env().items() if k != "BCRYPT_ROUNDS"}
    own_keys = {"FIELD_ENCRYPTION_KEY": base64.b64encode(b"r" * 32).decode(), "BLIND_INDEX_KEY": base64.b64encode(b"s" * 32).decode()}
    s = Settings.from_env({**base, **own_keys, "ENVIRONMENT": "production", "NOTIFIER": "smtp", "SMTP_HOST": "m.example.org", "SMTP_FROM": "a@b.org"})
    assert s.bcrypt_rounds == 12 and s.enable_docs is False and s.max_body_bytes == 1_048_576


# ------------------------------------------------------------------ SAP settings
PEM = "-----BEGIN CERTIFICATE-----\\nAAAA\\n-----END CERTIFICATE-----"
SAML = {"SAML_IDP_SSO_URL": "https://idp.example.com/sso", "SAML_IDP_ENTITY_ID": "https://idp.example.com", "SAML_IDP_CERT": PEM,
        "SAML_SP_ENTITY_ID": "https://lounge.example.org/saml", "SAML_ACS_URL": "https://lounge.example.org/api/auth/sso/acs",
        "SSO_FRONTEND_URL": "https://lounge.example.org"}
SF = {"SF_API_BASE_URL": "https://api.sf.example.com", "SF_COMPANY_ID": "packages", "SF_CLIENT_ID": "abc", "SF_API_USER": "svc",
      "SF_SIGNING_KEY": "-----BEGIN PRIVATE KEY-----\\nAAAA\\n-----END PRIVATE KEY-----", "SF_SIGNING_CERT": PEM}


def test_sap_is_off_by_default():
    s = Settings.from_env(valid_env())
    assert s.saml is None and s.successfactors is None


def test_complete_saml_and_sf_settings_load_and_unescape_pem():
    s = Settings.from_env(env(**SAML, **SF))
    assert s.saml and s.saml.idp_cert_pem.startswith("-----BEGIN CERTIFICATE-----\nAAAA")
    assert s.saml.clock_skew_seconds == 120 and s.successfactors and s.successfactors.company_id == "packages"


@pytest.mark.parametrize("group", [SAML, SF])
def test_a_partial_sap_configuration_is_refused(group):
    first = next(iter(group))
    with pytest.raises(ConfigError):
        Settings.from_env(env(**{first: group[first]}))


def test_sap_urls_must_be_https_in_production():
    with pytest.raises(ConfigError):
        Settings.from_env(env(**{**SAML, "SAML_IDP_SSO_URL": "http://idp.example.com/sso", "ENVIRONMENT": "production"}))


def test_clock_skew_is_bounded():
    with pytest.raises(ConfigError):
        Settings.from_env(env(**{**SAML, "SAML_CLOCK_SKEW_SECONDS": "9999"}))


# ------------------------------------------------------------------ the public demo keys
def test_production_refuses_the_public_demo_keys():
    base = {**valid_env(), "ENVIRONMENT": "production", "NOTIFIER": "smtp", "SMTP_HOST": "m.example.org", "SMTP_FROM": "a@b.org"}
    with pytest.raises(ConfigError, match="demo"):
        Settings.from_env(base)                                    # valid_env() uses the same keys as demo/demo.env
    for name in ("FIELD_ENCRYPTION_KEY", "BLIND_INDEX_KEY"):
        other = {**base, "FIELD_ENCRYPTION_KEY": base64.b64encode(b"r" * 32).decode(), "BLIND_INDEX_KEY": base64.b64encode(b"s" * 32).decode()}
        other[name] = valid_env()[name]                           # even one demo key is enough to refuse
        with pytest.raises(ConfigError, match="demo"):
            Settings.from_env(other)


def test_production_accepts_its_own_keys():
    own = {**valid_env(), "ENVIRONMENT": "production", "NOTIFIER": "smtp", "SMTP_HOST": "m.example.org", "SMTP_FROM": "a@b.org",
           "FIELD_ENCRYPTION_KEY": base64.b64encode(b"r" * 32).decode(), "BLIND_INDEX_KEY": base64.b64encode(b"s" * 32).decode()}
    assert Settings.from_env(own).environment == "production"
