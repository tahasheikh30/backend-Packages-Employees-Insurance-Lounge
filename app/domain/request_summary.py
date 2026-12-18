"""What an underwriter needs to start on a new request without signing in: who asked, what for, what they entered and
what it costs. It never holds the CNIC, a date of birth, the mobile number, a vehicle registration, engine or chassis number,
a family member's name or anything the employee typed as free text about their health. Those go only into the PDF
(see sensitive_sections)."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domain.people import age_on

_MONEY_KEYS = {"vehicle_value", "accessories_value", "device_value"}
_PDF_ONLY_DETAILS = {"registration_no", "engine_no", "chassis_no"}


def _label(key: str) -> str:
    names = {"imei": "IMEI", "make_model": "Car model", "registration_no": "Registration number", "engine_no": "Engine number",
             "chassis_no": "Chassis number", "vehicle_value": "Invoice price", "car_company": "Car company",
             "model_year": "Model year", "vehicle_color": "Colour", "vehicle_use": "Use of vehicle", "filer": "Filer status"}
    return names.get(key, key.replace("_", " ").capitalize())


def _value(key: str, value: Any) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if key in _MONEY_KEYS:
        try:
            return f"PKR {Decimal(str(value)):,.0f}"
        except InvalidOperation:
            pass
    return str(value)


def _entered(application: Mapping[str, Any]) -> Mapping[str, Any]:
    """What the employee typed. An application keeps it under "inputs" next to the price lines."""
    details = application.get("details") or {}
    inner = details.get("inputs")
    return inner if isinstance(inner, Mapping) else details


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
                ("Work email", a["work_email"]),
            ]),
            ("Request", [
                ("Product", a["product_name"]), ("Plan", a["plan_name"]), ("Submitted", str(a["submitted_at"])[:16]),
                ("Premium", f"PKR {a['premium_net']:,.2f} per {a['premium_period']}"),
                ("Employee discount", f"{a['discount_percent']:.2f}%"), ("Payroll deduction", str(a["frequency"]).replace("_", " ")),
                ("Payroll consent given", "Yes" if a.get("consent_given") else "No"),
            ]),
            ("Details entered", [(_label(k), _value(k, v)) for k, v in _entered(a).items()
                                 if k not in _PDF_ONLY_DETAILS] or [("None", "-")]),
            ("Also covered", [(m["relation"] or "Family member", f"{age_on(m['date_of_birth'], today)} years")
                              for m in members if m["relation"]] or [("None", "-")]),
        ],
    }


_SAP_FIELDS = [("father_name", "Father / husband name"), ("cnic_issue_date", "CNIC issuance date"), ("telephone", "Telephone"),
               ("city", "City"), ("address", "Residential address"), ("ntn", "NTN"), ("source_of_income", "Source of income"),
               ("customer_profile", "Profile of customer")]


def _yes_no(value: str | None) -> str:
    return {"yes": "Yes", "no": "No"}.get(value or "", "Not on record")


def sap_section(gender: str | None, profile: Mapping[str, str]) -> tuple[str, list[tuple[str, str]]]:
    """The customer details the motor form shows from SAP, with a gap shown as such rather than left out."""
    rows = [(label, profile.get(key) or "Not on record") for key, label in _SAP_FIELDS]
    rows.insert(1, ("Gender", gender.capitalize() if gender else "Not on record"))
    rows += [("Politically exposed person", _yes_no(profile.get("politically_exposed"))),
             ("Related to a politically exposed person", _yes_no(profile.get("related_to_pep")))]
    return "Customer details from SAP", rows


def sensitive_sections(
    cnic: str, application: Mapping[str, Any], members: Sequence[Mapping[str, Any]],
    sap: tuple[str, list[tuple[str, str]]] | None = None,
) -> list[tuple[str, list[tuple[str, str]]]]:
    """What stays out of the email body and goes only into the PDF: the CNIC, dates of birth, the mobile number,
    the registration number and the names of the people covered."""
    digits = "".join(c for c in cnic if c.isdigit())
    shown = f"{digits[:5]}-{digits[5:12]}-{digits[12:]}" if len(digits) == 13 else digits
    dob = application.get("employee_dob")
    rows = [("CNIC", shown), ("Employee date of birth", dob.isoformat() if dob else "Not on record"),
            ("Mobile", application.get("mobile") or "Not on record")]
    for key in sorted(_PDF_ONLY_DETAILS):
        if _entered(application).get(key):
            rows.append((_label(key), str(_entered(application)[key])))
    covered = [
        (m["relation"], f"{m['full_name']}, born {m['date_of_birth'].isoformat() if m['date_of_birth'] else 'not on record'}")
        for m in members
        if m["relation"]
    ]
    return [("Identity (confidential)", rows), *([sap] if sap else []),
            ("Also covered, names and dates of birth", covered or [("None", "-")])]


def encode(summary: Mapping[str, Any]) -> str:
    return json.dumps(summary, default=str)


def decode(text: str) -> dict[str, Any]:
    return dict(json.loads(text))


def as_text(summary: Mapping[str, Any]) -> str:
    lines: list[str] = []
    for title, rows in summary["sections"]:
        lines += ["", title.upper()] + [f"{k}: {v}" for k, v in rows]
    return "\n".join(lines).lstrip()
