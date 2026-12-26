"""The deduction files are emailed to each company's HR on a monthly schedule.

Revision ID: 0030
Revises: 0029
"""
from pathlib import Path

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0030_payroll_schedule.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TABLE payroll_sends; DROP TABLE payroll_schedule;")
