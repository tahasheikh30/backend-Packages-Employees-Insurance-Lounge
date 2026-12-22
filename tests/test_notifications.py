from __future__ import annotations

import pytest

from app.domain.privileges import Preset
from app.repositories.unit_of_work import UnitOfWork
from tests import factories as f
from tests.env import Env


def enqueue(env: Env, n: int = 1, template: str = "otp_login", **payload):
    with UnitOfWork(env.container.db) as uow:
        for i in range(n):
            uow.outbox.enqueue(f"user{i}@example.com", template, payload or {"code": "123456", "minutes": 10}, env.clock.now())


def status(env):
    with env.conn.cursor() as cur:
        cur.execute("SELECT status, attempts, payload::text FROM notifications_outbox ORDER BY created_at, recipient")
        return cur.fetchall()


def test_delivery_sends_and_scrubs_the_payload(env):
    enqueue(env, 3)
    assert env.container.notifications.deliver_due() == 3
    assert [(s, p) for s, _, p in status(env)] == [("sent", "{}")] * 3
    assert [m[0] for m in env.notifier.sent] == ["user0@example.com", "user1@example.com", "user2@example.com"]


def test_nothing_is_sent_twice(env):
    enqueue(env, 2)
    env.container.notifications.deliver_due()
    assert env.container.notifications.deliver_due() == 0 and len(env.notifier.sent) == 2


def test_a_failure_is_retried_later_with_backoff_and_does_not_stop_the_batch(env):
    enqueue(env, 3)
    env.notifier.fail_next = 1
    assert env.container.notifications.deliver_due() == 2
    assert [s for s, _, _ in status(env)].count("sent") == 2
    assert env.container.notifications.deliver_due() == 0                  # not due again yet
    env.clock.advance(minutes=3)
    assert env.container.notifications.deliver_due() == 1
    assert {s for s, _, _ in status(env)} == {"sent"}


def test_it_gives_up_after_five_attempts_and_scrubs_the_payload(env):
    enqueue(env, 1, code="654321", minutes=10)
    env.notifier.fail_next = 99
    for _ in range(6):
        env.container.notifications.deliver_due()
        env.clock.advance(hours=1)
    (state, attempts, payload), = status(env)
    assert state == "failed" and attempts == 5 and payload == "{}"


def test_the_batch_size_limit_is_respected(env):
    enqueue(env, 5)
    assert env.container.notifications.deliver_due(limit=2) == 2
    assert env.container.notifications.deliver_due(limit=10) == 3


def test_emails_for_sign_in_codes_go_out_after_the_request(env):
    co = f.company(env.conn, "alpha")
    env.staff("hr", Preset.COMPANY_HR, companies=(co,))
    before = len(env.notifier.sent)
    r = env.start_login("hr")
    assert r.status_code == 200 and len(env.notifier.sent) == before + 1


def test_a_down_mail_server_does_not_break_login_but_the_code_is_retried(env):
    from app.domain.privileges import Preset
    co = f.company(env.conn, "alpha")
    env.staff("hr", Preset.COMPANY_HR, companies=(co,))
    env.notifier.fail_next = 1
    r = env.start_login("hr")
    assert r.status_code == 200 and not env.notifier.sent
    env.clock.advance(minutes=3)
    assert env.container.notifications.deliver_due() == 1
    code = env.last_code()
    ok = env.client.post("/api/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": code})
    assert ok.status_code == 200


def test_no_transaction_is_open_while_the_mail_server_is_being_talked_to(env, monkeypatch):
    """A slow mail server must not hold a database connection, and a cut transaction must not cause the same email twice."""
    enqueue(env, 2)
    depth: list[int] = []
    monkeypatch.setattr(env.notifier, "send", lambda *_: depth.append(len(env.container.db._stack)))
    assert env.container.notifications.deliver_due() == 2 and depth == [0, 0]


def test_an_email_is_retried_when_its_sender_died_before_marking_it(env, monkeypatch):
    class Killed(BaseException):
        pass

    def die(*_):
        raise Killed
    enqueue(env, 1)
    with monkeypatch.context() as m:
        m.setattr(env.notifier, "send", die)
        with pytest.raises(Killed):
            env.container.notifications.deliver_due()
    assert env.container.notifications.deliver_due() == 0                  # another sender may still have it
    env.clock.advance(minutes=6)
    assert env.container.notifications.deliver_due() == 1


def test_an_email_queued_while_every_sender_is_busy_is_picked_up_by_one_of_them(env, monkeypatch):
    svc = env.container.notifications
    svc._senders = type(svc._senders)(1)
    real, nested = env.notifier.send, []

    def send(*a):
        if not nested:
            enqueue(env, 1)
            nested.append(svc.deliver_due())                               # the only sender is this one: returns at once
        real(*a)
    monkeypatch.setattr(env.notifier, "send", send)
    enqueue(env, 1)
    assert svc.deliver_due() == 2 and nested == [0]
