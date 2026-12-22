from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from app.domain.privileges import Preset
from tests import factories as f
from tests.env import Env
from tests.w4 import NOMINEE


class Setup:
    def __init__(self, env: Env):
        self.env = env
        env.seed()
        self.general = f.one(env.conn, "SELECT id FROM providers WHERE code='igi-general'")
        self.life = f.one(env.conn, "SELECT id FROM providers WHERE code='igi-life'")
        self.uw = env.sign_in(env.staff("uw-general", Preset.UNDERWRITER, providers=(self.general,)))
        self.uw_life = env.sign_in(env.staff("uw-life", Preset.UNDERWRITER, providers=(self.life,)))
        self.root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
        self.hr_co = f.company(env.conn, "alpha")
        self.emp_acct = env.employee("worker", self.hr_co, "1", age=30)
        self.emp = env.sign_in(self.emp_acct)

    def product(self, code):
        return f.one(self.env.conn, "SELECT id FROM products WHERE code=%s", (code,))

    def new_plan(self, headers=None, **over):
        body = {"product_id": str(self.product("bike")), "code": "bike-comprehensive", "name": "Bike Comprehensive", "terms": {"period": "year", "round_to": 10}}
        body.update(over)
        return self.env.client.post("/api/underwriting/plans", headers=headers or self.uw, json=body)

    def rates(self, plan_id, rates, headers=None):
        return self.env.client.put(f"/api/underwriting/plans/{plan_id}/rates", headers=headers or self.uw, json={"rates": rates})


@pytest.fixture
def s(env: Env) -> Setup:
    return Setup(env)


BIKE_RATES = [{"method": "percent_of_value", "criteria": {"tracker": True}, "amount": "2.5"}, {"method": "percent_of_value", "criteria": {"tracker": False}, "amount": "3"}]


# ================================================================ visibility by provider
def test_an_underwriter_sees_only_their_providers_products_including_ones_without_plans(s):
    mine = s.env.client.get("/api/underwriting/products", headers=s.uw).json()
    assert {p["code"] for p in mine} == {"motor", "bike", "handset", "travel"}
    life = s.env.client.get("/api/underwriting/products", headers=s.uw_life).json()
    assert {p["code"] for p in life} == {"health-takaful", "health-conventional", "term-life"}
    assert len(s.env.client.get("/api/underwriting/products", headers=s.root).json()) == 7


def test_plan_listing_is_scoped_and_shows_rates(s):
    plans = s.env.client.get("/api/underwriting/plans", headers=s.uw).json()
    assert {p["provider"] for p in plans} == {"igi-general"} and len(plans) == 27
    motor = next(p for p in plans if p["product"] == "Motor Comprehensive (Car)")
    assert {r["amount"] for r in motor["rates"]} == {"1.5", "1.75"}
    only = s.env.client.get("/api/underwriting/plans", headers=s.uw, params={"product_id": str(s.product("motor"))}).json()
    assert len(only) == 1
    assert len(s.env.client.get("/api/underwriting/plans", headers=s.root).json()) == 36
    assert s.env.client.get("/api/underwriting/plans", headers=s.uw, params={"product_id": "x"}).status_code == 422


def test_an_underwriter_without_provider_grants_sees_nothing(s):
    empty = f.provider(s.env.conn, "igi-empty", "general")
    nobody = s.env.sign_in(s.env.staff("uw-none", Preset.UNDERWRITER, providers=(empty,)))
    assert s.env.client.get("/api/underwriting/plans", headers=nobody).json() == []
    assert s.env.client.get("/api/underwriting/products", headers=nobody).json() == []
    # with no plan privileges at all the answer is a refusal, not an empty list
    bare = s.env.sign_in(s.env.staff("uw-bare", Preset.UNDERWRITER, grants=[]))
    assert s.env.client.get("/api/underwriting/plans", headers=bare).status_code == 403


