"""Which rows the database lets the current piece of work touch.

This is the backstop behind `AccessScope`: PostgreSQL enforces it (row level security), so a query that forgets to filter still
returns nothing of anybody else's. A signed-in request is narrowed to its caller. Work with no caller (sign-in, scheduled jobs,
first-time setup) runs unrestricted."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.privileges import DIMENSION, AccountKind, Dimension, Grant, Permission


def _stays_within_companies(grant: Grant) -> bool:
    """True when the grant gives no reason to see another company's rows."""
    if grant.permission is Permission.CATALOGUE_READ:             # plans and prices: nobody's personal rows
        return True
    return DIMENSION[grant.permission] is Dimension.COMPANY and not grant.everything


@dataclass(frozen=True)
class RowAccess:
    everything: bool = False
    person_id: UUID | None = None                       # an employee: their own rows
    company_ids: frozenset[UUID] = frozenset()          # company staff: those companies' rows

    @classmethod
    def for_user(cls, user: CurrentUser) -> RowAccess:
        """Company staff are limited to their companies. Underwriting, administration and the securities desk work across them."""
        if not user.is_active:
            return cls()
        if user.kind is AccountKind.EMPLOYEE:
            return cls(person_id=user.person_id)
        grants = user.grants.values()
        if not all(_stays_within_companies(g) for g in grants):
            return cls(everything=True)
        return cls(company_ids=frozenset().union(*(g.targets for g in grants)))


UNRESTRICTED = RowAccess(everything=True)
_current: ContextVar[RowAccess] = ContextVar("row_access", default=UNRESTRICTED)


def current() -> RowAccess:
    return _current.get()


def bind(access: RowAccess) -> None:
    """Narrow the rest of this request. Each request has its own context, so there is nothing to undo."""
    _current.set(access)


@contextmanager
def unrestricted() -> Iterator[None]:
    """For the few jobs that must look across the boundary, such as recognising a person who already works elsewhere in the group."""
    token = _current.set(UNRESTRICTED)
    try:
        yield
    finally:
        _current.reset(token)
