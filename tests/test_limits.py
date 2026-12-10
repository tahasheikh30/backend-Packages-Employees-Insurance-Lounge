from __future__ import annotations

from app.domain.privileges import Preset
from app.middleware.security import SECURITY_HEADERS
from tests import factories as f
from tests.env import Env


def test_general_rate_limit_returns_429_with_retry_after_and_headers(conn):
    env = Env(conn, RATE_LIMIT_PER_IP="10")
    codes = [env.client.get("/api/health").status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and codes[10:] == [429, 429]
    r = env.client.get("/api/health")
    assert int(r.headers["retry-after"]) >= 1 and r.json()["code"] == "rate_limited"
    for name, value in SECURITY_HEADERS.items():
        assert r.headers[name.decode()] == value.decode()                 # error responses are hardened too


def test_auth_endpoints_have_a_stricter_limit_than_the_rest(conn):
    env = Env(conn, AUTH_RATE_LIMIT_PER_IP="5")
    codes = [env.client.post("/api/auth/login", json={"identifier": "x@y.z", "password": "pw"}).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]
    assert env.client.get("/api/health").status_code == 200               # other routes are unaffected


def test_a_forged_forwarded_header_does_not_dodge_the_limit(conn):
    env = Env(conn, AUTH_RATE_LIMIT_PER_IP="5", TRUSTED_PROXIES="1")
    codes = [env.client.post("/api/auth/login", headers={"X-Forwarded-For": f"6.6.6.{i}, 203.0.113.9"},
                             json={"identifier": "x@y.z", "password": "pw"}).status_code for i in range(8)]
    assert codes.count(429) == 3                                          # the trusted (last) entry never changed


def test_without_a_trusted_proxy_the_header_is_ignored(conn):
    env = Env(conn, AUTH_RATE_LIMIT_PER_IP="5", TRUSTED_PROXIES="0")
    codes = [env.client.post("/api/auth/login", headers={"X-Forwarded-For": f"6.6.6.{i}"},
                             json={"identifier": "x@y.z", "password": "pw"}).status_code for i in range(8)]
    assert codes.count(429) == 3


def test_oversized_json_bodies_are_refused_by_declared_length(conn):
    env = Env(conn, MAX_BODY_BYTES="2048")
    r = env.client.post("/api/auth/login", json={"identifier": "a", "password": "x" * 5000})
    assert r.status_code == 413 and r.json()["code"] == "payload_too_large"


def test_oversized_bodies_are_refused_even_without_a_content_length(conn):
    env = Env(conn, MAX_BODY_BYTES="2048")

    def chunks():
        for _ in range(10):
            yield b'{"identifier": "' + b"a" * 500 + b'"'
    r = env.client.post("/api/auth/login", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_a_bad_content_length_is_a_clean_400(conn):
    env = Env(conn)
    r = env.client.post("/api/auth/login", content=b"{}", headers={"Content-Length": "abc", "Content-Type": "application/json"})
    assert r.status_code in (400, 422)


def test_the_upload_endpoint_allows_larger_bodies_than_json_endpoints(conn):
    env = Env(conn, MAX_BODY_BYTES="2048")
    co = f.company(conn, "alpha")
    h = env.sign_in(env.staff("hr", Preset.COMPANY_HR, companies=(co,)))
    r = env.client.post(f"/api/companies/{co}/employments/upload", headers=h,
                        files={"file": ("x.xlsx", b"PK" + b"0" * 5000, "application/octet-stream")})
    assert r.status_code == 422                                           # reached the handler: refused as a bad file, not as too large


def test_nul_bytes_in_a_json_body_are_a_422_not_a_500(conn):
    env = Env(conn)
    r = env.client.post("/api/auth/login", content=b'{"identifier": "a\\u0000b", "password": "x"}', headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_malformed_json_is_a_422_not_a_500(conn):
    env = Env(conn)
    for raw in (b"{", b"[]", b"null", b'"text"', b"\xff\xfe", b""):
        r = env.client.post("/api/auth/login", content=raw, headers={"Content-Type": "application/json"})
        assert r.status_code == 422, raw


def test_deeply_nested_json_does_not_crash_the_server(conn):
    env = Env(conn, MAX_BODY_BYTES="1000000")
    r = env.client.post("/api/auth/login", content=b"[" * 50000 + b"]" * 50000, headers={"Content-Type": "application/json"})
    assert r.status_code in (400, 413, 422)


def test_other_content_types_are_refused(conn):
    env = Env(conn)
    r = env.client.post("/api/auth/login", content=b"identifier=a&password=b", headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 422


def test_unsupported_methods_are_405(conn):
    env = Env(conn)
    assert env.client.delete("/api/auth/login").status_code == 405
    assert env.client.put("/api/me").status_code == 405
