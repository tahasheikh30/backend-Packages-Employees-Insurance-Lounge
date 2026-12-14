"""System settings: the shared alert mailboxes, set in the portal.

Revision ID: 0012
Revises: 0011
"""
from pathlib import Path

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0012_system_settings.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TABLE system_settings;")