# ================================================================ adding a plan end to end
def test_bike_goes_from_no_plan_to_a_quotable_plan(s):
    assert not [p for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json() if p["code"] == "bike"]
    plan = s.new_plan()
    assert plan.status_code == 201 and plan.json()["version"] == 1 and plan.json()["rates"] == []
    assert s.env.client.post("/api/quotes", headers=s.emp, json={"plan_id": plan.json()["id"], "inputs": {"vehicle_value": "400000"}}).status_code == 422   # no rates yet
    r = s.rates(plan.json()["id"], BIKE_RATES)
    assert r.status_code == 200 and r.json()["version"] == 2 and len(r.json()["rates"]) == 2
    visible = [p for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json() if p["code"] == "bike"]
    assert len(visible) == 1
    q = s.env.client.post("/api/quotes", headers=s.emp, json={"plan_id": plan.json()["id"], "inputs": {"vehicle_value": "400000", "tracker": False}}).json()
    assert q["gross"] == "12000.00"                                                          # 3% of 400,000


def test_creating_a_plan_is_audited(s):
    s.new_plan()
    assert f.one(s.env.conn, "SELECT count(*) FROM audit_log WHERE action='plan.created'") == 1


@pytest.mark.parametrize("over,code", [
    ({"code": "a"}, 422), ({"code": "has space"}, 422), ({"code": "x" * 41}, 422),
    ({"name": ""}, 422), ({"name": "n" * 121}, 422), ({"name": "a\x00b"}, 422), ({"description": "d" * 1001}, 422),
    ({"sum_insured": "-1"}, 422), ({"sum_insured": "abc"}, 422), ({"terms": {"colour": "red"}}, 422), ({"terms": {"period": "decade"}}, 422),
    ({"terms": {"pricing_keys": ["trip"]}}, 422),                      # belongs to a different pricing strategy
    ({"terms": {"round_to": 0}}, 422), ({"product_id": "x"}, 422), ({"extra": 1}, 422), ({"effective_from": "nope"}, 422),
    ({"product_id": str(uuid4())}, 404),
])
def test_plan_creation_is_validated(s, over, code):
    assert s.new_plan(**over).status_code == code


def test_plan_codes_are_stored_lowercase(s):
    r = s.new_plan(code="Bike-Mixed-CASE")
    assert r.status_code == 201 and r.json()["code"] == "bike-mixed-case"


def test_a_duplicate_plan_code_is_a_conflict(s):
    assert s.new_plan().status_code == 201
    assert s.new_plan().status_code == 409
    assert s.new_plan(code="bike-second").status_code == 201


def test_underwriters_cannot_touch_another_providers_products_or_plans(s):
    life_product = s.product("term-life")
    assert s.new_plan(product_id=str(life_product), terms={"period": "month"}).status_code == 403
    life_plan = s.env.plan_id("term-life", "cover-250k")
    assert s.env.client.patch(f"/api/underwriting/plans/{life_plan}", headers=s.uw, json={"version": 1, "name": "Hijacked"}).status_code == 403
    assert s.env.client.delete(f"/api/underwriting/plans/{life_plan}", headers=s.uw).status_code == 403
    assert s.rates(life_plan, [{"method": "fixed", "criteria": {}, "amount": "1"}]).status_code == 403
    assert s.env.client.put(f"/api/underwriting/products/{life_product}/discount", headers=s.uw, json={"percent": "50"}).status_code == 403
    assert f.one(s.env.conn, "SELECT name FROM plans WHERE id=%s", (life_plan,)) == "Rs 250,000 cover"


def test_super_admin_may_manage_every_provider(s):
    assert s.new_plan(headers=s.root, product_id=str(s.product("term-life")), code="cover-1m", terms={"period": "month"}).status_code == 201


