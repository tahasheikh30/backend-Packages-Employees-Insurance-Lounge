from __future__ import annotations

import pytest

from app.domain.preferences import DEFAULTS, merged
from app.domain.privileges import Preset
from tests import factories as f
from tests.env import Env


@pytest.fixture
def two(env: Env):
    co = f.company(env.conn, "alpha")
    a, b = env.employee("amna", co, "1", age=35), env.employee("bilal", co, "2", age=35)
    return env.sign_in(a), env.sign_in(b)


def test_a_new_account_starts_with_the_defaults(env, two):
    r = env.client.get("/api/me/preferences", headers=two[0])
    assert r.status_code == 200 and r.json() == DEFAULTS


def test_choices_are_saved_and_come_back_after_signing_in_again(env):
    co = f.company(env.conn, "alpha")
    acct = env.employee("amna", co, "1", age=35)
    h = env.sign_in(acct)
    r = env.client.patch("/api/me/preferences", headers=h, json={"theme": "dark", "density": "compact"})
    assert r.status_code == 200 and r.json() == {**DEFAULTS, "theme": "dark", "density": "compact"}
    again = env.sign_in(acct)                                                   # a new session, as on another device
    assert env.client.get("/api/me/preferences", headers=again).json()["theme"] == "dark"
    assert env.client.get("/api/me", headers=again).json()["preferences"]["density"] == "compact"


def test_a_change_only_touches_what_it_names(env, two):
    env.client.patch("/api/me/preferences", headers=two[0], json={"theme": "dark", "text_size": "large"})
    r = env.client.patch("/api/me/preferences", headers=two[0], json={"animations": False})
    assert r.json() == {**DEFAULTS, "theme": "dark", "text_size": "large", "animations": False}


def test_everyone_has_their_own_choices(env, two):
    env.client.patch("/api/me/preferences", headers=two[0], json={"theme": "dark"})
    assert env.client.get("/api/me/preferences", headers=two[1]).json()["theme"] == DEFAULTS["theme"]


def test_staff_can_save_choices_too(env):
    h = env.sign_in(env.staff("admin", Preset.GROUP_ADMIN))
    assert env.client.patch("/api/me/preferences", headers=h, json={"text_size": "large"}).json()["text_size"] == "large"


@pytest.mark.parametrize("body", [
    {}, {"theme": "purple"}, {"density": 3}, {"animations": "yes"}, {"text_size": "huge"}, {"colour": "red"}, {"theme": None},
])
def test_bad_choices_are_refused(env, two, body):
    assert env.client.patch("/api/me/preferences", headers=two[0], json=body).status_code == 422
    assert env.client.get("/api/me/preferences", headers=two[0]).json() == DEFAULTS


def test_you_must_be_signed_in(env):
    assert env.client.get("/api/me/preferences").status_code == 401
    assert env.client.patch("/api/me/preferences", json={"theme": "dark"}).status_code == 401


def test_damaged_saved_values_fall_back_to_the_defaults():
    assert merged({"theme": "neon", "density": "compact", "animations": "no", "junk": 1}, {}) == {**DEFAULTS, "density": "compact"}
    assert merged(None, {"theme": "dark"}) == {**DEFAULTS, "theme": "dark"}
