"""What an administrator sets in the portal instead of on the server: who gets which alert, and who is asked for a sign-in code."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.errors import NotFound, ValidationFailed
from app.domain.people import is_email
from app.domain.ports import Clock
from app.domain.privileges import AccountKind, Permission
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit


def _provider_view(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p[k] for k in ("id", "code", "name", "kind", "underwriting_email", "claims_email")}


def _mailbox(value: str) -> str:
    """An empty string clears the address; anything else must be exactly one valid address."""
    value = value.strip().lower()
    if value and not is_email(value):
        raise ValidationFailed("Mailbox must be a single valid email address")
    return value


def _sign_in_view(required: dict[AccountKind, bool]) -> dict[str, bool]:
    return {"employees": required[AccountKind.EMPLOYEE], "staff": required[AccountKind.STAFF]}


class PortalSettingsService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, mailbox_defaults: Mapping[str, str]) -> None:
        """`mailbox_defaults` is every shared mailbox with its value from the environment, used until an administrator saves one."""
        self._uow, self._clock, self._mailbox_defaults = uow, clock, mailbox_defaults

    # ------------------------------------------------------------------ each provider's alert mailboxes
    def list_providers(self, actor: CurrentUser) -> list[dict[str, Any]]:
        actor.require(Permission.PROVIDER_READ)
        scope = actor.provider_scope(Permission.PROVIDER_READ)
        with self._uow() as uow:
            return [_provider_view(p) for p in uow.catalogue.providers(scope.provider_ids)]

    def set_provider_mailboxes(self, actor: CurrentUser, provider_id: UUID, *, underwriting_email: str | None,
                               claims_email: str | None) -> dict[str, Any]:
        actor.require(Permission.PROVIDER_MANAGE)
        actor.assert_provider_access(Permission.PROVIDER_MANAGE, provider_id)
        with self._uow() as uow:
            provider = uow.catalogue.provider(provider_id, for_update=True)
            if provider is None:
                raise NotFound("Provider not found")
            uw = provider["underwriting_email"] if underwriting_email is None else _mailbox(underwriting_email)
            cl = provider["claims_email"] if claims_email is None else _mailbox(claims_email)
            uow.catalogue.set_provider_mailboxes(provider_id, uw, cl)
            audit.record(uow, actor, "provider.mailboxes_changed", entity_type="provider", entity_id=provider_id,
                         underwriting_set=bool(uw), claims_set=bool(cl))
            return _provider_view({**provider, "underwriting_email": uw, "claims_email": cl})

    # ------------------------------------------------------------------ shared alert mailboxes
    def get_mailboxes(self, actor: CurrentUser) -> dict[str, str]:
        actor.require(Permission.INTEGRATION_READ)
        with self._uow() as uow:
            return self._mailbox_view(uow)

    def set_mailboxes(self, actor: CurrentUser, changes: dict[str, str | None]) -> dict[str, str]:
        actor.require(Permission.INTEGRATION_MANAGE)
        now = self._clock.now()
        with self._uow() as uow:
            changed = {k: _mailbox(v) for k, v in changes.items() if v is not None}
            for key, value in changed.items():
                uow.settings.set(key, value, actor.id, now)
            # Which settings changed and whether each is now on or off; never the addresses.
            states: dict[str, Any] = {k: ("set" if v else "cleared") for k, v in changed.items()}
            audit.record(uow, actor, "settings.mailboxes_changed", entity_type="system_settings", **states)
            return self._mailbox_view(uow)

    def _mailbox_view(self, uow: UnitOfWork) -> dict[str, str]:
        saved = uow.settings.all()
        return {k: saved.get(k, env) for k, env in self._mailbox_defaults.items()}

    # ------------------------------------------------------------------ emailed sign-in codes
    def get_sign_in_codes(self, actor: CurrentUser) -> dict[str, bool]:
        actor.require(Permission.SECURITY_MANAGE)
        with self._uow() as uow:
            return _sign_in_view(uow.sign_in_rules.code_required())

    def set_sign_in_codes(self, actor: CurrentUser, wanted: dict[AccountKind, bool]) -> dict[str, bool]:
        actor.require(Permission.SECURITY_MANAGE)
        now = self._clock.now()
        with self._uow() as uow:
            before = uow.sign_in_rules.code_required()
            changed = {kind: required for kind, required in wanted.items() if required != before[kind]}
            for kind, required in changed.items():
                uow.sign_in_rules.set(kind, required, actor.id, now)
            if changed:
                states: dict[str, Any] = {kind.value: "on" if required else "off" for kind, required in changed.items()}
                audit.record(uow, actor, "settings.sign_in_codes_changed", entity_type="sign_in_code_rules", **states)
            return _sign_in_view(uow.sign_in_rules.code_required())