# ================================================================ editing, versions, retiring
def test_edit_needs_the_current_version_and_bumps_it(s):
    plan = s.new_plan().json()
    url = f"/api/underwriting/plans/{plan['id']}"
    assert s.env.client.patch(url, headers=s.uw, json={"name": "No version"}).status_code == 422
    ok = s.env.client.patch(url, headers=s.uw, json={"version": 1, "name": "Renamed Plan", "sum_insured": "500000"})
    assert ok.status_code == 200 and ok.json()["version"] == 2 and ok.json()["name"] == "Renamed Plan" and ok.json()["sum_insured"] == "500000.00"
    stale = s.env.client.patch(url, headers=s.uw, json={"version": 1, "name": "Stale write"})
    assert stale.status_code == 409 and f.one(s.env.conn, "SELECT name FROM plans WHERE id=%s", (plan["id"],)) == "Renamed Plan"


@pytest.mark.parametrize("patch,code", [
    ({"terms": {"colour": "red"}}, 422), ({"is_active": "yes"}, 422), ({"is_active": 1}, 422), ({"version": 0}, 422), ({"version": "1"}, 422),
    ({"effective_to": "2000-01-01"}, 422), ({"code": "new-code"}, 422), ({"product_id": str(uuid4())}, 422), ({"sum_insured": "99999999999999"}, 422),
])
def test_plan_edit_validation(s, patch, code):
    plan = s.new_plan().json()
    body = {"version": 1, **patch} if "version" not in patch else patch
    assert s.env.client.patch(f"/api/underwriting/plans/{plan['id']}", headers=s.uw, json=body).status_code == code


def test_unknown_plans_are_404(s):
    assert s.env.client.patch(f"/api/underwriting/plans/{uuid4()}", headers=s.uw, json={"version": 1, "name": "x y"}).status_code == 404
    assert s.env.client.delete(f"/api/underwriting/plans/{uuid4()}", headers=s.uw).status_code == 404
    assert s.rates(uuid4(), BIKE_RATES).status_code == 404


def test_retiring_hides_the_plan_but_keeps_existing_applications(s):
    plan = s.env.plan_id("motor", "comprehensive")
    app = s.env.client.post("/api/applications", headers={**s.emp, "Idempotency-Key": "key-retire-0001"},
                            json={"plan_id": str(plan), "inputs": {"vehicle_value": "100000", "tracker": True}, "member_ids": [], "frequency": "monthly"})
    assert app.status_code == 201
    r = s.env.client.delete(f"/api/underwriting/plans/{plan}", headers=s.uw)
    assert r.status_code == 200 and r.json()["is_active"] is False and r.json()["effective_to"] is not None
    assert "motor" not in {p["code"] for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json()}
    assert s.env.client.post("/api/quotes", headers=s.emp, json={"plan_id": str(plan), "inputs": {"vehicle_value": "1", "tracker": True}}).status_code == 404
    assert s.env.client.get(f"/api/applications/{app.json()['id']}", headers=s.emp).json()["premium_net"] == "1500.00"
    assert s.env.client.delete(f"/api/underwriting/plans/{plan}", headers=s.uw).status_code == 200      # twice is harmless
    assert f.one(s.env.conn, "SELECT count(*) FROM audit_log WHERE action='plan.retired'") == 1
    assert f.one(s.env.conn, "SELECT count(*) FROM plans WHERE id=%s", (plan,)) == 1                    # never deleted


def test_a_retired_plan_can_be_brought_back(s):
    plan = s.env.plan_id("term-life", "cover-250k")
    s.env.client.delete(f"/api/underwriting/plans/{plan}", headers=s.uw_life)
    version = s.env.client.get("/api/underwriting/plans", headers=s.uw_life).json()
    current = next(p for p in version if p["id"] == str(plan))
    back = s.env.client.patch(f"/api/underwriting/plans/{plan}", headers=s.uw_life, json={"version": current["version"], "is_active": True, "effective_to": None})
    assert back.status_code == 200 and back.json()["is_active"] is True
    assert any(p["code"] == "term-life" for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json())


