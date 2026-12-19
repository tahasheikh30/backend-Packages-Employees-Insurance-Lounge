"""A request can be bought for a family member.

Revision ID: 0020
Revises: 0019
"""
from pathlib import Path

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0020_buy_for_family.sql").read_text())


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS applications_insured_dependent_idx;")
    op.execute("ALTER TABLE applications DROP COLUMN insured_dependent_id;")
