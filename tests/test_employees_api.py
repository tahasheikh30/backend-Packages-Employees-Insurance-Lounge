from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.privileges import Preset
from tests import factories as f
from tests.env import Env
from tests.helpers import workbook_bytes

CNIC = "42101-1234567-1"
DIGITS = "4210112345671"


def body(no="1001", name="Ayesha Raza", cnic=CNIC, email="ayesha.raza@a.example.com", **extra):
    return {"employee_no": no, "full_name": name, "cnic": cnic, "work_email": email, **extra}


class Setup:
    def __init__(self, env: Env):
        self.env = env
        self.a, self.b = f.company(env.conn, "alpha"), f.company(env.conn, "beta")
        self.hr_a = env.sign_in(env.staff("hr-a", Preset.COMPANY_HR, companies=(self.a,)))
        self.hr_b = env.sign_in(env.staff("hr-b", Preset.COMPANY_HR, companies=(self.b,)))
        self.hr_ab = env.sign_in(env.staff("hr-ab", Preset.COMPANY_HR, companies=(self.a, self.b)))
        self.group = env.sign_in(env.staff("group", Preset.GROUP_ADMIN))
        self.root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
        self.uw = env.sign_in(env.staff("uw", Preset.UNDERWRITER, grants=[]))
        self.emp = env.sign_in(env.employee("worker", self.a, "9001"))

    def add(self, company, headers, **kw):
        return self.env.client.post(f"/api/companies/{company}/employments", headers=headers, json=body(**kw))

    def upload(self, company, headers, data, name="staff.xlsx"):
        return self.env.client.post(f"/api/companies/{company}/employments/upload", headers=headers,
                                    files={"file": (name, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})


@pytest.fixture
def s(env: Env) -> Setup:
    return Setup(env)


def count(env, sql, params=None):
    return f.one(env.conn, sql, params)


# ================================================================ who can list what
def test_hr_sees_only_their_own_company(s):
    s.add(s.a, s.hr_a, no="1", cnic="42101-1111111-1", email="one@a.example.com")
    s.add(s.b, s.hr_b, no="2", cnic="42101-2222222-2", email="two@b.example.com")
    mine = s.env.client.get(f"/api/companies/{s.a}/employments", headers=s.hr_a).json()
    assert {e["employee_no"] for e in mine["items"]} >= {"1"} and "2" not in {e["employee_no"] for e in mine["items"]}
    assert all(e["company_id"] == str(s.a) for e in mine["items"])


def test_hr_cannot_read_another_company(s):
    s.add(s.b, s.hr_b, no="2", cnic="42101-2222222-2", email="two@b.example.com")
    r = s.env.client.get(f"/api/companies/{s.b}/employments", headers=s.hr_a)
    assert r.status_code == 403 and "two@b.example.com" not in r.text


def test_hr_with_two_grants_sees_both_but_one_at_a_time(s):
    for co, hdr, n in ((s.a, s.hr_a, "1"), (s.b, s.hr_b, "2")):
        s.add(co, hdr, no=n, cnic=f"42101-{n}{n}{n}{n}{n}{n}{n}-1", email=f"e{n}@x.example.com")
    for co, n in ((s.a, "1"), (s.b, "2")):
        items = s.env.client.get(f"/api/companies/{co}/employments", headers=s.hr_ab).json()["items"]
        assert n in {e["employee_no"] for e in items} and all(e["company_id"] == str(co) for e in items)


def test_group_admin_and_super_admin_see_every_company(s):
    s.add(s.b, s.hr_b, no="2", cnic="42101-2222222-2", email="two@b.example.com")
    for who in (s.group, s.root):
        assert s.env.client.get(f"/api/companies/{s.b}/employments", headers=who).status_code == 200


def test_unknown_company_is_404_for_the_unrestricted_and_403_for_hr(s):
    ghost = uuid4()
    assert s.env.client.get(f"/api/companies/{ghost}/employments", headers=s.group).status_code == 404
    assert s.env.client.get(f"/api/companies/{ghost}/employments", headers=s.hr_a).status_code == 403


@pytest.mark.parametrize("who", ["emp", "uw"])
def test_employees_and_underwriters_cannot_use_hr_endpoints(s, who):
    h = getattr(s, who)
    assert s.env.client.get(f"/api/companies/{s.a}/employments", headers=h).status_code == 403
    assert s.add(s.a, h).status_code == 403
    assert s.upload(s.a, h, workbook_bytes([])).status_code == 403


def test_hr_company_list_is_scoped(s):
    assert [c["id"] for c in s.env.client.get("/api/hr/companies", headers=s.hr_a).json()] == [str(s.a)]
    assert {c["id"] for c in s.env.client.get("/api/hr/companies", headers=s.group).json()} >= {str(s.a), str(s.b)}


# ================================================================ adding an employee
def test_add_employee_creates_person_employment_and_account(s):
    r = s.add(s.a, s.hr_a)
    assert r.status_code == 201
    out = r.json()
    assert out["cnic_masked"] == "*********5671" and out["employee_no"] == "1001" and out["status"] == "active"
    assert DIGITS not in r.text and CNIC not in r.text
    u = f.one(s.env.conn, "SELECT kind||':'||must_change_password FROM users WHERE username='ayesha.raza@a.example.com'")
    assert u == "employee:true"
    mail = s.env.notifier.last("welcome")
    assert mail[0] == "ayesha.raza@a.example.com" and len(mail[2]["password"]) >= 10
    assert count(s.env, "SELECT payload::text FROM notifications_outbox WHERE template='welcome' ORDER BY created_at DESC LIMIT 1") == "{}"


def test_the_cnic_is_never_stored_readable(s):
    s.add(s.a, s.hr_a)
    enc = bytes(f.one(s.env.conn, "SELECT cnic_enc FROM persons WHERE cnic_last4='5671'"))
    assert DIGITS.encode() not in enc and CNIC.encode() not in enc and b"1234567" not in enc
    for table, col in (("audit_log", "details"), ("notifications_outbox", "payload"), ("employments", "extra")):
        text = count(s.env, f"SELECT coalesce(string_agg({col}::text, ' '), '') FROM {table}")
        assert DIGITS not in text and "1234567" not in text, table


def test_the_stored_cnic_decrypts_back_for_authorised_code_only(s):
    from app.core.crypto import FieldCipher
    s.add(s.a, s.hr_a)
    enc = bytes(f.one(s.env.conn, "SELECT cnic_enc FROM persons WHERE cnic_last4='5671'"))
    key = s.env.settings.field_encryption_key
    assert FieldCipher(key).decrypt(enc, "persons.cnic") == DIGITS


def test_adding_writes_an_audit_entry(s):
    s.add(s.a, s.hr_a)
    assert count(s.env, "SELECT count(*) FROM audit_log WHERE action='employment.created' AND company_id=%s", (s.a,)) == 1


def test_duplicate_employee_number_for_another_person_is_a_conflict(s):
    assert s.add(s.a, s.hr_a).status_code == 201
    before = count(s.env, "SELECT count(*) FROM persons")
    r = s.add(s.a, s.hr_a, cnic="42101-7654321-1", email="other@a.example.com")
    assert r.status_code == 409 and count(s.env, "SELECT count(*) FROM persons") == before    # nothing half-created


def test_the_same_person_cannot_hold_two_active_employments_in_one_company(s):
    s.add(s.a, s.hr_a)
    assert s.add(s.a, s.hr_a, no="1002", email="second@a.example.com").status_code == 409


def test_the_same_person_in_two_companies_shares_one_account(s):
    assert s.add(s.a, s.hr_a).status_code == 201
    assert s.add(s.b, s.hr_b, no="B-77", email="ayesha.raza@b.example.com").status_code == 201
    assert count(s.env, "SELECT count(*) FROM persons WHERE cnic_last4='5671'") == 1
    assert count(s.env, "SELECT count(*) FROM users WHERE kind='employee' AND person_id=(SELECT id FROM persons WHERE cnic_last4='5671')") == 1


def test_a_work_email_used_by_someone_else_is_refused(s):
    s.add(s.a, s.hr_a)
    r = s.add(s.a, s.hr_a, no="2", cnic="42101-7654321-1", email="ayesha.raza@a.example.com")
    assert r.status_code == 409


@pytest.mark.parametrize("override", [{"cnic": "12"}, {"work_email": "nope"}, {"full_name": "=cmd()"}, {"employee_no": "a b"},
                                      {"joining_date": "2999-01-01"}, {"gender": "x"}, {"mobile": "abc"}])
def test_add_employee_input_is_validated(s, override):
    r = s.add(s.a, s.hr_a, **override)
    assert r.status_code == 422 and DIGITS not in r.text


def test_unknown_fields_are_refused(s):
    r = s.env.client.post(f"/api/companies/{s.a}/employments", headers=s.hr_a, json={**body(), "role": "super_admin", "company_id": str(s.b)})
    assert r.status_code == 422


def test_hr_cannot_add_to_another_company(s):
    assert s.add(s.b, s.hr_a).status_code == 403
    assert count(s.env, "SELECT count(*) FROM employments WHERE company_id=%s", (s.b,)) == 0


# ================================================================ editing and leaving
def test_edit_changes_only_employment_fields(s):
    emp = s.add(s.a, s.hr_a).json()
    r = s.env.client.patch(f"/api/companies/{s.a}/employments/{emp['id']}", headers=s.hr_a, json={"department": "Finance", "grade": "M4"})
    assert r.status_code == 200 and r.json()["department"] == "Finance" and r.json()["full_name"] == "Ayesha Raza"
    for forbidden in ({"employee_no": "x"}, {"full_name": "X Y"}, {"cnic": CNIC}, {"status": "inactive"}, {"company_id": str(s.b)}):
        assert s.env.client.patch(f"/api/companies/{s.a}/employments/{emp['id']}", headers=s.hr_a, json=forbidden).status_code == 422


def test_hr_cannot_edit_or_see_an_employee_of_another_company(s):
    other = s.add(s.b, s.hr_b, no="2", cnic="42101-2222222-2", email="two@b.example.com").json()
    # through their own company path: the id is simply not found there
    assert s.env.client.patch(f"/api/companies/{s.a}/employments/{other['id']}", headers=s.hr_a, json={"grade": "X"}).status_code == 404
    # through the other company's path: forbidden
    assert s.env.client.patch(f"/api/companies/{s.b}/employments/{other['id']}", headers=s.hr_a, json={"grade": "X"}).status_code == 403
    assert s.env.client.post(f"/api/companies/{s.a}/employments/{other['id']}/deactivate", headers=s.hr_a).status_code == 404
    assert count(s.env, "SELECT grade IS NULL AND status='active' FROM employments WHERE id=%s", (other["id"],))


def test_random_ids_are_404_not_500(s):
    assert s.env.client.patch(f"/api/companies/{s.a}/employments/{uuid4()}", headers=s.hr_a, json={"grade": "X"}).status_code == 404
    assert s.env.client.patch(f"/api/companies/{s.a}/employments/not-a-uuid", headers=s.hr_a, json={"grade": "X"}).status_code == 422


def test_offboarding_switches_off_sign_in_immediately(s):
    emp = s.add(s.a, s.hr_a).json()
    acct_name = "ayesha.raza@a.example.com"
    f.run(s.env.conn, "UPDATE users SET must_change_password=false WHERE username=%s", (acct_name,))
    pw = s.env.notifier.last("welcome")[2]["password"]
    session = s.env.sign_in(acct_name, pw)
    assert s.env.client.get("/api/me", headers=session).status_code == 200
    r = s.env.client.post(f"/api/companies/{s.a}/employments/{emp['id']}/deactivate", headers=s.hr_a)
    assert r.status_code == 200 and r.json()["status"] == "inactive"
    assert s.env.client.get("/api/me", headers=session).status_code == 401
    assert s.env.start_login(acct_name, pw).status_code == 401


def test_offboarding_keeps_the_account_if_they_still_work_elsewhere(s):
    emp = s.add(s.a, s.hr_a).json()
    s.add(s.b, s.hr_b, no="B-1", email="ayesha.raza@b.example.com")
    s.env.client.post(f"/api/companies/{s.a}/employments/{emp['id']}/deactivate", headers=s.hr_a)
    assert count(s.env, "SELECT is_active FROM users WHERE username='ayesha.raza@a.example.com'") is True


def test_offboarding_twice_is_harmless(s):
    emp = s.add(s.a, s.hr_a).json()
    for _ in range(2):
        assert s.env.client.post(f"/api/companies/{s.a}/employments/{emp['id']}/deactivate", headers=s.hr_a).status_code == 200
    assert count(s.env, "SELECT count(*) FROM audit_log WHERE action='employment.deactivated'") == 1


def test_a_returning_employee_gets_their_account_back_with_a_new_temporary_password(s):
    emp = s.add(s.a, s.hr_a).json()
    s.env.client.post(f"/api/companies/{s.a}/employments/{emp['id']}/deactivate", headers=s.hr_a)
    s.env.clock.advance(seconds=2)
    assert count(s.env, "SELECT is_active FROM users WHERE username='ayesha.raza@a.example.com'") is False
    first_pw = s.env.notifier.last("welcome")[2]["password"]
    r = s.add(s.a, s.hr_a)                            # same person, same number, hired again
    assert r.status_code == 201 and r.json()["id"] == emp["id"] and r.json()["status"] == "active"
    assert count(s.env, "SELECT is_active AND must_change_password FROM users WHERE username='ayesha.raza@a.example.com'") is True
    new_pw = s.env.notifier.last("password_reset_temp")[2]["password"]
    assert new_pw != first_pw
    assert count(s.env, "SELECT count(*) FROM employments WHERE company_id=%s AND person_id=(SELECT person_id FROM employments WHERE id=%s)", (s.a, emp["id"])) == 1


# ================================================================ listing details
def test_masked_ids_everywhere_and_no_full_cnic_in_any_response(s):
    s.add(s.a, s.hr_a)
    for h in (s.hr_a, s.group, s.root):
        r = s.env.client.get(f"/api/companies/{s.a}/employments", headers=h)
        assert DIGITS not in r.text and CNIC not in r.text and "cnic_enc" not in r.text and "cnic_bidx" not in r.text
        assert all(e["cnic_masked"].startswith("*********") for e in r.json()["items"])


def test_search_pagination_and_wildcards(s):
    for i in range(5):
        s.add(s.a, s.hr_a, no=f"E{i}", name=f"Person Number{i}", cnic=f"42101-000000{i}-1", email=f"p{i}@a.example.com")
    r = s.env.client.get(f"/api/companies/{s.a}/employments", headers=s.hr_a, params={"limit": 2, "offset": 0}).json()
    assert len(r["items"]) == 2 and r["total"] >= 5
    r = s.env.client.get(f"/api/companies/{s.a}/employments", headers=s.hr_a, params={"q": "number3"}).json()
    assert [e["employee_no"] for e in r["items"]] == ["E3"]
    assert s.env.client.get(f"/api/companies/{s.a}/employments", headers=s.hr_a, params={"q": "%"}).json()["items"] == []
    assert s.env.client.get(f"/api/companies/{s.a}/employments", headers=s.hr_a, params={"q": "' OR 1=1 --"}).json()["items"] == []
    assert s.env.client.get(f"/api/companies/{s.a}/employments", headers=s.hr_a, params={"status": "inactive"}).json()["items"] == []


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}, {"status": "x"}, {"q": "x" * 101}])
def test_list_parameters_are_bounded(s, params):
    assert s.env.client.get(f"/api/companies/{s.a}/employments", headers=s.hr_a, params=params).status_code == 422


