from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.factory import create_app
from app.middleware.security import SECURITY_HEADERS
from tests.conftest import valid_env


def make(**over: str) -> TestClient:
    env = valid_env()
    env.update(over)
    app = create_app(Settings.from_env(env))

    @app.get("/api/_t/notfound")
    def _nf():
        raise NotFound("Thing not found")

    @app.get("/api/_t/conflict")
    def _cf():
        raise Conflict("Already exists")

    @app.get("/api/_t/invalid")
    def _iv():
        raise ValidationFailed("Bad value")

    @app.get("/api/_t/boom")
    def _boom():
        raise RuntimeError("secret internal detail: password=hunter2")

    return TestClient(app, raise_server_exceptions=False)


def test_health():
    r = make().get("/api/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/api/health", "/api/_t/notfound", "/api/_t/boom", "/api/nope"])
def test_security_headers_on_every_response(path):
    r = make().get(path)
    for name, value in SECURITY_HEADERS.items():
        assert r.headers[name.decode()] == value.decode()


@pytest.mark.parametrize("url", ["/api/health?x=%00", "/api/health?x=a%00b", "/api/%00", "/api/health/%00abc"])
def test_nul_byte_gets_400_not_500(url):
    r = make().get(url)
    assert r.status_code == 400 and r.json()["code"] == "bad_request"


def test_app_errors_map_to_their_status():
    c = make()
    assert c.get("/api/_t/notfound").status_code == 404
    assert c.get("/api/_t/conflict").status_code == 409
    r = c.get("/api/_t/invalid")
    assert r.status_code == 422 and r.json() == {"detail": "Bad value", "code": "validation_failed"}


def test_unhandled_error_leaks_nothing():
    r = make().get("/api/_t/boom")
    assert r.status_code == 500
    assert r.json() == {"detail": "Internal server error", "code": "internal_error"}
    assert "hunter2" not in r.text and "RuntimeError" not in r.text


def test_docs_are_off_by_default():
    c = make()
    for path in ("/api/docs", "/docs", "/redoc", "/api/openapi.json", "/openapi.json"):
        assert c.get(path).status_code == 404


def test_docs_can_be_enabled_explicitly():
    c = make(ENABLE_DOCS="true")
    assert c.get("/api/openapi.json").status_code == 200


def test_cors_allows_only_the_configured_origin():
    c = make()
    ok = c.options("/api/health", headers={"Origin": "https://lounge.example.org", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "https://lounge.example.org"
    bad = c.options("/api/health", headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in bad.headers


def test_unknown_methods_are_refused():
    assert make().request("TRACE", "/api/health").status_code in (405, 404)
    assert make().post("/api/health").status_code == 405


def test_ready_answers_only_when_the_database_does():
    assert make().get("/api/ready").status_code == 503      # no container wired: not ready


def test_ready_is_ok_with_a_working_database(conn):
    from tests.env import Env
    r = Env(conn).client.get("/api/ready")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
