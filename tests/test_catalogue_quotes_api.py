from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.privileges import Preset
from tests import factories as f
from tests.env import Env
from tests.travel_form import trip_details
from tests.w4 import NOMINEE


class Setup:
    def __init__(self, env: Env):
        self.env = env
        env.seed()
        self.co = f.company(env.conn, "alpha")
        self.emp_acct = env.employee("worker", self.co, "9001", age=30)
        self.emp = env.sign_in(self.emp_acct)
        self.person = f.one(env.conn, "SELECT person_id FROM users WHERE id=%s", (self.emp_acct.id,))

    def quote(self, plan, inputs=None, members=None, headers=None):
        return self.env.client.post("/api/quotes", headers=headers or self.emp, json={"plan_id": str(plan), "inputs": inputs or {}, "member_ids": [str(m) for m in members or []]})

    def child(self, age=8, name="Sana Raza"):
        dob = self.env.dob_for_age(age)
        return f.one(self.env.conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'child',%s,%s) RETURNING id", (self.person, name, dob))


@pytest.fixture
def s(env: Env) -> Setup:
    return Setup(env)


# ================================================================ browsing
def test_employees_see_the_products_that_have_current_plans(s):
    r = s.env.client.get("/api/catalogue/products", headers=s.emp)
    assert r.status_code == 200
    names = [p["name"] for p in r.json()]
    assert len(names) == 6 and "Motor Comprehensive (Bike)" not in names and "Handset Insurance" in names
    motor = next(p for p in r.json() if p["code"] == "motor")
    assert motor["provider"] == "igi-general" and motor["discount_percent"] == "0.00" and motor["plans"][0]["period"] == "year"
    assert "rates" not in r.text and "terms" not in motor["plans"][0]                      # rate tables are not shown to employees


def test_plan_view_tells_the_app_which_questions_to_ask(s):
    travel = next(p for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json() if p["code"] == "travel")
    inputs = travel["plans"][0]["inputs"]
    assert inputs["pricing_keys"] == ["trip", "traveller", "duration_days"] and "single" in inputs["input_options"]["trip"]


def test_the_catalogue_tells_the_app_everything_a_quote_needs_to_ask(s):
    """Every plan lists the questions its pricing needs, so the app never has to guess (motor needs the vehicle value)."""
    products = {p["code"]: p for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json()}
    motor = products["motor"]["plans"][0]["inputs"]
    assert motor["detail_keys"]["vehicle_value"] == "money" and motor["pricing_keys"] == ["tracker"]
    assert motor["input_options"]["tracker"] == [True, False]
    assert {"accessories_value", "registration_no", "make_model", "engine_no", "chassis_no"} <= set(motor["optional_keys"])
    assert {"car_company", "model_year", "vehicle_color", "filer", "vehicle_value"}.isdisjoint(motor["optional_keys"])
    assert products["travel"]["plans"][0]["inputs"]["optional_keys"] == ["beneficiary_cnic", "medical_history"]
    assert products["health-conventional"]["plans"][0]["inputs"] == {"pricing_keys": [], "input_options": {}, "detail_keys": {}, "optional_keys": []}


def test_a_form_built_only_from_the_published_questions_always_gets_a_price(s):
    """The regression that matters: answer exactly what each plan asks (first choice, a sample amount, some text) and every plan prices."""
    for product in s.env.client.get("/api/catalogue/products", headers=s.emp).json():
        for plan in product["plans"]:
            spec = plan["inputs"]
            answers = {k: spec["input_options"][k][0] for k in spec["pricing_keys"]}
            answers |= {k: {"money": "2500000", "imei": "490154203237518", "year": 2022}.get(kind, "sample") for k, kind in spec["detail_keys"].items()}
            if product["code"] == "travel":
                answers |= trip_details()
            if product["code"] == "term-life":
                answers |= NOMINEE
            answers |= {k: spec["input_options"][k][0] for k, kind in spec["detail_keys"].items() if kind == "choice"}
            r = s.quote(plan["id"], answers)
            assert r.status_code == 200, (product["code"], plan["name"], answers, r.text)



def test_one_product_and_unknown_product(s):
    pid = next(p["id"] for p in s.env.client.get("/api/catalogue/products", headers=s.emp).json() if p["code"] == "term-life")
    assert s.env.client.get(f"/api/catalogue/products/{pid}", headers=s.emp).json()["code"] == "term-life"
    assert s.env.client.get(f"/api/catalogue/products/{uuid4()}", headers=s.emp).status_code == 404
    assert s.env.client.get("/api/catalogue/products/not-a-uuid", headers=s.emp).status_code == 422
    assert s.env.client.get("/api/catalogue/products").status_code == 401


