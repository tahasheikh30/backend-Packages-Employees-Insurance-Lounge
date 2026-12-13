"""IGI Securities account opening by pictures (CNIC front and back, cheque leaf).

Revision ID: 0010
Revises: 0009
"""
from pathlib import Path

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0010_securities_pictures.sql").read_text())


def downgrade() -> None:
    # The pictures go; the old answers cannot come back, so the columns return empty and optional.
    op.execute(
        """
        DROP TABLE securities_documents;
        ALTER TABLE securities_requests DROP CONSTRAINT securities_requests_id_company_key;
        ALTER TABLE securities_requests
            ADD COLUMN iban_enc bytea, ADD COLUMN iban_last4 char(4), ADD COLUMN nominee_name text, ADD COLUMN nominee_relation text,
            ADD COLUMN experience text, ADD COLUMN risk_comfort text;
        """
    )