# ================================================================ rate tables
@pytest.mark.parametrize("rates", [
    [],
    [{"method": "fixed", "criteria": {}, "amount": "5"}],                                                    # vehicle products use percentages
    [{"method": "percent_of_value", "criteria": {"tracker": "yes"}, "amount": "2"}],
    [{"method": "percent_of_value", "criteria": {"colour": "red"}, "amount": "2"}],
    [{"method": "percent_of_value", "criteria": {}, "amount": "0"}],
    [{"method": "percent_of_value", "criteria": {}, "amount": "101"}],
    [{"method": "percent_of_value", "criteria": {}, "amount": "-1"}],
    [{"method": "percent_of_value", "criteria": {"tracker": True}, "amount": "2"}] * 2,                      # duplicate criteria
    [{"method": "percent_of_value", "criteria": {}, "amount": "1.23456"}],                                   # more than 4 decimals
    [{"method": "magic", "criteria": {}, "amount": "1"}],
    [{"method": "percent_of_value", "criteria": {}}],
    [{"method": "percent_of_value", "criteria": {}, "amount": "1", "extra": 1}],
    [{"method": "percent_of_value", "criteria": {"bad key": 1}, "amount": "1"}],
])
def test_bad_rate_tables_are_refused_and_change_nothing(s, rates):
    plan = s.new_plan().json()
    assert s.rates(plan["id"], BIKE_RATES).status_code == 200
    assert s.rates(plan["id"], rates).status_code == 422
    assert len(s.env.client.get("/api/underwriting/plans", headers=s.uw, params={"product_id": str(s.product("bike"))}).json()[0]["rates"]) == 2


def test_age_band_tables_must_not_overlap_and_must_be_complete(s):
    plan = s.env.plan_id("health-takaful", "silver")
    ok = [{"method": "fixed", "criteria": {"age_min": 0, "age_max": 17}, "amount": "1000"}, {"method": "fixed", "criteria": {"age_min": 18, "age_max": 64}, "amount": "2000"}]
    assert s.rates(plan, ok, headers=s.uw_life).status_code == 200
    overlap = [ok[0], {"method": "fixed", "criteria": {"age_min": 17, "age_max": 64}, "amount": "2000"}]
    assert s.rates(plan, overlap, headers=s.uw_life).status_code == 422
    assert s.rates(plan, [{"method": "fixed", "criteria": {"age_min": 30}, "amount": "1"}], headers=s.uw_life).status_code == 422
    assert s.rates(plan, [{"method": "fixed", "criteria": {"age_min": 40, "age_max": 30}, "amount": "1"}], headers=s.uw_life).status_code == 422


def test_replacing_rates_changes_the_next_quote_but_nothing_already_sold(s):
    plan = s.env.plan_id("term-life", "cover-250k")
    assert s.rates(plan, [{"method": "fixed", "criteria": {}, "amount": "150"}], headers=s.uw_life).status_code == 200
    q = s.env.client.post("/api/quotes", headers=s.emp, json={"plan_id": str(plan), "inputs": NOMINEE}).json()
    assert q["net"] == "150.00"
    assert f.one(s.env.conn, "SELECT count(*) FROM plan_rates WHERE plan_id=%s", (plan,)) == 1


def test_a_table_of_more_than_500_rows_is_refused(s):
    plan = s.new_plan().json()
    many = [{"method": "percent_of_value", "criteria": {}, "amount": "1"}] * 501
    assert s.rates(plan["id"], many).status_code == 422


def test_rate_changes_are_audited_with_counts_only(s):
    plan = s.new_plan().json()
    s.rates(plan["id"], BIKE_RATES)
    d = f.one(s.env.conn, "SELECT details::text FROM audit_log WHERE action='plan.rates_replaced'")
    assert '"rows": 2' in d and "2.5" not in d


# ================================================================ discount
def test_setting_the_flat_discount_changes_catalogue_and_quotes(s):
    r = s.env.client.put(f"/api/underwriting/products/{s.product('motor')}/discount", headers=s.uw, json={"percent": "15"})
    assert r.status_code == 200 and r.json()["percent"] == "15.00"
    motor = next(p for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json() if p["code"] == "motor")
    assert motor["discount_percent"] == "15.00"
    q = s.env.client.post("/api/quotes", headers=s.emp, json={"plan_id": str(s.env.plan_id("motor", "comprehensive")), "inputs": {"vehicle_value": "3200000", "tracker": True}}).json()
    assert (q["gross"], q["net"]) == ("48000.00", "40800.00")
    assert next(p for p in s.env.client.get("/api/underwriting/products", headers=s.uw).json() if p["code"] == "motor")["discount_percent"] == "15.00"


