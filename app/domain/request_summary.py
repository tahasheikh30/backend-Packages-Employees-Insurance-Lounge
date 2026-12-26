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
_PDF_ONLY_DETAILS = {"registration_no", "engine_no", "chassis_no", "passport_no", "mother_name", "beneficiary_name",
                     "beneficiary_cnic", "beneficiary_relationship", "beneficiary_address", "medical_history"}
_BENEFICIARY = ("beneficiary_name", "beneficiary_cnic", "beneficiary_relationship", "beneficiary_address")
# Answered by the employee on the motor form (SAP does not hold them); they go in the PDF with the customer profile.
_PROFILE_ANSWERS = ("source_of_income", "customer_profile", "politically_exposed", "related_to_pep")
DETAILS = "Details entered"
IDENTITY = "Identity"
CONTACT = "Contact and customer profile"
NOT_ON_RECORD = "Not on record"

type Pairs = list[tuple[str, str]]          # a label and its value


def _label(key: str) -> str:
    names = {"imei": "IMEI", "make_model": "Car model", "registration_no": "Registration number", "engine_no": "Engine number",
             "chassis_no": "Chassis number", "vehicle_value": "Invoice price", "car_company": "Car company",
             "model_year": "Model year", "vehicle_color": "Colour", "vehicle_use": "Use of vehicle", "filer": "Filer status",
             "politically_exposed": "Politically exposed person (PEP)", "related_to_pep": "Related to a PEP",
             "travel_from": "Travelling from", "duration_days": "Days", "passport_no": "Passport number", "mother_name": "Mother's name",
             "beneficiary_cnic": "Beneficiary CNIC", "declaration_not_for_treatment": "Not travelling for medical treatment",
             "declaration_good_health": "In good health, no heart disease, high blood pressure, kidney disease, cancer or diabetes",
             "medical_history": "Existing ailment or medical history"}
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


def build(application: Mapping[str, Any], members: Sequence[Mapping[str, Any]], today: date, provider_name: str = "") -> dict[str, Any]:
    """Sections of label and value pairs, plain strings only, so it can travel in the outbox as JSON."""
    a = application
    return {
        "reference": str(a["id"]),
        "title": f"{a['product_name']}: {a['plan_name']}",
        "details_title": {"vehicle": "Vehicle details", "travel": "Trip details"}.get(str(a.get("category")), "Details entered"),
        "sections": [
            ("Employee", [
                ("Name", a["employee_name"]), ("Employee number", a["employee_no"]), ("Company", a["company_name"]),
                ("Department", a.get("department") or NOT_ON_RECORD), ("Grade", a.get("grade") or NOT_ON_RECORD),
                ("Work email", a["work_email"]),
            ]),
            ("Requested plan", [
                ("Product", a["product_name"]), ("Plan", a["plan_name"]), *([("Provider", provider_name)] if provider_name else []),
                ("Bought for", _bought_for(members)), ("Submitted", str(a["submitted_at"])[:16]),
                (_money_word(a), f"PKR {a['premium_net']:,.2f} per {a['premium_period']}"),
                *([("Takaful model", _model(a))] if a.get("takaful") else []),
                *[(c["label"], f"PKR {c['amount']}") for c in (a.get("details") or {}).get("charges", [])],
                ("Employee discount", f"{a['discount_percent']:.2f}%"), ("Payroll deduction", str(a["frequency"]).replace("_", " ")),
                ("Payroll consent given", "Yes" if a.get("consent_given") else "No"),
            ]),
            (DETAILS, [(_label(k), _value(k, v)) for k, v in _entered(a).items()
                                 if k not in _PDF_ONLY_DETAILS and k not in _PROFILE_ANSWERS] or [("None", "-")]),
            ("Also covered", [(m["relation"] or "Family member", f"{age_on(m['date_of_birth'], today)} years")
                              for m in members if m["relation"] and not m.get("insured")] or [("None", "-")]),
        ],
    }


def _money_word(a: Mapping[str, Any]) -> str:
    """A takaful participant pays a contribution into the pool; only a conventional policyholder pays a premium."""
    return "Contribution" if a.get("takaful") else "Premium"


def _model(a: Mapping[str, Any]) -> str:
    fee = a.get("wakala_fee_percent")
    return "Takaful (wakala)" + (f", wakala fee {Decimal(str(fee)).normalize():f}% of the contribution" if fee else "")


def _relation(member: Mapping[str, Any]) -> str:
    return str(member["relation"]).replace("_", " ").capitalize()


def _bought_for(members: Sequence[Mapping[str, Any]]) -> str:
    """The email names only the relationship; who the person is stays in the PDF."""
    insured = next((m for m in members if m.get("insured")), None)
    return "Myself" if insured is None else f"A family member ({_relation(insured)})"


def _declaration(application: Mapping[str, Any]) -> str:
    when = application.get("insured_declared_at")
    if not when:
        return NOT_ON_RECORD
    return (f"The employee confirmed on {str(when)[:10]} that they have an insurable interest in this person, "
            "and that this person knows about the cover and agrees to it")


def _yes_no(value: str | None) -> str:
    return {"yes": "Yes", "no": "No"}.get((value or "").lower(), NOT_ON_RECORD)


def _answer(entered: Mapping[str, Any], profile: Mapping[str, Any], key: str) -> str | None:
    """What the employee answered on the form; for older requests, whatever SAP or the HR sheet held."""
    return entered.get(key) or profile.get(key)


def _gap(value: Any) -> str:
    return str(value) if value else NOT_ON_RECORD


def _date_or_gap(value: date | None) -> str:
    return value.isoformat() if value else NOT_ON_RECORD


