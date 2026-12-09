"""SAP SuccessFactors sign-in and directory sync.

Revision ID: 0006
Revises: 0005
"""
from pathlib import Path

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0006_sap_integration.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS directory_sync_runs")
    op.execute("DROP TABLE IF EXISTS sso_codes")
    op.execute("DROP TABLE IF EXISTS sso_requests")
    op.execute("DROP INDEX IF EXISTS employments_sf_user_id_uq")
    op.execute("ALTER TABLE employments DROP COLUMN IF EXISTS sf_user_id")
