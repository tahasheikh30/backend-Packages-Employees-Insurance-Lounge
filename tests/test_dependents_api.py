from __future__ import annotations

from uuid import uuid4

import pytest

from app.core.crypto import FieldCipher
from app.domain.privileges import Preset
from tests import factories as f
from tests.env import Env

CNIC = "42101-7654321-9"
DIGITS = "4210176543219"


class Setup:
    def __init__(self, env: Env):
        self.env = env
        self.co = f.company(env.conn, "alpha")
        self.a_acct = env.employee("amna", self.co, "1", age=35)
        self.b_acct = env.employee("bilal", self.co, "2", age=35)
        self.a, self.b = env.sign_in(self.a_acct), env.sign_in(self.b_acct)

    def add(self, headers=None, **over):
        body = {"relation": "child", "full_name": "Sana Raza", "date_of_birth": str(self.env.dob_for_age(8))}
        body.update(over)
        return self.env.client.post("/api/dependents", headers=headers or self.a, json=body)


@pytest.fixture
def s(env: Env) -> Setup:
    return Setup(env)


def test_add_and_list_with_masked_ids(s):
    r = s.add(relation="spouse", full_name="Hira Khan", date_of_birth=str(s.env.dob_for_age(33)), id_number=CNIC)
    assert r.status_code == 201 and r.json()["id_number_masked"] == "*********3219"
    assert DIGITS not in r.text and CNIC not in r.text
    listed = s.env.client.get("/api/dependents", headers=s.a)
    assert listed.status_code == 200 and [d["relation"] for d in listed.json()] == ["spouse"]
    assert DIGITS not in listed.text and "id_number_enc" not in listed.text


def test_the_id_number_is_stored_encrypted_and_never_leaks(s):
    s.add(relation="spouse", full_name="Hira Khan", date_of_birth=str(s.env.dob_for_age(33)), id_number=CNIC)
    enc = bytes(f.one(s.env.conn, "SELECT id_number_enc FROM dependents LIMIT 1"))
    assert DIGITS.encode() not in enc and b"7654321" not in enc
    assert FieldCipher(s.env.settings.field_encryption_key).decrypt(enc, "dependents.id_number") == DIGITS
    for table, col in (("audit_log", "details"), ("notifications_outbox", "payload")):
        assert DIGITS not in (f.one(s.env.conn, f"SELECT coalesce(string_agg({col}::text,' '),'') FROM {table}") or "")


def test_an_id_number_is_optional(s):
    r = s.add()
    assert r.status_code == 201 and r.json()["id_number_masked"] is None


@pytest.mark.parametrize("over", [
    {"relation": "friend"}, {"relation": "parent", "date_of_birth": "2020-01-01"}, {"full_name": ""}, {"full_name": "x"}, {"full_name": "=cmd()"}, {"full_name": "a\x00b"},
    {"full_name": "n" * 121}, {"date_of_birth": "2999-01-01"}, {"date_of_birth": "1900-01-01"}, {"date_of_birth": "not-a-date"},
    {"relation": "spouse", "date_of_birth": "2020-01-01"}, {"id_number": "123"}, {"id_number": "abcdefghijklm"}, {"id_number": "42101-1234567-12"},
])
def test_dependent_input_is_validated(s, over):
    r = s.add(**over)
    assert r.status_code == 422 and DIGITS not in r.text


def test_a_child_over_30_is_refused_and_unknown_fields_too(s):
    assert s.add(date_of_birth=str(s.env.dob_for_age(31))).status_code == 422
    assert s.env.client.post("/api/dependents", headers=s.a, json={"relation": "child", "full_name": "Ok Name", "date_of_birth": "2018-01-01", "person_id": str(uuid4())}).status_code == 422


def test_duplicates_and_a_second_spouse_are_refused(s):
    assert s.add().status_code == 201
    assert s.add().status_code == 409
    sp = {"relation": "spouse", "date_of_birth": str(s.env.dob_for_age(33))}
    assert s.add(full_name="Hira Khan", **sp).status_code == 201
    assert s.add(full_name="Another Person", **sp).status_code == 409


