"""SAP single sign-on for employees.

The browser goes to SAP, signs in there, and SAP posts a signed answer to us. We check it (app/core/saml.py),
find the employee by their SAP user ID, and send the browser back to the frontend with a one-time code that
lives for a minute. The frontend swaps the code for the session token, so no token ever travels in a URL.

An answer is accepted once: the request id we generated is spent the moment it is used, so a captured answer
cannot be replayed. A person who signs in at SAP but is not an active employee here is told so, and nothing is created.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from urllib.parse import quote

from app.domain.errors import Unauthorized
from app.domain.ports import Clock, SamlAuthority, TokenCodec
from app.domain.privileges import AccountKind
from app.domain.sso import CODE_TTL_SECONDS, REQUEST_TTL_SECONDS, SamlRejected, hash_code, new_code, new_request_id
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.auth import GENERIC_CODE, SessionResult


class SsoService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, tokens: TokenCodec, saml: SamlAuthority,
                 frontend_url: str) -> None:
        self._uow, self._clock, self._tokens, self._saml = uow, clock, tokens, saml
        self._frontend = frontend_url.rstrip("/")

    def metadata(self) -> str:
        return self._saml.metadata()

    def start(self) -> str:
        """The address of the SAP sign-in page, carrying a request we will recognise when the answer comes back."""
        with self._uow() as uow:
            now = self._clock.now()
            request_id = new_request_id()
            uow.sso.create_request(request_id, now, now + timedelta(seconds=REQUEST_TTL_SECONDS))
            uow.sso.purge(now)
        return self._saml.login_url(request_id, now)

    def complete(self, saml_response: str) -> str:
        """Check SAP's answer. Returns where to send the browser: the frontend, with a code or an error word."""
        now = self._clock.now()
        try:
            identity = self._saml.read_response(saml_response, now)
        except SamlRejected as exc:
            self._log_refusal(exc.reason)
            return self._error("failed")
        with self._uow() as uow:
            if not uow.sso.consume_request(identity.in_response_to, now):
                audit.record(uow, None, "auth.sso_refused", reason="unknown_request")
                return self._error("failed")
            employment = uow.employments.find_by_sf_user_id(identity.subject)
            user = uow.users.for_person(employment["person_id"]) if employment and employment["status"] == "active" else None
            if user is None or not user.is_active or user.kind is not AccountKind.EMPLOYEE:
                audit.record(uow, None, "auth.sso_refused", reason="not_an_active_employee")
                return self._error("no_access")
            code = new_code()
            uow.sso.create_code(hash_code(code), user.id, now, now + timedelta(seconds=CODE_TTL_SECONDS))
            audit.record(uow, user.id, "auth.sso_accepted", entity_type="user", entity_id=user.id)
        return f"{self._frontend}/sso/callback#code={quote(code, safe='')}"

    def exchange(self, code: str) -> SessionResult:
        """The one-time code from the redirect, for a session token. Works once, within a minute."""
        result: SessionResult | None = None
        with self._uow() as uow:
            now = self._clock.now()
            user_id = uow.sso.consume_code(hash_code(code), now)
            user = uow.users.get(user_id, for_update=True) if user_id else None
            if user is not None and user.is_active and user.kind is AccountKind.EMPLOYEE and not user.is_locked(now):
                if user.must_change_password:
                    uow.users.clear_must_change(user.id)         # a leftover temporary password no longer matters
                uow.users.register_success(user.id, now)
                audit.record(uow, user.id, "auth.login", entity_type="user", entity_id=user.id, method="sso")
                result = SessionResult(self._tokens.issue(user.id, user.fingerprint), False)
        if result is None:
            raise Unauthorized(GENERIC_CODE)
        return result

    def _log_refusal(self, reason: str) -> None:
        with self._uow() as uow:
            audit.record(uow, None, "auth.sso_refused", reason=reason)

    def _error(self, word: str) -> str:
        return f"{self._frontend}/sso/callback#error={word}"