def test_my_employments_shows_only_my_own(s):
    r = s.env.client.get("/api/me/employments", headers=s.emp)
    assert r.status_code == 200 and [e["employee_no"] for e in r.json()] == ["9001"]
    mine = r.json()[0]
    # what the employee sees on the purchase form (read only there): name, work email, mobile and the last four of the CNIC, never the full CNIC
    assert mine["full_name"] and mine["work_email"] and set(mine) >= {"mobile", "cnic_last4", "department", "grade", "company_name"}
    assert len(mine["cnic_last4"]) == 4 and "cnic" not in mine and not any("enc" in k or "bidx" in k for k in mine)
    assert s.env.client.get("/api/me/employments", headers=s.hr_a).json() == []


# ================================================================ bulk upload
def test_upload_creates_updates_and_reports_rejections(s):
    data = workbook_bytes([
        ("1", "Ayesha Raza", "42101-1111111-1", "a1@a.example.com", "Finance"),
        ("2", "Bilal Khan", "42101-2222222-2", "b2@a.example.com", "HR"),
        ("3", "Bad Cnic", "123", "c3@a.example.com", "IT"),
        ("4", "=HYPERLINK(1)", "42101-4444444-4", "d4@a.example.com", "IT"),
        ("5", "No Email", "42101-5555555-5", "", "IT"),
    ])
    r = s.upload(s.a, s.hr_a, data)
    assert r.status_code == 200
    out = r.json()
    assert (out["total"], out["created"], out["updated"], out["rejected_count"]) == (5, 2, 0, 3)
    assert {(x["row"], x["field"]) for x in out["rejected"]} == {(4, "cnic"), (5, "full_name"), (6, "work_email")}
    assert all("42101" not in x["message"] for x in out["rejected"])
    assert count(s.env, "SELECT count(*) FROM employments WHERE company_id=%s AND employee_no IN ('1','2')", (s.a,)) == 2


