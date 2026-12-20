"""Family purchases record the employee's declaration.

Revision ID: 0021
Revises: 0020
"""
from pathlib import Path

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0021_insured_declaration.sql").read_text())


def downgrade() -> None:
    op.execute("ALTER TABLE applications DROP COLUMN insured_declared_at;")
