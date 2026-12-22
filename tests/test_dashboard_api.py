"""The staff dashboard: each person gets the sections of their own work, counted within their own scope."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.domain.privileges import Preset
from app.services.dashboard import SECTIONS
from tests import factories as f
from tests.env import Env


@pytest.fixture
def world(env: Env):
    env.w = f.build_world(env.conn)
    now, today = env.clock.now(), env.clock.now().date()
    f.run(env.conn, "UPDATE policies SET issued_at=%s, start_date=%s, end_date=%s", (now, today, today + timedelta(days=20)))
    f.run(env.conn, "UPDATE applications SET submitted_at=%s, status='issued'", (now - timedelta(days=4),))
    env.month = f"{today:%Y-%m}"
    return env


def sections(env: Env, who):
    r = env.client.get("/api/dashboard", headers=env.sign_in(who))
    assert r.status_code == 200, r.text
    return r.json()["sections"]


def test_everyone_sees_the_sections_of_their_own_work_and_no_others(world):
    w = world.w
    assert set(sections(world, world.staff("uw", Preset.UNDERWRITER, providers=(w.provider_id,)))) == {"requests", "policies", "claims"}
    assert set(sections(world, world.staff("hr", Preset.COMPANY_HR, companies=(w.a.company_id,)))) == {"cover", "deductions"}
    assert set(sections(world, world.staff("desk", Preset.SECURITIES_DESK))) == {"securities"}
    assert set(sections(world, world.staff("group", Preset.GROUP_ADMIN))) == {"cover", "deductions", "accounts", "system"}
    assert set(sections(world, world.staff("root", Preset.SUPER_ADMIN))) == {s.name for s in SECTIONS}
    assert sections(world, world.employee("worker", w.a.company_id, "9001")) == {}


def test_the_underwriters_figures(world):
    w = world.w
    asked = f.application(world.conn, w.a.company_id, w.a.employment_id, w.plan_id)
    f.run(world.conn, "UPDATE applications SET submitted_at=%s WHERE id=%s", (world.clock.now() - timedelta(days=9), asked))
    got = sections(world, world.staff("uw", Preset.UNDERWRITER, providers=(w.provider_id,)))
    assert got["requests"]["waiting"] == {
        "submitted": {"count": 1, "oldest_days": 9}, **{s: {"count": 0, "oldest_days": None} for s in ("in_review", "info_requested", "approved")}}
    assert len(got["requests"]["months"]) == 12 and got["requests"]["months"][-1]["month"] == world.month
    assert got["requests"]["months"][-1]["issued"] == 2 and got["requests"]["average_days"] == 4.0
    book = got["policies"]
    assert (book["active"], book["ending_soon"], book["awaiting_number"], book["annual_premium"]) == (2, 2, 0, "17000.00")
    assert book["products"] == [{"name": "Motor", "policies": 2, "annual_premium": "17000.00"}]


def test_another_insurers_work_is_never_counted(world):
    life = f.provider(world.conn, "igi-life", "life")
    got = sections(world, world.staff("life", Preset.UNDERWRITER, providers=(life,)))
    assert got["policies"]["active"] == 0 and got["requests"]["waiting"]["submitted"] == {"count": 0, "oldest_days": None}
    assert sum(m["issued"] for m in got["requests"]["months"]) == 0 and got["requests"]["average_days"] is None


def test_a_monthly_price_counts_twelve_times_in_the_annual_premium(world):
    f.run(world.conn, "UPDATE applications SET premium_period='month' WHERE id=%s", (world.w.a.application_id,))
    got = sections(world, world.staff("uw", Preset.UNDERWRITER, providers=(world.w.provider_id,)))
    assert got["policies"]["annual_premium"] == "110500.00"          # 8,500 x 12 + 8,500


def test_claims_waiting_and_settled(world):
    a, now = world.w.a, world.clock.now()
    for reference, status, amount in (("CLM-1", "intimated", None), ("CLM-2", "approved", None), ("CLM-3", "settled", 40000)):
        f.run(world.conn, "INSERT INTO claims (company_id, employment_id, policy_id, reference, claim_type, incident_date, routed_provider_id, status, "
                          "settled_amount, settled_at, created_at) VALUES (%s,%s,%s,%s,'Theft',%s,%s,%s,%s,%s,%s)",
              (a.company_id, a.employment_id, a.policy_id, reference, now.date(), world.w.provider_id, status, amount, now if amount else None,
               now - timedelta(days=6)))
    got = sections(world, world.staff("uw", Preset.UNDERWRITER, providers=(world.w.provider_id,)))["claims"]
    assert {s: w["count"] for s, w in got["waiting"].items()} == {"intimated": 1, "documents_requested": 0, "under_review": 0, "approved": 1}
    assert (got["settled"], got["settled_amount"], got["average_days"]) == (1, "40000.00", 6.0)


def test_hr_sees_take_up_by_department_and_the_group_by_company(world):
    a = world.w.a
    f.employment(world.conn, a.company_id, f.person(world.conn, "Not Covered"), "Alpha-002")
    f.run(world.conn, "UPDATE employments SET department='Sales' WHERE company_id=%s", (a.company_id,))
    got = sections(world, world.staff("hr", Preset.COMPANY_HR, companies=(a.company_id,)))["cover"]
    assert (got["employees"], got["covered"], got["active"], got["grouped_by"]) == (2, 1, 1, "department")
    assert got["groups"] == [{"name": "Sales", "employees": 2, "covered": 1}]
    group = sections(world, world.staff("group", Preset.GROUP_ADMIN))["cover"]
    assert group["grouped_by"] == "company" and group["employees"] == 3 and group["active"] == 2


def test_deductions_by_month_count_only_the_callers_companies(world):
    period = world.clock.now().date().replace(day=1)
    for side in (world.w.a, world.w.b):
        f.run(world.conn, "INSERT INTO deduction_lines (company_id, employment_id, policy_id, period, amount) VALUES (%s,%s,%s,%s,700)",
              (side.company_id, side.employment_id, side.policy_id, period))
    months = sections(world, world.staff("hr", Preset.COMPANY_HR, companies=(world.w.a.company_id,)))["deductions"]["months"]
    assert len(months) == 6 and months[0]["by_status"] == {}
    assert months[-1] == {"month": world.month, "by_status": {"scheduled": {"count": 1, "amount": "700.00"}}}


def test_the_securities_desk_and_the_administrators(world):
    f.run(world.conn, "INSERT INTO securities_requests (company_id, employment_id, created_at) VALUES (%s,%s,%s)",
          (world.w.a.company_id, world.w.a.employment_id, world.clock.now()))
    got = sections(world, world.staff("root", Preset.SUPER_ADMIN))
    assert got["securities"]["waiting"]["submitted"]["count"] == 1 and got["securities"]["months"][-1]["received"] == 1
    assert got["accounts"]["staff"] == 6 and got["accounts"]["employees"] == 2 and got["accounts"]["locked"] == 0
    assert got["system"]["emails_failed"] == 0 and got["system"]["last_sync"] is None
