"""Claims capture: amounts, details, settlement and document kinds.

Revision ID: 0026
Revises: 0025
"""
from pathlib import Path

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0026_claims_capture.sql").read_text())


def downgrade() -> None:
    op.execute("""ALTER TABLE claim_documents DROP COLUMN kind;
        ALTER TABLE claims DROP CONSTRAINT claims_settled_has_date,
        DROP COLUMN amount_claimed, DROP COLUMN claim_details, DROP COLUMN approved_amount, DROP COLUMN settled_amount,
        DROP COLUMN decided_at, DROP COLUMN settled_at;
        UPDATE plans SET terms = terms - 'detail_keys' - 'optional_keys' WHERE terms->'detail_keys' ? 'beneficiary_cnic';""")
