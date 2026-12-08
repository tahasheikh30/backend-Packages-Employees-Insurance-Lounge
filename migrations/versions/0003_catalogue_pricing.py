"""Pricing strategy per product, premium period per application.

Revision ID: 0003
Revises: 0002
"""
from pathlib import Path

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0003_catalogue_pricing.sql").read_text())


def downgrade() -> None:
    op.execute("ALTER TABLE applications DROP COLUMN IF EXISTS premium_period")
    op.execute("ALTER TABLE products DROP COLUMN IF EXISTS pricing_strategy")
