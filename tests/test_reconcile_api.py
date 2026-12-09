"""After payroll runs, HR reports which approved deductions were taken and which failed."""
from __future__ import annotations

import pytest

from tests import factories as f
from tests.env import Env
from tests.w4 import Flow


@pytest.fixture
def w(env: Env) -> Flow:
    return Flow(env)


def row(employee_no="A1", policy_number="A-0001", outcome="deducted"):
    return {"employee_no": employee_no, "policy_number": policy_number, "outcome": outcome}


def reconcile(w: Flow, results, period=None, who="hr_a", company=None, key=None):
    return w.client.post(f"/api/companies/{company or w.a}/deductions/reconcile", headers=w.idem(who, key),
                         json={"period": w.next_period() if period is None else period, "results": results})


def approved(w: Flow):
    """Amna and Carla each hold an issued policy with this month's line approved."""
    w.issued("amna", number="A-0001")
    w.issued("carla", number="A-0002")
    w.client.post(f"/api/companies/{w.a}/deductions/approve", headers=w.idem("hr_a"), json={"period": w.next_period()})


def statuses(w: Flow):
    return dict(f.rows(w.conn, "SELECT pol.policy_number, dl.status FROM deduction_lines dl JOIN policies pol ON pol.id=dl.policy_id "
                               "WHERE dl.period=%s", (w.next_period() + "-01",)))


def test_hr_marks_lines_deducted_and_failed(w):
    approved(w)
    r = reconcile(w, [row(), row("A2", "A-0002", "failed")])
    assert r.status_code == 200
    assert r.json() == {"period": w.next_period(), "deducted": 1, "failed": 1, "amount_deducted": "4000.00", "amount_failed": "4000.00",
                        "skipped": [], "remaining_approved": 0}
    assert statuses(w) == {"A-0001": "deducted", "A-0002": "failed"}
    assert f.one(w.conn, "SELECT deducted_at IS NOT NULL FROM deduction_lines dl JOIN policies p ON p.id=dl.policy_id WHERE p.policy_number='A-0001' AND dl.period=%s",
                 (w.next_period() + "-01",)) is True


def test_lines_not_mentioned_stay_approved_and_are_counted(w):
    approved(w)
    r = reconcile(w, [row()]).json()
    assert r["remaining_approved"] == 1 and statuses(w)["A-0002"] == "approved"


def test_unknown_and_unapproved_rows_are_skipped_with_a_reason_and_the_rest_applied(w):
    approved(w)
    w.issued("bilal", number="B-0001")                                   # another company's policy
    f.run(w.conn, "UPDATE deduction_lines SET status='cancelled' WHERE policy_id=(SELECT id FROM policies WHERE policy_number='A-0002') AND period=%s",
          (w.next_period() + "-01",))
    r = reconcile(w, [row("A1", "A-0001"), row("A2", "A-0002"), row("ZZ", "A-0001"), row("B1", "B-0001"), row("A1", "A-0001")]).json()
    assert r["deducted"] == 1
    assert r["skipped"] == [{"row": 2, "reason": "not_approved"}, {"row": 3, "reason": "not_found"}, {"row": 4, "reason": "not_found"},
                            {"row": 5, "reason": "duplicate"}]
    assert w.count("SELECT count(*) FROM deduction_lines dl JOIN policies p ON p.id=dl.policy_id WHERE p.policy_number='B-0001' AND dl.status<>'scheduled'") == 0


def test_a_line_already_deducted_cannot_be_changed_by_a_second_report(w):
    approved(w)
    reconcile(w, [row()])
    r = reconcile(w, [row(outcome="failed")]).json()
    assert r["failed"] == 0 and r["skipped"] == [{"row": 1, "reason": "not_approved"}] and statuses(w)["A-0001"] == "deducted"


def test_it_is_idempotent(w):
    approved(w)
    first = reconcile(w, [row()], key="recon-key-0001")
    again = reconcile(w, [row()], key="recon-key-0001")
    assert first.json() == again.json() and again.headers["idempotent-replayed"] == "true"
    assert reconcile(w, [row("A2", "A-0002")], key="recon-key-0001").status_code == 409


def test_only_the_chosen_month_is_touched(w):
    approved(w)
    reconcile(w, [row()], period="2031-01")
    assert statuses(w)["A-0001"] == "approved"


def test_it_is_audited_with_counts_only(w):
    approved(w)
    reconcile(w, [row()])
    d = f.one(w.conn, "SELECT details::text FROM audit_log WHERE action='deductions.reconciled'")
    assert "4000.00" in d and "A-0001" not in d and "Amna" not in d


@pytest.mark.parametrize("results", [[], [{}], [row(outcome="paid")], [row(outcome="")], [{"employee_no": "A1", "outcome": "deducted"}],
                                     [{**row(), "extra": 1}], [row("")], [row(policy_number="")], "x", None, [row()] * 5001])
def test_input_is_validated(w, results):
    approved(w)
    assert reconcile(w, results).status_code == 422 and statuses(w)["A-0001"] == "approved"


@pytest.mark.parametrize("period", ["", "2026", "2026-13", "bad"])
def test_the_period_is_checked(w, period):
    assert reconcile(w, [row()], period=period).status_code == 422


def test_needs_a_key_and_the_right_company_and_role(w):
    approved(w)
    assert w.client.post(f"/api/companies/{w.a}/deductions/reconcile", headers=w.tok("hr_a"), json={"period": w.next_period(), "results": [row()]}).status_code == 422
    assert reconcile(w, [row()], who="hr_b", company=w.a).status_code == 403
    assert reconcile(w, [row()], who="hr_a", company=w.b).status_code == 403
    for who in ("amna", "uw_g"):
        assert reconcile(w, [row()], who=who).status_code == 403
    assert statuses(w)["A-0001"] == "approved"
    assert reconcile(w, [row()], who="group").status_code == 200
