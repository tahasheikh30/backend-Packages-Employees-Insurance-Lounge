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
