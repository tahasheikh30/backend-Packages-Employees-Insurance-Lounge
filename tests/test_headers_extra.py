"""ZAP asked for the Cross-Origin-Resource-Policy header; nothing else may embed our answers."""
from tests.env import Env


def test_cross_origin_resource_policy_is_set_on_every_kind_of_answer(conn):
    env = Env(conn)
    for r in (env.client.get("/api/health"), env.client.get("/api/me"), env.client.get("/api/nope"), env.client.post("/api/auth/login", json={})):
        assert r.headers["cross-origin-resource-policy"] == "same-origin"
        assert r.headers["x-permitted-cross-domain-policies"] == "none"
