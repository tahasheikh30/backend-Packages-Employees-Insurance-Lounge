"""Per-provider underwriting and claims mailboxes.

Revision ID: 0008
Revises: 0007
"""
from pathlib import Path

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0008_provider_mailboxes.sql").read_text())


def downgrade() -> None:
    op.execute("""
    DELETE FROM user_privileges WHERE permission IN ('provider.read', 'provider.manage');
    ALTER TABLE providers DROP COLUMN underwriting_email;
    ALTER TABLE providers DROP COLUMN claims_email;
    """)
