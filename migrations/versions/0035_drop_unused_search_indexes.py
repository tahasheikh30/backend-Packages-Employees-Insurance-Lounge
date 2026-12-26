"""Drop search indexes that row level security made unusable.

Revision ID: 0035
Revises: 0034
"""
from pathlib import Path

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0035_drop_unused_search_indexes.sql").read_text())


def downgrade() -> None:
    op.execute("CREATE INDEX persons_full_name_trgm_idx ON persons USING gin (full_name gin_trgm_ops);"
               "CREATE INDEX employments_employee_no_trgm_idx ON employments USING gin (employee_no gin_trgm_ops);"
               "CREATE INDEX policies_number_trgm_idx ON policies USING gin (policy_number gin_trgm_ops);")
