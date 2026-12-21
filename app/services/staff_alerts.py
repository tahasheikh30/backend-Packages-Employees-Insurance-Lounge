"""Alerts to the underwriting and claims mailboxes of the provider the case belongs to. Queued in the outbox inside the
same transaction as the event that caused them, so they are sent exactly when the event is saved. A provider without a
mailbox of its own uses the default from the settings; no address at all means no alert."""
from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.crypto import FieldCipher
from app.domain import application_documents, request_summary
from app.repositories.unit_of_work import UnitOfWork


class StaffAlerts:
    def __init__(self, underwriting_email: str, claims_email: str, securities_email: str = "",
                 cipher: FieldCipher | None = None) -> None:
        self._default_underwriting, self._default_claims, self._securities = underwriting_email, claims_email, securities_email
        self._cipher = cipher

    def new_request(self, uow: UnitOfWork, application: dict[str, Any], now: datetime) -> None:
        to = self._mailbox(uow, application["provider_id"], "underwriting_email", self._uw_default(uow))
        members = uow.applications.members_for_review(application["id"])
        provider = uow.catalogue.provider(application["provider_id"])
        summary = request_summary.build(application, members, now.date(), provider["name"] if provider else "")
        extra = {}
        identity = uow.applications.identity_for_application(application["id"]) if self._cipher and to else None
        if identity and self._cipher:
            cnic = self._cipher.decrypt(bytes(identity["cnic_enc"]), "persons.cnic")
            sap: dict[str, Any] | None = None
            if application.get("category") in application_documents.CATEGORIES_WITH_DOCUMENTS:
                sealed_profile = identity["profile_enc"]
                opened = json.loads(self._cipher.decrypt(bytes(sealed_profile), "persons.profile")) if sealed_profile else {}
                sap = {"gender": identity["gender"], "profile": opened}
            opened_members = [{**{k: v for k, v in m.items() if k != "id_number_enc"},
                               "id_number": self._cipher.decrypt(bytes(m["id_number_enc"]), "dependents.id_number")
                               if m.get("id_number_enc") else None} for m in members]
            sealed = request_summary.sensitive_sections(cnic, application, opened_members, now.date(), sap)
            blob = self._cipher.encrypt(request_summary.encode(sealed), "outbox.sensitive")
            extra["sensitive"] = base64.b64encode(blob).decode()
        if uow.applications.documents(application["id"]):
            extra["has_documents"] = "1"
        self._send(uow, to, "staff_new_request", now, reference=application["id"],
                   employee=application["employee_name"], company=application["company_name"],
                   product=application["product_name"], plan=application["plan_name"], summary=request_summary.encode(summary), **extra)

    def renewal_request(self, uow: UnitOfWork, policy: dict[str, Any], who: dict[str, Any], now: datetime) -> None:
        to = self._mailbox(uow, who["provider_id"], "underwriting_email", self._uw_default(uow))
        self._send(uow, to, "staff_renewal_request", now, policy_number=policy["policy_number"],
                   employee=who["employee_name"], company=who["company_name"], product=policy["product_name"],
                   plan=policy["plan_name"], end_date=policy["end_date"].isoformat())

    def cancellation_request(self, uow: UnitOfWork, policy: dict[str, Any], who: dict[str, Any], now: datetime) -> None:
        to = self._mailbox(uow, who["provider_id"], "underwriting_email", self._uw_default(uow))
        self._send(uow, to, "staff_cancellation_request", now, policy_number=policy["policy_number"],
                   employee=who["employee_name"], company=who["company_name"], product=policy["product_name"],
                   plan=policy["plan_name"])

    def claim_submitted(self, uow: UnitOfWork, claim: dict[str, Any], now: datetime) -> None:
        to = self._mailbox(uow, claim["routed_provider_id"], "claims_email", self._saved(uow, "default_claims_email", self._default_claims))
        self._send(uow, to, "staff_claim_submitted", now, reference=claim["reference"],
                   employee=claim["employee_name"], company=claim["company_name"], product=claim["product_name"],
                   claim_type=claim["claim_type"])

    def securities_requested(self, uow: UnitOfWork, employee: dict[str, Any], now: datetime) -> None:
        """The IGI Securities contact, told that a request is waiting. Names who and where from, never the pictures."""
        to = self._saved(uow, "securities_email", self._securities)
        self._send(uow, to, "staff_securities_request", now, employee=employee["full_name"],
                   company=employee["company_name"], employee_no=employee["employee_no"])

    def _uw_default(self, uow: UnitOfWork) -> str:
        return self._saved(uow, "default_underwriting_email", self._default_underwriting)

    @staticmethod
    def _saved(uow: UnitOfWork, key: str, environment: str) -> str:
        """What an administrator saved in the portal (empty means off); the environment value only when nothing was saved."""
        return uow.settings.all().get(key, environment)

    @staticmethod
    def _mailbox(uow: UnitOfWork, provider_id: UUID, column: str, default: str) -> str:
        provider = uow.catalogue.provider(provider_id)
        return (provider[column] if provider else "") or default

    @staticmethod
    def _send(uow: UnitOfWork, recipient: str, template: str, now: datetime, **payload: Any) -> None:
        if recipient:
            uow.outbox.enqueue(recipient, template, {k: str(v) for k, v in payload.items()}, now)
