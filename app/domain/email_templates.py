"""Plain-text email templates. Pure functions so they are trivially testable."""
from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from app.domain import request_summary
from app.domain.errors import ValidationFailed

_FOOTER = "\n\nIf you did not expect this email, please contact IT. Never share this message with anyone."


_CLAIM_STATUS = {
    "intimated": "received", "documents_requested": "waiting for your documents", "under_review": "under review",
    "approved": "approved", "rejected": "not approved", "settled": "settled", "closed": "closed",
}


_SECURITIES_STATUS = {
    "in_progress": "being processed by IGI Securities", "opened": "opened", "rejected": "not accepted",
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
                f"Your {p['product']} request was approved. You will receive your policy number once the policy is issued." + _FOOTER)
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


_STAFF_FOOTER = "\n\nSign in to the Insurance Lounge to review it. This is an automatic message."


def _render_staff(template: str, p: Mapping[str, Any]) -> tuple[str, str] | None:
    """Alerts to the underwriting and claims mailboxes. They name the case and who it is for, never what the employee wrote
    (claim description, medical details), identity numbers or bank details."""
    if template not in {"staff_new_request", "staff_renewal_request", "staff_cancellation_request", "staff_claim_submitted",
                        "staff_securities_request", "staff_error"}:
        return None
    if template == "staff_error":
        return (f"Insurance Lounge error: {p['kind']}",
                f"A new {p['source']} error has been recorded.\nType: {p['kind']}\nWhere: {p['location']}"
                "\n\nSign in to the Insurance Lounge and open Errors for the details. This is an automatic message.")
    who = f"Employee: {p['employee']}\nCompany: {p['company']}\n"
    if template == "staff_new_request":
        detail = "\n\n" + request_summary.as_text(request_summary.decode(p["summary"])) if p.get("summary") else ""
        return (f"New insurance request: {p['product']} for {p['employee']}",
                f"A new {p['product']} request ({p['plan']}) is waiting for review.\n{who}Reference: {p['reference']}{detail}"
                "\n\nA PDF summary is attached. It also holds the CNIC, dates of birth, mobile number, vehicle numbers, SAP"
                " customer details and family names." + _STAFF_FOOTER)
    if template == "staff_renewal_request":
        return (f"Renewal requested: policy {p['policy_number']}",
                f"A renewal was requested for {p['product']} policy {p['policy_number']} ({p['plan']}), "
                f"which ends on {p['end_date']}.\n{who}" + _STAFF_FOOTER)
    if template == "staff_cancellation_request":
        return (f"Cancellation requested: policy {p['policy_number']}",
                f"An employee has asked to cancel {p['product']} policy {p['policy_number']} ({p['plan']}).\n{who}"
                "The reason is in the staff portal under Cancellations." + _STAFF_FOOTER)
    if template == "staff_securities_request":
        return ("New IGI Securities account request",
                f"An employee has asked to open an IGI Securities account.\nEmployee: {p['employee']} ({p['employee_no']})\n"
                "Company: " + p["company"] + "\nThe pictures are in the staff portal under Securities." + _STAFF_FOOTER)
    if template == "staff_claim_submitted":
        return (f"New claim {p['reference']}: {p['product']}",
                f"A {p['product']} claim has been submitted.\n{who}Reference: {p['reference']}\nType: {p['claim_type']}" + _STAFF_FOOTER)
    return None


def _render_week5(template: str, p: Mapping[str, Any]) -> tuple[str, str] | None:
    if template == "payroll_file":
        return (f"Payroll deductions for {p['company']}, {p['month']}",
                f"Attached is the deduction file for {p['company']} for {p['month']}, with {p['rows']} line(s).\n"
                "It lists everything due this month, including deductions not yet approved. "
                "Please check and approve them in the staff portal." + _FOOTER)
    """Policy, claims and securities emails. Nothing the employee wrote (claim description, pictures) goes in an email."""
    if template == "policy_renewal_due":
        return (f"Your {p['product']} policy ends in {p['days_left']} days",
                f"Your {p['product']} policy {p['policy_number']} ({p['plan']}) ends on {p['end_date']}.\n"
                "To keep your cover without a gap, open the policy in your wallet in the Insurance Lounge and ask for a renewal." + _FOOTER)
    if template == "policy_cancelled":
        basis = ("Because you cancelled within the free-look period, the whole amount deducted is returned."
                 if p["basis"] == "free_look"
                 else "The insurer keeps the premium for the days you were covered; the rest of what was deducted is returned.")
        refund = (f"Refund due to you: PKR {p['refund']}. Finance will arrange it." if Decimal(p["refund"]) > 0
                  else "No refund is due: what was deducted does not exceed the premium for the days you were covered.")
        return (f"Your {p['product']} policy has been cancelled",
                f"Your {p['product']} policy {p['policy_number']} was cancelled with effect from {p['effective_date']}. "
                f"Remaining instalments will not be deducted.\n{basis}\n{refund}" + _FOOTER)
    if template == "policy_expired":
        return (f"Your {p['product']} policy has ended",
                f"Your {p['product']} policy {p['policy_number']} ended on {p['end_date']} and is no longer in force. "
                "Any instalments still to come after that date will not be deducted from your salary.\n"
                "You can request a new policy from the Insurance Lounge." + _FOOTER)
    if template == "claim_intimated":
        return ("We have received your claim",
                f"Your {p['product']} claim has been received. Your reference is {p['reference']}.\n"
                "The IGI claims team will contact you for documents. You can follow the claim in the Insurance Lounge." + _FOOTER)
    if template == "claim_status_changed":
        label = _CLAIM_STATUS.get(p["status"], p["status"])
        note = f"\n\nNote from the claims team:\n{p['note']}" if p.get("note") else ""
        money = f"\n\nAmount: PKR {Decimal(p['amount']):,.2f}" if p.get("amount") else ""
        body = f"Your {p['product']} claim {p['reference']} is now: {label}.{money}{note}"
        return (f"Your claim {p['reference']} is now {label}", body + _FOOTER)
    if template == "securities_status_changed":
        label = _SECURITIES_STATUS.get(p["status"], p["status"])
        note = f"\n\nNote from IGI Securities:\n{p['note']}" if p.get("note") else ""
        body = f"Your request to open an IGI Securities account is now: {label}.{note}"
        return (f"Your IGI Securities request is now {label}", body + _FOOTER)
    if template == "securities_request_received":
        return ("We have received your IGI Securities request",
                "Your request to open an IGI Securities account has been received. "
                "IGI Securities will contact you to complete the account opening." + _FOOTER)
    return _render_staff(template, p)
