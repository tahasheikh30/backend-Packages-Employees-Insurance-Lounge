"""Indexes behind the policy search and the staff dashboard.

Revision ID: 0028
Revises: 0027
"""
from pathlib import Path

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0028_search_and_report_indexes.sql").read_text())


def downgrade() -> None:
    # The extension stays: something else may have started to use it.
    op.execute("DROP INDEX persons_full_name_trgm_idx, employments_employee_no_trgm_idx, policies_number_trgm_idx, "
               "policies_active_employment_idx, policies_active_end_idx, deduction_lines_period_idx;")
