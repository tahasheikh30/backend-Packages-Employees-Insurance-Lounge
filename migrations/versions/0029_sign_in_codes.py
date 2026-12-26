"""Sign-in codes can be switched off per kind of account, by the super admin.

Revision ID: 0029
Revises: 0028
"""
from pathlib import Path

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0029_sign_in_codes.sql").read_text())


def downgrade() -> None:
    op.execute("DELETE FROM user_privileges WHERE permission = 'security.manage'; DROP TABLE sign_in_code_rules;")
