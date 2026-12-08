"""What company HR sees and does: enrollments, the deduction schedule for a month, and approving that month.
Every read and write is limited to the company in the path, and HR never sees medical or identity details."""
from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest

from tests import factories as f
from tests.env import Env
from tests.w4 import MOTOR, TERM, Flow


@pytest.fixture
def w(env: Env) -> Flow:
    return Flow(env)


def enrol(w: Flow, who="hr_a", company=None, **params):
    return w.client.get(f"/api/companies/{company or w.a}/enrollments", headers=w.tok(who), params=params)


def deds(w: Flow, period, who="hr_a", company=None, **params):
    return w.client.get(f"/api/companies/{company or w.a}/deductions", headers=w.tok(who), params={"period": period, **params})


def approve(w: Flow, period, who="hr_a", company=None, key=None):
    return w.client.post(f"/api/companies/{company or w.a}/deductions/approve", headers=w.idem(who, key), json={"period": period})


# ================================================================ enrollments
def test_hr_sees_only_their_companys_enrollments(w):
    mine = w.submitted("amna")
    w.submitted("bilal")
    r = enrol(w).json()
    assert r["total"] == 1 and [i["application_id"] for i in r["items"]] == [mine]
    assert enrol(w, "hr_b", w.b).json()["total"] == 1 and enrol(w, "group", w.b).json()["total"] == 1


def test_an_enrollment_row_has_operational_facts_only(w):
    w.issued("amna", number="POL-77")
    item = enrol(w).json()["items"][0]
    assert item["employee_name"] == "Amna" and item["employee_no"] == "A1" and item["product"].startswith("Motor") and item["plan"] == "Comprehensive"
    assert item["application_status"] == "issued" and item["policy_number"] == "POL-77" and item["policy_status"] == "active"
    assert item["premium_net"] == "48000.00" and item["frequency"] == "monthly" and item["instalment_amount"] == "4000.00" and item["members_count"] == 1
    text = str(item).lower()
    for hidden in ("cnic", "inputs", "vehicle", "details", "date_of_birth", "review_note", "full_name"):
        assert hidden not in text


def test_hr_never_sees_dependent_names_or_the_answers_in_the_form(w):
    child = f.one(w.conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'child','Sana Raza',%s) RETURNING id",
                  (w.person_of("amna"), w.env.dob_for_age(8)))
    w.submitted("amna", {"plan": ("health-takaful", "silver"), "inputs": {}, "frequency": "monthly"}, member_ids=[str(child)])
    r = enrol(w)
    assert "Sana" not in r.text and r.json()["items"][0]["members_count"] == 2


def test_the_default_list_is_open_and_issued_work_and_a_filter_can_show_the_rest(w):
    kept, dropped, turned_down = w.submitted("amna"), w.submitted("carla"), w.submitted("amna")
    w.client.post(f"/api/applications/{dropped}/withdraw", headers=w.tok("carla"))
    w.step(turned_down, "start-review")
    w.step(turned_down, "reject", note="No")
    assert {i["application_id"] for i in enrol(w).json()["items"]} == {kept}
    assert [i["application_id"] for i in enrol(w, status="withdrawn").json()["items"]] == [dropped]
    assert [i["application_id"] for i in enrol(w, status="rejected").json()["items"]] == [turned_down]


def test_enrollments_can_be_searched_and_paged(w):
    ids = [w.submitted("amna"), w.submitted("carla"), w.submitted("amna")]
    assert enrol(w, q="carla").json()["total"] == 1 and enrol(w, q="A2").json()["total"] == 1 and enrol(w, q="nobody").json()["total"] == 0
    page = enrol(w, limit=2).json()
    rest = enrol(w, limit=2, offset=2).json()
    assert page["total"] == rest["total"] == 3 and len(page["items"]) == 2 and len(rest["items"]) == 1
    assert {i["application_id"] for i in page["items"] + rest["items"]} == set(ids)


@pytest.mark.parametrize("params", [{"status": "bogus"}, {"limit": 0}, {"limit": 201}, {"offset": -1}, {"q": "x" * 300}])
def test_enrollment_parameters_are_validated(w, params):
    assert enrol(w, **params).status_code == 422