def test_a_discount_can_be_scheduled_and_replaced(s):
    url = f"/api/underwriting/products/{s.product('motor')}/discount"
    tomorrow = str(s.env.clock.now().date() + timedelta(days=1))
    s.env.client.put(url, headers=s.uw, json={"percent": "10"})
    s.env.client.put(url, headers=s.uw, json={"percent": "20", "effective_from": tomorrow})
    quote = lambda: s.env.client.post("/api/quotes", headers=s.emp, json={"plan_id": str(s.env.plan_id("motor", "comprehensive")),  # noqa: E731
                                                                           "inputs": {"vehicle_value": "1000000", "tracker": True}}).json()["discount_percent"]
    assert quote() == "10.00"
    s.env.clock.advance(days=1)
    s.emp = s.env.sign_in(s.emp_acct)                                    # the 12-hour sessions have expired by now
    s.uw = s.env.sign_in("uw-general")
    assert quote() == "20.00"
    assert s.env.client.put(url, headers=s.uw, json={"percent": "5", "effective_from": tomorrow}).status_code == 200   # same date replaces
    assert quote() == "5.00"
    assert f.one(s.env.conn, "SELECT count(*) FROM product_discounts WHERE product_id=%s", (s.product("motor"),)) == 2


@pytest.mark.parametrize("body", [{"percent": "-1"}, {"percent": "100.01"}, {"percent": "15.555"}, {"percent": "abc"}, {}, {"percent": "10", "extra": 1},
                                  {"percent": "10", "effective_from": "2000-01-01"}, {"percent": "10", "effective_from": "x"}])
def test_discount_validation(s, body):
    assert s.env.client.put(f"/api/underwriting/products/{s.product('motor')}/discount", headers=s.uw, json=body).status_code == 422


def test_discount_edges_and_unknown_product(s):
    url = f"/api/underwriting/products/{s.product('motor')}/discount"
    assert s.env.client.put(url, headers=s.uw, json={"percent": "0"}).status_code == 200
    assert s.env.client.put(url, headers=s.uw, json={"percent": "100"}).status_code == 200
    assert s.env.client.put(f"/api/underwriting/products/{uuid4()}/discount", headers=s.uw, json={"percent": "5"}).status_code == 404


def test_discount_changes_are_audited(s):
    s.env.client.put(f"/api/underwriting/products/{s.product('motor')}/discount", headers=s.uw, json={"percent": "15"})
    assert f.one(s.env.conn, "SELECT details->>'percent' FROM audit_log WHERE action='discount.set'") == "15"


# ================================================================ who may do any of this
def test_only_underwriters_and_super_admin_reach_underwriting(s):
    hr = s.env.sign_in(s.env.staff("hr", Preset.COMPANY_HR, companies=(s.hr_co,)))
    group = s.env.sign_in(s.env.staff("group", Preset.GROUP_ADMIN))
    for h in (s.emp, hr, group):
        assert s.env.client.get("/api/underwriting/plans", headers=h).status_code == 403
        assert s.new_plan(headers=h).status_code == 403
        assert s.env.client.put(f"/api/underwriting/products/{s.product('motor')}/discount", headers=h, json={"percent": "5"}).status_code == 403


def test_hostile_text_in_plan_names_is_stored_as_plain_text(s):
    r = s.new_plan(name="'; DROP TABLE plans; --", description="<script>alert(1)</script>")
    assert r.status_code == 201 and r.json()["name"] == "'; DROP TABLE plans; --"
    assert f.one(s.env.conn, "SELECT count(*) FROM plans") >= 37


