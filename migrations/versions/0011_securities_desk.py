"""Securities desk: review note, version and updated_at on requests.

Revision ID: 0011
Revises: 0010
"""
from pathlib import Path

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0011_securities_desk.sql").read_text())


def downgrade() -> None:
    op.execute("ALTER TABLE securities_requests DROP COLUMN review_note, DROP COLUMN version, DROP COLUMN updated_at;")