def test_uploading_the_same_file_again_updates_instead_of_duplicating(s):
    rows = [("1", "Ayesha Raza", "42101-1111111-1", "a1@a.example.com", "Finance")]
    s.upload(s.a, s.hr_a, workbook_bytes(rows))
    again = s.upload(s.a, s.hr_a, workbook_bytes([("1", "Ayesha Raza", "42101-1111111-1", "a1@a.example.com", "Treasury")])).json()
    assert (again["created"], again["updated"]) == (0, 1)
    assert count(s.env, "SELECT department FROM employments WHERE employee_no='1' AND company_id=%s", (s.a,)) == "Treasury"
    assert count(s.env, "SELECT count(*) FROM employments WHERE employee_no='1' AND company_id=%s", (s.a,)) == 1
    assert count(s.env, "SELECT count(*) FROM users WHERE username='a1@a.example.com'") == 1


def test_one_bad_row_does_not_spoil_the_others(s):
    s.add(s.a, s.hr_a, no="9", cnic="42101-9999999-9", email="taken@a.example.com")
    out = s.upload(s.a, s.hr_a, workbook_bytes([
        ("1", "Good One", "42101-1111111-1", "g1@a.example.com", "A"),
        ("2", "Email Clash", "42101-2222222-2", "taken@a.example.com", "A"),
        ("3", "Good Two", "42101-3333333-3", "g3@a.example.com", "A"),
    ])).json()
    assert (out["created"], out["rejected_count"]) == (2, 1)
    assert out["rejected"][0]["row"] == 3 and out["rejected"][0]["field"] == "work_email"
    assert count(s.env, "SELECT count(*) FROM persons WHERE cnic_last4='2222'") == 0          # the failed row left nothing behind


