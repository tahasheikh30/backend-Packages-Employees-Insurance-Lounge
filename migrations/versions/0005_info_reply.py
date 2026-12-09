"""The employee's answer to a request for more information.

Revision ID: 0005
Revises: 0004
"""
from pathlib import Path

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0005_info_reply.sql").read_text())


def downgrade() -> None:
    op.execute("ALTER TABLE applications DROP COLUMN IF EXISTS reply_note")
