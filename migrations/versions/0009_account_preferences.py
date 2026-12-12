"""Saved display choices per account.

Revision ID: 0009
Revises: 0008
"""
from pathlib import Path

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0009_account_preferences.sql").read_text())


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN preferences;")
