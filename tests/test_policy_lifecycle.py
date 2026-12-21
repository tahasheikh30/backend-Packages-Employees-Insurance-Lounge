"""Policies end: reminders go out as the end date nears, once each, and a policy whose last day has passed expires."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.domain.policy import reminder_due
from tests import factories as f
from tests.env import Env
from tests.w5 import Claims


@pytest.mark.parametrize("days_left, sent, expected", [
    (90, set(), None), (60, set(), 60), (45, set(), 60), (45, {60}, None), (30, {60}, 30), (12, {60, 30}, None),
    (7, {60, 30}, 7), (0, {60, 30, 7}, None), (3, {60, 30}, 7), (-1, set(), None),
])
def test_the_reminder_for_a_day(days_left, sent, expected):
    assert reminder_due(days_left, sent) == expected


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn))


def _end_in(w: Claims, policy_id: str, days: int) -> None:
    f.run(w.conn, "UPDATE policies SET start_date=%s, end_date=%s WHERE id=%s",
          (w.today - timedelta(days=400), w.today + timedelta(days=days), policy_id))


def _sent(w: Claims, template: str) -> list:
    w.env.container.notifications.deliver_due()
    return [m for m in w.env.notifier.sent if m[1] == template]


def test_a_reminder_goes_out_once_for_each_band(w):
    pid = w.policy()
    _end_in(w, pid, 29)
    assert w.env.container.policy_lifecycle.run_daily()["reminded"] == 1
    assert w.env.container.policy_lifecycle.run_daily()["reminded"] == 0           # a second run the same day sends nothing
    sent = _sent(w, "policy_renewal_due")
    assert len(sent) == 1 and sent[0][2]["days_left"] == 29 and sent[0][2]["policy_number"].startswith("POL-")
    w.env.clock.advance(days=22)                                                     # 7 days left: the next band
    assert w.env.container.policy_lifecycle.run_daily()["reminded"] == 1
    assert len(_sent(w, "policy_renewal_due")) == 2


def test_a_policy_far_from_its_end_gets_no_reminder(w):
    w.policy()
    assert w.env.container.policy_lifecycle.run_daily() == {"expired": 0, "reminded": 0}


def test_a_policy_past_its_last_day_expires_and_its_later_instalments_are_cancelled(w):
    pid = w.policy()
    _end_in(w, pid, -1)
    f.run(w.conn, "UPDATE deduction_lines SET period=%s WHERE id=(SELECT id FROM deduction_lines WHERE policy_id=%s ORDER BY period DESC LIMIT 1)",
          ((w.today + timedelta(days=700)).replace(day=1), pid))
    assert w.env.container.policy_lifecycle.run_daily()["expired"] == 1
    assert w.one("SELECT status FROM policies WHERE id=%s", (pid,)) == "expired"
    assert w.count("SELECT count(*) FROM deduction_lines WHERE policy_id=%s AND status='cancelled'", (pid,)) >= 1
    assert len(_sent(w, "policy_expired")) == 1
    assert w.env.container.policy_lifecycle.run_daily() == {"expired": 0, "reminded": 0}   # nothing left to do, nothing sent twice


def test_the_last_day_itself_is_still_in_force(w):
    pid = w.policy()
    _end_in(w, pid, 0)
    assert w.env.container.policy_lifecycle.run_daily()["expired"] == 0
    assert w.one("SELECT status FROM policies WHERE id=%s", (pid,)) == "active"


def test_an_expired_policy_can_still_ask_for_renewal_for_thirty_days(w):
    pid = w.policy()
    _end_in(w, pid, -1)
    w.env.container.policy_lifecycle.run_daily()
    ask = lambda: w.client.post(f"/api/policies/{pid}/renewal-request", headers=w.idem("amna"))  # noqa: E731
    assert ask().status_code == 201
    f.run(w.conn, "UPDATE policies SET end_date=%s WHERE id=%s", (w.today - timedelta(days=31), pid))
    assert ask().status_code == 409
