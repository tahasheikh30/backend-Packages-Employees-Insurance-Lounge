"""Allow parents as dependents.

Revision ID: 0014
Revises: 0013
"""
from pathlib import Path

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0014_parent_dependents.sql").read_text())


def downgrade() -> None:
    # Fails while any parent is still on file, which is the safe outcome: nothing is deleted.
    op.execute(
        "ALTER TABLE dependents DROP CONSTRAINT dependents_relation_check;"
        "ALTER TABLE dependents ADD CONSTRAINT dependents_relation_check CHECK (relation IN ('spouse','child'));"
    )
