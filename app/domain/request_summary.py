"""What an underwriter needs to start on a new request without signing in: who asked, what for, what they entered and
what it costs. It never holds the CNIC, a date of birth or anything the employee typed as free text about their health."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domain.people import age_on

_MONEY_KEYS = {"vehicle_value", "accessories_value", "device_value"}


def _label(key: str) -> str:
    return {"imei": "IMEI", "make_model": "Car model"}.get(key, key.replace("_", " ").capitalize())


def _value(key: str, value: Any) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if key in _MONEY_KEYS:
        try:
            return f"PKR {Decimal(str(value)):,.0f}"
        except InvalidOperation:
            pass
    return str(value)


def build(application: Mapping[str, Any], members: Sequence[Mapping[str, Any]], today: date) -> dict[str, Any]:
    """Sections of label and value pairs, plain strings only, so it can travel in the outbox as JSON."""
    a = application
    return {
        "reference": str(a["id"]),
        "title": f"{a['product_name']}: {a['plan_name']}",
        "sections": [
            ("Employee", [
                ("Name", a["employee_name"]), ("Employee number", a["employee_no"]), ("Company", a["company_name"]),
                ("Department", a.get("department") or "Not on record"), ("Grade", a.get("grade") or "Not on record"),
                ("Work email", a["work_email"]), ("Mobile", a.get("mobile") or "Not on record"),
            ]),
            ("Request", [
                ("Product", a["product_name"]), ("Plan", a["plan_name"]), ("Submitted", str(a["submitted_at"])[:16]),
                ("Premium", f"PKR {a['premium_net']:,.2f} per {a['premium_period']}"),
                ("Employee discount", f"{a['discount_percent']:.2f}%"), ("Payroll deduction", str(a["frequency"]).replace("_", " ")),
                ("Payroll consent given", "Yes" if a.get("consent_given") else "No"),
            ]),
            ("Details entered", [(_label(k), _value(k, v)) for k, v in (a["details"] or {}).items()] or [("None", "-")]),
            ("Also covered", [(m["relation"] or "Family member", f"{m['full_name']}, {age_on(m['date_of_birth'], today)} years")
                              for m in members if m["relation"]] or [("None", "-")]),
        ],
    }


def sensitive_sections(
    cnic: str, employee_dob: date | None, members: Sequence[Mapping[str, Any]]
) -> list[tuple[str, list[tuple[str, str]]]]:
    """What stays out of the email body and goes only into the PDF: the CNIC and dates of birth."""
    digits = "".join(c for c in cnic if c.isdigit())
    shown = f"{digits[:5]}-{digits[5:12]}-{digits[12:]}" if len(digits) == 13 else digits
    rows = [("CNIC", shown), ("Employee date of birth", employee_dob.isoformat() if employee_dob else "Not on record")]
    covered = [
        (m["relation"], f"{m['full_name']}: {m['date_of_birth'].isoformat() if m['date_of_birth'] else 'Not on record'}")
        for m in members
        if m["relation"]
    ]
    return [("Identity (confidential)", rows), ("Also covered, dates of birth", covered or [("None", "-")])]


def encode(summary: Mapping[str, Any]) -> str:
    return json.dumps(summary, default=str)


def decode(text: str) -> dict[str, Any]:
    return dict(json.loads(text))


def as_text(summary: Mapping[str, Any]) -> str:
    lines: list[str] = []
    for title, rows in summary["sections"]:
        lines += ["", title.upper()] + [f"{k}: {v}" for k, v in rows]
    return "\n".join(lines).lstrip()
