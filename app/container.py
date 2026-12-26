"""Composition root: the one place that builds the object graph. Everything else receives its
dependencies; nothing creates its own. Tests build a container with fakes (see tests/conftest.py)."""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.config import Settings
from app.core.clock import SystemClock
from app.core.crypto import BlindIndex, FieldCipher
from app.core.database import Database, PooledDatabase, bypasses_row_security
from app.core.hasher import BcryptHasher
from app.core.notifier import ConsoleNotifier, SmtpNotifier
from app.core.saml import Saml
from app.core.spreadsheet import ExcelReader
from app.core.successfactors import SuccessFactorsDirectory
from app.core.tokens import JwtCodec
from app.domain import application_documents
from app.domain.errors import ConfigError
from app.domain.otp import OtpPolicy
from app.domain.ports import Clock, EmployeeDirectory, Notifier, PasswordHasher, SamlAuthority, SpreadsheetReader, TokenCodec
from app.repositories.unit_of_work import UnitOfWork
from app.services.accounts import AccountService
from app.services.applications import ApplicationService
from app.services.audit_log import AuditLogService
from app.services.auth import AuthService
from app.services.catalogue import CatalogueService
from app.services.catalogue_look import CatalogueLookService
from app.services.claims import ClaimService
from app.services.companies import CompanyService
from app.services.dashboard import DashboardService
from app.services.deductions import DeductionService
from app.services.dependents import DependentService
from app.services.directory_sync import DirectorySyncService
from app.services.employees import EmployeeService
from app.services.error_tracking import ErrorTracker
from app.services.health import HealthService
from app.services.notifications import NotificationService
from app.services.payroll import PayrollService
from app.services.payroll_schedule import PayrollScheduleService
from app.services.plans import PlanService
from app.services.policies import PolicyService
from app.services.policy_cancellation import PolicyCancellationService
from app.services.policy_history import EmployerPolicyHistory, InsurerPolicyHistory
from app.services.policy_lifecycle import PolicyLifecycleService
from app.services.portal_settings import PortalSettingsService
from app.services.products import ProductService
from app.services.securities import SecuritiesService
from app.services.sso import SsoService
from app.services.staff_alerts import StaffAlerts
from app.services.underwriting import UnderwritingService


@dataclass
class Container:
    settings: Settings
    db: Database
    clock: Clock
    hasher: PasswordHasher
    tokens: TokenCodec
    notifier: Notifier
    auth: AuthService
    accounts: AccountService
    companies: CompanyService
    portal_settings: PortalSettingsService
    audit_log: AuditLogService
    employees: EmployeeService
    notifications: NotificationService
    catalogue: CatalogueService
    dependents: DependentService
    applications: ApplicationService
    products: ProductService
    plans: PlanService
    catalogue_look: CatalogueLookService
    underwriting: UnderwritingService
    policies: PolicyService
    policy_lifecycle: PolicyLifecycleService
    cancellations: PolicyCancellationService
    deductions: DeductionService
    payroll: PayrollService
    payroll_schedule: PayrollScheduleService
    claims: ClaimService
    securities: SecuritiesService
    dashboard: DashboardService
    insurer_history: InsurerPolicyHistory
    employer_history: EmployerPolicyHistory
    errors: ErrorTracker
    health: HealthService
    sso: SsoService | None = None
    directory_sync: DirectorySyncService | None = None


