"""When underwriting was told about a request.

Revision ID: 0018
Revises: 0017
"""
from pathlib import Path

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0018_staff_notified.sql").read_text())


def downgrade() -> None:
    op.execute("ALTER TABLE applications DROP COLUMN staff_notified_at;")
