"""The employee directory (SAP SuccessFactors Employee Central) as the Lounge sees it, and the mapping from the OData
JSON to it. Pure: no network. The mapping rules are in one place so a tenant that differs can be adjusted here."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

_MS_DATE = re.compile(r"^/Date\((-?\d+)(?:[+-]\d+)?\)/$")
_GENDER = {"M": "male", "F": "female"}
OPEN_ENDED = date(9999, 12, 31)                       # SuccessFactors marks "no end date" with this


@dataclass(frozen=True)
class DirectoryEmployee:
    sf_user_id: str
    is_active: bool
    company_code: str | None = None
    full_name: str | None = None
    national_id: str | None = None
    work_email: str | None = None
    mobile: str | None = None
    department: str | None = None
    grade: str | None = None
    joining_date: date | None = None
    date_of_birth: date | None = None
    gender: str | None = None
    # Customer details for the motor form. Where a tenant keeps these is the part most likely to differ: adjust map_employment.
    profile: Mapping[str, str | None] | None = None


@dataclass(frozen=True)
class SkippedRecord:
    """A record that could not even be read. `ref` is the SuccessFactors user ID when there was one."""

    ref: str | None
    reason: str


def parse_sf_date(value: Any) -> date | None:
    """SuccessFactors sends /Date(1700000000000)/ in OData v2 and ISO text in some fields."""
    if value in (None, ""):
        return None
    if isinstance(value, str):
        m = _MS_DATE.match(value.strip())
        if m:
            return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=UTC).date()
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).date()
        except ValueError:
            return None
    return None


def _items(value: Any) -> list[Mapping[str, Any]]:
    """A navigation property is one object, a {"results": [...]} collection, a list, or missing."""
    if isinstance(value, Mapping):
        inner = value.get("results")
        if isinstance(inner, list):
            return [i for i in inner if isinstance(i, Mapping)]
        return [value]
    if isinstance(value, list):
        return [i for i in value if isinstance(i, Mapping)]
    return []


def _latest(items: list[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The record in force now: the one with the latest start date."""
    dated = sorted(items, key=lambda i: parse_sf_date(i.get("startDate")) or date.min)
    return dated[-1] if dated else None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    out = str(value).strip()
    return out or None


def _primary(items: list[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    for item in items:
        if str(item.get("isPrimary")).lower() == "true":
            return item
    return items[0] if items else None


def _national_id(items: list[Mapping[str, Any]]) -> str | None:
    for item in items:
        if str(item.get("cardType") or "").upper() == "CNIC" or str(item.get("country") or "").upper() in {"PAK", "PK"}:
            return _text(item.get("nationalId"))
    return None


def _national_id_of(items: list[Mapping[str, Any]], card: str) -> Mapping[str, Any] | None:
    return next((i for i in items if str(i.get("cardType") or "").upper() == card), None)


def _profile(person: Mapping[str, Any], info: Mapping[str, Any] | None) -> dict[str, str | None]:
    """Only what SAP actually holds; empty when it holds none of it."""
    found = _profile_all(person, info)
    return {k: v for k, v in found.items() if v}


def _profile_all(person: Mapping[str, Any], info: Mapping[str, Any] | None) -> dict[str, str | None]:
    ids = _items(person.get("nationalIdNav"))
    cnic = _national_id_of(ids, "CNIC")
    ntn = _national_id_of(ids, "NTN")
    address = _primary(_items(person.get("homeAddressNav")))
    landline = next((p for p in _items(person.get("phoneNav")) if str(p.get("phoneType") or "").upper() in {"LANDLINE", "HOME"}), None)
    issued = parse_sf_date(cnic.get("issueDate")) if cnic else None
    street = " ".join(p for p in (_text(address.get("address1")), _text(address.get("address2"))) if p) if address else ""
    return {
        "father_name": _text(info.get("fatherName")) if info else None,
        "cnic_issue_date": issued.isoformat() if issued else None,
        "city": _text(address.get("city")) if address else None,
        "address": street or None,
        "telephone": _text(landline.get("phoneNumber")) if landline else None,
        "ntn": _text(ntn.get("nationalId")) if ntn else None,
    }


def map_employment(entity: Mapping[str, Any], today: date) -> DirectoryEmployee | SkippedRecord:  # noqa: C901 - one read per field
    """One EmpEmployment record (with its person and job expanded) to a DirectoryEmployee."""
    user_id = _text(entity.get("userId"))
    if user_id is None:
        return SkippedRecord(None, "missing_user_id")
    end = parse_sf_date(entity.get("endDate"))
    active = end is None or end >= OPEN_ENDED or end > today
    person = entity.get("personNav") if isinstance(entity.get("personNav"), Mapping) else {}
    assert isinstance(person, Mapping)
    info = _latest(_items(person.get("personalInfoNav")))
    job = _latest(_items(entity.get("jobInfoNav")))
    name = " ".join(p for p in (_text(info.get("firstName")), _text(info.get("lastName"))) if p) if info else ""
    email = _primary(_items(person.get("emailNav")))
    phone = _primary(_items(person.get("phoneNav")))
    return DirectoryEmployee(
        sf_user_id=user_id,
        is_active=active,
        company_code=_text(job.get("company")) if job else None,
        full_name=name or None,
        national_id=_national_id(_items(person.get("nationalIdNav"))),
        work_email=(_text(email.get("emailAddress")) or "").lower() or None if email else None,
        mobile=_text(phone.get("phoneNumber")) if phone else None,
        department=_text(job.get("department")) if job else None,
        grade=_text(job.get("payGrade")) if job else None,
        joining_date=parse_sf_date(entity.get("startDate")),
        date_of_birth=parse_sf_date(person.get("dateOfBirth")),
        gender=_GENDER.get(str(info.get("gender") or "").upper()) if info else None,
        profile=_profile(person, info) or None,
    )