def build_container(settings: Settings, *, db: Database | None = None, clock: Clock | None = None,
                    notifier: Notifier | None = None, reader: SpreadsheetReader | None = None,
                    hasher: PasswordHasher | None = None, saml: SamlAuthority | None = None,
                    directory: EmployeeDirectory | None = None, frontend_url: str = "https://localhost") -> Container:
    clock = clock or SystemClock()
    db = db or PooledDatabase(settings.database_url, 1, settings.db_pool_max, statement_timeout_ms=settings.db_statement_timeout_ms)
    if settings.environment == "production" and bypasses_row_security(db):
        raise ConfigError("DATABASE_URL logs in as a superuser or BYPASSRLS role, which switches row level security off. "
                          "Use an ordinary role (see docs/GO_LIVE.md)")
    hasher = hasher or BcryptHasher(settings.bcrypt_rounds)
    tokens = JwtCodec(settings.jwt_secret, settings.session_hours, clock)
    cipher, blind = FieldCipher(settings.field_encryption_key), BlindIndex(settings.blind_index_key)
    otp_key = hashlib.sha256(b"otp:" + settings.jwt_secret.encode()).digest()
    policy = OtpPolicy(settings.otp_ttl_seconds, settings.otp_max_attempts, settings.otp_resend_seconds)

    def uow() -> UnitOfWork:
        return UnitOfWork(db)

    def request_documents(application_id: str) -> tuple[int, bytes | None]:
        """What was sent with a request, as one zip for the underwriting email. Opened only at the moment of sending."""
        with uow() as u:
            rows = u.applications.documents_with_content(UUID(application_id))
        items = [(r["kind"], r["mime_type"], cipher.decrypt_bytes(bytes(r["content_enc"]), application_documents.CONTEXT)) for r in rows]
        return len(items), application_documents.bundle(items)

    def payroll_file(company_id: str, export_id: str) -> bytes:
        with uow() as u:
            content = u.payroll.content(UUID(company_id), UUID(export_id))
        if content is None:
            raise LookupError("The payroll file is gone")       # the delivery is retried, never sent without its file
        return content

    notifier = notifier or _notifier(settings, cipher, request_documents, payroll_file)

    saml = saml or (Saml(settings.saml) if settings.saml else None)
    directory = directory or (SuccessFactorsDirectory(settings.successfactors, clock) if settings.successfactors else None)
    sso_on = saml is not None                    # employees sign in with SAP; staff keep password + OTP
    employees = EmployeeService(uow, clock, hasher, cipher, blind, reader or ExcelReader(), sso_only=sso_on)
    catalogue = CatalogueService(uow, clock, settings.catalogue_cache_seconds)
    errors = ErrorTracker(uow, clock, settings.errors_email)
    alerts = StaffAlerts(settings.underwriting_email, settings.claims_email, settings.securities_email, cipher)
    return Container(
        errors=errors, health=HealthService(uow, clock, errors),
        settings=settings, db=db, clock=clock, hasher=hasher, tokens=tokens, notifier=notifier,
        auth=AuthService(uow, clock, hasher, tokens, policy, otp_key, sso_enforced=sso_on),
        accounts=AccountService(uow, clock, hasher),
        companies=CompanyService(uow),
        portal_settings=PortalSettingsService(uow, clock, {
            "default_underwriting_email": settings.underwriting_email, "default_claims_email": settings.claims_email,
            "securities_email": settings.securities_email, "errors_email": settings.errors_email}),
        audit_log=AuditLogService(uow, clock, settings.audit_full_verify_seconds),
        employees=employees,
        notifications=NotificationService(uow, clock, notifier, errors, settings.email_senders),
        catalogue=catalogue,
        dependents=DependentService(uow, clock, cipher, blind),
        applications=ApplicationService(uow, clock, catalogue, alerts, cipher),
        products=ProductService(uow, clock),
        plans=PlanService(uow, clock),
        catalogue_look=CatalogueLookService(uow),
        underwriting=UnderwritingService(uow, clock, cipher),
        policies=PolicyService(uow, clock, alerts),
        policy_lifecycle=PolicyLifecycleService(uow, clock),
        cancellations=PolicyCancellationService(uow, clock),
        deductions=DeductionService(uow, clock),
        payroll=PayrollService(uow, clock),
        payroll_schedule=PayrollScheduleService(uow, clock),
        claims=ClaimService(uow, clock, alerts),
        securities=SecuritiesService(uow, clock, cipher, alerts),
        dashboard=DashboardService(uow, clock),
        insurer_history=InsurerPolicyHistory(uow),
        employer_history=EmployerPolicyHistory(uow),
        sso=SsoService(uow, clock, tokens, saml, settings.saml.frontend_url if settings.saml else frontend_url) if saml else None,
        directory_sync=DirectorySyncService(uow, clock, directory, employees) if directory else None,
    )


def _notifier(s: Settings, cipher: FieldCipher | None = None, documents: Callable[[str], tuple[int, bytes | None]] | None = None,
              payroll_file: Callable[[str, str], bytes] | None = None) -> Any:
    if s.notifier == "console":
        return ConsoleNotifier()
    return SmtpNotifier(s.smtp_host, s.smtp_port, s.smtp_user, s.smtp_password, s.smtp_from, cipher, documents, payroll_file)
