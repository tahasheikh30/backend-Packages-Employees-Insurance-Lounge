"""The note a claims handler leaves on a claim, and one open securities request per employment.

Revision ID: 0004
Revises: 0003
"""
from pathlib import Path

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0004_claim_review_note.sql").read_text())


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS securities_one_open_idx")
    op.execute("ALTER TABLE claims DROP COLUMN IF EXISTS review_note")
