"""Taxes and fees on top of the premium.

Revision ID: 0022
Revises: 0021
"""
from pathlib import Path

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0022_premium_charges.sql").read_text())


def downgrade() -> None:
    op.execute("ALTER TABLE applications DROP COLUMN premium_charges;")
