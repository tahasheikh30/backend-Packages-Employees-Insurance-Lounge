"""Products get a description and an icon, managed in the staff portal.

Revision ID: 0015
Revises: 0014
"""
from pathlib import Path

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0015_product_presentation.sql").read_text())


def downgrade() -> None:
    op.execute("ALTER TABLE products DROP COLUMN icon; ALTER TABLE products DROP COLUMN description;")
