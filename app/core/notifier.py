"""Email adapters. FakeNotifier records messages for tests; ConsoleNotifier is for development only
(the configuration refuses it in production); SmtpNotifier is the real one."""
from __future__ import annotations

import base64
import logging
import smtplib
import ssl
from collections.abc import Callable, Mapping
from email.message import EmailMessage
from typing import Any

from app.core.crypto import FieldCipher
from app.core.pdf import request_summary_pdf
from app.domain import request_summary
from app.domain.email_templates import render

log = logging.getLogger("lounge.notifier")


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict[str, Any]]] = []
        self.fail_next = 0

    def send(self, recipient: str, template: str, payload: Mapping[str, Any]) -> None:
        if self.fail_next:
            self.fail_next -= 1
            raise RuntimeError("simulated delivery failure")
        self.sent.append((recipient, template, dict(payload)))

    def last(self, template: str | None = None) -> tuple[str, str, dict[str, Any]]:
        items = [m for m in self.sent if template is None or m[1] == template]
        return items[-1]


class ConsoleNotifier:
    def send(self, recipient: str, template: str, payload: Mapping[str, Any]) -> None:
        subject, body = render(template, payload)
        print(f"[dev email] to={recipient} subject={subject}\n{body}")   # noqa: T201 - development only


class SmtpNotifier:
    def __init__(self, host: str, port: int, user: str, password: str, sender: str, cipher: FieldCipher | None = None,
                 documents: Callable[[str], tuple[int, bytes | None]] | None = None,
                 payroll_file: Callable[[str, str], bytes] | None = None) -> None:
        self._host, self._port, self._user, self._password, self._sender = host, port, user, password, sender
        self._cipher = cipher
        self._documents = documents       # request id -> (how many papers, a zip of them or None when too big)
        self._payroll_file = payroll_file  # (company id, export id) -> the CSV

    def send(self, recipient: str, template: str, payload: Mapping[str, Any]) -> None:
        subject, body = render(template, payload)
        pdf = archive = None
        if template == "staff_new_request" and payload.get("summary"):
            summary = request_summary.decode(payload["summary"])
            sealed = None
            if payload.get("sensitive") and self._cipher:       # sealed in the outbox; opened here, into the PDF only
                sealed = request_summary.decode(self._cipher.decrypt(base64.b64decode(payload["sensitive"]), "outbox.sensitive"))
            summary = request_summary.for_pdf(summary, sealed)
            pdf = request_summary_pdf(summary)
            if payload.get("has_documents") and self._documents:
                count, archive = self._documents(str(payload["reference"]))
                noun = "document" if count == 1 else "documents"
                body += (f"\n\n{count} uploaded {noun} attached as a zip file." if archive
                         else f"\n\n{count} uploaded {noun} too large to attach. Open the request in the staff portal.")
        sheet = None
        if template == "payroll_file" and self._payroll_file:
            sheet = self._payroll_file(str(payload["company_id"]), str(payload["export_id"]))
        short = str(payload.get("reference", ""))[:8]
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self._sender, recipient, subject
        msg.set_content(body)
        if sheet:
            msg.add_attachment(sheet, maintype="text", subtype="csv", filename=str(payload["filename"]))
        if pdf:
            msg.add_attachment(pdf, maintype="application", subtype="pdf", filename=f"request-{short}.pdf")
        if archive:
            msg.add_attachment(archive, maintype="application", subtype="zip", filename=f"request-{short}-documents.zip")
        with smtplib.SMTP(self._host, self._port, timeout=15) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if self._user:
                smtp.login(self._user, self._password)
            smtp.send_message(msg)
        log.info("email sent template=%s", template)       # never the recipient or the payload
