"""Answers that must not be steered by the request's own headers."""
from __future__ import annotations


def test_a_trailing_slash_is_not_found_and_never_redirects_to_the_claimed_host(env):
    for path in ("/api/dashboard/", "/api/health/", "/api/me/"):
        r = env.client.get(path, headers={"Host": "evil.example", "X-Forwarded-Host": "evil.example"}, follow_redirects=False)
        assert r.status_code == 404 and "location" not in r.headers


def test_the_real_paths_still_answer(env):
    assert env.client.get("/api/health").status_code == 200
    assert env.client.get("/api/me").status_code == 401
