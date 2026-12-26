"""Plain-text email templates. Pure functions so they are trivially testable."""
from __future__ import annotations

from collections.abc import Callable, Mapping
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


_STAFF_FOOTER = "\n\nSign in to the Insurance Lounge to review it. This is an automatic message."

type Payload = Mapping[str, Any]
type Email = tuple[str, str]                    # the subject and the body
_TEMPLATES: dict[str, Callable[[Payload], Email]] = {}


def _template(write: Callable[[Payload], Email]) -> Callable[[Payload], Email]:
    """Registers a template under its function's name, which is the name the outbox stores."""
    _TEMPLATES[write.__name__] = write
    return write


def render(template: str, payload: Payload) -> Email:
    write = _TEMPLATES.get(template)
    if write is None:
        raise ValidationFailed(f"Unknown email template {template!r}")
    return write(payload)


# ---------------------------------------------------------------- to the employee or account holder. Nothing they wrote (claim
# description, pictures) goes in an email.
@_template
def otp_login(p: Payload) -> Email:
    return ("Your Insurance Lounge sign-in code",
            f"Your sign-in code is {p['code']}. It expires in {p['minutes']} minutes." + _FOOTER)


@_template
def otp_password_reset(p: Payload) -> Email:
    return ("Reset your Insurance Lounge password",
            f"Your password reset code is {p['code']}. It expires in {p['minutes']} minutes." + _FOOTER)


@_template
def welcome(p: Payload) -> Email:
    return ("Your Insurance Lounge account",
            f"An account has been created for you.\nUsername: {p['username']}\nTemporary password: {p['password']}\n"
            "You will be asked to choose a new password the first time you sign in." + _FOOTER)


@_template
def password_reset_temp(p: Payload) -> Email:
    return ("Your Insurance Lounge password was reset",
            f"Username: {p['username']}\nTemporary password: {p['password']}\n"
            "You will be asked to choose a new password the next time you sign in." + _FOOTER)


@_template
def application_info_requested(p: Payload) -> Email:
    return ("More information is needed for your insurance request",
            f"The underwriter reviewing your {p['product']} request needs more information:\n\n{p['reason']}\n\n"
            "Please contact the Insurance Lounge team to provide it." + _FOOTER)


@_template
def application_approved(p: Payload) -> Email:
    return ("Your insurance request was approved",
            f"Your {p['product']} request was approved. You will receive your policy number once the policy is issued." + _FOOTER)


@_template
def application_rejected(p: Payload) -> Email:
    return ("Your insurance request was not approved",
            f"Your {p['product']} request was not approved.\n\nReason: {p['reason']}" + _FOOTER)


@_template
def policy_issued(p: Payload) -> Email:
    return ("Your policy has been issued",
            f"Your {p['product']} policy has been issued.\nPolicy number: {p['policy_number']}\n"
            f"Cover: {p['start_date']} to {p['end_date']}\nYou can see it in your policy wallet in the Insurance Lounge." + _FOOTER)


@_template
def payroll_file(p: Payload) -> Email:
    return (f"Payroll deductions for {p['company']}, {p['month']}",
            f"Attached is the deduction file for {p['company']} for {p['month']}, with {p['rows']} line(s).\n"
            "It lists everything due this month, including deductions not yet approved. "
            "Please check and approve them in the staff portal." + _FOOTER)


@_template
def policy_renewal_due(p: Payload) -> Email:
    return (f"Your {p['product']} policy ends in {p['days_left']} days",
            f"Your {p['product']} policy {p['policy_number']} ({p['plan']}) ends on {p['end_date']}.\n"
            "To keep your cover without a gap, open the policy in your wallet in the Insurance Lounge and ask for a renewal." + _FOOTER)


@_template
def policy_cancelled(p: Payload) -> Email:
    basis = ("Because you cancelled within the free-look period, the whole amount deducted is returned."
             if p["basis"] == "free_look"
             else "The insurer keeps the premium for the days you were covered; the rest of what was deducted is returned.")
    refund = (f"Refund due to you: PKR {p['refund']}. Finance will arrange it." if Decimal(p["refund"]) > 0
              else "No refund is due: what was deducted does not exceed the premium for the days you were covered.")
    return (f"Your {p['product']} policy has been cancelled",
            f"Your {p['product']} policy {p['policy_number']} was cancelled with effect from {p['effective_date']}. "
            f"Remaining instalments will not be deducted.\n{basis}\n{refund}" + _FOOTER)


