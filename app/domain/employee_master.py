"""Validation of one employee-master row (from the Excel upload or the add-employee form).

Pure functions: no I/O. Each problem is reported with its field and a plain message, and never
echoes the value of a sensitive field (a rejected CNIC is not printed back)."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

_HEADER_ALIASES = {
    "employee_no": "employee_no", "employee_id": "employee_no", "emp_no": "employee_no", "emp_id": "employee_no",
    "employee_code": "employee_no", "employee_number": "employee_no", "staff_no": "employee_no",
    "full_name": "full_name", "name": "full_name", "employee_name": "full_name",
    "cnic": "cnic", "cnic_no": "cnic", "cnic_number": "cnic", "nic": "cnic",
    "work_email": "work_email", "email": "work_email", "official_email": "work_email", "company_email": "work_email",
    "mobile": "mobile", "mobile_no": "mobile", "phone": "mobile", "cell": "mobile",
    "department": "department", "dept": "department",
    "grade": "grade", "designation": "grade",
    "joining_date": "joining_date", "date_of_joining": "joining_date", "doj": "joining_date",
    "date_of_birth": "date_of_birth", "dob": "date_of_birth",
    "gender": "gender", "sex": "gender",
    "father_name": "father_name", "father_husband_name": "father_name", "father_or_husband_name": "father_name",
    "cnic_issue_date": "cnic_issue_date", "cnic_issuance_date": "cnic_issue_date",
    "city": "city", "address": "address", "residential_address": "address",
    "telephone": "telephone", "landline": "telephone", "ntn": "ntn", "ntn_no": "ntn",
    "source_of_income": "source_of_income", "customer_profile": "customer_profile", "profile_of_customer": "customer_profile",
    "politically_exposed": "politically_exposed", "pep": "politically_exposed",
    "related_to_pep": "related_to_pep", "related_to_politically_exposed_person": "related_to_pep",
}
# Customer details the motor form shows read-only. Kept together, encrypted, on the person.
PROFILE_TEXT = {"father_name": 80, "city": 60, "address": 250, "telephone": 20, "ntn": 20, "source_of_income": 60, "customer_profile": 60}
PROFILE_YES_NO = ("politically_exposed", "related_to_pep")
KNOWN = {"employee_no", "full_name", "cnic", "work_email", "mobile", "department", "grade",
         "joining_date", "date_of_birth", "gender", "cnic_issue_date", *PROFILE_TEXT, *PROFILE_YES_NO}
REQUIRED = ("employee_no", "full_name", "cnic", "work_email")
MAX_EXTRA_COLUMNS = 20

_EMPNO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,39}$")
_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
_PHONE = re.compile(r"^\+?[0-9][0-9 -]{6,18}[0-9]$")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def normalise_digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def masked_id(last4: str | None) -> str:
    return "*********" + (last4 or "****")


def normalise_header(raw: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(raw or "").strip().lower()).strip("_")


def canonical_header(raw: Any) -> str:
    h = normalise_header(raw)
    return _HEADER_ALIASES.get(h, h)


@dataclass(frozen=True)
class RowError:
    row: int
    field: str
    message: str


@dataclass(frozen=True)
class EmployeeInput:
    employee_no: str
    full_name: str
    cnic: str                      # digits only, 13 of them
    work_email: str
    mobile: str | None = None
    department: str | None = None
    grade: str | None = None
    joining_date: date | None = None
    date_of_birth: date | None = None
    gender: str | None = None
    extra: dict[str, str] = field(default_factory=dict)
    profile: dict[str, str] = field(default_factory=dict)       # father_name, cnic_issue_date, city, address, ntn and so on


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)                      # Excel stores 1001 as 1001.0
    return str(value).strip()


def _clean_label(value: str, name: str, errors: list[str], *, maxlen: int, required: bool) -> str | None:
    if not value:
        if required:
            errors.append(f"{name} is required")
        return None
    if len(value) > maxlen:
        errors.append(f"{name} is too long")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        errors.append(f"{name} contains invalid characters")
    if value.startswith(_FORMULA_START):
        errors.append(f"{name} must not start with = + - or @")     # spreadsheet formula injection
    return value


def _date(value: Any, name: str, errors: list[str]) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    errors.append(f"{name} is not a valid date")
    return None


def validate_row(  # noqa: C901 - ten independent field checks; splitting them would only scatter the rules
        raw: Mapping[str, Any], row_no: int, today: date) -> tuple[EmployeeInput | None, list[RowError]]:
    msgs: dict[str, list[str]] = {}

    def bucket(name: str) -> list[str]:
        return msgs.setdefault(name, [])

    emp = _clean_label(_text(raw.get("employee_no")), "employee_no", bucket("employee_no"), maxlen=40, required=True)
    if emp and not _EMPNO.match(emp):
        bucket("employee_no").append("employee_no may contain only letters, digits and . _ / -")
    name = _clean_label(_text(raw.get("full_name")), "full_name", bucket("full_name"), maxlen=120, required=True)
    if name and len(name) < 2:
        bucket("full_name").append("full_name is too short")

    cnic_digits = ""
    cnic_raw = _text(raw.get("cnic"))
    if not cnic_raw:
        bucket("cnic").append("cnic is required")
    else:
        cnic_digits = normalise_digits(cnic_raw)
        if len(cnic_digits) != 13 or not re.fullmatch(r"[0-9 -]+", cnic_raw):
            bucket("cnic").append("cnic must have 13 digits")      # the value itself is never echoed

    email = _text(raw.get("work_email")).lower()
    if not email:
        bucket("work_email").append("work_email is required")
    elif len(email) > 254 or not _EMAIL.match(email):
        bucket("work_email").append("work_email is not a valid email address")

    mobile = _text(raw.get("mobile")) or None
    if mobile and not _PHONE.match(mobile):
        bucket("mobile").append("mobile is not a valid phone number")
    dept = _clean_label(_text(raw.get("department")), "department", bucket("department"), maxlen=80, required=False)
    grade = _clean_label(_text(raw.get("grade")), "grade", bucket("grade"), maxlen=80, required=False)

    joining = _date(raw.get("joining_date"), "joining_date", bucket("joining_date"))
    if joining and joining > today:
        bucket("joining_date").append("joining_date cannot be in the future")
    dob = _date(raw.get("date_of_birth"), "date_of_birth", bucket("date_of_birth"))
    if dob and not (16 <= (today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))) <= 100):
        bucket("date_of_birth").append("date_of_birth gives an implausible age")

    gender_raw = _text(raw.get("gender")).lower()
    gender = {"m": "male", "male": "male", "f": "female", "female": "female", "": None}.get(gender_raw, "?")
    if gender == "?":
        bucket("gender").append("gender must be male or female")
        gender = None

    profile: dict[str, str] = {}
    for key, limit in PROFILE_TEXT.items():
        value = _clean_label(_text(raw.get(key)), key, bucket(key), maxlen=limit, required=False)
        if value:
            profile[key] = value
    issued = _date(raw.get("cnic_issue_date"), "cnic_issue_date", bucket("cnic_issue_date"))
    if issued and issued > today:
        bucket("cnic_issue_date").append("cnic_issue_date cannot be in the future")
    elif issued:
        profile["cnic_issue_date"] = issued.isoformat()
    for key in PROFILE_YES_NO:
        answer = _text(raw.get(key)).lower()
        if answer in {"yes", "y", "true"}:
            profile[key] = "yes"
        elif answer in {"no", "n", "false"}:
            profile[key] = "no"
        elif answer:
            bucket(key).append(f"{key} must be yes or no")

    extra: dict[str, str] = {}
    for key, value in raw.items():
        if key in KNOWN or not key:
            continue
        if len(extra) >= MAX_EXTRA_COLUMNS:
            break
        text = _text(value)
        if text:
            extra[str(key)[:60]] = text[:200]

    errors = [RowError(row_no, f, m) for f, ms in msgs.items() for m in ms]
    if errors:
        return None, errors
    return EmployeeInput(emp or "", name or "", cnic_digits, email, mobile, dept, grade, joining, dob, gender, extra, profile), []
