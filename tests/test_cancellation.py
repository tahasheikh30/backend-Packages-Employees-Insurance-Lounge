"""Cancelling a policy: free look, pro rata, the instalments that stop, and who may do it."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.domain.cancellation import FREE_LOOK, PRO_RATA, check_effective_date, settle
from app.domain.errors import Conflict, ValidationFailed
from tests import factories as f
from tests.env import Env
from tests.w5 import Claims

D = date(2026, 1, 1)
END = date(2026, 12, 31)           # 365 days


def _settle(effective, collected, claims=False, issued=D, premium="1200.00"):
    return settle(start=D, end=END, issued_on=issued, effective=effective, term_premium=Decimal(premium),
                  collected=Decimal(collected), claims_made=claims)


def test_within_the_free_look_everything_collected_is_returned():
    s = _settle(D + timedelta(days=7), "200.00")
    assert (s.basis, s.earned, s.refund, s.shortfall) == (FREE_LOOK, 0, Decimal("200.00"), 0)


def test_a_claim_ends_the_free_look():
    assert _settle(D + timedelta(days=5), "200.00", claims=True).basis == PRO_RATA


def test_the_free_look_is_seven_days_from_issue():
    assert _settle(D + timedelta(days=7), "200.00").basis == FREE_LOOK
    assert _settle(D + timedelta(days=8), "200.00").basis == PRO_RATA


def test_after_the_free_look_the_insurer_keeps_the_days_covered():
    s = _settle(D + timedelta(days=73), "500.00")       # 73 of 365 days = a fifth of 1200
    assert s.basis == PRO_RATA and s.earned == Decimal("240.00") and s.refund == Decimal("260.00") and s.shortfall == 0


def test_when_more_is_earned_than_collected_nothing_is_returned_and_the_gap_is_shown():
    s = _settle(D + timedelta(days=182), "100.00")
    assert s.refund == 0 and s.shortfall == s.earned - Decimal("100.00") and s.shortfall > 0


def test_rounding_is_to_the_paisa():
    s = _settle(D + timedelta(days=30), "0", premium="1000.00")
    assert s.earned == Decimal("82.19")                  # 1000 * 30 / 365


@pytest.mark.parametrize("effective, error", [(D - timedelta(days=1), ValidationFailed), (date(2026, 6, 2), ValidationFailed),
                                              (date(2027, 2, 1), Conflict)])
def test_the_cancellation_date_must_fall_inside_the_term_and_not_be_in_the_future(effective, error):
    with pytest.raises(error):
        check_effective_date(D, END, effective, today=date(2026, 6, 1) if effective != date(2027, 2, 1) else date(2027, 3, 1))


@pytest.fixture
def w(conn) -> Claims:
    return Claims(Env(conn, UNDERWRITING_EMAIL="uw@example.com"))


def _ask(w, pid, who="amna", reason="I no longer need it"):
    return w.client.post(f"/api/policies/{pid}/cancellation-request", headers=w.idem(who), json={"reason": reason})


def _cancel(w, pid, version, uw="uw_g", **over):
    return w.client.post(f"/api/underwriting/policies/{pid}/cancel", headers=w.tok(uw), json={"version": version, **over})


def _ver(w, pid):
    return w.one("SELECT version FROM policies WHERE id=%s", (pid,))


def _deduct(w, pid, n):
    f.run(w.conn, "UPDATE deduction_lines SET status='deducted' WHERE id IN "
                  "(SELECT id FROM deduction_lines WHERE policy_id=%s ORDER BY period LIMIT %s)", (pid, n))


def test_the_employee_asks_and_underwriting_sees_the_reason_but_the_email_does_not(w):
    pid = w.policy()
    assert _ask(w, pid).status_code == 201
    assert _ask(w, pid).status_code == 409                                      # asked once already
    assert w.one("SELECT status FROM policies WHERE id=%s", (pid,)) == "active"    # nothing changes until underwriting acts
    w.env.container.notifications.deliver_due()
    mail = [m for m in w.env.notifier.sent if m[1] == "staff_cancellation_request"]
    assert len(mail) == 1 and "no longer need" not in str(mail[0][2])
    rows = w.client.get("/api/underwriting/cancellation-requests", headers=w.tok("uw_g")).json()
    assert [r["reason"] for r in rows] == ["I no longer need it"]


def test_someone_elses_policy_cannot_be_cancelled_by_asking(w):
    pid = w.policy("amna")
    assert _ask(w, pid, who="carla").status_code == 404


def test_free_look_cancellation_returns_what_was_deducted_and_stops_the_rest(w):
    pid = w.policy()
    _deduct(w, pid, 2)
    collected = w.one("SELECT sum(amount) FROM deduction_lines WHERE policy_id=%s AND status='deducted'", (pid,))
    preview = w.client.get(f"/api/underwriting/policies/{pid}/cancel-preview", headers=w.tok("uw_g")).json()
    assert preview["basis"] == "free_look" and Decimal(preview["refund"]) == collected
    r = _cancel(w, pid, _ver(w, pid), note="Employee request")
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and Decimal(r.json()["refund"]) == collected
    assert w.one("SELECT status FROM policies WHERE id=%s", (pid,)) == "cancelled"
    assert w.count("SELECT count(*) FROM deduction_lines WHERE policy_id=%s AND status='scheduled'", (pid,)) == 0
    assert w.count("SELECT count(*) FROM deduction_lines WHERE policy_id=%s AND status='cancelled'", (pid,)) > 0
    w.env.container.notifications.deliver_due()
    mail = [m for m in w.env.notifier.sent if m[1] == "policy_cancelled"][0]
    assert mail[2]["basis"] == "free_look" and Decimal(mail[2]["refund"]) == collected
    card = w.client.get(f"/api/policies/{pid}", headers=w.tok("amna")).json()
    assert card["status"] == "cancelled" and card["cancellation"]["basis"] == "free_look"


def test_after_the_free_look_it_is_pro_rata_from_the_chosen_date(w):
    pid = w.policy()
    f.run(w.conn, "UPDATE policies SET issued_at=%s, start_date=%s, end_date=%s WHERE id=%s",
          (w.env.clock.now() - timedelta(days=100), w.today - timedelta(days=100), w.today + timedelta(days=264), pid))
    _deduct(w, pid, 3)
    r = _cancel(w, pid, _ver(w, pid), effective_date=(w.today - timedelta(days=50)).isoformat()).json()
    assert r["basis"] == "pro_rata"
    assert Decimal(r["earned"]) == (Decimal(r["term_premium"]) * 50 / 365).quantize(Decimal("0.01"))
    assert Decimal(r["refund"]) == max(Decimal(r["collected"]) - Decimal(r["earned"]), 0)


def test_a_claim_on_the_policy_ends_the_free_look(w):
    pid = w.policy()
    assert w.client.post("/api/claims", headers=w.idem("amna"), json=w.body(pid)).status_code == 201
    assert w.client.get(f"/api/underwriting/policies/{pid}/cancel-preview", headers=w.tok("uw_g")).json()["basis"] == "pro_rata"


def test_a_deduction_in_flight_blocks_cancellation_and_a_stale_version_is_refused(w):
    pid = w.policy()
    assert _cancel(w, pid, _ver(w, pid) + 5).status_code == 409
    f.run(w.conn, "UPDATE deduction_lines SET status='approved', approved_by=(SELECT id FROM users LIMIT 1), approved_at=now() WHERE id=(SELECT id FROM deduction_lines WHERE policy_id=%s LIMIT 1)", (pid,))
    r = _cancel(w, pid, _ver(w, pid))
    assert r.status_code == 409 and "payroll" in r.text.lower()


def test_only_the_providers_own_underwriter_can_cancel_and_only_once(w):
    pid = w.policy()
    assert _cancel(w, pid, _ver(w, pid), uw="uw_l").status_code == 404           # the life underwriter has no grant on this provider
    assert _cancel(w, pid, _ver(w, pid)).status_code == 200
    assert _cancel(w, pid, _ver(w, pid)).status_code == 409
    assert _ask(w, pid).status_code == 409


def test_the_employee_cannot_use_the_underwriting_endpoints(w):
    pid = w.policy()
    assert w.client.post(f"/api/underwriting/policies/{pid}/cancel", headers=w.tok("amna"), json={"version": 1}).status_code == 403
