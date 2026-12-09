"""Plain-text email templates. Pure functions so they are trivially testable."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domain.errors import ValidationFailed

_FOOTER = "\n\nIf you did not expect this email, please contact IT. Never share this message with anyone."


_CLAIM_STATUS = {
    "intimated": "received", "documents_requested": "waiting for your documents", "under_review": "under review",
    "approved": "approved", "rejected": "not approved", "settled": "settled", "closed": "closed",
}


def render(template: str, payload: Mapping[str, Any]) -> tuple[str, str]:
    p = payload
    if template == "otp_login":
        return ("Your Insurance Lounge sign-in code",
                f"Your sign-in code is {p['code']}. It expires in {p['minutes']} minutes." + _FOOTER)
    if template == "otp_password_reset":
        return ("Reset your Insurance Lounge password",
                f"Your password reset code is {p['code']}. It expires in {p['minutes']} minutes." + _FOOTER)
    if template == "welcome":
        return ("Your Insurance Lounge account",
                f"An account has been created for you.\nUsername: {p['username']}\nTemporary password: {p['password']}\n"
                "You will be asked to choose a new password the first time you sign in." + _FOOTER)
    if template == "password_reset_temp":
        return ("Your Insurance Lounge password was reset",
                f"Username: {p['username']}\nTemporary password: {p['password']}\n"
                "You will be asked to choose a new password the next time you sign in." + _FOOTER)
    if template == "application_info_requested":
        return ("More information is needed for your insurance request",
                f"The underwriter reviewing your {p['product']} request needs more information:\n\n{p['reason']}\n\n"
                "Please contact the Insurance Lounge team to provide it." + _FOOTER)
    if template == "application_approved":
        return ("Your insurance request was approved",
                f"Your {p['product']} request was approved. Please sign in to the Insurance Lounge and confirm your consent to the "
                "payroll deduction if you have not already. You will receive your policy number once the policy is issued." + _FOOTER)
    if template == "application_rejected":
        return ("Your insurance request was not approved",
                f"Your {p['product']} request was not approved.\n\nReason: {p['reason']}" + _FOOTER)
    if template == "policy_issued":
        return ("Your policy has been issued",
                f"Your {p['product']} policy has been issued.\nPolicy number: {p['policy_number']}\n"
                f"Cover: {p['start_date']} to {p['end_date']}\nYou can see it in your policy wallet in the Insurance Lounge." + _FOOTER)
    later = _render_week5(template, p)
    if later is not None:
        return later
    raise ValidationFailed(f"Unknown email template {template!r}")


def _render_week5(template: str, p: Mapping[str, Any]) -> tuple[str, str] | None:
    """Claims and securities emails. Nothing the employee wrote (description, IBAN) is ever put in an email."""
    if template == "claim_intimated":
        return ("We have received your claim",
                f"Your {p['product']} claim has been received. Your reference is {p['reference']}.\n"
                "The IGI claims team will contact you for documents. You can follow the claim in the Insurance Lounge." + _FOOTER)
    if template == "claim_status_changed":
        label = _CLAIM_STATUS.get(p["status"], p["status"])
        note = f"\n\nNote from the claims team:\n{p['note']}" if p.get("note") else ""
        body = f"Your {p['product']} claim {p['reference']} is now: {label}.{note}"
        return (f"Your claim {p['reference']} is now {label}", body + _FOOTER)
    if template == "securities_request_received":
        return ("We have received your IGI Securities request",
                "Your request to open an IGI Securities account has been received. "
                "IGI Securities will contact you to complete the account opening." + _FOOTER)
    return None