# ================================================================ quotes
def test_motor_quote_applies_the_flat_discount(s):
    f.run(s.env.conn, "INSERT INTO product_discounts (product_id, percent, effective_from) SELECT id, 15, current_date - 1 FROM products WHERE code='motor'")
    q = s.quote(s.env.plan_id("motor", "comprehensive"), {"vehicle_value": "3200000", "tracker": True}).json()
    assert (q["gross"], q["discount_percent"], q["net"], q["period"]) == ("48000.00", "15.00", "40800.00", "year")
    opts = {o["frequency"]: o for o in q["payroll_options"]}
    assert opts["monthly"]["count"] == 12 and opts["monthly"]["first_amount"] == "3400.00" and opts["annual"]["first_amount"] == "40800.00"
    assert {"monthly", "quarterly", "half_yearly", "annual"} == set(opts)


def test_instalments_add_up_exactly(s):
    q = s.quote(s.env.plan_id("motor", "comprehensive"), {"vehicle_value": "1234567", "tracker": False}).json()
    for o in q["payroll_options"]:
        assert o["total"] == q["net"]
    assert q["payroll_options"][0]["first_amount"] != "0.00"


def test_travel_and_term_life_and_handset_quotes(s):
    t = s.quote(s.env.plan_id("travel", "majestic"), {"trip": "single", "traveller": "individual", "duration_days": 14, **trip_details()}).json()
    assert (t["net"], t["period"], [o["frequency"] for o in t["payroll_options"]]) == ("5550.00", "trip", ["annual"])
    life = s.quote(s.env.plan_id("term-life", "cover-500k"), NOMINEE).json()
    assert (life["net"], life["period"], [o["frequency"] for o in life["payroll_options"]]) == ("240.00", "month", ["monthly"])
    h = s.quote(s.env.plan_id("handset", "gold"), {"device_model": "Galaxy A55", "imei": "490154203237518", "device_value": "90000"}).json()
    assert h["net"] == "138.00" and h["period"] == "month"


def test_health_quote_prices_each_person_by_age_next_birthday(s):
    child = s.child(8)
    q = s.quote(s.env.plan_id("health-takaful", "silver"), {}, [child]).json()
    assert q["gross"] == "22685.00" and len(q["lines"]) == 2                              # self (30 -> band 18-44): 14,170 + child 8,515
    only_child = s.quote(s.env.plan_id("health-takaful", "silver"), {"include_self": False}, [child]).json()
    assert only_child["gross"] == "8515.00"


@pytest.mark.parametrize("age,ok", [(17, False), (18, True), (64, True), (65, False)])
def test_health_eligible_ages_for_the_employee(env, age, ok):
    env.seed()
    co = f.company(env.conn, "alpha")
    h = env.sign_in(env.employee("w", co, "1", age=age))
    r = env.client.post("/api/quotes", headers=h, json={"plan_id": str(env.plan_id("health-takaful", "bronze")), "inputs": {}, "member_ids": []})
    assert (r.status_code == 200) is ok and (ok or r.status_code == 422)


def test_a_missing_date_of_birth_is_explained(env):
    env.seed()
    co = f.company(env.conn, "alpha")
    h = env.sign_in(env.employee("w", co, "1", age=None))
    r = env.client.post("/api/quotes", headers=h, json={"plan_id": str(env.plan_id("health-takaful", "bronze")), "inputs": {}, "member_ids": []})
    assert r.status_code == 422 and "Date of birth" in r.json()["detail"]


def test_quoting_saves_nothing(s):
    before = f.one(s.env.conn, "SELECT (SELECT count(*) FROM applications)+(SELECT count(*) FROM idempotency_keys)")
    s.quote(s.env.plan_id("motor", "comprehensive"), {"vehicle_value": "100000", "tracker": True})
    assert f.one(s.env.conn, "SELECT (SELECT count(*) FROM applications)+(SELECT count(*) FROM idempotency_keys)") == before


@pytest.mark.parametrize("inputs", [{}, {"vehicle_value": "0"}, {"vehicle_value": "abc"}, {"vehicle_value": 1.5}, {"vehicle_value": True},
                                    {"vehicle_value": "1000", "tracker": "yes"}, {"vehicle_value": "1000", "extra": 1},
                                    {"vehicle_value": "99999999999"}, {"vehicle_value": "-5"}])
def test_motor_inputs_are_validated(s, inputs):
    r = s.quote(s.env.plan_id("motor", "comprehensive"), inputs)
    assert r.status_code == 422 and "Traceback" not in r.text


@pytest.mark.parametrize("body", [{}, {"plan_id": "x"}, {"plan_id": str(uuid4()), "extra": 1}, {"plan_id": str(uuid4()), "inputs": []},
                                  {"plan_id": str(uuid4()), "inputs": {"a b": 1}}, {"plan_id": str(uuid4()), "member_ids": ["x"]},
                                  {"plan_id": str(uuid4()), "member_ids": [str(uuid4())] * 11},
                                  {"plan_id": str(uuid4()), "inputs": {f"k{i}": 1 for i in range(21)}},
                                  {"plan_id": str(uuid4()), "inputs": {"vehicle_value": {"nested": 1}}}])