@_template
def policy_expired(p: Payload) -> Email:
    return (f"Your {p['product']} policy has ended",
            f"Your {p['product']} policy {p['policy_number']} ended on {p['end_date']} and is no longer in force. "
            "Any instalments still to come after that date will not be deducted from your salary.\n"
            "You can request a new policy from the Insurance Lounge." + _FOOTER)


@_template
def claim_intimated(p: Payload) -> Email:
    return ("We have received your claim",
            f"Your {p['product']} claim has been received. Your reference is {p['reference']}.\n"
            "The IGI claims team will contact you for documents. You can follow the claim in the Insurance Lounge." + _FOOTER)


@_template
def claim_status_changed(p: Payload) -> Email:
    label = _CLAIM_STATUS.get(p["status"], p["status"])
    note = f"\n\nNote from the claims team:\n{p['note']}" if p.get("note") else ""
    money = f"\n\nAmount: PKR {Decimal(p['amount']):,.2f}" if p.get("amount") else ""
    body = f"Your {p['product']} claim {p['reference']} is now: {label}.{money}{note}"
    return (f"Your claim {p['reference']} is now {label}", body + _FOOTER)


@_template
def securities_status_changed(p: Payload) -> Email:
    label = _SECURITIES_STATUS.get(p["status"], p["status"])
    note = f"\n\nNote from IGI Securities:\n{p['note']}" if p.get("note") else ""
    body = f"Your request to open an IGI Securities account is now: {label}.{note}"
    return (f"Your IGI Securities request is now {label}", body + _FOOTER)


@_template
def securities_request_received(p: Payload) -> Email:
    return ("We have received your IGI Securities request",
            "Your request to open an IGI Securities account has been received. "
            "IGI Securities will contact you to complete the account opening." + _FOOTER)


# ---------------------------------------------------------------- to the insurer's mailboxes. They name the case and who it is for, never
# what the employee wrote (claim description, medical details), identity numbers or bank details.
def _who(p: Payload) -> str:
    return f"Employee: {p['employee']}\nCompany: {p['company']}\n"


@_template
def staff_error(p: Payload) -> Email:
    return (f"Insurance Lounge error: {p['kind']}",
            f"A new {p['source']} error has been recorded.\nType: {p['kind']}\nWhere: {p['location']}"
            "\n\nSign in to the Insurance Lounge and open Errors for the details. This is an automatic message.")


@_template
def staff_new_request(p: Payload) -> Email:
    detail = "\n\n" + request_summary.as_text(request_summary.decode(p["summary"])) if p.get("summary") else ""
    return (f"New insurance request: {p['product']} for {p['employee']}",
            f"A new {p['product']} request ({p['plan']}) is waiting for review.\n{_who(p)}Reference: {p['reference']}{detail}"
            "\n\nA PDF summary is attached. It also holds the CNIC, dates of birth, mobile number, vehicle numbers, SAP"
            " customer details and family names." + _STAFF_FOOTER)


@_template
def staff_renewal_request(p: Payload) -> Email:
    return (f"Renewal requested: policy {p['policy_number']}",
            f"A renewal was requested for {p['product']} policy {p['policy_number']} ({p['plan']}), "
            f"which ends on {p['end_date']}.\n{_who(p)}" + _STAFF_FOOTER)


@_template
def staff_cancellation_request(p: Payload) -> Email:
    return (f"Cancellation requested: policy {p['policy_number']}",
            f"An employee has asked to cancel {p['product']} policy {p['policy_number']} ({p['plan']}).\n{_who(p)}"
            "The reason is in the staff portal under Cancellations." + _STAFF_FOOTER)


@_template
def staff_securities_request(p: Payload) -> Email:
    return ("New IGI Securities account request",
            f"An employee has asked to open an IGI Securities account.\nEmployee: {p['employee']} ({p['employee_no']})\n"
            "Company: " + p["company"] + "\nThe pictures are in the staff portal under Securities." + _STAFF_FOOTER)


@_template
def staff_claim_submitted(p: Payload) -> Email:
    return (f"New claim {p['reference']}: {p['product']}",
            f"A {p['product']} claim has been submitted.\n{_who(p)}Reference: {p['reference']}\nType: {p['claim_type']}" + _STAFF_FOOTER)
