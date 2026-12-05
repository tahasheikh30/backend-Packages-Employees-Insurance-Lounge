"""Baseline schema.

Revision ID: 0001
Revises:
"""
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_TABLES = [
    "audit_log", "notifications_outbox", "idempotency_keys", "securities_requests",
    "claim_documents", "claims", "payroll_exports", "payroll_export_formats", "deduction_lines",
    "deduction_consents", "policies", "application_members", "applications",
    "employee_upload_batches", "product_discounts", "plan_rates", "plans", "products",
    "user_provider_access", "providers", "otp_challenges", "user_company_access", "users",
    "dependents", "employments", "persons", "companies",
]


def upgrade() -> None:
    sql = (Path(__file__).resolve().parent.parent / "sql" / "0001_baseline.sql").read_text()
    op.execute(sql)


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS audit_log_chain() CASCADE")
    op.execute("DROP FUNCTION IF EXISTS audit_log_immutable() CASCADE")
