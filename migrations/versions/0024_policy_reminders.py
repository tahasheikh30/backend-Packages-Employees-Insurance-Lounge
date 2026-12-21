"""Renewal reminders already sent.

Revision ID: 0024
Revises: 0023
"""
from pathlib import Path

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0024_policy_reminders.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TABLE policy_reminders;")
