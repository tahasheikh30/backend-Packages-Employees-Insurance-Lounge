"""One connection, one transaction, every repository bound to it. Commits on a clean exit and rolls
back on any exception, so a use case is all-or-nothing and its audit entry commits with it."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import TracebackType
from typing import Any

from app.core.database import Database
from app.domain import row_access
from app.repositories.applications import ApplicationRepository
from app.repositories.audit import AuditRepository
from app.repositories.catalogue import CatalogueRepository
from app.repositories.claims import ClaimRepository
from app.repositories.companies import CompanyRepository
from app.repositories.dashboard import DashboardRepository
from app.repositories.deductions import DeductionRepository
from app.repositories.dependents import DependentRepository
from app.repositories.directory_runs import DirectoryRunRepository
from app.repositories.employments import EmploymentRepository
from app.repositories.error_reports import ErrorReportRepository
from app.repositories.health import HealthRepository
from app.repositories.idempotency import IdempotencyRepository
from app.repositories.otp import OtpRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.payroll import PayrollRepository
from app.repositories.payroll_schedule import PayrollScheduleRepository
from app.repositories.policies import PolicyRepository
from app.repositories.policy_history import PolicyHistoryRepository
from app.repositories.row_access import apply_row_access
from app.repositories.securities import SecuritiesRepository
from app.repositories.settings import SettingsRepository
from app.repositories.sign_in_rules import SignInRuleRepository
from app.repositories.sso import SsoRepository
from app.repositories.users import UserRepository


class UnitOfWork:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._conn: Any = None

    def __enter__(self) -> UnitOfWork:
        self._conn = self._db.acquire()
        c = self._conn
        try:
            apply_row_access(c, row_access.current())
        except BaseException:
            self._db.release(c)
            raise
        self.users, self.otp, self.audit = UserRepository(c), OtpRepository(c), AuditRepository(c)
        self.companies, self.employments, self.outbox = CompanyRepository(c), EmploymentRepository(c), OutboxRepository(c)
        self.catalogue, self.dependents = CatalogueRepository(c), DependentRepository(c)
        self.applications, self.idempotency = ApplicationRepository(c), IdempotencyRepository(c)
        self.policies, self.deductions, self.payroll = PolicyRepository(c), DeductionRepository(c), PayrollRepository(c)
        self.claims, self.securities = ClaimRepository(c), SecuritiesRepository(c)
        self.sso, self.directory_runs = SsoRepository(c), DirectoryRunRepository(c)
        self.settings, self.dashboard, self.policy_history = SettingsRepository(c), DashboardRepository(c), PolicyHistoryRepository(c)
        self.sign_in_rules = SignInRuleRepository(c)
        self.payroll_schedule = PayrollScheduleRepository(c)
        self.error_reports = ErrorReportRepository(c)
        self.health = HealthRepository(c)
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        try:
            if exc_type is None:
                self._db.commit(self._conn)
            else:
                self._db.rollback(self._conn)
        finally:
            self._db.release(self._conn)
            self._conn = None

    @contextmanager
    def savepoint(self) -> Iterator[None]:
        """A nested all-or-nothing block: used so one bad spreadsheet row cannot spoil the others."""
        self._sp = getattr(self, "_sp", 0) + 1
        name = f"sp_{self._sp}"
        with self._conn.cursor() as cur:
            cur.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            with self._conn.cursor() as cur:
                cur.execute(f"ROLLBACK TO SAVEPOINT {name}")
                cur.execute(f"RELEASE SAVEPOINT {name}")
            raise
        else:
            with self._conn.cursor() as cur:
                cur.execute(f"RELEASE SAVEPOINT {name}")