def test_parents_can_be_added_up_to_two(s):
    pa = {"relation": "parent", "date_of_birth": str(s.env.dob_for_age(62))}
    r = s.add(full_name="Rashid Khan", **pa)
    assert r.status_code == 201 and r.json()["relation"] == "parent"
    assert s.add(full_name="Rashid Khan", **pa).status_code == 409
    assert s.add(full_name="Nasreen Khan", **pa).status_code == 201
    assert s.add(full_name="Third Parent", **pa).status_code == 409
    assert sorted(d["relation"] for d in s.env.client.get("/api/dependents", headers=s.a).json()) == ["parent", "parent"]


def test_at_most_eight_dependents(s):
    for i in range(8):
        assert s.add(full_name=f"Child Number{i}").status_code == 201
    assert s.add(full_name="One Too Many").status_code == 409


def test_edit_changes_name_birth_date_and_id(s):
    d = s.add().json()
    r = s.env.client.patch(f"/api/dependents/{d['id']}", headers=s.a, json={"full_name": "Sana R. Khan", "id_number": CNIC})
    assert r.status_code == 200 and r.json()["full_name"] == "Sana R. Khan" and r.json()["id_number_masked"] == "*********3219"
    for forbidden in ({"relation": "spouse"}, {"person_id": str(uuid4())}, {"is_active": False}):
        assert s.env.client.patch(f"/api/dependents/{d['id']}", headers=s.a, json=forbidden).status_code == 422
    assert s.env.client.patch(f"/api/dependents/{d['id']}", headers=s.a, json={"date_of_birth": "2999-01-01"}).status_code == 422


def test_an_employee_cannot_see_or_change_someone_elses_dependent(s):
    d = s.add().json()
    assert s.env.client.get("/api/dependents", headers=s.b).json() == []
    assert s.env.client.patch(f"/api/dependents/{d['id']}", headers=s.b, json={"full_name": "Hijacked Name"}).status_code == 404
    assert s.env.client.delete(f"/api/dependents/{d['id']}", headers=s.b).status_code == 404
    assert f.one(s.env.conn, "SELECT full_name FROM dependents WHERE id=%s", (d["id"],)) == "Sana Raza"


def test_remove_hides_the_dependent_but_keeps_the_row(s):
    d = s.add().json()
    assert s.env.client.delete(f"/api/dependents/{d['id']}", headers=s.a).status_code == 204
    assert s.env.client.get("/api/dependents", headers=s.a).json() == []
    assert f.one(s.env.conn, "SELECT is_active FROM dependents WHERE id=%s", (d["id"],)) is False
    assert s.env.client.delete(f"/api/dependents/{d['id']}", headers=s.a).status_code == 404
    assert s.add().status_code == 201                                   # the same person can be added again


def test_a_dependent_in_an_open_application_cannot_be_removed(s):
    s.env.seed()
    d = s.add().json()
    r = s.env.client.post("/api/applications", headers={**s.a, "Idempotency-Key": "key-health-0001"},
                          json={"plan_id": str(s.env.plan_id("health-takaful", "silver")), "inputs": {}, "member_ids": [d["id"]], "frequency": "monthly"})
    assert r.status_code == 201
    assert s.env.client.delete(f"/api/dependents/{d['id']}", headers=s.a).status_code == 409
    s.env.client.post(f"/api/applications/{r.json()['id']}/withdraw", headers=s.a)
    assert s.env.client.delete(f"/api/dependents/{d['id']}", headers=s.a).status_code == 204


def test_staff_have_no_dependents(s):
    hr = s.env.sign_in(s.env.staff("hr", Preset.COMPANY_HR, companies=(s.co,)))
    assert s.env.client.get("/api/dependents", headers=hr).status_code == 403


def test_dependent_changes_are_audited_without_personal_data(s):
    d = s.add(id_number=CNIC).json()
    s.env.client.patch(f"/api/dependents/{d['id']}", headers=s.a, json={"full_name": "New Name Here"})
    s.env.client.delete(f"/api/dependents/{d['id']}", headers=s.a)
    rows = f.one(s.env.conn, "SELECT string_agg(action, ',' ORDER BY id) FROM audit_log WHERE action LIKE 'dependent.%%'")
    assert rows == "dependent.created,dependent.updated,dependent.removed"
    blob = f.one(s.env.conn, "SELECT string_agg(details::text, ' ') FROM audit_log WHERE action LIKE 'dependent.%%'")
    assert "Sana" not in blob and DIGITS not in blob and "New Name" not in blob
