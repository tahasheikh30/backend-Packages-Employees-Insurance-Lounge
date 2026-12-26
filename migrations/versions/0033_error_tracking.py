"""Error tracking.

Revision ID: 0033
Revises: 0032
"""
from pathlib import Path

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0033_error_tracking.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TABLE error_reports;")
