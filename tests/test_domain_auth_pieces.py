from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest

from app.domain.email_templates import render
from app.domain.employee_master import canonical_header, masked_id, validate_row
from app.domain.errors import ValidationFailed
from app.domain.otp import code_matches, generate_code, hash_code
from app.domain.passwords import generate_temporary_password, validate_new_password

KEY = b"o" * 32
TODAY = date(2026, 12, 7)


# ---------------------------------------------------------------- OTP
def test_codes_are_six_digits():
    for _ in range(300):
        c = generate_code()
        assert len(c) == 6 and c.isdigit()


def test_codes_are_not_constant():
    assert len({generate_code() for _ in range(50)}) > 20


def test_hash_matches_only_the_right_code_and_challenge():
    cid = uuid4()
    h = hash_code("123456", cid, KEY)
    assert code_matches("123456", cid, KEY, h)
    assert not code_matches("123457", cid, KEY, h)
    assert not code_matches("123456", uuid4(), KEY, h)           # bound to the challenge
    assert not code_matches("123456", cid, b"x" * 32, h)         # bound to the server key


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "12345a", " 12345", "１２３４５６", "123 456", "12345\n"])
def test_malformed_codes_never_match(bad):
    cid = uuid4()
    assert not code_matches(bad, cid, KEY, hash_code("123456", cid, KEY))


def test_hash_does_not_contain_the_code():
    assert "123456" not in hash_code("123456", uuid4(), KEY)


# ---------------------------------------------------------------- passwords
@pytest.mark.parametrize("pw", ["Abcdef1234", "a-long-passphrase-with-1-digit", "ПарольПароль1"])
def test_acceptable_passwords(pw):
    validate_new_password(pw, username="ayesha")


@pytest.mark.parametrize("pw,why", [
    ("Short1", "length"), ("onlyletterslongenough", "digit"), ("1234567890123", "letter"),
    ("a" * 80 + "1", "too long"), ("tab\there1234", "control"), ("nul\x00char1234", "nul"),
])
def test_rejected_passwords(pw, why):
    with pytest.raises(ValidationFailed):
        validate_new_password(pw)


def test_password_may_not_contain_username_or_equal_old():
    with pytest.raises(ValidationFailed):
        validate_new_password("xxAyeshaxx12345", username="ayesha")
    with pytest.raises(ValidationFailed):
        validate_new_password("Sameone12345", old="Sameone12345")
    validate_new_password("Abc12345678", username="ab")          # short usernames are not matched


def test_temporary_passwords_are_valid_and_varied():
    seen = set()
    for _ in range(100):
        pw = generate_temporary_password()
        validate_new_password(pw)
        assert any(c.isupper() for c in pw) and any(c.islower() for c in pw) and any(c.isdigit() for c in pw)
        assert not set(pw) & set("0O1lI")
        seen.add(pw)
    assert len(seen) == 100


# ---------------------------------------------------------------- email templates
def test_every_template_renders():
    for t, p in [("otp_login", {"code": "123456", "minutes": 10}), ("otp_password_reset", {"code": "123456", "minutes": 10}),
                 ("welcome", {"username": "a@b.c", "password": "x"}), ("password_reset_temp", {"username": "a", "password": "x"})]:
        subject, body = render(t, p)
        assert subject and body


def test_unknown_template_is_refused():
    with pytest.raises(ValidationFailed):
        render("nope", {})


# ---------------------------------------------------------------- employee master rows
GOOD = {"employee_no": "1001", "full_name": "Ayesha Raza", "cnic": "42101-1234567-1", "work_email": "Ayesha.Raza@Packages.com.pk",
        "department": "Finance", "grade": "M3", "joining_date": "2020-03-01", "gender": "F", "mobile": "0300-1234567"}


def ok(**over):
    data, errs = validate_row({**GOOD, **over}, 2, TODAY)
    assert not errs, errs
    return data


def bad(**over):
    data, errs = validate_row({**GOOD, **over}, 2, TODAY)
    assert data is None and errs
    return errs


def test_good_row():
    d = ok()
    assert d.cnic == "4210112345671" and d.work_email == "ayesha.raza@packages.com.pk" and d.gender == "female"
    assert d.joining_date == date(2020, 3, 1)


def test_excel_numbers_and_dates_are_understood():
    d = ok(employee_no=1001.0, joining_date=date(2020, 3, 1))
    assert d.employee_no == "1001"


@pytest.mark.parametrize("field", ["employee_no", "full_name", "cnic", "work_email"])
def test_required_fields(field):
    errs = bad(**{field: ""})
    assert any(e.field == field for e in errs)


@pytest.mark.parametrize("cnic", ["123", "42101-123456-1", "4210112345", "abcdefghijklm", "42101/1234567/1", "42101-1234567-12"])
def test_bad_cnic_is_rejected_without_echoing_it(cnic):
    errs = bad(cnic=cnic)
    assert all(cnic not in e.message for e in errs)


@pytest.mark.parametrize("email", ["nope", "a@b", "a b@c.com", "@c.com", "a@c..", "x" * 250 + "@a.com"])
def test_bad_emails(email):
    assert any(e.field == "work_email" for e in bad(work_email=email))


@pytest.mark.parametrize("value", ["=SUM(A1)", "+1", "-2", "@cmd"])
@pytest.mark.parametrize("field", ["full_name", "department", "grade"])
def test_formula_injection_is_refused(field, value):
    assert any(e.field == field for e in bad(**{field: value}))


def test_control_characters_are_refused():
    assert bad(full_name="Bad\x00Name")
    assert bad(department="line\nbreak")


@pytest.mark.parametrize("no", ["../etc", "a b", "x" * 41, "-1", "1001;DROP"])
def test_bad_employee_numbers(no):
    assert any(e.field == "employee_no" for e in bad(employee_no=no))


def test_dates_are_checked():
    assert any(e.field == "joining_date" for e in bad(joining_date="2027-01-01"))        # future
    assert any(e.field == "joining_date" for e in bad(joining_date="yesterday"))
    assert any(e.field == "date_of_birth" for e in bad(date_of_birth="2020-01-01"))      # age 6
    assert any(e.field == "date_of_birth" for e in bad(date_of_birth="1900-01-01"))
    assert ok(joining_date="01/03/2020").joining_date == date(2020, 3, 1)


def test_gender_values():
    assert ok(gender="Male").gender == "male" and ok(gender="").gender is None
    assert any(e.field == "gender" for e in bad(gender="other"))


def test_unknown_columns_become_extra_and_are_bounded():
    extra = {f"col{i}": f"v{i}" for i in range(40)}
    d = ok(**extra)
    assert len(d.extra) == 20 and all(len(v) <= 200 for v in d.extra.values())
    assert ok(blood_group="O+").extra == {"blood_group": "O+"}


def test_all_problems_are_reported_together():
    errs = bad(full_name="", cnic="1", work_email="x")
    assert {e.field for e in errs} == {"full_name", "cnic", "work_email"}


@pytest.mark.parametrize("raw,canon", [("Employee ID", "employee_no"), ("EMP NO.", "employee_no"), ("Name", "full_name"),
                                       ("CNIC No", "cnic"), ("Email", "work_email"), ("Date of Joining", "joining_date"),
                                       ("Department", "department"), ("Something Else", "something_else")])
def test_header_aliases(raw, canon):
    assert canonical_header(raw) == canon


def test_masked_id():
    assert masked_id("5671") == "*********5671" and masked_id(None).endswith("****")
