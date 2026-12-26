"""Sign-in: password, then an emailed one-time code unless the super admin has switched codes off. Also password change and reset.

Design rules carried over from the Attendance app, plus its two findings designed out:
* Privileges (each permission with its own scope) are read from the database on every request; the token only identifies.
* Wrong credentials, unknown accounts and locked accounts all answer identically.
* Lockout is per ACCOUNT, never per IP, so offices sharing one address cannot lock each other out
  (ATT-11). Wrong password changes and wrong codes count toward the same account lockout.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from app.domain.access import CurrentUser
from app.domain.errors import Forbidden, RateLimited, Unauthorized, ValidationFailed
from app.domain.otp import OtpPolicy, code_matches, generate_code, hash_code
from app.domain.passwords import validate_new_password
from app.domain.ports import Clock, PasswordHasher, TokenCodec
from app.domain.preferences import merged
from app.domain.privileges import AccountKind
from app.domain.records import UserRecord
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

GENERIC_LOGIN = "Invalid credentials, or the account is temporarily locked"
GENERIC_CODE = "The code is invalid or has expired"
SIGN_INS_SHOWN = 10
LOCK_AFTER = 5
LOCK_MINUTES = 15
TOO_MANY_WRONG = f"Too many wrong passwords. Try again in {LOCK_MINUTES} minutes"


@dataclass(frozen=True)
class SessionResult:
    token: str
    must_change_password: bool


def _sign_in_method(details: dict[str, object]) -> str:
    if details.get("method") == "sso":
        return "sap"
    return "code" if details.get("one_time_code") else "password"


class AuthService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, hasher: PasswordHasher, tokens: TokenCodec,
                 policy: OtpPolicy, otp_key: bytes, *, sso_enforced: bool = False) -> None:
        self._uow, self._clock, self._hasher, self._tokens = uow, clock, hasher, tokens
        self._sso_enforced = sso_enforced      # employees sign in with SAP only; staff keep password + OTP
        self._policy, self._otp_key = policy, otp_key

    # ------------------------------------------------------------------ step 1: password
    def login(self, identifier: str, password: str) -> UUID | SessionResult:
        """The id of the emailed code's challenge, or the session itself where codes are switched off for this kind of account.

        The password check is slow on purpose (about a quarter of a second), so no database connection is held during it: a
        morning rush of sign-ins must not take the connections everyone else needs."""
        with self._uow() as uow:
            user = uow.users.find_for_login(identifier)
        if user is None or not self._may_sign_in(user):
            self._hasher.verify_decoy(password)
            raise Unauthorized(GENERIC_LOGIN)
        correct = self._hasher.verify(password, user.password_hash)
        outcome: UUID | SessionResult | None = None
        with self._uow() as uow:
            checked, user = user, uow.users.get(user.id, for_update=True)
            # Locked, switched off or given a new password while we were checking: the answer no longer counts.
            if user is None or not self._may_sign_in(user) or user.password_hash != checked.password_hash:
                pass
            elif not correct:
                uow.users.register_failure(user.id, self._clock.now(), LOCK_AFTER, LOCK_MINUTES)
                audit.record(uow, None, "auth.login_failed", entity_type="user", entity_id=user.id)
            elif uow.sign_in_rules.code_required()[user.kind]:
                outcome = self._issue_otp(uow, user, "login", enforce_resend=False)
                audit.record(uow, user.id, "auth.password_ok", entity_type="user", entity_id=user.id)
            else:
                outcome = self._start_session(uow, user, one_time_code=False)
        if outcome is None:
            raise Unauthorized(GENERIC_LOGIN)
        return outcome

    # ------------------------------------------------------------------ step 2: code
    def verify_login_code(self, challenge_id: UUID, code: str) -> SessionResult:
        result: SessionResult | None = None
        with self._uow() as uow:
            user = self._check_code(uow, challenge_id, code, "login")
            if user is not None:
                result = self._start_session(uow, user, one_time_code=True)
        if result is None:
            raise Unauthorized(GENERIC_CODE)
        return result

    def resend_code(self, challenge_id: UUID) -> UUID:
        """New code for an existing challenge. Unknown challenges get a plausible id and no email."""
        with self._uow() as uow:
            old = uow.otp.get(challenge_id)
            user = uow.users.get(old.user_id) if old else None
            if old is None or user is None or not user.is_active or self._sso_only(user):
                return uuid4()
            return self._issue_otp(uow, user, old.purpose, enforce_resend=True)

    # ------------------------------------------------------------------ password reset
    def forgot_password(self, identifier: str) -> UUID:
        """Always answers the same way, whether or not the account exists."""
        with self._uow() as uow:
            user = uow.users.find_for_login(identifier)
            if user is None or not user.is_active or self._sso_only(user):
                return uuid4()
            try:
                challenge = self._issue_otp(uow, user, "password_reset", enforce_resend=True)
            except RateLimited:
                return uuid4()
            audit.record(uow, None, "auth.password_reset_requested", entity_type="user", entity_id=user.id)
            return challenge

    def reset_password(self, challenge_id: UUID, code: str, new_password: str) -> None:
        done = False
        with self._uow() as uow:
            user = self._check_code(uow, challenge_id, code, "password_reset", consume_on_success=False)
            if user is not None:
                validate_new_password(new_password, username=user.username)   # raises 422 before the code is spent
                uow.otp.consume(challenge_id, self._clock.now())
                uow.users.set_password(user.id, self._hasher.hash(new_password), self._clock.now(), must_change=False)
                audit.record(uow, None, "auth.password_reset", entity_type="user", entity_id=user.id)
                done = True
        if not done:
            raise Unauthorized(GENERIC_CODE)

    def change_password(self, user_id: UUID, current: str, new: str) -> SessionResult:
        # A wrong or locked-out attempt is refused without 401: the session itself is still good, and 401 would sign the person out.
        result: SessionResult | None = None
        with self._uow() as uow:
            now = self._clock.now()
            user = uow.users.get(user_id, for_update=True)
            if user is None or not user.is_active:
                raise Unauthorized("Not allowed")
            if user.is_locked(now):
                raise RateLimited(TOO_MANY_WRONG)
            if self._sso_only(user):
                raise Forbidden("Employees sign in with their SAP account; change the password there")
            if self._hasher.verify(current, user.password_hash):
                validate_new_password(new, username=user.username, old=current)
                uow.users.set_password(user.id, self._hasher.hash(new), now, must_change=False)
                audit.record(uow, user.id, "auth.password_changed", entity_type="user", entity_id=user.id)
                fresh = uow.users.get(user.id)
                assert fresh is not None
                result = SessionResult(self._tokens.issue(fresh.id, fresh.fingerprint), False)
            else:
                # Counts toward the ACCOUNT's lockout only, never an IP-wide one.
                uow.users.register_failure(user.id, now, LOCK_AFTER, LOCK_MINUTES)
                audit.record(uow, user.id, "auth.password_change_failed", entity_type="user", entity_id=user.id)
        if result is None:
            raise ValidationFailed("The current password is incorrect")
        return result

    def logout(self, user_id: UUID) -> None:
        with self._uow() as uow:
            uow.users.revoke_sessions(user_id, self._clock.now())
            audit.record(uow, user_id, "auth.logout", entity_type="user", entity_id=user_id)

    def sign_out_others(self, user_id: UUID) -> SessionResult:
        """Ends every session but the caller's, who is handed a fresh one."""
        with self._uow() as uow:
            now = self._clock.now()
            user = uow.users.get(user_id, for_update=True)
            if user is None or not user.is_active:
                raise Unauthorized("Not allowed")
            # A token made at or before the cut-off is refused, so the cut-off sits just before the new one.
            uow.users.revoke_sessions(user_id, now - timedelta(milliseconds=1))
            audit.record(uow, user_id, "auth.other_sessions_revoked", entity_type="user", entity_id=user_id)
            return SessionResult(self._tokens.issue(user.id, user.fingerprint), user.must_change_password)

    def recent_sign_ins(self, user_id: UUID) -> list[dict[str, object]]:
        with self._uow() as uow:
            rows = uow.audit.sign_ins(user_id, limit=SIGN_INS_SHOWN)
        return [{"at": r["ts"], "method": _sign_in_method(r["details"])} for r in rows]

    def profile(self, user_id: UUID) -> dict[str, object]:
        with self._uow() as uow:
            found = uow.users.with_preferences(user_id)
            if found is None:
                raise Unauthorized("Invalid or expired session")
            user, preferences = found
            grants = uow.users.effective_grants(user.id) if user.kind is AccountKind.STAFF else {}
            return {"id": user.id, "username": user.username, "email": user.email, "kind": user.kind.value,
                    "must_change_password": user.must_change_password,
                    "preferences": merged(preferences, {}),
                    "privileges": [{"permission": p.value, "all": g.everything, "targets": sorted(g.targets)}
                                   for p, g in sorted(grants.items(), key=lambda kv: kv[0].value)]}

    def preferences(self, user_id: UUID) -> dict[str, object]:
        with self._uow() as uow:
            return merged(uow.users.preferences(user_id), {})

    def set_preferences(self, user_id: UUID, patch: dict[str, object]) -> dict[str, object]:
        with self._uow() as uow:
            result = merged(uow.users.preferences(user_id), patch)
            uow.users.set_preferences(user_id, result)
            return result

    # ------------------------------------------------------------------ every request
    def authenticate(self, token: str) -> CurrentUser:
        claims = self._tokens.decode(token)
        with self._uow() as uow:
            found = uow.users.for_session(claims.user_id)
            if found is None:
                raise Unauthorized("Invalid or expired session")
            user, company_ids = found
            if (not user.is_active or user.fingerprint != claims.fingerprint
                    or claims.issued_at <= user.sessions_valid_after.timestamp()):
                raise Unauthorized("Invalid or expired session")
            return CurrentUser(
                id=user.id, kind=user.kind, person_id=user.person_id,
                grants=uow.users.effective_grants(user.id) if user.kind is AccountKind.STAFF else {},
                employment_company_ids=company_ids,
                is_active=True, must_change_password=user.must_change_password)

    # ------------------------------------------------------------------ internals
    def _may_sign_in(self, user: UserRecord) -> bool:
        return user.is_active and not user.is_locked(self._clock.now()) and not self._sso_only(user)

    def _sso_only(self, user: UserRecord) -> bool:
        return self._sso_enforced and user.kind is AccountKind.EMPLOYEE

    def _start_session(self, uow: UnitOfWork, user: UserRecord, *, one_time_code: bool) -> SessionResult:
        uow.users.register_success(user.id, self._clock.now())
        audit.record(uow, user.id, "auth.login", entity_type="user", entity_id=user.id, one_time_code=one_time_code)
        return SessionResult(self._tokens.issue(user.id, user.fingerprint), user.must_change_password)

    def _issue_otp(self, uow: UnitOfWork, user: UserRecord, purpose: str, *, enforce_resend: bool) -> UUID:
        now, p = self._clock.now(), self._policy
        if uow.otp.count_since(user.id, purpose, now - timedelta(hours=1)) >= p.max_per_hour:
            raise RateLimited("Too many codes requested. Try again later")
        last = uow.otp.latest_created_at(user.id, purpose)
        if enforce_resend and last is not None and (now - last).total_seconds() < p.resend_seconds:
            raise RateLimited("Please wait a moment before asking for another code")
        uow.otp.purge_old(now)           # codes are useless after minutes; keep two days for support, not forever
        uow.otp.burn_open(user.id, purpose, now)
        challenge_id, code = uuid4(), generate_code()
        uow.otp.create(challenge_id, user.id, purpose, hash_code(code, challenge_id, self._otp_key), now,
                       now + timedelta(seconds=p.ttl_seconds), p.max_attempts)
        template = "otp_login" if purpose == "login" else "otp_password_reset"
        uow.outbox.enqueue(user.email, template, {"code": code, "minutes": p.ttl_seconds // 60}, now)
        return challenge_id

    def _check_code(self, uow: UnitOfWork, challenge_id: UUID, code: str, purpose: str, *,
                    consume_on_success: bool = True) -> UserRecord | None:
        """The user if the code is right; None for every kind of failure (the caller answers generically).
        A wrong code counts toward the attempt limit AND the account lockout."""
        now = self._clock.now()
        ch = uow.otp.get(challenge_id, for_update=True)
        if (ch is None or ch.purpose != purpose or ch.consumed_at is not None or ch.expires_at <= now
                or ch.attempts >= ch.max_attempts):
            return None
        user = uow.users.get(ch.user_id, for_update=True)
        if user is None or not user.is_active or user.is_locked(now) or self._sso_only(user):
            return None
        if code_matches(code, challenge_id, self._otp_key, ch.code_hash):
            if consume_on_success:
                uow.otp.consume(challenge_id, now)
            return user
        attempts = uow.otp.add_attempt(challenge_id)
        if attempts >= ch.max_attempts:
            uow.otp.consume(challenge_id, now)
        uow.users.register_failure(user.id, now, LOCK_AFTER, LOCK_MINUTES)
        audit.record(uow, None, "auth.code_failed", entity_type="user", entity_id=user.id)
        return None