def test_a_duplicate_row_inside_one_file_is_handled(s):
    row = ("1", "Ayesha Raza", "42101-1111111-1", "a1@a.example.com", "A")
    out = s.upload(s.a, s.hr_a, workbook_bytes([row, row, ("1", "Someone Else", "42101-2222222-2", "x@a.example.com", "A")])).json()
    assert (out["created"], out["updated"], out["rejected_count"]) == (1, 1, 1)


def test_hr_cannot_upload_into_another_company(s):
    r = s.upload(s.b, s.hr_a, workbook_bytes([("1", "Ayesha Raza", "42101-1111111-1", "a1@a.example.com", "A")]))
    assert r.status_code == 403 and count(s.env, "SELECT count(*) FROM employments WHERE company_id=%s", (s.b,)) == 0


@pytest.mark.parametrize("name,data", [("a.xlsx", b""), ("a.xlsx", b"just text"), ("a.xlsx", b"PK\x03\x04broken"), ("a.csv", b"1,2,3")])
def test_unusable_files_are_a_clean_422(s, name, data):
    r = s.upload(s.a, s.hr_a, data, name)
    assert r.status_code == 422 and r.json()["code"] == "validation_failed"


def test_a_file_with_no_rows_is_refused(s):
    assert s.upload(s.a, s.hr_a, workbook_bytes([])).status_code == 422


