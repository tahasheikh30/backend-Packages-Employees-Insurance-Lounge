"""The passport is a kind of paper a travel request takes.

Revision ID: 0019
Revises: 0018
"""
from pathlib import Path

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parent.parent / "sql" / "0019_travel_documents.sql").read_text())


def downgrade() -> None:
    op.execute("DELETE FROM application_documents WHERE kind = 'passport';")
    op.execute("ALTER TABLE application_documents DROP CONSTRAINT application_documents_kind_check;")
    op.execute("ALTER TABLE application_documents ADD CONSTRAINT application_documents_kind_check CHECK (kind IN ('delivery_order',"
               "'registration_certificate','cnic_front','cnic_back','picture_1','picture_2','picture_3','picture_4','picture_5',"
               "'picture_6','picture_7','picture_8'));")