def test_quote_body_is_validated(s, body):
    assert s.env.client.post("/api/quotes", headers=s.emp, json=body).status_code == 422


def test_unknown_and_retired_plans_are_404(s):
    assert s.quote(uuid4()).status_code == 404
    plan = s.env.plan_id("term-life", "cover-250k")
    f.run(s.env.conn, "UPDATE plans SET is_active=false WHERE id=%s", (plan,))
    assert s.quote(plan).status_code == 404
    f.run(s.env.conn, "UPDATE plans SET is_active=true, effective_from=current_date + 5 WHERE id=%s", (plan,))
    assert s.quote(plan).status_code == 404                                              # not yet effective
    f.run(s.env.conn, "UPDATE plans SET effective_from=current_date - 5, effective_to=current_date - 1 WHERE id=%s", (plan,))
    assert s.quote(plan).status_code == 404                                              # expired
    f.run(s.env.conn, "UPDATE plans SET effective_to=NULL WHERE id=%s", (plan,))
    f.run(s.env.conn, "UPDATE products SET is_active=false WHERE code='term-life'")
    assert s.quote(plan).status_code == 404                                              # product switched off


def test_a_plan_without_rates_cannot_be_quoted(s):
    f.run(s.env.conn, "DELETE FROM plan_rates WHERE plan_id=%s", (s.env.plan_id("term-life", "cover-250k"),))
    r = s.quote(s.env.plan_id("term-life", "cover-250k"), NOMINEE)
    assert r.status_code == 422 and "No rate" in r.json()["detail"]


def test_members_must_be_the_employees_own_dependents(s):
    other_co = f.company(s.env.conn, "beta")
    other = s.env.employee("other", other_co, "5", age=40)
    other_person = f.one(s.env.conn, "SELECT person_id FROM users WHERE id=%s", (other.id,))
    foreign = f.one(s.env.conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'child','Not Yours','2018-01-01') RETURNING id", (other_person,))
    assert s.quote(s.env.plan_id("health-takaful", "silver"), {}, [foreign]).status_code == 422
    assert s.quote(s.env.plan_id("health-takaful", "silver"), {}, [uuid4()]).status_code == 422
    gone = s.child()
    f.run(s.env.conn, "UPDATE dependents SET is_active=false WHERE id=%s", (gone,))
    assert s.quote(s.env.plan_id("health-takaful", "silver"), {}, [gone]).status_code == 422


def test_only_employees_can_quote(s):
    hr = s.env.sign_in(s.env.staff("hr", Preset.COMPANY_HR, companies=(s.co,)))
    root = s.env.sign_in(s.env.staff("root", Preset.SUPER_ADMIN))
    for h in (hr, root):
        assert s.quote(s.env.plan_id("term-life", "cover-250k"), headers=h).status_code == 403
        assert s.env.client.get("/api/catalogue/products", headers=h).status_code == 200      # but everyone may browse


def test_a_phone_needs_a_valid_imei_even_on_a_plan_that_does_not_list_it(s):
    plan = s.env.plan_id("handset", "gold")
    base = {"device_model": "Galaxy A55", "device_value": "90000"}
    products = s.env.client.get("/api/catalogue/products", headers=s.emp).json()
    handset = next(p for p in products if p["code"] == "handset")
    assert handset["plans"][0]["inputs"]["detail_keys"]["imei"] == "imei"
    for bad in (None, "", "12345", "490154203237519", "49015420323751x"):
        assert s.quote(plan, base if bad is None else {**base, "imei": bad}).status_code == 422
    assert s.quote(plan, {**base, "imei": "49-015420-323751-8"}).status_code == 200


def test_family_members_only_where_the_plan_allows_them(s):
    child = s.child(8)
    motor = s.quote(s.env.plan_id("motor", "comprehensive"), {"vehicle_value": "100000", "tracker": True}, [child])
    assert motor.status_code == 422 and "family members" in motor.json()["detail"]
    life = s.env.plan_id("term-life", "cover-500k")
    assert s.quote(life, NOMINEE, [child]).status_code == 422                       # life: off until underwriting allows it
    f.run(s.env.conn, "UPDATE plans SET terms = terms || '{\"family_cover\": true}' WHERE id=%s", (life,))
    assert s.quote(life, NOMINEE, [child]).status_code == 200
    health = s.env.plan_id("health-takaful", "silver")
    assert s.quote(health, {}, [child]).status_code == 200                     # health: on unless switched off
    f.run(s.env.conn, "UPDATE plans SET terms = terms || '{\"family_cover\": false}' WHERE id=%s", (health,))
    assert s.quote(health, {}, [child]).status_code == 422