def test_oversized_uploads_are_refused_before_they_are_read(s):
    big = b"PK" + b"0" * (12 * 1024 * 1024)
    assert s.upload(s.a, s.hr_a, big).status_code == 413


def test_a_hostile_filename_is_stored_harmlessly(s):
    rows = [("1", "Ayesha Raza", "42101-1111111-1", "a1@a.example.com", "A")]
    assert s.upload(s.a, s.hr_a, workbook_bytes(rows), name="..\\..\\x\x00<script>.xlsx").status_code == 200
    name = count(s.env, "SELECT filename FROM employee_upload_batches ORDER BY created_at DESC LIMIT 1")
    assert "\x00" not in name and len(name) <= 255


def test_upload_is_audited_with_counts_only(s):
    s.upload(s.a, s.hr_a, workbook_bytes([("1", "Ayesha Raza", "42101-1111111-1", "a1@a.example.com", "A")]))
    d = count(s.env, "SELECT details::text FROM audit_log WHERE action='employment.upload'")
    assert '"created": 1' in d and "4210111111111" not in d and "Ayesha" not in d
    assert count(s.env, "SELECT rows_created FROM employee_upload_batches WHERE company_id=%s", (s.a,)) == 1


def test_upload_welcome_emails_are_queued_and_scrubbed(s):
    s.upload(s.a, s.hr_a, workbook_bytes([("1", "Ayesha Raza", "42101-1111111-1", "a1@a.example.com", "A")]))
    assert any(m[1] == "welcome" and m[0] == "a1@a.example.com" for m in s.env.notifier.sent)
    assert count(s.env, "SELECT count(*) FROM notifications_outbox WHERE template='welcome' AND payload::text <> '{}'") == 0
