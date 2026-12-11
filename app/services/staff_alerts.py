"""Alerts to the underwriting and claims mailboxes. Queued in the outbox inside the same transaction as the event that
caused them, so they are sent exactly when the event is saved. No address configured means no alert."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.repositories.unit_of_work import UnitOfWork


class StaffAlerts:
    def __init__(self, underwriting_email: str, claims_email: str) -> None:
        self._underwriting, self._claims = underwriting_email, claims_email

    def new_request(self, uow: UnitOfWork, application: dict[str, Any], now: datetime) -> None:
        self._send(uow, self._underwriting, "staff_new_request", now, reference=application["id"],
                   employee=application["employee_name"], company=application["company_name"],
                   product=application["product_name"], plan=application["plan_name"])

    def renewal_request(self, uow: UnitOfWork, policy: dict[str, Any], who: dict[str, Any], now: datetime) -> None:
        self._send(uow, self._underwriting, "staff_renewal_request", now, policy_number=policy["policy_number"],
                   employee=who["employee_name"], company=who["company_name"], product=policy["product_name"],
                   plan=policy["plan_name"], end_date=policy["end_date"].isoformat())

    def claim_submitted(self, uow: UnitOfWork, claim: dict[str, Any], now: datetime) -> None:
        self._send(uow, self._claims, "staff_claim_submitted", now, reference=claim["reference"],
                   employee=claim["employee_name"], company=claim["company_name"], product=claim["product_name"],
                   claim_type=claim["claim_type"])

    @staticmethod
    def _send(uow: UnitOfWork, recipient: str, template: str, now: datetime, **payload: Any) -> None:
        if recipient:
            uow.outbox.enqueue(recipient, template, {k: str(v) for k, v in payload.items()}, now)