def test_enrollment_search_treats_wildcards_as_plain_text(w):
    w.submitted("amna")
    assert enrol(w, q="%").json()["total"] == 0 and enrol(w, q="_").json()["total"] == 0 and enrol(w, q="' OR 1=1 --").json()["total"] == 0


def test_hr_cannot_read_another_companys_enrollments_even_by_guessing(w):
    w.submitted("bilal")
    assert enrol(w, "hr_a", w.b).status_code == 403
    assert enrol(w, "hr_a", uuid4()).status_code == 403
    assert enrol(w, "amna").status_code == 403 and enrol(w, "uw_g").status_code == 403


# ================================================================ the schedule for a month
def test_hr_sees_the_deductions_due_in_a_month_with_a_total(w):
    w.issued("amna", number="A-0001")
    c_app = w.approved("carla")
    w.consent(c_app, "carla")
    w.issue(c_app, number="A-0002")
    r = deds(w, w.next_period()).json()
    assert r["period"] == w.next_period() and r["total"] == 2 and r["amount_total"] == "8000.00"
    assert r["by_status"] == {"scheduled": 2} and len(r["items"]) == 2
    row = sorted(r["items"], key=lambda i: i["employee_no"])[0]
    assert (row["employee_no"], row["employee_name"], row["policy_number"], row["amount"], row["status"]) == ("A1", "Amna", "A-0001", "4000.00", "scheduled")
    assert row["product"].startswith("Motor") and "cnic" not in str(row).lower()


def test_a_company_never_sees_another_companys_lines(w):
    w.issued("amna", number="A-0001")
    w.issued("bilal", number="B-0001")
    mine, theirs = deds(w, w.next_period()).json(), deds(w, w.next_period(), "hr_b", w.b).json()
    assert [i["policy_number"] for i in mine["items"]] == ["A-0001"] and [i["policy_number"] for i in theirs["items"]] == ["B-0001"]
    assert deds(w, w.next_period(), "hr_a", w.b).status_code == 403


def test_a_month_with_nothing_due_is_an_empty_list(w):
    r = deds(w, "2031-05").json()
    assert r == {"period": "2031-05", "total": 0, "amount_total": "0.00", "by_status": {}, "items": []}


@pytest.mark.parametrize("period", ["", "2026", "2026-13", "2026-1", "2026-12-01", "abc", "0000-01", "2026-12 "])
def test_the_period_is_required_and_checked(w, period):
    assert deds(w, period).status_code == 422
    assert w.client.get(f"/api/companies/{w.a}/deductions", headers=w.tok("hr_a")).status_code == 422


def test_deduction_lists_are_paged_and_the_totals_cover_every_page(w):
    for who, n in (("amna", "P-1"), ("carla", "P-2")):
        w.issued(who, number=n)
    page = deds(w, w.next_period(), limit=1).json()
    assert len(page["items"]) == 1 and page["total"] == 2 and page["amount_total"] == "8000.00"


# ================================================================ approving a month
def test_approving_a_month_moves_the_scheduled_lines_and_reports_the_total(w):
    w.issued("amna", number="A-0001")
    w.issued("bilal", number="B-0001")
    r = approve(w, w.next_period())
    assert r.status_code == 200 and r.json() == {"period": w.next_period(), "approved": 1, "amount_total": "4000.00"}
    assert deds(w, w.next_period()).json()["by_status"] == {"approved": 1}
    assert deds(w, w.next_period(), "hr_b", w.b).json()["by_status"] == {"scheduled": 1}             # the other company is untouched
    assert f.one(w.conn, "SELECT approved_by=%s AND approved_at IS NOT NULL FROM deduction_lines dl JOIN policies p ON p.id=dl.policy_id WHERE p.company_id=%s AND dl.status='approved'",
                 (w.accounts["hr_a"].id, w.a)) is True


def test_only_the_chosen_month_is_approved(w):
    w.issued("amna")
    approve(w, w.next_period())
    assert w.count("SELECT count(*) FROM deduction_lines WHERE status='approved'") == 1
    assert w.count("SELECT count(*) FROM deduction_lines WHERE status='scheduled'") == 11


