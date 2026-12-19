"""The details every travel request carries besides the trip type, family and days that price it."""
from datetime import date, timedelta


def trip_details(**over: object) -> dict[str, object]:
    return {"travel_from": (date.today() + timedelta(days=5)).isoformat(), "destination": "Worldwide", "passport_no": "AB1234567",
            "mother_name": "Nasreen Khan", "beneficiary_name": "Sana Khan", "beneficiary_cnic": "42101-7654321-0",
            "beneficiary_relationship": "Spouse", "beneficiary_address": "House 1, Block 2, Karachi",
            "declaration_not_for_treatment": "Yes", "declaration_good_health": "Yes", "medical_history": "Mild asthma", **over}
