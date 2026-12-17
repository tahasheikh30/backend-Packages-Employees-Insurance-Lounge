"""Categories and extra icons become managed data.

Revision ID: 0016
Revises: 0015
"""
from pathlib import Path

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0016_managed_categories_icons.sql").read_text())


def downgrade() -> None:
    # Fails if a product uses a category added after the original seven, which is the safe outcome.
    op.execute(
        "DROP TABLE product_icons;"
        "ALTER TABLE products DROP CONSTRAINT products_category_fkey;"
        "ALTER TABLE products ADD CONSTRAINT products_category_check "
        "CHECK (category IN ('vehicle','home','travel','device','health','life','investment'));"
        "DROP TABLE product_categories;"
    )