def test_approval_is_idempotent_and_a_second_run_changes_nothing(w):
    w.issued("amna")
    first = approve(w, w.next_period(), key="approve-key-0001")
    again = approve(w, w.next_period(), key="approve-key-0001")
    assert first.json() == again.json() and again.headers["idempotent-replayed"] == "true"
    fresh = approve(w, w.next_period())
    assert fresh.status_code == 200 and fresh.json()["approved"] == 0 and fresh.json()["amount_total"] == "0.00"
    assert w.count("SELECT count(*) FROM audit_log WHERE action='deductions.approved'") == 2
    assert w.count("SELECT count(*) FROM deduction_lines WHERE status='approved'") == 1


def test_the_same_key_for_a_different_month_is_a_conflict(w):
    w.issued("amna")
    assert approve(w, w.next_period(), key="approve-key-0002").status_code == 200
    assert approve(w, "2031-01", key="approve-key-0002").status_code == 409


def test_only_scheduled_lines_are_approved(w):
    w.issued("amna")
    f.run(w.conn, "UPDATE deduction_lines SET status='cancelled' WHERE id=(SELECT id FROM deduction_lines ORDER BY period LIMIT 1)")
    r = approve(w, w.next_period())
    assert r.json()["approved"] == 0
    f.run(w.conn, "UPDATE deduction_lines SET status='deducted' WHERE id=(SELECT id FROM deduction_lines ORDER BY period LIMIT 1)")
    assert approve(w, w.next_period()).json()["approved"] == 0 and w.count("SELECT count(*) FROM deduction_lines WHERE status='approved'") == 0


@pytest.mark.parametrize("body", [{}, {"period": ""}, {"period": "2026-13"}, {"period": "2026-12-01"}, {"period": 202612}, {"period": "2026-12", "extra": 1}])
def test_approval_input_is_validated(w, body):
    r = w.client.post(f"/api/companies/{w.a}/deductions/approve", headers=w.idem("hr_a"), json=body)
    assert r.status_code == 422


def test_approval_needs_a_key_and_the_right_company(w):
    w.issued("amna")
    no_key = w.client.post(f"/api/companies/{w.a}/deductions/approve", headers=w.tok("hr_a"), json={"period": w.next_period()})
    assert no_key.status_code == 422
    assert approve(w, w.next_period(), "hr_b", w.a).status_code == 403
    assert approve(w, w.next_period(), "hr_a", w.b).status_code == 403
    assert approve(w, w.next_period(), "amna").status_code == 403
    assert w.count("SELECT count(*) FROM deduction_lines WHERE status='approved'") == 0
    assert approve(w, w.next_period(), "group").status_code == 200


def test_approval_is_audited_with_counts_and_amount_only(w):
    w.issued("amna", number="SECRET-POLICY-9")
    approve(w, w.next_period())
    d = f.one(w.conn, "SELECT details::text FROM audit_log WHERE action='deductions.approved' AND company_id=%s", (w.a,))
    assert w.next_period() in d and "4000.00" in d and "SECRET-POLICY-9" not in d and "Amna" not in d


def test_two_approvals_in_a_row_with_different_keys_never_double_count(w):
    w.issued("amna")
    totals = [approve(w, w.next_period()).json()["amount_total"] for _ in range(3)]
    assert totals == ["4000.00", "0.00", "0.00"]


def test_line_amounts_stay_exact_across_the_whole_schedule(w):
    _, _ = w.issued("amna", {**MOTOR, "inputs": {"vehicle_value": "3200001", "tracker": True}})
    net = Decimal(f.one(w.conn, "SELECT premium_net FROM applications"))
    assert Decimal(f.one(w.conn, "SELECT sum(amount) FROM deduction_lines")) == net
    assert w.count("SELECT count(*) FROM deduction_lines WHERE amount <= 0") == 0


def test_term_life_lines_are_the_monthly_premium(w):
    w.issued("carla", TERM)
    amounts = {Decimal(r) for r in [f.one(w.conn, "SELECT array_agg(DISTINCT amount::text) FROM deduction_lines")][0]}
    assert len(amounts) == 1
