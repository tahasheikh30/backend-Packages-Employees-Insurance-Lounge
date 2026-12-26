"""An index for each account's recent sign-ins.

Revision ID: 0032
Revises: 0031
"""
from pathlib import Path

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0032_sign_in_history.sql").read_text())


def downgrade() -> None:
    op.execute("DROP INDEX audit_log_sign_in_idx;")
