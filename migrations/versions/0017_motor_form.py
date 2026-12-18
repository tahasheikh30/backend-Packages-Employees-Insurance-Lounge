"""Customer profile on the person and documents on an application.

Revision ID: 0017
Revises: 0016
"""
from pathlib import Path

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0017_motor_form.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TABLE application_documents; ALTER TABLE persons DROP COLUMN profile_enc;")
