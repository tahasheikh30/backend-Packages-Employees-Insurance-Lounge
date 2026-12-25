"""Searching the policy history: who finds what, from the insurer's side and from the employer's."""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from app.domain.privileges import Grant, Preset
from app.domain.privileges import Permission as P
from tests import factories as f
from tests.env import Env

INSURER, EMPLOYER = "/api/underwriting/policies", "/api/hr/policies"


@pytest.fixture
def world(env: Env):
    w = f.build_world(env.conn)
    today = env.clock.now().date()
    f.run(env.conn, "UPDATE policies SET issued_at=%s, start_date=%s, end_date=%s", (env.clock.now(), today, today + timedelta(days=200)))
    f.run(env.conn, "UPDATE applications SET submitted_at=%s, status='issued'", (env.clock.now() - timedelta(days=4),))
    env.w, env.today = w, today
    env.uw = env.sign_in(env.staff("uw", Preset.UNDERWRITER, providers=(w.provider_id,)))
    env.hr = env.sign_in(env.staff("hr", Preset.COMPANY_HR, companies=(w.a.company_id,)))
    return env


def find(env: Env, path: str, who: dict[str, str], **params):
    r = env.client.get(path, headers=who, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def numbers(result) -> set[str]:
    return {p["policy_number"] for p in result["items"]}


def test_the_insurer_finds_every_employers_policies_and_hr_only_its_own_companys(world):
    assert numbers(find(world, INSURER, world.uw)) == {"POL-Alpha-1", "POL-Beta-1"}
    mine = find(world, EMPLOYER, world.hr)
    assert numbers(mine) == {"POL-Alpha-1"} and mine["total"] == 1


def test_an_insurer_never_finds_another_insurers_policies(world):
    other = f.provider(world.conn, "igi-life", "life")
    life = world.sign_in(world.staff("life", Preset.UNDERWRITER, providers=(other,)))
    assert find(world, INSURER, life) == {"total": 0, "by_status": {"pending_number": 0, "active": 0, "expired": 0, "cancelled": 0}, "items": []}
    assert world.client.get(f"{INSURER}/{world.w.a.policy_id}", headers=life).status_code == 404


@pytest.mark.parametrize("text", ["alpha emp", "ALPHA-001", "pol-alpha"])
def test_finds_by_name_employee_number_and_policy_number(world, text):
    assert numbers(find(world, INSURER, world.uw, q=text)) == {"POL-Alpha-1"}


def test_a_search_that_matches_in_several_ways_lists_each_policy_once_and_pages_through_them(world):
    both = [find(world, INSURER, world.uw, q="-", limit=1, offset=i) for i in (0, 1)]   # in every employee and policy number
    assert [page["total"] for page in both] == [2, 2]
    assert numbers(both[0]) | numbers(both[1]) == {"POL-Alpha-1", "POL-Beta-1"}


def test_the_wildcards_of_a_search_are_plain_text(world):
    assert find(world, INSURER, world.uw, q="%")["total"] == 0
    assert find(world, INSURER, world.uw, q="_")["total"] == 0


def test_filters_by_company_product_and_status_and_counts_the_other_statuses(world):
    f.run(world.conn, "UPDATE policies SET status='expired' WHERE id=%s", (world.w.b.policy_id,))
    active = find(world, INSURER, world.uw, status="active")
    assert numbers(active) == {"POL-Alpha-1"} and active["total"] == 1
    assert active["by_status"] == {"pending_number": 0, "active": 1, "expired": 1, "cancelled": 0}     # the tabs keep their numbers
    assert numbers(find(world, INSURER, world.uw, company_id=str(world.w.b.company_id))) == {"POL-Beta-1"}
    assert find(world, INSURER, world.uw, product_id=str(uuid4()))["total"] == 0
    assert world.client.get(INSURER, headers=world.uw, params={"status": "nonsense"}).status_code == 422


def test_filters_by_the_day_it_was_issued_starts_or_ends(world):
    today, end = world.today, world.today + timedelta(days=200)
    f.run(world.conn, "UPDATE policies SET end_date=%s WHERE id=%s", (end + timedelta(days=30), world.w.b.policy_id))
    assert find(world, INSURER, world.uw, date_from=today, date_to=today)["total"] == 2
    assert find(world, INSURER, world.uw, date_from=today + timedelta(days=1))["total"] == 0
    assert numbers(find(world, INSURER, world.uw, date_kind="ends", date_from=today, date_to=end)) == {"POL-Alpha-1"}
    soonest = find(world, INSURER, world.uw, date_kind="ends")["items"]
    assert [p["policy_number"] for p in soonest] == ["POL-Alpha-1", "POL-Beta-1"]                       # in the order they end
    r = world.client.get(INSURER, headers=world.uw, params={"date_from": str(end), "date_to": str(today)})
    assert r.status_code == 422 and "before its start" in r.text


def test_pages_through_the_results(world):
    first, second = (find(world, INSURER, world.uw, limit=1, offset=i) for i in (0, 1))
    assert first["total"] == second["total"] == 2
    assert numbers(first) | numbers(second) == {"POL-Alpha-1", "POL-Beta-1"}


def test_the_choices_are_the_companies_and_products_within_reach(world):
    assert [c["name"] for c in find(world, f"{EMPLOYER}/choices", world.hr)["companies"]] == ["Company-A"]
    everything = find(world, f"{INSURER}/choices", world.uw)
    assert len(everything["companies"]) == 2 and len(everything["products"]) == 1


def test_one_policy_shows_the_insurer_its_people_payments_and_claims(world):
    a = world.w.a
    f.run(world.conn, "INSERT INTO application_members (company_id, application_id) VALUES (%s,%s)", (a.company_id, a.application_id))
    f.run(world.conn, "INSERT INTO deduction_lines (company_id, employment_id, policy_id, period, amount, status, deducted_at) VALUES "
                      "(%s,%s,%s,'2026-01-01',100,'deducted',now()), (%s,%s,%s,'2026-02-01',100,'scheduled',null)",
          (a.company_id, a.employment_id, a.policy_id) * 2)
    f.run(world.conn, "INSERT INTO claims (company_id, employment_id, policy_id, reference, claim_type, incident_date, routed_provider_id) "
                      "VALUES (%s,%s,%s,'CLM-1','Theft',%s,%s)", (a.company_id, a.employment_id, a.policy_id, world.today, world.w.provider_id))
    p = find(world, f"{INSURER}/{a.policy_id}", world.uw)
    assert p["members"] == [{"full_name": "Alpha Employee", "relation": "self"}]
    assert p["instalments"] == {"planned": 2, "taken": 1, "total": "200.00", "collected": "100.00", "next_period": "2026-02-01"}
    assert [c["reference"] for c in p["claims"]] == ["CLM-1"]
    assert f.one(world.conn, "SELECT count(*) FROM audit_log WHERE action='policy.viewed'") == 1


def test_hr_is_never_told_about_claims_people_or_the_reason_for_cancelling(world):
    f.run(world.conn, "UPDATE policies SET cancellation_reason='private', cancellation_requested_at=now() WHERE id=%s", (world.w.a.policy_id,))
    p = find(world, f"{EMPLOYER}/{world.w.a.policy_id}", world.hr)
    assert p["cancellation_requested"] is True and "instalments" in p
    assert not {"claims", "members", "cancellation_reason", "cancel_refund", "application_id"} & set(p)
    assert "private" not in str(p)


def test_payments_and_claims_need_their_own_permission(world):
    reader = world.sign_in(world.staff("reader", Preset.UNDERWRITER, grants=[Grant(P.APPLICATION_READ, everything=True)]))
    assert not {"instalments", "claims"} & set(find(world, f"{INSURER}/{world.w.a.policy_id}", reader))
    enrol = world.sign_in(world.staff("enrol", Preset.COMPANY_HR, grants=[Grant(P.ENROLLMENT_READ, everything=True)]))
    assert "instalments" not in find(world, f"{EMPLOYER}/{world.w.a.policy_id}", enrol)


def test_shows_the_employees_other_policies_but_only_those_within_reach(world):
    a, w = world.w.a, world.w
    life = f.provider(world.conn, "igi-life", "life")
    for provider, code, number in ((w.provider_id, "home", "HOME-1"), (life, "term", "TERM-1")):
        plan = f.plan(world.conn, f.product(world.conn, provider, code), "basic")
        f.policy(world.conn, a.company_id, a.employment_id, f.application(world.conn, a.company_id, a.employment_id, plan), plan, provider, number)
    theirs = {o["policy_number"] for o in find(world, f"{INSURER}/{a.policy_id}", world.uw)["others"]}
    assert theirs == {"HOME-1"}                                   # the life insurer's policy is not this underwriter's business
    assert {o["policy_number"] for o in find(world, f"{EMPLOYER}/{a.policy_id}", world.hr)["others"]} == {"HOME-1", "TERM-1"}


def test_hr_cannot_open_another_companys_policy(world):
    assert world.client.get(f"{EMPLOYER}/{world.w.b.policy_id}", headers=world.hr).status_code == 404
    assert find(world, EMPLOYER, world.hr, company_id=str(world.w.b.company_id))["total"] == 0
