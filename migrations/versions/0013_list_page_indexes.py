"""Indexes behind the list pages (measured at volume).

Revision ID: 0013
Revises: 0012
"""
from pathlib import Path

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0013_list_page_indexes.sql").read_text())


def downgrade() -> None:
    op.execute("DROP INDEX applications_queue_idx, claims_queue_idx, claims_employment_idx, claims_policy_idx, users_person_idx;")
