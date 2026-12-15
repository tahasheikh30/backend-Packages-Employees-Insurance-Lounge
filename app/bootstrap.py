"""Create the very first administrator of a real deployment:

    python -m app.bootstrap --username it.admin --email it.admin@your-company.example

The password is typed at a hidden prompt (never on the command line, never printed, never stored anywhere but as a hash).
It works only while the system has no staff account at all. After that, administrators are created in the portal."""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Callable
from uuid import UUID

from app.config import Settings
from app.container import Container, build_container
from app.domain.errors import AppError, ConfigError, Conflict, ValidationFailed
from app.domain.passwords import validate_new_password
from app.domain.ports import Clock, PasswordHasher
from app.domain.privileges import AccountKind, Preset, preset_grants
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.admin import EMAIL_PATTERN, USERNAME_PATTERN


def create_first_admin(uow_factory: Callable[[], UnitOfWork], hasher: PasswordHasher, clock: Clock, *,
                       username: str, email: str, password: str) -> UUID:
    username, email = username.strip().lower(), email.strip().lower()
    if not USERNAME_PATTERN.match(username):
        raise ValidationFailed("Username must be 3 to 80 characters: letters, digits and . _ @ -")
    if len(email) > 254 or not EMAIL_PATTERN.match(email):
        raise ValidationFailed("Email is not valid")
    validate_new_password(password, username=username)
    with uow_factory() as uow:
        uow.users.lock_first_admin()
        if uow.users.any_staff_exists():
            raise Conflict("A staff account already exists. Create further administrators in the portal.")
        uid = uow.users.create(username=username, email=email, kind=AccountKind.STAFF, password_hash=hasher.hash(password),
                               person_id=None, now=clock.now(), must_change=False)
        uow.users.replace_grants(uid, preset_grants(Preset.SUPER_ADMIN, frozenset(), frozenset()), uid)
        audit.record(uow, uid, "user.first_admin_created", entity_type="user", entity_id=uid)
    return uid


def ask_password(ask: Callable[[str], str]) -> str:
    first = ask("Password: ")
    if ask("Repeat the password: ") != first:
        raise ValidationFailed("The two passwords are not the same")
    return first


def main(argv: list[str] | None = None, *, ask: Callable[[str], str] = getpass.getpass, container: Container | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create the first administrator of a new deployment.")
    parser.add_argument("--username", required=True)
    parser.add_argument("--email", required=True)
    args = parser.parse_args(argv)
    try:
        c = container or build_container(Settings.from_env(os.environ))   # refuse bad settings before asking for a password
        password = ask_password(ask)
        uid = create_first_admin(lambda: UnitOfWork(c.db), c.hasher, c.clock, username=args.username, email=args.email, password=password)
    except (AppError, ConfigError) as exc:
        print(f"Not created: {exc}", file=sys.stderr)  # noqa: T201
        return 1
    print(f"Administrator '{args.username.strip().lower()}' created ({uid}). Sign in with the password you just typed.")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