# ================================================================ products, managed from the staff portal
def new_product(s, headers=None, **over):
    body = {"provider_id": str(s.general), "code": "pet", "name": "Pet Care", "category": "home", "pricing_strategy": "criteria_fixed",
            "description": "Vet bills for your pet.", "icon": "shield"}
    body.update(over)
    return s.env.client.post("/api/underwriting/products", headers=headers or s.uw, json=body)


def test_an_underwriter_adds_a_product_to_their_provider(s):
    r = new_product(s)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["code"] == "pet" and body["provider"] == "igi-general" and body["icon"] == "shield" and body["discount_percent"] == "0.00"
    mine = {p["code"] for p in s.env.client.get("/api/underwriting/products", headers=s.uw).json()}
    assert "pet" in mine
    assert "pet" not in {p["code"] for p in s.env.client.get("/api/underwriting/products", headers=s.uw_life).json()}


def test_a_new_product_reaches_employees_once_it_has_a_plan_with_its_description_and_icon(s):
    pid = new_product(s).json()["id"]
    assert "pet" not in {p["code"] for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json()}   # no plan yet
    plan = s.env.client.post("/api/underwriting/plans", headers=s.uw, json={"product_id": pid, "code": "basic", "name": "Basic", "terms": {"period": "year"}})
    assert plan.status_code == 201, plan.text
    assert s.rates(plan.json()["id"], [{"method": "fixed", "criteria": {}, "amount": "1200"}]).status_code == 200
    seen = next(p for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json() if p["code"] == "pet")
    assert seen["icon"] == "shield" and seen["description"] == "Vet bills for your pet." and seen["category"] == "home"


def test_product_rules(s):
    assert new_product(s, code="Pet Care").status_code == 422                    # code shape
    assert new_product(s, category="boats").status_code == 422
    assert new_product(s, icon="rocket").status_code == 422
    assert new_product(s, pricing_strategy="magic").status_code == 422
    assert new_product(s).status_code == 201
    assert new_product(s).status_code == 409                                      # code already used
    assert new_product(s, code="other", provider_id=str(s.life)).status_code == 403    # not their provider
    assert new_product(s, headers=s.emp, code="third").status_code == 403
    assert new_product(s, headers=s.root, code="fourth", provider_id=str(s.life)).status_code == 201


def test_a_product_can_be_edited_and_taken_off_sale(s):
    pid = new_product(s).json()["id"]
    r = s.env.client.patch(f"/api/underwriting/products/{pid}", headers=s.uw, json={"name": "Pet Care Plus", "description": None, "icon": "heart"})
    assert r.status_code == 200 and r.json()["name"] == "Pet Care Plus" and r.json()["description"] is None and r.json()["icon"] == "heart"
    assert s.env.client.patch(f"/api/underwriting/products/{pid}", headers=s.uw, json={"icon": "rocket"}).status_code == 422
    assert s.env.client.patch(f"/api/underwriting/products/{pid}", headers=s.uw_life, json={"name": "Mine now"}).status_code == 403
    assert s.env.client.patch(f"/api/underwriting/products/{pid}", headers=s.uw, json={"code": "changed"}).status_code == 422   # the code is fixed
    off = s.env.client.patch(f"/api/underwriting/products/{pid}", headers=s.uw, json={"is_active": False})
    assert off.json()["is_active"] is False


def test_the_options_list_only_what_the_caller_may_use(s):
    mine = s.env.client.get("/api/underwriting/options", headers=s.uw).json()
    assert [p["code"] for p in mine["providers"]] == ["igi-general"]
    assert {"vehicle", "travel", "investment"} <= {c["code"] for c in mine["categories"]}
    assert "car" in {i["code"] for i in mine["icons"]}
    strategies = {x["name"]: x for x in mine["strategies"]}
    assert set(strategies) == {"vehicle_value", "criteria_fixed", "age_band"}
    assert strategies["age_band"]["rate_shape"] == "age_band" and "adult_ages" in strategies["age_band"]["term_keys"]
    assert {p["code"] for p in s.env.client.get("/api/underwriting/options", headers=s.root).json()["providers"]} == {"igi-general", "igi-life"}
    assert s.env.client.get("/api/underwriting/options", headers=s.emp).status_code == 403


