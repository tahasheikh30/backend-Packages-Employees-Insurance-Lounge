"""Mark takaful plans.

Revision ID: 0023
Revises: 0022
"""
from pathlib import Path

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0023_takaful_plans.sql").read_text())


def downgrade() -> None:
    op.execute("UPDATE plans SET terms = terms - 'takaful' - 'wakala_fee_percent' WHERE terms ? 'takaful';")