def _age_or_gap(born: date | None, today: date) -> str:
    return f"{age_on(born, today)} years" if born else NOT_ON_RECORD


def _cnic(value: str) -> str:
    digits = "".join(c for c in value if c.isdigit())
    return f"{digits[:5]}-{digits[5:12]}-{digits[12:]}" if len(digits) == 13 else digits


def _entered_rows(entered: Mapping[str, Any], keys: Sequence[str]) -> Pairs:
    return [(_label(k), str(entered[k])) for k in keys if entered.get(k)]


def _identity(cnic: str, application: Mapping[str, Any], sap: Mapping[str, Any] | None, *, travel: bool) -> Pairs:
    rows: Pairs = [("CNIC", _cnic(cnic)), ("Date of birth", _date_or_gap(application.get("employee_dob")))]
    if sap is not None:
        profile, gender = sap.get("profile") or {}, sap.get("gender")
        rows += [("Gender", gender.capitalize() if gender else NOT_ON_RECORD), ("CNIC issuance date", _gap(profile.get("cnic_issue_date")))]
        if not travel:
            rows += [("Father / husband name", _gap(profile.get("father_name"))), ("NTN", _gap(profile.get("ntn")))]
    return rows + _entered_rows(_entered(application), ("passport_no", "mother_name"))


def _contact(application: Mapping[str, Any], sap: Mapping[str, Any] | None, *, travel: bool) -> Pairs:
    rows: Pairs = [("Mobile", _gap(application.get("mobile")))]
    if sap is None:
        return rows
    profile, entered = sap.get("profile") or {}, _entered(application)
    rows += [("Telephone", _gap(profile.get("telephone"))), ("City", _gap(profile.get("city"))),
             ("Residential address", _gap(profile.get("address")))]
    if not travel:
        rows += [("Source of income", _gap(_answer(entered, profile, "source_of_income"))),
                 ("Profile of customer", _gap(_answer(entered, profile, "customer_profile"))),
                 ("Politically exposed person (PEP)", _yes_no(_answer(entered, profile, "politically_exposed"))),
                 ("Related to a PEP", _yes_no(_answer(entered, profile, "related_to_pep")))]
    return rows


def _insured_person(application: Mapping[str, Any], members: Sequence[Mapping[str, Any]], today: date) -> Pairs:
    """The family member the plan is bought for, if it is not the employee."""
    insured = next((m for m in members if m.get("insured")), None)
    if insured is None:
        return []
    return [("Name", insured["full_name"]), ("Relationship", _relation(insured)),
            ("Date of birth", _date_or_gap(insured["date_of_birth"])), ("Age", _age_or_gap(insured["date_of_birth"], today)),
            ("CNIC / B-form number", _gap(insured.get("id_number"))), ("Declaration", _declaration(application))]


def sensitive_sections(
    cnic: str, application: Mapping[str, Any], members: Sequence[Mapping[str, Any]], today: date,
    sap: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """What stays out of the email body and goes only into the PDF: the CNIC, dates of birth, the mobile number, the
    customer details held in SAP (vehicle plans), the vehicle registration, engine and chassis numbers and the names of
    the people covered. `sap` is {"gender": ..., "profile": {...}} and is None for plans that do not ask for it. A gap
    is shown as "Not on record" rather than left out."""
    entered, travel = _entered(application), application.get("category") == "travel"
    sections: list[tuple[str, Pairs]] = [
        ("Insured person (the employee is buying and paying for this person)", _insured_person(application, members, today)),
        (IDENTITY, _identity(cnic, application, sap, travel=travel)),
        (CONTACT, _contact(application, sap, travel=travel)),
        (DETAILS, _entered_rows(entered, ("engine_no", "chassis_no", "registration_no"))),
        ("Beneficiary", _entered_rows(entered, _BENEFICIARY)),
        ("Medical history", _entered_rows(entered, ("medical_history",))),
        ("Plan questions", [(a["label"], a["value"]) for a in (application.get("details") or {}).get("answers", [])]),
    ]
    return {
        "sections": [(title, rows) for title, rows in sections if rows],
        "covered": [{"relation": m["relation"], "name": m["full_name"], "age": _age_or_gap(m["date_of_birth"], today),
                     "dob": _date_or_gap(m["date_of_birth"])}
                    for m in members if m["relation"] and not m.get("insured")],
    }


def for_pdf(summary: Mapping[str, Any], sealed: Mapping[str, Any] | None) -> dict[str, Any]:
    """The email summary joined with what was sealed in the outbox, ready for the PDF. Sealed rows of a section that the
    summary also has (the vehicle numbers next to the details entered) are added to it; the rest become sections of
    their own."""
    merged = {**summary, "sections": [(t, list(r)) for t, r in summary["sections"]]}
    if not sealed:
        return merged
    for title, rows in sealed.get("sections", []):
        for existing_title, existing in merged["sections"]:
            if existing_title == title:
                existing += [r for r in rows if tuple(r) not in {tuple(e) for e in existing}]
                break
        else:
            merged["sections"].append((title, list(rows)))
    if "covered" in sealed:
        merged["covered"] = list(sealed["covered"])
    return merged


def encode(summary: Mapping[str, Any]) -> str:
    return json.dumps(summary, default=str)


def decode(text: str) -> dict[str, Any]:
    return dict(json.loads(text))


def as_text(summary: Mapping[str, Any]) -> str:
    lines: list[str] = []
    for title, rows in summary["sections"]:
        lines += ["", title.upper()] + [f"{k}: {v}" for k, v in rows]
    return "\n".join(lines).lstrip()
