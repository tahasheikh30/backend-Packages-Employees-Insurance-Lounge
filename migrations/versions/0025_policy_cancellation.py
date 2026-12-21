"""Policy cancellation with a settlement.

Revision ID: 0025
Revises: 0024
"""
from pathlib import Path

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0025_policy_cancellation.sql").read_text())


def downgrade() -> None:
    op.execute("""ALTER TABLE policies DROP CONSTRAINT policies_cancelled_has_settlement,
        DROP COLUMN cancellation_requested_at, DROP COLUMN cancellation_reason, DROP COLUMN cancelled_at, DROP COLUMN cancelled_by,
        DROP COLUMN cancel_effective_date, DROP COLUMN cancel_basis, DROP COLUMN cancel_earned, DROP COLUMN cancel_refund,
        DROP COLUMN cancel_shortfall, DROP COLUMN cancel_note;""")
