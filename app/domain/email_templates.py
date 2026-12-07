"""Plain-text email templates. Pure functions so they are trivially testable."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domain.errors import ValidationFailed

_FOOTER = "\n\nIf you did not expect this email, please contact IT. Never share this message with anyone."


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
    raise ValidationFailed(f"Unknown email template {template!r}")
