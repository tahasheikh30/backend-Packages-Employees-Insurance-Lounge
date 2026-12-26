"""Scheduled job runs.

Revision ID: 0034
Revises: 0033
"""
from pathlib import Path

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0034_job_runs.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TABLE job_runs;")