def test_a_retired_plan_can_be_put_back_on_sale(s):
    plan = s.new_plan().json()
    s.env.client.delete(f"/api/underwriting/plans/{plan['id']}", headers=s.uw)
    back = s.env.client.patch(f"/api/underwriting/plans/{plan['id']}", headers=s.uw, json={"version": 2, "is_active": True, "effective_to": None})
    assert back.status_code == 200, back.text
    assert back.json()["is_active"] is True and back.json()["effective_to"] is None


# ================================================================ categories and icons, managed by the group admin
def test_the_group_admin_adds_and_retires_a_category_and_products_follow(s):
    group = s.env.sign_in(s.env.staff("groupadm", Preset.GROUP_ADMIN))
    c = s.env.client
    made = c.post("/api/admin/catalogue/categories", headers=group, json={"code": "pets", "label": "Pets", "chip": "Pets and more", "sort_order": 80})
    assert made.status_code == 201 and made.json()["chip"] == "Pets and more"
    assert c.post("/api/admin/catalogue/categories", headers=group, json={"code": "pets", "label": "Pets"}).status_code == 409
    assert "pets" in {x["code"] for x in c.get("/api/underwriting/options", headers=s.uw).json()["categories"]}
    assert new_product(s, category="pets").status_code == 201
    c.patch("/api/admin/catalogue/categories/pets", headers=group, json={"label": "Pet care", "is_active": False})
    assert "pets" not in {x["code"] for x in c.get("/api/underwriting/options", headers=s.uw).json()["categories"]}
    assert new_product(s, code="pet2", category="pets").status_code == 422          # retired categories cannot be chosen again
    assert c.patch("/api/admin/catalogue/categories/nope", headers=group, json={"label": "x"}).status_code == 404


def test_only_the_group_admin_and_super_admin_manage_categories_and_icons(s):
    c = s.env.client
    for h in (s.uw, s.emp):
        assert c.post("/api/admin/catalogue/categories", headers=h, json={"code": "pets", "label": "Pets"}).status_code == 403
        assert c.post("/api/admin/catalogue/icons", headers=h, json={"code": "paw", "label": "Paw", "path": "M4 4 L20 20"}).status_code == 403


def test_a_staff_icon_is_checked_used_and_protected_while_in_use(s):
    group = s.env.sign_in(s.env.staff("groupadm2", Preset.GROUP_ADMIN))
    c = s.env.client
    bad = c.post("/api/admin/catalogue/icons", headers=group, json={"code": "paw", "label": "Paw", "path": "M4 4 <script>"})
    assert bad.status_code == 422
    assert c.post("/api/admin/catalogue/icons", headers=group, json={"code": "car", "label": "Car", "path": "M4 4 L20 20"}).status_code == 409
    ok = c.post("/api/admin/catalogue/icons", headers=group, json={"code": "paw", "label": "Paw", "path": "M4 4 L20 20 Z"})
    assert ok.status_code == 201
    assert c.put("/api/admin/catalogue/icons/paw", headers=group, json={"label": "Paw print", "path": "M5 5 L19 19"}).json()["label"] == "Paw print"
    listed = {i["code"]: i for i in c.get("/api/admin/catalogue/icons", headers=group).json()}
    assert listed["car"]["path"] is None and listed["paw"]["path"] == "M5 5 L19 19"
    pid = new_product(s, icon="paw").json()["id"]
    assert c.delete("/api/admin/catalogue/icons/paw", headers=group).status_code == 409
    assert c.get("/api/catalogue/icons", headers=s.emp).json() == {"paw": "M5 5 L19 19"}
    c.patch(f"/api/underwriting/products/{pid}", headers=s.uw, json={"icon": "heart"})
    assert c.delete("/api/admin/catalogue/icons/paw", headers=group).status_code == 204
    assert c.delete("/api/admin/catalogue/icons/paw", headers=group).status_code == 404
