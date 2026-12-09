"""Records shaped like SuccessFactors Employee Central OData v2 answers."""
from __future__ import annotations

from typing import Any


def ms(year: int, month: int, day: int) -> str:
    from datetime import UTC, datetime
    return f"/Date({int(datetime(year, month, day, tzinfo=UTC).timestamp() * 1000)})/"


def entity(user_id: str = "SF1001", *, first: str = "Amna", last: str = "Raza", cnic: str | None = "42101-1234567-1",
           email: str | None = "amna@alpha.example", phone: str | None = "0300-1234567", company: str = "alpha",
           department: str = "Finance", grade: str = "G5", start=(2020, 1, 15), end: tuple[int, int, int] | None = None,
           dob=(1990, 5, 20), gender: str = "F") -> dict[str, Any]:
    return {
        "userId": user_id,
        "startDate": ms(*start),
        "endDate": ms(*end) if end else ms(9999, 12, 31),
        "personNav": {
            "dateOfBirth": ms(*dob),
            "personalInfoNav": {"results": [{"startDate": ms(2000, 1, 1), "firstName": first, "lastName": last, "gender": gender}]},
            "emailNav": {"results": ([{"emailAddress": email, "isPrimary": True, "emailType": "B"}] if email else [])},
            "phoneNav": {"results": ([{"phoneNumber": phone, "isPrimary": True}] if phone else [])},
            "nationalIdNav": {"results": ([{"country": "PAK", "cardType": "CNIC", "nationalId": cnic}] if cnic else [])},
        },
        "jobInfoNav": {"results": [{"startDate": ms(2020, 1, 15), "company": company, "department": department, "payGrade": grade}]},
    }


def page(items: list[dict[str, Any]], next_url: str | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {"results": items}
    if next_url:
        d["__next"] = next_url
    return {"d": d}
